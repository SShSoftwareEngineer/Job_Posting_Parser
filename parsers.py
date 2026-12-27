"""
Parsing of Telegram messages, emails and vacancy pages of the site
Разбор сообщений Telegram, писем и страниц вакансий с сайта
"""

import base64
import binascii
import json
import re
import urllib.parse
from abc import ABC, abstractmethod
from collections import ChainMap
from dataclasses import dataclass, field
from datetime import datetime
from email import message_from_bytes, policy
from email.message import EmailMessage
from typing import Any

from bs4 import BeautifulSoup, Comment, Tag
from config_handler import config, Repls, Selector
from configs.config import MessageSources, MessageTypes, VacancyAttrs
from utils import str_to_numeric, parse_date_string, html_to_text, normalize_vacancy_url


class MessageParser(ABC):
    """
    Base class of the parsers
    Базовый класс парсеров
    """

    @abstractmethod
    def parse(self, **options: Any) -> Any:
        """
        Parse the source passed in the keyword arguments
        Разбирает источник, переданный именованными аргументами
        """


class TgRawParser(MessageParser):
    """
    Parser of a Telegram message as a whole
    Парсер сообщения Telegram целиком
    """

    def parse(self, **options: Any) -> dict:
        """
        Take the common fields of a message and detect its type
        Берет общие поля сообщения и определяет его тип

        Args:
            options: `message` - Telethon message object
        Returns:
            Fields of a raw message record, empty without a message
        """

        message = options.get('message', None)
        if message is None:
            return {}
        if hasattr(message, 'text'):
            message_text = message.text
        elif hasattr(message, 'raw_message'):
            message_text = message.raw_message
        elif hasattr(message, 'message'):
            message_text = message.message
        else:
            message_text = ''
        message_type = tg_detect_message_type(message_text or '')
        parsed_data = {
            'date': message.date.astimezone(),
            'message_id': message.id,
            'email_uid': None,
            'text': message_text,
            'message_source_id': MessageSources.TELEGRAM.value,
            'message_type_id': message_type.get_message_type_id(message_type),
        }
        # Подсчет успешно распарсенных полей / Counting successfully parsed fields
        parsed_fields = ['date', 'message_id', 'text']
        if error := missing_fields_error(parsed_data, parsed_fields):
            parsed_data['raw_parsing_error'] = error
        return parsed_data


class TgVacancyParser(MessageParser):
    """
    Parser of a Telegram message with vacancies
    Парсер сообщения Telegram с вакансиями
    """

    @staticmethod
    def vacancy_split(text: str) -> list[str]:
        """
        Split a message into vacancies by empty lines, keeping the empty lines inside a vacancy
        Делит сообщение на вакансии по пустым строкам, сохраняя пустые строки внутри вакансии
        """

        text = text.replace('\n\n', 'Possible_Vacancy_Splitter')
        pattern = fr'((?:{"|".join(config.tg_vacancy_text_signs.splitter_pattern)}).*?)(Possible_Vacancy_Splitter)'
        text = re.sub(pattern, r'\1\n\n', text)
        text = text.replace('Possible_Vacancy_Splitter', '\n')
        return text.split('\n\n')

    @staticmethod
    def strip_markup(line: str) -> str:
        """
        Remove the Markdown marks and double spaces of a line
        Убирает из строки разметку Markdown и двойные пробелы
        """

        return re.sub(r'[*_`]+', '', line).replace('  ', ' ')

    @staticmethod
    def parse_position_line(line: str, parsed_data: dict) -> None:
        """
        Take the position and the company from the first line of a vacancy
        Берет позицию и компанию из первой строки вакансии

        Args:
            line: The line without markup
            parsed_data: Parsed attributes by ID, changed by the method
        """

        matching = re.split(f"{'|'.join(config.tg_vacancy_text_signs.position_company)}", line)
        parsed_data[VacancyAttrs.POSITION.attr_id] = matching[0]
        if len(matching) > 1:
            parsed_data[VacancyAttrs.COMPANY.attr_id] = matching[1]

    @staticmethod
    def parse_requirements_line(line: str, parsed_data: dict) -> bool:
        """
        Take the location, experience and salary from the second line of a vacancy
        Берет локацию, опыт и зарплату из второй строки вакансии

        Args:
            line: The line without markup
            parsed_data: Parsed attributes by ID, changed by the method
        Returns:
            True if the line gives the experience without a location, as the newer messages do
        """

        signs = config.tg_vacancy_text_signs.location_experience
        matching = re.search(f'(?:(.+), )?{config.regex_patterns.numeric}? ?({"|".join(signs)})', line)
        if matching:
            parsed_data[VacancyAttrs.LOCATION.attr_id] = matching.group(1)
            # A sign without a number means no experience / Признак без числа означает отсутствие опыта
            years = matching.group(2)
            parsed_data[VacancyAttrs.EXPERIENCE.attr_id] = str_to_numeric(years) if years else 0
        set_salary(parsed_data, line)
        return bool(matching and not matching.group(1))

    def parse_vacancy(self, vacancy_text: str) -> dict | None:
        """
        Extract the attributes of one vacancy
        Извлекает атрибуты одной вакансии

        Returns:
            Attributes by attribute ID and 'message_parsing_error', None if the text is not a vacancy
        """

        # Извлечение строк с необходимой информацией / Extracting lines with the necessary information
        strings = vacancy_text.split('\n')
        if len(strings) < 2:
            return None  # A single line is not a vacancy / Одна строка - не вакансия
        requirements_line = self.strip_markup(strings[1])
        parsed_data: dict[int | str, str | int | float | None] = {}
        # Extracting the vacancy description /Извлечение описания вакансии
        parsed_data[VacancyAttrs.JOB_DESC_PREV.attr_id] = '\n'.join(strings[2:-2] if len(strings) > 4 else [])
        # Extracting the position and company name / Извлечение позиции, названия компании
        self.parse_position_line(self.strip_markup(strings[0]), parsed_data)
        # Extracting the company location and experience requirements / Извлечение локации компании, опыта работы
        location_omitted = self.parse_requirements_line(requirements_line, parsed_data)
        # Extracting full vacancy text URL on the website / Извлечение URL вакансии на сайте
        matching_url = re.search(config.regex_patterns.url, vacancy_text)
        if matching_url:
            parsed_data[VacancyAttrs.URL.attr_id] = normalize_vacancy_url(matching_url.group(0))
        # Extracting subscription to job vacancy messages / Извлечение информации о подписке рассылки
        subscription = re.sub(f'{"|".join(config.tg_vacancy_text_signs.subscription)}', '',
                              self.strip_markup(strings[-1]))
        if subscription:
            parsed_data[VacancyAttrs.SUBSCRIPTION.attr_id] = subscription.strip('\"\' *_`')
        # Подсчет успешно распарсенных полей / Counting successfully parsed fields
        parsed_field_ids = [VacancyAttrs.POSITION.attr_id, VacancyAttrs.JOB_DESC_PREV.attr_id,
                            VacancyAttrs.LOCATION.attr_id, VacancyAttrs.EXPERIENCE.attr_id,
                            VacancyAttrs.SALARY_FROM.attr_id, VacancyAttrs.SALARY_TO.attr_id,
                            VacancyAttrs.COMPANY.attr_id, VacancyAttrs.URL.attr_id,
                            VacancyAttrs.SUBSCRIPTION.attr_id]
        # Newer messages have no location / В новых сообщениях локации нет
        if location_omitted:
            parsed_field_ids.remove(VacancyAttrs.LOCATION.attr_id)
        # The salary stands in the second line, amounts in the description are not it
        # Зарплата стоит во второй строке, суммы из описания к ней не относятся
        parsed_data['message_parsing_error'] = get_parsing_error(parsed_data, parsed_field_ids, requirements_line)
        return parsed_data

    def parse(self, **options: Any) -> list[dict]:
        """
        Extract the vacancies of a message
        Извлекает вакансии из сообщения

        Args:
            options: `text` - message text
        Returns:
            Attributes of each vacancy by attribute ID, and 'message_parsing_error'
        """

        text = options.get('text', None)
        if not text:
            return []
        # Разделение текста сообщения Telegram с несколькими вакансиями на отдельные части по двойным переносам строк
        # Process each part of the text / Обработка каждой части текста сообщения
        vacancies = (self.parse_vacancy(part.strip()) for part in self.vacancy_split(text))
        return [vacancy for vacancy in vacancies if vacancy is not None]


