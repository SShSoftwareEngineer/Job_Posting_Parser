"""
Parsing of the vacancy pages of the site
Разбор страниц вакансий с сайта
"""

import re
from collections import ChainMap
from dataclasses import dataclass, field
from typing import Any

from bs4 import BeautifulSoup, Tag
from config_handler import config
from configs.config import VacancyAttrs
from parser_utils import MessageParser, remove_repl, set_salary, find_by, get_parsing_error
from utils import str_to_numeric, html_to_text, normalize_vacancy_url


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
        english_names = ('English', 'Англійська')
        # Only English is a level to take, other languages are not lost without it
        # Уровень берется только для английского, без него другие языки не считаются потерей
        data.has_languages = any(lingvo.get(english) for english in english_names)
        if lingvo:
            # The English level is taken separately / Уровень английского извлекаем отдельно
            for english in english_names:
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
