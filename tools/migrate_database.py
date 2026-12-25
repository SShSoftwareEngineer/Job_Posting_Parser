"""
One-time migration of the database to the schema with page versions. The old file is only read,
a new file is created: the letters are cleaned, the links to the pages are restored from the messages,
the saved pages are parsed again. Run from the project root:
    poetry run python -m tools.migrate_database database/job_archive.db database/job_archive_new.db
Разовый перенос базы на схему с версиями страниц. Старый файл только читается, создается новый: письма
очищаются, ссылки на страницы восстанавливаются по сообщениям, сохраненные страницы разбираются заново.
Запускать из корня проекта (команда выше)
"""

import importlib
import io
import sqlite3
import sys
from collections import Counter
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from typing import Any

from tqdm import tqdm

from configs.config import GlobalConst, MessageSources, MessageTypes, VacancyAttrs
from parsers import TgVacancyParser, WebVacancyParser, clean_email_html, clean_email_text, email_vacancy_parser
from utils import normalize_vacancy_url, vacancy_hash

VACANCY_TYPES = (MessageTypes.TG_VACANCY.type_id, MessageTypes.EMAIL_VACANCY.type_id)
# Tables copied without changes / Таблицы, которые копируются без изменений
UNCHANGED_TABLES = ('statistic', 'service')


def create_schema(target: Path) -> None:
    """
    Create an empty database of the current schema
    Создает пустую базу нынешней схемы
    """

    # The import opens the database, so the path is set first / Импорт открывает базу, поэтому путь задается раньше
    GlobalConst.database_file = target
    handler = importlib.import_module('database_handler').DatabaseHandler()
    handler.session.close()
    handler.engine.dispose()


def insert(database: sqlite3.Connection, table: str, row: dict) -> None:
    """
    Add one row, given by the column names
    Добавляет одну строку, заданную именами колонок
    """

    database.execute(f'INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})',
                     list(row.values()))


def copy_messages(old: sqlite3.Connection, new: sqlite3.Connection) -> dict[str, tuple[dict, int]]:
    """
    Copy the messages with cleaned letters and parse the vacancies out of them
    Копирует сообщения с очищенными письмами и разбирает из них вакансии

    Returns:
        Parsed values and the source of each vacancy by its identifier
    """

    vacancies: dict[str, tuple[dict, int]] = {}
    rows = old.execute('SELECT * FROM raw_messages ORDER BY id').fetchall()
    for row in tqdm(rows, desc='Messages'):
        message = dict(row)
        is_email = message['message_source_id'] == MessageSources.EMAIL.value
        date = datetime.fromisoformat(message['date'])
        if message['message_type_id'] in VACANCY_TYPES:
            parsed = (email_vacancy_parser(date).parse(html=message['html']) if is_email
                      else TgVacancyParser().parse(text=message['text']))
            key = message['email_uid' if is_email else 'message_id']
            for number, data in enumerate(parsed):
                vacancies[vacancy_hash(date, key, number)] = data, message['message_source_id']
        if is_email:
            message['html'] = clean_email_html(message['html'])
            message['text'] = clean_email_text(message['text'] or '')
        insert(new, 'raw_messages', message)
    for table in UNCHANGED_TABLES:
        for row in old.execute(f'SELECT * FROM {table}'):
            insert(new, table, dict(row))
    return vacancies


def copy_pages(old: sqlite3.Connection, new: sqlite3.Connection) -> tuple[dict[int, dict], dict[str, int]]:
    """
    Copy the pages and parse the saved ones; the error texts kept instead of pages are dropped
    Копирует страницы и разбирает сохраненные; тексты ошибок, записанные вместо страниц, отбрасываются

    Returns:
        Parsed values by page ID and page IDs by address
    """

    parsed: dict[int, dict] = {}
    addresses: dict[str, int] = {}
    rows = old.execute('SELECT id, url, raw_html, last_check, status_code, parsing_date FROM vacancy_web ORDER BY id')
    for row in tqdm(rows.fetchall(), desc='Pages'):
        page = dict(row)
        page['url'] = normalize_vacancy_url(page['url']) or page['url']
        if not (page['raw_html'] or '').startswith('<'):
            page['raw_html'] = None
        else:
            parsed[page['id']] = WebVacancyParser().parse(html=page['raw_html'])
            page['parsing_date'] = datetime.now().isoformat(sep=' ')
        addresses[page['url']] = page['id']
        insert(new, 'vacancy_web', page)
    return parsed, addresses


class AttributeValues:
    """
    Attribute values of the new database, the old IDs are kept
    Значения атрибутов новой базы, прежние ID сохраняются

    Attributes:
        database: the new database
        old_ids: IDs of the old database by attribute ID and value
        ids: IDs of the values already saved
    """

    def __init__(self, old: sqlite3.Connection, new: sqlite3.Connection) -> None:
        """
        Remember the IDs of the old database
        Запоминает ID старой базы
        """
        self.database = new
        self.old_ids = {(row['attr_name_id'], row['attr_value']): row['id']
                        for row in old.execute('SELECT * FROM vacancy_data')}
        self.next_id = max(self.old_ids.values(), default=0) + 1
        self.ids: dict[tuple[int, str], int] = {}

    def get_id(self, key: tuple[int, str]) -> int:
        """
        ID of a value, the value is saved at the first request
        ID значения, при первом обращении значение сохраняется
        """
        if key not in self.ids:
            if key in self.old_ids:
                self.ids[key] = self.old_ids[key]
            else:
                self.ids[key], self.next_id = self.next_id, self.next_id + 1
            insert(self.database, 'vacancy_data',
                   {'id': self.ids[key], 'attr_name_id': key[0], 'attr_value': key[1]})
        return self.ids[key]

    def link(self, vacancy_id: int, links: dict[tuple[int, str], int]) -> None:
        """
        Link a vacancy with its values
        Связывает вакансию с ее значениями
        """
        for key, source_id in links.items():
            insert(self.database, 'vacancy_data_vacancies_links',
                   {'vacancy_id': vacancy_id, 'vacancy_data_id': self.get_id(key), 'source_id': source_id})