class TgStatisticParser(MessageParser):
    """
    Parser of a Telegram message with statistics
    Парсер сообщения Telegram со статистикой
    """

    @staticmethod
    def set_numeric_attr(text: str, patterns: list[str]) -> None | int | float:
        """
        Find the number that follows any of the signatures
        Находит число, стоящее после любой из сигнатур
        """

        result = None
        pattern = f"(?:({'|'.join(patterns)}):? +)({config.regex_patterns.numeric})"
        match = re.search(pattern, text)
        if match and len(match.groups()) >= 2:
            result = str_to_numeric(match.group(2))
        return result

    def parse(self, **options: Any) -> dict:
        """
        Extract the statistics of a message
        Извлекает статистику из сообщения

        Args:
            options: `text` - message text
        Returns:
            Fields of a statistics record, empty without a text
        """

        text = options.get('text', None)
        if not text:
            return {}
        # Extracting numerical values / Извлечение числовых значений
        signs = config.tg_statistic_text_signs
        parsed_data: dict[str, int | float | str | None] = {
            'vacancies_in_30d': self.set_numeric_attr(text, signs.vacancies_in_30d),
            'candidates_online': self.set_numeric_attr(text, signs.candidates_online),
            'responses_to_vacancies': self.set_numeric_attr(text, signs.responses_to_vacancies),
            'vacancies_per_week': self.set_numeric_attr(text, signs.vacancies_per_week),
            'candidates_per_week': self.set_numeric_attr(text, signs.candidates_per_week),
        }
        # Extracting salary information / Извлечение информации о зарплате
        pattern = f"(?:({'|'.join(config.tg_statistic_text_signs.salary)}):? +){config.regex_patterns.salary_range}"
        match = re.search(pattern, text)
        if match and len(match.groups()) >= 3:
            parsed_data['min_salary'] = str_to_numeric(match.group(2))
            parsed_data['max_salary'] = str_to_numeric(match.group(3))
        # Подсчет успешно распарсенных полей / Counting successfully parsed fields
        parsed_fields = ['vacancies_in_30d', 'candidates_online', 'responses_to_vacancies', 'vacancies_per_week',
                         'candidates_per_week']
        if error := missing_fields_error(parsed_data, parsed_fields):
            parsed_data['stat_parsing_error'] = error
        return parsed_data


class EmailRawParser(MessageParser):
    """
    Parser of a letter as a whole
    Парсер письма целиком
    """

    @staticmethod
    def read_body(email_message: EmailMessage) -> dict[str, Any]:
        """
        Take the plain text and the HTML of a letter
        Берет из письма простой текст и HTML

        Returns:
            'text' and 'html', empty if the letter has no such part
        """

        body: dict[str, Any] = {'text': '', 'html': ''}
        if email_message.is_multipart():
            for part in email_message.walk():
                content_type = part.get_content_type()
                if content_type == 'text/plain':
                    body['text'] = part.get_content()
                elif content_type == 'text/html':
                    body['html'] = part.get_content()
            return body
        try:
            content = email_message.get_content()
            body['html' if email_message.get_content_type() == 'text/html' else 'text'] = content
        except (KeyError, AttributeError, UnicodeDecodeError, LookupError) as err:
            # Decoding errors: take the payload as it is / Ошибки декодирования: берем содержимое как есть
            print(err.__class__.__name__, str(err))
            payload = email_message.get_payload(decode=True)
            body['text'] = payload.decode('utf-8', errors='ignore') if isinstance(payload, bytes) else str(payload)
        return body

    def parse(self, **options: Any) -> dict:
        """
        Decode a letter, take its text and HTML and detect its type
        Декодирует письмо, берет его текст и HTML и определяет тип

        Args:
            options: `email_uid` and `email_body` - the UID and the data of a letter from the server
        Returns:
            Fields of the letter, empty without both arguments
        """

        email_uid = options.get('email_uid', None)
        email_body = options.get('email_body', None)
        if not email_uid or not email_body:
            return {}
        # Получаем объект сообщения электронной почты (email.message.Message или EmailMessage)
        email_message = message_from_bytes(email_body[b'RFC822'], policy=policy.default)
        # Extract the text / Извлекаем текст
        date = parse_date_string(email_message['Date'])
        parsed_data: dict[str, Any] = {'email_uid': email_uid,
                                       'message_id': None,
                                       'date': date.astimezone() if date else None,
                                       **self.read_body(email_message),
                                       'message_source_id': MessageSources.EMAIL.value}
        # Определение типа сообщения / Determining the message type
        message_type = email_detect_message_type(parsed_data['html'])
        parsed_data['message_type_id'] = message_type.get_message_type_id(message_type)
        # Only what the parsing needs is saved / Сохраняется только то, что нужно для разбора
        parsed_data['html'] = clean_email_html(parsed_data['html'])
        parsed_data['text'] = clean_email_text(parsed_data['text'])
        # Подсчет успешно распарсенных полей / Counting successfully parsed fields
        parsed_fields = ['email_uid', 'date', 'text', 'html']
        if error := missing_fields_error(parsed_data, parsed_fields):
            parsed_data['raw_parsing_error'] = error
        return parsed_data


