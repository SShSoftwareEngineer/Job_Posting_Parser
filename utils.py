"""
Helpers for converting dates, numbers and HTML text
Вспомогательные преобразования дат, чисел и HTML-текста
"""

import hashlib
import html
import json
import re
from datetime import datetime

from dateutil.parser import parse


def normalize_vacancy_url(url: str | None) -> str | None:
    """
    Bring the address of a vacancy to the form https://djinni.co/jobs/<number>, without the title and parameters
    Приводит адрес вакансии к виду https://djinni.co/jobs/<номер>, без названия и параметров

    Returns:
        The address, or None if it is not the address of a vacancy on djinni.co
    """
    matching = re.match(r'https?://(?:www\.)?djinni\.co/jobs/(\d+)(?=$|[-/?#])', url or '')
    return f'https://djinni.co/jobs/{matching.group(1)}' if matching else None


def vacancy_hash(date: datetime, message_key: int | None, data_number: int) -> str:
    """
    Identifier of a vacancy: the date and the number of its message and its place in the message
    Идентификатор вакансии: дата и номер сообщения и место вакансии в нем

    Args:
        message_key: Telegram message ID or email UID
        data_number: Number of the vacancy in the message, from 0
        date: Date of the message
    """
    key = json.dumps([date.strftime('%d/%m/%Y %H:%M:%S'), message_key, data_number], ensure_ascii=False)
    return hashlib.md5(key.encode('utf-8')).hexdigest()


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
    # Entities are replaced after the tags, so that "&lt;b&gt;" stays a text
    # Сущности заменяются после тегов, чтобы "&lt;b&gt;" остался текстом
    return html.unescape(text)


if __name__ == '__main__':
    pass