def as_values(data: dict) -> list[tuple[int, str]]:
    """
    Parsed attributes as pairs of attribute ID and value text, without the address and the service fields
    Разобранные атрибуты как пары ID атрибута и текста значения, без адреса и служебных полей
    """

    return [(key, str(value)) for key, value in data.items()
            if isinstance(key, int) and key != VacancyAttrs.URL.attr_id and value is not None]


def old_values(old: sqlite3.Connection) -> dict[int, list[tuple[tuple[int, str], int]]]:
    """
    Values and their sources of every vacancy of the old database
    Значения и их источники для каждой вакансии старой базы
    """

    result: dict[int, list[tuple[tuple[int, str], int]]] = {}
    for row in old.execute('SELECT l.vacancy_id, d.attr_name_id, d.attr_value, d.attr_source_id '
                           'FROM vacancy_data_vacancies_links l JOIN vacancy_data d ON d.id = l.vacancy_data_id'):
        result.setdefault(int(row[0]), []).append(((row[1], row[2]), row[3]))
    return result


def vacancy_links(message: tuple[dict, int | None], page: dict | None,
                  previous: list[tuple[tuple[int, str], int]]) -> dict[tuple[int, str], int]:
    """
    The values of one vacancy with their sources: from the message, then from the saved page.
    The old values stay where the message or the page is not available
    Значения одной вакансии с источниками: из сообщения, затем из сохраненной страницы.
    Прежние значения остаются там, где нет сообщения или страницы

    Args:
        message: Parsed values and the source of the message, the source is None if it was not found
        page: Parsed values of the saved page
        previous: Values and sources in the old database
    """

    data, source = message
    links: dict[tuple[int, str], int] = {} if source is None else dict.fromkeys(as_values(data), source)
    for key in as_values(page or {}):
        links.setdefault(key, MessageSources.WEB.value)
    if source is None or page is None:
        for key, old_source in previous:
            links.setdefault(key, old_source if source is None else MessageSources.WEB.value)
    return links


def copy_vacancies(old: sqlite3.Connection, new: sqlite3.Connection, messages: dict[str, tuple[dict, int]]) -> Counter:
    """
    Copy the vacancies, restoring the links to the pages and the sources of the values.
    Values of the site are taken from the saved page, without one the old values stay
    Копирует вакансии, восстанавливая ссылки на страницы и источники значений.
    Значения с сайта берутся из сохраненной страницы, без нее остаются прежние

    Returns:
        Counters of the report
    """

    pages, addresses = copy_pages(old, new)
    old_links = {int(row[1]): row[0] for row in old.execute('SELECT id, vacancy_id FROM vacancy_web')}
    values, previous = AttributeValues(old, new), old_values(old)
    report: Counter[str] = Counter()
    for row in tqdm(old.execute('SELECT * FROM vacancies ORDER BY id').fetchall(), desc='Vacancies'):
        vacancy: dict[str, Any] = dict(row)
        message: tuple[dict, int | None] = messages.get(vacancy['data_hash'], ({}, None))
        page_id = addresses.get(str(message[0].get(VacancyAttrs.URL.attr_id))) or old_links.get(vacancy['id'])
        vacancy['vacancy_web_id'] = page_id
        if message[1] is not None:
            vacancy['message_parsing_error'] = message[0].get('message_parsing_error')
        if page_id in pages:
            vacancy['web_parsing_error'] = pages[page_id].get('web_parsing_error')
        insert(new, 'vacancies', vacancy)
        values.link(vacancy['id'], vacancy_links(message, pages.get(page_id or 0), previous.get(vacancy['id'], [])))
        report.update({'vacancies': 1, 'with a page': page_id is not None,
                       'links restored': page_id is not None and vacancy['id'] not in old_links,
                       'not found in messages': message[1] is None})
    return report


def migrate(source: Path, target: Path) -> Counter:
    """
    Create the new database from the old one
    Создает новую базу из старой

    Raises:
        SystemExit: If there is no old database or the new file already exists
    """

    if not source.is_file():
        sys.exit(f'No such database / Нет такой базы: {source}')
    if target.exists():
        sys.exit(f'The file already exists / Файл уже существует: {target}')
    create_schema(target)
    old = sqlite3.connect(f'{source.resolve().as_uri()}?mode=ro', uri=True)
    new = sqlite3.connect(target)
    old.row_factory = sqlite3.Row
    try:
        with redirect_stdout(io.StringIO()):
            messages = copy_messages(old, new)
        report = copy_vacancies(old, new, messages)
        if broken := new.execute('PRAGMA foreign_key_check').fetchall():
            sys.exit(f'Broken links / Нарушены связи: {broken[:5]}')
        new.commit()
    finally:
        old.close()
        new.close()
    return report


def main() -> None:
    """
    Read the paths from the command line, migrate and print the report
    Читает пути из командной строки, переносит базу и выводит отчет
    """

    if len(sys.argv) != 3:
        sys.exit('Usage / Использование: python -m tools.migrate_database <old.db> <new.db>')
    for name, number in migrate(Path(sys.argv[1]), Path(sys.argv[2])).items():
        print(f'{name:24} {number}')


if __name__ == '__main__':
    main()