class EmailVacancyParser(MessageParser):
    """
    Base class of the parsers of vacancy letters: a letter is a list of vacancy cards
    Базовый класс парсеров писем с вакансиями: письмо - это список карточек вакансий
    """

    # Attribute IDs that every card is expected to give / ID атрибутов, ожидаемых от каждой карточки
    expected_fields: tuple[int, ...] = ()

    @abstractmethod
    def find_cards(self, soup: BeautifulSoup) -> list[Tag]:
        """
        Find the vacancy cards of a letter
        Находит карточки вакансий письма
        """

    @abstractmethod
    def parse_card(self, card: Tag) -> tuple[dict, str]:
        """
        Extract the attributes of one card
        Извлекает атрибуты одной карточки

        Returns:
            Attributes by attribute ID and the source text of the salary
        """

    @staticmethod
    def add_position(position_url_tag: Tag | None, parsed_data: dict) -> None:
        """
        Add the position and the address of a vacancy taken from its link
        Добавляет позицию и адрес вакансии, взятые из ее ссылки
        """

        if position_url_tag:
            parsed_data[VacancyAttrs.POSITION.attr_id] = position_url_tag.get_text(strip=True)
            # URL находится в атрибуте href
            parsed_data[VacancyAttrs.URL.attr_id] = get_real_url(str(position_url_tag.get('href') or ''))

    @staticmethod
    def add_description(description_tag: Tag | None, parsed_data: dict) -> None:
        """
        Add the beginning of the job description
        Добавляет начало описания вакансии
        """

        if description_tag and (description := description_tag.get_text(strip=True)):
            parsed_data[VacancyAttrs.JOB_DESC_PREV.attr_id] = remove_repl(description,
                                                                          config.email_vacancy_repls.job_desc_prev)

    def parse(self, **options: Any) -> list[dict]:
        """
        Extract the vacancies from the HTML of a letter
        Извлекает вакансии из HTML письма

        Args:
            options: `html` - HTML of the letter
        Returns:
            Attributes of each vacancy by attribute ID, and 'message_parsing_error'
        """

        parsed_vacancies_data: list[dict] = []
        html = options.get('html', None)
        if not html:
            return parsed_vacancies_data
        # Create a BeautifulSoup object for parsing the HTML page with the job posting text
        # Создаем объект BeautifulSoup для парсинга HTML-страницы с текстом вакансии
        soup = BeautifulSoup(html, 'lxml')
        # Обработка каждой части HTML сообщения с вакансией
        for card in self.find_cards(soup):
            parsed_data, salary_text = self.parse_card(card)
            # Подсчет успешно распарсенных полей / Counting successfully parsed fields
            parsed_data['message_parsing_error'] = get_parsing_error(parsed_data, list(self.expected_fields),
                                                                     salary_text)
            parsed_vacancies_data.append(parsed_data)
        return parsed_vacancies_data


class EmailVacancyParserVer0(EmailVacancyParser):
    """
    Parser of vacancy letters of the format used up to 24.01.2025
    Парсер писем с вакансиями в формате, действовавшем до 24.01.2025
    """

    expected_fields = (VacancyAttrs.POSITION.attr_id, VacancyAttrs.URL.attr_id, VacancyAttrs.COMPANY.attr_id,
                       VacancyAttrs.SALARY_FROM.attr_id, VacancyAttrs.SALARY_TO.attr_id,
                       VacancyAttrs.EXPERIENCE.attr_id, VacancyAttrs.JOB_DESC_PREV.attr_id)

    def find_cards(self, soup: BeautifulSoup) -> list[Tag]:
        """
        The cards of the first splitter selector that finds anything
        Карточки по первому из селекторов-разделителей, который что-то находит
        """

        # Разделение HTML сообщения с несколькими вакансиями на отдельные части по заданному тегу и стилю
        for splitter in config.email_vacancy_sel_0.splitter_selectors:
            if cards := find_all_by(soup, splitter):
                return cards
        return []

    @staticmethod
    def parse_location_experience_salary(card: Tag, parsed_data: dict) -> str:
        """
        Take the location, experience and salary that stand in one line of a card
        Берет локацию, опыт и зарплату, стоящие в одной строке карточки

        Args:
            card: Vacancy card
            parsed_data: Parsed attributes by ID, changed by the method
        Returns:
            The source text of the salary, may be empty
        """

        sels = config.email_vacancy_sel_0
        line_tag = find_by(card, sels.location_experience_salary_selector)
        if not line_tag or not (line := line_tag.get_text(strip=True)):
            return ''
        # Salary / Извлечение информации о зарплате
        salary_tag = find_by(line_tag, sels.salary_selector)
        salary_text = salary_tag.get_text(strip=True) if salary_tag else ''
        set_salary(parsed_data, salary_text)
        # Remove the salary to leave the location and experience / Убираем зарплату, остаются локация и опыт
        # Extracting a company location and experience requirements / Извлечение локации компании, опыта работы
        parts = [part.strip() for part in line.replace(salary_text, '').strip().split('·')]
        # The mark of a product company is neither a location nor experience
        # Отметка о продуктовой компании - не локация и не опыт
        parts = [part for part in parts if part and 'Український продукт' not in part]
        experience_text = parts[0] if parts else None
        if len(parts) >= 2:
            experience_text = parts[1]
            parsed_data[VacancyAttrs.LOCATION.attr_id] = parts[0]
        if experience := str_to_numeric(remove_repl(experience_text, config.web_vacancy_repls.experience)):
            parsed_data[VacancyAttrs.EXPERIENCE.attr_id] = experience
        return salary_text

    def parse_card(self, card: Tag) -> tuple[dict, str]:
        """
        Extract the attributes of one card
        Извлекает атрибуты одной карточки

        Returns:
            Attributes by attribute ID and the source text of the salary
        """

        sels = config.email_vacancy_sel_0
        parsed_data: dict[int | str, str | int | float | None] = {}
        # Извлечение позиции и URL
        self.add_position(find_by(card, sels.position_url_selector), parsed_data)
        # Company name / Извлечение названия компании
        company_tag = find_by(card, sels.company_selector)
        if company_tag and (company := company_tag.get_text(strip=True)):
            parsed_data[VacancyAttrs.COMPANY.attr_id] = remove_repl(company, config.email_vacancy_repls.pos_comp)
        # Location, experience and salary / Извлечение локации компании, опыта работы, зарплаты
        salary_text = self.parse_location_experience_salary(card, parsed_data)
        # Description: the first <p> after the main table / Описание: первый <p> после таблицы с основными данными
        self.add_description(find_by(card, sels.job_desc_prev_selector), parsed_data)
        return parsed_data, salary_text


