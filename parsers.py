"""
Parsing of Telegram messages and emails
Разбор сообщений Telegram и писем
"""

import re
from abc import abstractmethod
from datetime import datetime
from email import message_from_bytes, policy
from email.message import EmailMessage
from typing import Any

from bs4 import BeautifulSoup, Comment, Tag
from config_handler import config
from configs.config import MessageSources, MessageTypes, VacancyAttrs
from parser_utils import (MessageParser, remove_repl, set_salary, get_real_url, find_by, find_all_by,
                          missing_fields_error, get_parsing_error)
from utils import str_to_numeric, parse_date_string, normalize_vacancy_url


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


if __name__ == '__main__':
    pass
