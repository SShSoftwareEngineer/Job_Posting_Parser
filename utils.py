"""
Helpers for converting dates, numbers and HTML text
Вспомогательные преобразования дат, чисел и HTML-текста
"""

import re
from datetime import datetime

from dateutil.parser import parse


def parse_date_string(date_str: str) -> datetime | None:
    """
    Parse a date string, the day going first in an ambiguous date
    Разбирает строку с датой, в неоднозначной дате первым считается день

    Returns:
        The date, or None if the string is empty or cannot be parsed
    """

    if not date_str:
        return None
    try:
        return parse(date_str, dayfirst=True)
    except (ValueError, OverflowError):
        return None


def str_to_numeric(value: str | None) -> int | float | None:
    """
    Safely convert a string to a number, a comma being accepted as the decimal separator
    Безопасно преобразует строку в число, десятичным разделителем может быть и запятая
    """
    result = None
    if value:
        try:
            if "." in value or "," in value:
                result = float(value.replace(",", "."))
            else:
                result = int(value)
        except (ValueError, AttributeError):
            pass
    if result is not None and not result % 1:
        result = int(result)
    return result


def html_to_text(html_str: str) -> str:
    """
    Convert HTML to plain text, block tags becoming line breaks
    Преобразует HTML в обычный текст, блочные теги становятся переносами строк
    """
    # Replacing '\n' sequences with spaces.
    # Заменяем последовательности '\n' на пробелы
    text = re.sub(r'\n+', ' ', html_str)
    # Replacing tags <p>, <div>, <li>, <hN> with '\n'
    # Заменяем теги <p>, <div>, <li>, <hN> на '\n'
    text = re.sub(r'</?(p|div|li|h\d)[^>]*>', '\n', text, flags=re.IGNORECASE)
    # Replacing tag <br> with '\n'
    # Заменяем тег <br> на '\n'
    text = re.sub(r'<br\s*/?>', '\n', text, flags=re.IGNORECASE)
    # Remove all remaining HTML tags
    # Удаляем все оставшиеся HTML теги
    text = re.sub(r'<[^>]+>', '', text)
    # Replace multiple spaces and tab characters within lines with a single space
    # Заменяем множественные пробелы и символы табуляции внутри строк на один пробел
    text = re.sub(r'[ \t]+', ' ', text)
    # Removing extra spaces and empty lines
    # Убираем лишние пробелы и пустые строки
    text = re.sub(r'\n+', '\n', text).strip()
    # Removing extra spaces at the beginning and end of each line
    # Убираем лишние пробелы в начале и конце каждой строки
    text = re.sub(r'^\s+|\s+$', '', text, flags=re.MULTILINE)
    # Removing extra spaces in lines
    # Удаляем лишние пробелы в строках
    text = re.sub(r' +', ' ', text).strip()
    return text


if __name__ == '__main__':
    pass