class EmailVacancyParserVer1(EmailVacancyParser):
    """
    Parser of vacancy letters of the format used after 24.01.2025
    Парсер писем с вакансиями в формате, действующем после 24.01.2025
    """

    expected_fields = (VacancyAttrs.POSITION.attr_id, VacancyAttrs.URL.attr_id,
                       VacancyAttrs.SALARY_FROM.attr_id, VacancyAttrs.SALARY_TO.attr_id,
                       VacancyAttrs.EXPERIENCE.attr_id, VacancyAttrs.EMPLOYMENT.attr_id,
                       VacancyAttrs.CANDIDATE_LOCATIONS.attr_id, VacancyAttrs.JOB_DESC_PREV.attr_id,
                       VacancyAttrs.SUBSCRIPTION.attr_id)

    def find_cards(self, soup: BeautifulSoup) -> list[Tag]:
        """
        Find the vacancy cards of a letter
        Находит карточки вакансий письма
        """

        # Разделение HTML сообщения с несколькими вакансиями на отдельные части по заданному тегу и стилю
        return find_all_by(soup, config.email_vacancy_sel_1.splitter_selector)

    @staticmethod
    def parse_company(card: Tag, parsed_data: dict) -> None:
        """
        Take the company name of a card
        Берет название компании из карточки
        """

        sels = config.email_vacancy_sel_1
        company_div_tag = find_by(card, sels.company_div_selector)
        if company_div_tag:
            company_span_tag = find_by(company_div_tag, sels.company_span_selector)
            if company_span_tag:
                parsed_data[VacancyAttrs.COMPANY.attr_id] = company_span_tag.get_text(strip=True)

    @staticmethod
    def parse_details(card: Tag, parsed_data: dict) -> None:
        """
        Take the experience, English level, work format and location that stand in one line of a card
        Берет опыт, уровень английского, формат работы и локацию, стоящие в одной строке карточки

        Args:
            card: Vacancy card
            parsed_data: Parsed attributes by ID, changed by the method
        """

        details_tag = find_by(card, config.email_vacancy_sel_1.experience_lingvo_worktype_location_selector)
        if not details_tag:
            return
        repls = config.web_vacancy_repls
        parts = [part.strip() for part in details_tag.get_text().split('·')]
        parts += [''] * (4 - len(parts))  # Missing details are empty / Отсутствующие детали - пустые
        if parts[0]:
            # Extracting the experience requirements / Извлечение опыта работы
            matching = re.search(
                f'{config.regex_patterns.numeric}? ?({"|".join(repls.experience.remove)})', parts[0])
            if matching:
                parsed_data[VacancyAttrs.EXPERIENCE.attr_id] = (
                    str_to_numeric(remove_repl(matching.group(1), repls.experience)))
                if matching.group(1) is None and matching.group(2) is not None:
                    parsed_data[VacancyAttrs.EXPERIENCE.attr_id] = 0
        if parts[1]:
            # Extracting the lingvo level / Извлечение уровня знания языка
            parsed_data[VacancyAttrs.LINGVO.attr_id] = remove_repl(parts[1], repls.lingvo)
        if parts[2]:
            # Extracting work format / Извлечение формата работы
            parsed_data[VacancyAttrs.EMPLOYMENT.attr_id] = remove_repl(parts[2], repls.employment)
        if parts[3]:
            # Extracting candidate locations / Извлечение локации соискателей
            parsed_data[VacancyAttrs.CANDIDATE_LOCATIONS.attr_id] = remove_repl(parts[3], repls.candidate_locations)

    def parse_card(self, card: Tag) -> tuple[dict, str]:
        """
        Extract the attributes of one card
        Извлекает атрибуты одной карточки

        Returns:
            Attributes by attribute ID and the source text of the salary
        """

        sels = config.email_vacancy_sel_1
        parsed_data: dict[int | str, str | int | float | None] = {}
        # Извлечение позиции и URL
        self.add_position(card.select_one(sels.position_url_selector), parsed_data)
        # Salary / Извлечение информации о зарплате
        salary_tag = card.select_one(sels.salary_selector)
        salary_text = salary_tag.get_text(strip=True) if salary_tag else ''
        set_salary(parsed_data, salary_text)
        # Company name by the selector / Извлечение названия компании по селектору
        self.parse_company(card, parsed_data)
        # Details: experience, English, work format, location / Детали: опыт, английский, формат работы, локация
        self.parse_details(card, parsed_data)
        # Description / Извлекаем описание вакансии
        self.add_description(find_by(card, sels.job_desc_prev_selector), parsed_data)
        # Subscription / Извлекаем параметры подписки
        subscription_tag = find_by(card, sels.subscription_selector)
        if subscription_tag:
            parsed_data[VacancyAttrs.SUBSCRIPTION.attr_id] = remove_repl(subscription_tag.get_text(strip=True),
                                                                         config.email_vacancy_repls.subscription)
        return parsed_data, salary_text


@dataclass
class PageData:
    """
    What the blocks of a vacancy page give; several blocks add to the same field
    Что дают блоки страницы вакансии; в одно поле добавляют несколько блоков
    """

    attributes: dict[int | str, str | int | float | None] = field(default_factory=dict)
    # Инициализируем список заметок / Initializing the notes list
    notes: list[str] = field(default_factory=list)
    tech_stack: dict[str, str] = field(default_factory=dict)
    lingvo: list[str] = field(default_factory=list)
    employment: list[str] = field(default_factory=list)
    # Whether the page states them at all / Указаны ли они на странице вообще
    has_skills_block: bool = False
    has_languages: bool = False


