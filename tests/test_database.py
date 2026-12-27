"""
Tests of writing to the database
Тесты записи в базу данных
"""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from sqlalchemy import func, select, text

from configs.config import GlobalConst, MessageSources, VacancyAttrs
from database_handler import DatabaseHandler, Vacancy, VacancyAttribute, VacancyData, VacancyWeb
from job_posting_parser import save_attributes


def count(db: DatabaseHandler, model: type) -> int:
    """
    Number of records of a model
    Количество записей модели
    """
    return db.session.scalar(select(func.count()).select_from(model)) or 0


def test_reference_tables_are_filled(db: DatabaseHandler) -> None:
    """
    A new database gets the reference table of the vacancy attributes
    В новой базе заполняется справочник атрибутов вакансий
    """
    assert count(db, VacancyAttribute) == len(VacancyAttrs)


def test_upsert_creates_then_updates(db: DatabaseHandler) -> None:
    """
    The same filter finds the record again instead of creating another one
    Тот же фильтр находит запись снова, а не создает еще одну
    """
    first, added_first = db.upsert_record(VacancyWeb, {'url': 'u'}, {'status_code': 500})
    second, added_second = db.upsert_record(VacancyWeb, {'url': 'u'}, {'status_code': 200})
    assert (added_first, added_second) == (True, False)
    assert first is second
    assert second.status_code == 200
    assert count(db, VacancyWeb) == 1


def make_vacancy(db: DatabaseHandler, data_hash: str) -> Vacancy:
    """
    A new vacancy without attributes
    Новая вакансия без атрибутов
    """
    vacancy, _ = db.upsert_record(Vacancy, {'data_hash': data_hash}, {})
    return vacancy


def test_shared_value_keeps_its_source(db: DatabaseHandler) -> None:
    """
    One value of two vacancies has its own source for each of them
    Одно значение двух вакансий имеет свой источник у каждой
    """
    first, second = make_vacancy(db, 'first'), make_vacancy(db, 'second')
    attributes = {VacancyAttrs.POSITION.attr_id: 'Developer'}
    save_attributes(first, attributes, MessageSources.TELEGRAM)
    save_attributes(second, attributes, MessageSources.WEB)
    save_attributes(first, attributes, MessageSources.WEB)
    db.session.flush()
    assert count(db, VacancyData) == 1
    assert [link.source_id for link in first.data_links] == [MessageSources.TELEGRAM.value]
    assert [link.source_id for link in second.data_links] == [MessageSources.WEB.value]


def test_new_site_value_replaces_the_old_one(db: DatabaseHandler) -> None:
    """
    A page parsed again replaces its values, the values of the message and of the other attributes stay
    Повторный разбор страницы заменяет ее значения, значения сообщения и других атрибутов остаются
    """
    vacancy = make_vacancy(db, 'first')
    company, domain = VacancyAttrs.COMPANY.attr_id, VacancyAttrs.DOMAIN.attr_id
    save_attributes(vacancy, {company: 'From message'}, MessageSources.EMAIL)
    save_attributes(vacancy, {company: 'Old', domain: 'Energy'}, MessageSources.WEB)
    save_attributes(vacancy, {company: 'New'}, MessageSources.WEB)
    db.session.flush()
    assert {data.attr_value for data in vacancy.vacancy_data} == {'From message', 'New', 'Energy'}


def test_reposted_vacancy_keeps_both_links(db: DatabaseHandler) -> None:
    """
    Two publications of one page both keep the link to it
    Обе публикации одной страницы сохраняют ссылку на нее
    """
    vacancies = [make_vacancy(db, data_hash) for data_hash in ('first', 'second')]
    for vacancy in vacancies:
        vacancy.vacancy_web, _ = db.get_page('u')
    db.session.flush()
    db.session.expire_all()
    assert vacancies[0].vacancy_web is vacancies[1].vacancy_web


def test_view_lists_a_vacancy(db: DatabaseHandler) -> None:
    """
    The view gives one row per vacancy with the values in the columns
    Представление дает одну строку на вакансию со значениями в колонках
    """
    vacancy = make_vacancy(db, 'first')
    save_attributes(vacancy, {VacancyAttrs.POSITION.attr_id: 'Developer', VacancyAttrs.EMPLOYMENT.attr_id: 'Remote'},
                    MessageSources.EMAIL)
    db.session.flush()
    rows = db.session.execute(text('SELECT position, work_type, company FROM vacancy_final')).all()
    assert [tuple(row) for row in rows] == [('Developer', 'Remote', None)]


def test_old_schema_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    A database of the previous schema is not opened
    База прежней схемы не открывается
    """
    path = tmp_path / 'old.db'
    with closing(sqlite3.connect(path)) as old:
        old.execute('CREATE TABLE vacancies (id INTEGER PRIMARY KEY)')
    monkeypatch.setattr(GlobalConst, 'database_file', path)
    with pytest.raises(SystemExit, match='migrate_database'):
        DatabaseHandler().open()
