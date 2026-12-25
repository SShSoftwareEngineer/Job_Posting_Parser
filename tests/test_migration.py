"""
Tests of the migration of the database from the previous schema
Тесты переноса базы с прежней схемы
"""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import datetime
from pathlib import Path

import pytest

from configs.config import GlobalConst
from tools.migrate_database import migrate
from utils import vacancy_hash

OLD_SCHEMA = """
CREATE TABLE raw_messages (id INTEGER PRIMARY KEY, date DATETIME, message_id INTEGER, email_uid INTEGER, text TEXT,
    html TEXT, raw_parsing_error VARCHAR, message_source_id INTEGER, message_type_id INTEGER);
CREATE TABLE vacancies (id INTEGER PRIMARY KEY, data_hash VARCHAR, message_parsing_error VARCHAR,
    web_parsing_error VARCHAR, raw_message_id INTEGER);
CREATE TABLE vacancy_data (id INTEGER PRIMARY KEY, attr_value VARCHAR, attr_source_id INTEGER, attr_name_id INTEGER);
CREATE TABLE vacancy_data_vacancies_links (vacancy_id VARCHAR, vacancy_data_id INTEGER);
CREATE TABLE vacancy_web (id INTEGER PRIMARY KEY, url VARCHAR, raw_html TEXT, last_check DATETIME,
    status_code INTEGER, parsing_date DATETIME, vacancy_id INTEGER);
CREATE TABLE statistic (id INTEGER PRIMARY KEY);
CREATE TABLE service (id INTEGER PRIMARY KEY);
"""


def test_migration(tmp_path: Path, sample: Callable[[str], str], monkeypatch: pytest.MonkeyPatch) -> None:
    """
    A lost link is restored, the values get their sources, the old file is not changed
    Потерянная ссылка восстанавливается, значения получают источники, старый файл не меняется
    """
    source, target = tmp_path / 'old.db', tmp_path / 'new.db'
    message = sample('tg_vacancy.txt')
    with closing(sqlite3.connect(source)) as old:
        old.executescript(OLD_SCHEMA)
        for number in (1, 2):
            old.execute('INSERT INTO raw_messages VALUES (?, ?, ?, NULL, ?, NULL, NULL, 3, 1)',
                        (number, f'2026-04-0{number} 10:00:00.000000', number, message))
        date_hashes = [vacancy_hash(datetime(2026, 4, number, 10), number, 0) for number in (1, 2)]
        for number, data_hash in enumerate(date_hashes, start=1):
            old.execute('INSERT INTO vacancies VALUES (?, ?, NULL, NULL, ?)', (number, data_hash, number))
        old.execute("INSERT INTO vacancy_web VALUES (1, 'https://djinni.co/jobs/817926', 'Error for URL', NULL, 404, "
                    "NULL, 2)")
        old.execute("INSERT INTO vacancy_data VALUES (7, 'Old value', 1, 12)")
        old.execute('INSERT INTO vacancy_data_vacancies_links VALUES (1, 7)')
        old.commit()
    before = source.read_bytes()
    monkeypatch.setattr(GlobalConst, 'database_file', tmp_path / 'unused.db')
    report = migrate(source, target)
    assert (report['vacancies'], report['links restored']) == (2, 1)
    with closing(sqlite3.connect(target)) as new:
        assert new.execute('SELECT vacancy_web_id FROM vacancies').fetchall() == [(1,), (1,)]
        assert new.execute('SELECT raw_html FROM vacancy_web').fetchall() == [(None,)]
        assert new.execute('SELECT l.source_id FROM vacancy_data_vacancies_links l WHERE vacancy_data_id = 7'
                           ).fetchall() == [(1,)]
        assert new.execute('SELECT count(*), count(position) FROM vacancy_final').fetchone() == (2, 2)
    assert source.read_bytes() == before
    with pytest.raises(SystemExit, match='already exists'):
        migrate(source, target)