class WebVacancyParser(MessageParser):
    """
    Parser of a vacancy page of the site
    Парсер страницы вакансии на сайте
    """

    @staticmethod
    def parse_header(soup: BeautifulSoup, data: PageData) -> None:
        """
        Take the position, company, description and address of a vacancy
        Берет позицию, компанию, описание и адрес вакансии
        """

        sels = config.web_vacancy_sel
        # Position / Извлечение позиции
        position_tag = soup.select_one(sels.position_selector)
        if position_tag:
            # Badges and the salary stand inside the title / Пометки и зарплата стоят внутри заголовка
            for extra_tag in position_tag.select(sels.position_extra_selector):
                extra_tag.decompose()
            data.attributes[VacancyAttrs.POSITION.attr_id] = html_to_text(position_tag.get_text(strip=True))
        # Company / Компания
        company_tag = soup.select_one(sels.company_selector)
        if company_tag:
            data.attributes[VacancyAttrs.COMPANY.attr_id] = html_to_text(company_tag.get_text(strip=True))
        elif soup.title and (position := data.attributes.get(VacancyAttrs.POSITION.attr_id)):
            # A page without the company block names it in the title of the window
            # Страница без блока компании называет ее в заголовке окна
            title_pattern = re.escape(str(position)) + sels.title_company_pattern
            if matching := re.match(title_pattern, soup.title.get_text(strip=True)):
                data.attributes[VacancyAttrs.COMPANY.attr_id] = matching.group(1)
        # Job description / Описание вакансии
        job_desc_tag = find_by(soup, sels.job_desc_selector)
        if job_desc_tag:
            data.attributes[VacancyAttrs.JOB_DESC.attr_id] = html_to_text(str(job_desc_tag))
        # URL of the vacancy / URL вакансии
        url_tag = find_by(soup, sels.url_selector)
        if url_tag:
            data.attributes[VacancyAttrs.URL.attr_id] = normalize_vacancy_url(str(url_tag.get('href') or ''))

    @staticmethod
    def parse_tech_stack(soup: BeautifulSoup, data: PageData) -> None:
        """
        Take the skills of the page outside the job card
        Берет навыки со страницы вне карточки вакансии
        """

        sels = config.web_vacancy_sel
        # Extracting tech stack / Извлечение технического стека
        tech_stack_h2 = soup.find(lambda tag: tag.name == 'h2' and any(
            ['skills' in tag.get_text().lower(), 'досвід' in tag.get_text().lower()]))
        tech_stack_tag = tech_stack_h2.find_next('table') if tech_stack_h2 else None
        if tech_stack_tag:
            data.tech_stack.update(table_parsing(tech_stack_tag))
        more_tech_stack_div = find_by(soup, sels.more_tech_stack_selector)
        more_tech_stack_tag = more_tech_stack_div.find_next('table') if more_tech_stack_div else None
        if more_tech_stack_tag:
            data.tech_stack.update(table_parsing(more_tech_stack_tag))
        second_tech_stack = soup.select(sels.second_tech_stack_selector)
        # Some pages have no block of skills at all / На части страниц блока навыков нет совсем
        data.has_skills_block = bool(tech_stack_tag or second_tech_stack)
        if second_tech_stack:
            second_tech_stack_list = second_tech_stack[0].get_text(strip=True).split(', ')
            second_tech_stack_dict = dict.fromkeys(second_tech_stack_list, '')
            # Merge dictionaries, first dictionary has higher priority
            data.tech_stack = second_tech_stack_dict | data.tech_stack
        # Удаляем сведения о языках, случайно попавшие в технический стек
        data.tech_stack.pop('English', None)
        data.tech_stack.pop('Ukrainian', None)
        data.tech_stack.pop('Russian', None)
        for tech, skill in data.tech_stack.items():
            if skill and (note := remove_repl(f'{tech}: {skill}', config.web_vacancy_repls.notes)):
                data.notes.append(note)

    @staticmethod
    def parse_languages(soup: BeautifulSoup, data: PageData) -> None:
        """
        Take the language requirements of the page outside the job card
        Берет требования к языкам со страницы вне карточки вакансии
        """

        repls = config.web_vacancy_repls
        # Filling the lingvo level / Заполнение уровня знания языка
        lingvo_h2 = soup.find(lambda tag: tag.name == 'h2' and any(
            ['language' in tag.get_text().lower(), 'мовами' in tag.get_text().lower()]))
        lingvo_tag = lingvo_h2.find_next('table') if lingvo_h2 else None
        lingvo = table_parsing(lingvo_tag) if lingvo_tag else {}
        data.has_languages = bool(lingvo)
        if lingvo:
            # The English level is taken separately / Уровень английского извлекаем отдельно
            for english in ('English', 'Англійська'):
                if lingvo.get(english) and (level := remove_repl(lingvo.pop(english), repls.lingvo)):
                    data.lingvo.append(level)
            # Other languages go to notes / Требования к остальным языкам записываем в заметки
            for language, skill in lingvo.items():
                if note := remove_repl(f'{language}: {skill}', repls.notes):
                    data.notes.append(note)

    @staticmethod
    def collect_requirements(ul_tag: Tag, data: PageData) -> list[str]:
        """
        Read the items of the requirements list and take their notes
        Читает пункты списка требований и забирает примечания к ним
        """

        requirements: list[str] = []
        all_li_tag = ul_tag.find_all('li')
        # Collect the main and extra information of each item / Собираем основную и дополнительную информацию
        for index, li_tag in enumerate(all_li_tag or []):
            info_tag = li_tag.find('strong')
            if info_tag:
                info_tag_text = html_to_text(info_tag.get_text(strip=True))
                if info_tag_text and info_tag_text not in requirements:
                    requirements.append(info_tag_text)
            if index in [0, 3]:  # 0 - Experience, 3 - Lingvo
                note_tag = li_tag.find('small')  # примечания отправляем в заметки
                if note_tag:
                    data.notes.append(note_tag.get_text(strip=True))
        return requirements

    def parse_card_requirements(self, ul_tag: Tag, data: PageData) -> str:
        """
        Take the requirements and the salary from the first block of the job card
        Берет требования и зарплату из первого блока карточки вакансии

        Returns:
            The source text of the salary, may be empty
        """

        repls = config.web_vacancy_repls
        requirements = self.collect_requirements(ul_tag, data)
        salary_text = ''
        # A salary in the second line is parsed and removed / Зарплату из второй строки разбираем и убираем
        if len(requirements) >= 2 and requirements[1].find('$') != -1:
            # Extracting salary information / Извлечение информации о зарплате
            salary_text = requirements[1]
            set_salary(data.attributes, salary_text)
            del requirements[1]
        # The list of requirements / Разбор списка требований
        for index, req_str in enumerate(requirements):
            match index:
                case 0:  # Experience / Опыт
                    experience = re.search(config.regex_patterns.numeric,
                                           remove_repl(req_str, repls.experience) or '')
                    if experience:
                        data.attributes[VacancyAttrs.EXPERIENCE.attr_id] = str_to_numeric(experience[0])
                case 1:  # Work format / Формат работы
                    if work_format := remove_repl(req_str, repls.employment):
                        data.employment.append(work_format)
                case 2:  # Candidate locations / Локации кандидатов
                    data.attributes[VacancyAttrs.CANDIDATE_LOCATIONS.attr_id] = (
                        remove_repl(req_str, repls.candidate_locations))
                case 3:  # Languages / Языки
                    self.add_card_language(req_str, data)
                case _:  # Other requirements go to notes / Прочие требования - в заметки
                    data.notes.append(req_str)
        return salary_text

    @staticmethod
    def add_card_language(requirement: str, data: PageData) -> None:
        """
        Add the language level of the job card, an unknown text goes to notes
        Добавляет уровень языка из карточки вакансии, незнакомый текст идет в заметки
        """

        repls = config.web_vacancy_repls
        lingvo_in_card = remove_repl(requirement, repls.lingvo)
        if lingvo_in_card in ChainMap(*repls.lingvo.repl).keys():
            data.lingvo.append(str(lingvo_in_card))
            data.has_languages = True
        elif lingvo_in_card:
            data.notes.append(lingvo_in_card)

    @staticmethod
    def parse_card_skills(ul_tag: Tag, data: PageData) -> None:
        """
        Take the main technology and the skills from the second block of the job card
        Берет основную технологию и навыки из второго блока карточки вакансии
        """

        main_tech_tag = ul_tag.select_one(config.web_vacancy_sel.main_tech_selector)
        if main_tech_tag:
            data.attributes[VacancyAttrs.MAIN_TECH.attr_id] = html_to_text(main_tech_tag.get_text(strip=True))
        tech_stack_tag = ul_tag.find('table')
        if tech_stack_tag:
            data.has_skills_block = True
            data.tech_stack.update(table_parsing(tech_stack_tag))

    @staticmethod
    def add_offices(offices_text: str, data: PageData) -> None:
        """
        Add the offices of the company, another text in their place goes to notes
        Добавляет офисы компании, другой текст на их месте идет в заметки
        """

        repls = config.web_vacancy_repls
        for remove_sign in repls.offices.remove:
            if offices_text.find(remove_sign) != -1:
                data.attributes[VacancyAttrs.OFFICES.attr_id] = remove_repl(offices_text, repls.offices)
                offices_text = ''
        if offices_text:
            data.notes.append(offices_text)

    def parse_card_company(self, ul_tag: Tag, data: PageData) -> None:
        """
        Take the characteristics of the company from the third block of the job card
        Берет характеристики компании из третьего блока карточки вакансии
        """

        repls = config.web_vacancy_repls
        all_li_tag = ul_tag.find_all('li')
        for index, li_tag in enumerate(all_li_tag or []):
            item_text = html_to_text(li_tag.get_text(strip=True))
            match index:
                case 0:  # Work format / Формат работы
                    if work_format := remove_repl(item_text, repls.employment):
                        data.employment.append(work_format)
                case 1:  # Domain / Сфера
                    data.attributes[VacancyAttrs.DOMAIN.attr_id] = remove_repl(item_text, repls.domain)
                case 2:  # Company type / Тип компании
                    data.attributes[VacancyAttrs.COMPANY_TYPE.attr_id] = remove_repl(item_text, repls.company_type)
                case 3:  # Company offices / Офисы компании
                    self.add_offices(item_text, data)
                case _:  # Other characteristics go to notes / Прочие сведения - в заметки
                    data.notes.append(item_text)

    def parse_job_card(self, soup: BeautifulSoup, data: PageData) -> str:
        """
        Take the attributes from the three blocks of the job card
        Берет атрибуты из трех блоков карточки вакансии

        Returns:
            The source text of the salary, may be empty
        """

        # Job card processing / Разбор карточки вакансии
        job_card_tag = soup.select_one(config.web_vacancy_sel.job_card_selector)
        all_ul_tag = job_card_tag.find_all('ul', recursive=False) if job_card_tag else []
        if len(all_ul_tag) != 3:
            return ''
        # Block 1: requirements / Блок № 1. Требования вакансии
        salary_text = self.parse_card_requirements(all_ul_tag[0], data)
        # Блок № 2. Требования к навыкам / Filling in the skills table from card
        self.parse_card_skills(all_ul_tag[1], data)
        # Block 3: the company / Блок № 3. Характеристики компании
        self.parse_card_company(all_ul_tag[2], data)
        return salary_text

    def parse(self, **options: Any) -> dict:
        """
        Extract the vacancy attributes from the HTML of its page
        Извлекает атрибуты вакансии из HTML ее страницы

        Args:
            options: `html` - HTML of the page
        Returns:
            Attributes by attribute ID and 'web_parsing_error', empty without HTML
        """

        html = options.get('html', None)
        if not html:
            return {}
        soup = BeautifulSoup(html, 'lxml')
        data = PageData()
        self.parse_header(soup, data)
        self.parse_tech_stack(soup, data)
        self.parse_languages(soup, data)
        salary_text = self.parse_job_card(soup, data)
        parsed_data = data.attributes
        if data.tech_stack:
            parsed_data[VacancyAttrs.TECH_STACK.attr_id] = ', '.join(sorted(data.tech_stack.keys()))
        if data.lingvo:
            parsed_data[VacancyAttrs.LINGVO.attr_id] = ', '.join(sorted(set(data.lingvo)))
        if data.employment:
            parsed_data[VacancyAttrs.EMPLOYMENT.attr_id] = ', '.join(data.employment)
        if data.notes:
            parsed_data[VacancyAttrs.NOTES.attr_id] = '\n'.join(sorted(set(data.notes)))
        # Подсчет успешно распарсенных полей / Counting successfully parsed fields
        parsed_field_ids = [VacancyAttrs.POSITION.attr_id, VacancyAttrs.COMPANY.attr_id,
                            VacancyAttrs.JOB_DESC.attr_id, VacancyAttrs.URL.attr_id,
                            VacancyAttrs.SALARY_FROM.attr_id, VacancyAttrs.SALARY_TO.attr_id,
                            VacancyAttrs.EXPERIENCE.attr_id, VacancyAttrs.CANDIDATE_LOCATIONS.attr_id,
                            VacancyAttrs.LINGVO.attr_id, VacancyAttrs.EMPLOYMENT.attr_id,
                            VacancyAttrs.DOMAIN.attr_id, VacancyAttrs.COMPANY_TYPE.attr_id,
                            VacancyAttrs.MAIN_TECH.attr_id, VacancyAttrs.TECH_STACK.attr_id, ]
        if not data.has_languages:
            parsed_field_ids.remove(VacancyAttrs.LINGVO.attr_id)
        if not data.has_skills_block:
            parsed_field_ids.remove(VacancyAttrs.TECH_STACK.attr_id)
        parsed_data['web_parsing_error'] = get_parsing_error(parsed_data, parsed_field_ids, salary_text)
        return parsed_data


