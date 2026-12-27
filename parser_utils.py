"""
Base class and shared functions of the parsers
Базовый класс и общие функции парсеров
"""

import base64
import binascii
import json
import re
import urllib.parse
from abc import ABC, abstractmethod
from typing import Any

from bs4 import Tag
from config_handler import config, Repls, Selector
from configs.config import VacancyAttrs
from utils import str_to_numeric, normalize_vacancy_url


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
