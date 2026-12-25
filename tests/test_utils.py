"""
Tests of the helper functions and of the configuration
Тесты вспомогательных функций и конфигурации
"""

from datetime import datetime

import pytest

from config_handler import load_config
from configs.config import MessageTypes, VacancyAttrs
from utils import html_to_text, parse_date_string, str_to_numeric


@pytest.mark.parametrize('value, expected', [('5', 5), ('2.0', 2), ('1,5', 1.5), ('abc', None), ('', None),
                                             (None, None)])
def test_str_to_numeric(value: str | None, expected: float | None) -> None:
    """
    A string becomes an integer or a fraction, garbage becomes None
    Строка превращается в целое или дробное число, мусор - в None
    """
    assert str_to_numeric(value) == expected


def test_parse_date_string() -> None:
    """
    A date of an email header is parsed, an empty or wrong one gives None
    Дата из заголовка письма разбирается, пустая или неверная дает None
    """
    parsed = parse_date_string('Fri, 10 Apr 2026 13:51:00 +0300')
    assert isinstance(parsed, datetime)
    assert (parsed.year, parsed.month, parsed.day, parsed.hour) == (2026, 4, 10, 13)
    assert parse_date_string('') is None
    assert parse_date_string('not a date') is None


def test_html_to_text() -> None:
    """
    Block tags become line breaks, other tags and extra spaces disappear
    Блочные теги становятся переносами строк, прочие теги и лишние пробелы исчезают
    """
    assert html_to_text('<p>One   <b>two</b></p>\n<ul><li>three</li></ul><br/>four') == 'One two\nthree\nfour'


def test_config_is_loaded() -> None:
    """
    The configuration file is valid and the numeric pattern is substituted
    Файл конфигурации корректен, числовой шаблон подставлен
    """
    config = load_config()
    assert '{numeric_pattern}' not in config.regex_patterns.salary
    assert '{numeric_pattern}' not in config.regex_patterns.salary_range


def test_enum_lookups() -> None:
    """
    Attribute names and message types are found by their identifiers
    Имена атрибутов и типы сообщений находятся по идентификаторам
    """
    assert VacancyAttrs.get_name_by_id(VacancyAttrs.SALARY_FROM.attr_id) == 'salary_from'
    assert MessageTypes.get_message_type_by_config_name('tg_statistic') is MessageTypes.TG_STATISTIC
    assert MessageTypes.get_message_type_id(MessageTypes.EMAIL_VACANCY) == 5