def table_parsing(two_col_table: Tag) -> dict[str, str]:
    """
    Read a two-column table into a dictionary
    Читает таблицу из двух колонок в словарь
    """

    result_dict = {}
    for table_row in two_col_table.find_all('tr') or []:
        table_cols = table_row.find_all('td')
        if len(table_cols) == 2:
            result_dict.update({table_cols[0].get_text(strip=True): table_cols[1].get_text(strip=True)})
    return result_dict


def tg_detect_message_type(msg_text: str) -> MessageTypes:
    """
    Detect the type of a Telegram message by the signatures in its text
    Определяет тип сообщения Telegram по сигнатурам в тексте
    """
    result = MessageTypes.TG_UNKNOWN
    for config_type_name in type(config.tg_messages_signs).model_fields:
        matching = re.search(f"{'|'.join(getattr(config.tg_messages_signs, config_type_name))}", msg_text)
        if matching:
            result = MessageTypes.get_message_type_by_config_name(config_type_name)
    if all([result == MessageTypes.TG_UNKNOWN, len(msg_text) < 10, msg_text.find(' ') == -1]):
        result = MessageTypes.TG_SERVICE
    return result


def email_detect_message_type(email_html: str) -> MessageTypes:
    """
    Detect the type of a letter by the tags of its HTML
    Определяет тип письма по тегам его HTML
    """

    result = MessageTypes.EMAIL_UNKNOWN
    soup = BeautifulSoup(email_html, 'lxml')
    for vacancy_signs in config.email_messages_signs.vacancy:
        if find_all_by(soup, vacancy_signs):
            result = MessageTypes.EMAIL_VACANCY
    return result


def clean_email_html(email_html: str) -> str:
    """
    Keep only the vacancy cards of a letter, with the direct addresses of the vacancies instead of the tracking links.
    Unsubscribe and settings links, tracking pixels and everything around the cards are removed
    Оставляет только карточки вакансий письма с прямыми адресами вакансий вместо ссылок отслеживания.
    Ссылки отписки и настроек, пиксели отслеживания и все вокруг карточек удаляется

    Returns:
        The cleaned HTML; a letter without cards keeps its text, only without links and pictures
    """

    if not email_html:
        return email_html
    soup = BeautifulSoup(email_html, 'lxml')
    for tag in soup(['head', 'script', 'style', 'meta', 'link', 'img']):
        tag.decompose()
    for comment in soup.find_all(string=lambda text: isinstance(text, Comment)):
        comment.extract()
    for tag in soup.find_all(True):
        for attr_name in ('src', 'srcset', 'background'):
            del tag[attr_name]
        if tag.has_attr('href'):
            if address := get_real_url(str(tag['href'])):
                tag['href'] = address
            else:
                del tag['href']
    selectors = [*config.email_messages_signs.vacancy, config.email_vacancy_sel_1.splitter_selector,
                 *config.email_vacancy_sel_0.splitter_selectors]
    found: list[Tag] = []
    for selector in selectors:
        found.extend(find_all_by(soup, selector))
    found_ids = {id(card) for card in found}
    # The outermost cards in the order of the letter / Внешние карточки в порядке письма
    cards = [tag for tag in soup.find_all(True)
             if id(tag) in found_ids and not any(id(parent) in found_ids for parent in tag.parents)]
    if not cards:
        return str(soup)
    # A table cell is kept inside a table / Ячейка таблицы остается внутри таблицы
    parts = [f'<table><tr>{card}</tr></table>' if card.name == 'td' else str(card) for card in cards]
    return f'<html><body>{''.join(parts)}</body></html>'


def clean_email_text(text: str) -> str:
    """
    Keep only the direct addresses of vacancies among the links of the plain text of a letter
    Оставляет из ссылок текстовой части письма только прямые адреса вакансий
    """

    return re.sub(r'https?://[^\s"\'<>)\]]+', lambda match: get_real_url(match.group(0)) or '', text)


def email_vacancy_parser(date: datetime) -> MessageParser:
    """
    The parser of the letter format used on the date
    Парсер формата письма, действовавшего на эту дату
    """

    if date.replace(tzinfo=None) <= datetime(2025, 1, 24):
        return EmailVacancyParserVer0()
    return EmailVacancyParserVer1()


def remove_repl(text: str | None, patterns: Repls) -> str | None:
    """
    Replace a text that matches a known variant and remove the unnecessary fragments
    Заменяет текст, совпавший с известным вариантом, и убирает лишние фрагменты

    Returns:
        The cleaned text, or None if the source text is empty
    """
    if text is None or text.strip() == '':
        return None
    for repl_dict in patterns.repl:
        for key, value in repl_dict.items():
            if text in sorted(value, key=len, reverse=True):
                text = key
    for pattern in sorted(patterns.remove, key=len, reverse=True):
        text = text.replace(pattern, '')
    return text.strip()


def set_salary(parsed_data: dict, salary_text: str) -> None:
    """
    Add the salary bounds found in a text to the parsed attributes
    Добавляет к разобранным атрибутам границы зарплаты, найденные в тексте

    Args:
        parsed_data: Parsed attributes by ID, changed by the function
        salary_text: Text that ends with the salary, may be empty
    """

    salary_min, salary_max = get_salary(salary_text)
    if salary_min:
        parsed_data[VacancyAttrs.SALARY_FROM.attr_id] = salary_min
    if salary_max:
        parsed_data[VacancyAttrs.SALARY_TO.attr_id] = salary_max


def get_salary(salary_str: str) -> tuple[float | None, float | None]:
    """
    Extract a salary range or a single salary from the end of a string
    Извлекает вилку или одну сумму зарплаты из конца строки

    Returns:
        Lower and upper bounds, both None if there is no salary
    """
    salary_from = salary_to = None
    # Commas between thousands are not decimal points / Запятые между разрядами тысяч - не десятичные
    salary_str = re.sub(r'(?<=\d),(?=\d{3}(?!\d))', '', salary_str)
    matching = re.search(fr'{config.regex_patterns.salary_range}\Z', salary_str)
    if matching:
        if len(matching.groups()) == 2:
            salary_from = str_to_numeric(matching.groups()[-2])
            salary_to = str_to_numeric(matching.groups()[-1])
    else:
        matching = re.search(fr'{config.regex_patterns.salary}\Z', salary_str)
        if matching:
            salary_from = str_to_numeric(matching.groups()[-1])
            salary_to = salary_from
    return salary_from, salary_to


def get_real_url(link: str) -> str | None:
    """
    Take the address of a vacancy out of a Mandrill tracking link or a direct link
    Извлекает адрес вакансии из ссылки отслеживания Mandrill или из прямой ссылки

    Args:
        link: Link like https://mandrillapp.com/track/click/...?p=... or a direct one
    Returns:
        The normalized address of the vacancy, or None if there is none, so that nothing else is saved or requested
    """
    address: str | None = link
    try:
        # Извлекаем параметр p из URL
        parsed = urllib.parse.urlparse(link)
        params = urllib.parse.parse_qs(parsed.query)
        if parsed.hostname == 'mandrillapp.com' and 'p' in params:
            # Value of the `p` parameter / Значение параметра p
            base64_data = params['p'][0]
            # Корректируем padding для base64. Base64 строка должна быть кратна 4
            base64_data += '=' * (-len(base64_data) % 4)
            # Декодируем base64. Пробуем оба варианта декодирования
            try:
                decoded_bytes = base64.urlsafe_b64decode(base64_data)
            except binascii.Error:
                decoded_bytes = base64.b64decode(base64_data)
            # Парсим JSON и извлекаем вложенный JSON из поля 'p'
            inner_json = json.loads(json.loads(decoded_bytes.decode('utf-8'))['p'])
            # Извлекаем реальный URL, декодируем экранированные слэши
            address = inner_json['url'].replace('\\/', '/')
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        print(f'Unable to retrieve URL from a tracking link: {type(e).__name__}')
        return None
    return normalize_vacancy_url(address)


def attr_checker(attr_name: str, required_attrs: list[str]) -> dict:
    """
    Build a search condition for BeautifulSoup: the tag attribute holds all the required values
    Строит условие поиска для BeautifulSoup: атрибут тега содержит все требуемые значения

    Args:
        attr_name: Attribute name; for 'style' and 'class' the case and the order of values do not matter
        required_attrs: Values that must be present
    Returns:
        Keyword argument for `find` and `find_all`
    """
    if attr_name.lower() == 'style':

        def checker(value: Any) -> Any:
            """
            Check that all the styles are present
            Проверяет, что есть все стили
            """
            if not value:
                return False
            # Split the style string / Разбиваем строку стиля на отдельные стили
            styles = [stl.strip().lower() for stl in value.split(';') if stl.strip()]
            # All the styles are present / Все заданные стили есть
            return all(req_stl in styles for req_stl in required_attrs)

    elif attr_name.lower() in ('class', 'class_'):

        def checker(value: Any) -> Any:
            """
            Check that all the classes are present
            Проверяет, что есть все классы
            """
            if not value:
                return False
            # class_ в виде списка, разбиваем значения на отдельные классы
            if isinstance(value, list):
                classes = [clss.lower() for clss in value]
            else:
                classes = [clss.lower() for clss in value.split()]
            # All the classes are present / Все заданные классы есть
            return all(req_clss.lower() in classes for req_clss in required_attrs)

    else:

        def checker(value: Any) -> Any:
            """
            Check that all the substrings are present
            Проверяет, что есть все подстроки
            """
            if not value:
                return False
            return all(req_val in str(value) for req_val in required_attrs)

    key = 'class_' if attr_name.lower() == 'class' else attr_name
    return {key: checker}


def find_by(tag: Tag, selector: Selector) -> Tag | None:
    """
    The first element inside a tag that matches a selector of the settings
    Первый элемент внутри тега, подходящий под селектор из настроек
    """

    return tag.find(selector.tag, **attr_checker(selector.attr_name, selector.attr_value))


def find_all_by(tag: Tag, selector: Selector) -> list[Tag]:
    """
    All the elements inside a tag that match a selector of the settings
    Все элементы внутри тега, подходящие под селектор из настроек
    """

    return tag.find_all(selector.tag, **attr_checker(selector.attr_name, selector.attr_value))


def format_lost_fields(names: list[str], expected: int) -> str:
    """
    Error text: how many of the expected fields are lost and which ones
    Текст ошибки: сколько из ожидаемых полей потеряно и какие
    """

    return f'{len(names)} | {expected}, {', '.join(names)}'


def missing_fields_error(parsed_data: dict, fields: list[str]) -> str | None:
    """
    Describe the fields that have no value, None if all of them have one
    Описывает поля без значения, None - если значения есть у всех
    """

    lost = [field for field in fields if parsed_data.get(field) is None]
    return format_lost_fields(lost, len(fields)) if lost else None


def get_parsing_error(parsed_data: dict, parsed_field_ids: list[int], salary_text: str) -> str | None:
    """
    Describe the fields that were not parsed; the salary is expected only if its text has an amount with a "$"
    Описывает неразобранные поля; зарплата ожидается, только если в ее тексте есть сумма со знаком "$"

    Args:
        parsed_field_ids: Expected attribute IDs, the salary ones are removed from the list if not expected
        parsed_data: Parsed attributes by ID
        salary_text: Source text of the salary, may be empty
    Returns:
        The names of the lost fields, or None if all are parsed
    """

    # "$" without digits is not a salary / "$" без цифр - не зарплата
    if not re.search(r'\$\s?\d|\d\s?\$', salary_text):
        if VacancyAttrs.SALARY_FROM.attr_id in parsed_field_ids:
            parsed_field_ids.remove(VacancyAttrs.SALARY_FROM.attr_id)
        if VacancyAttrs.SALARY_TO.attr_id in parsed_field_ids:
            parsed_field_ids.remove(VacancyAttrs.SALARY_TO.attr_id)
    unsuccessfully_parsed_fields = [field_id for field_id in parsed_field_ids if parsed_data.get(field_id) is None]
    error_report = None
    if unsuccessfully_parsed_fields:
        names = [VacancyAttrs.get_name_by_id(attr_id) for attr_id in unsuccessfully_parsed_fields]
        if len(names) == 1:
            error_report = names[0]
        else:
            error_report = format_lost_fields(names, len(parsed_field_ids))
    return error_report


if __name__ == '__main__':
    pass
