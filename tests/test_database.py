"""
Tests of writing to the database
Тесты записи в базу данных
"""

from sqlalchemy import func, select

import pytest

from configs.config import MessageSources, VacancyAttrs
from database_handler import DatabaseHandler, Vacancy, VacancyAttribute, VacancyData, VacancyWeb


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


@pytest.mark.xfail(strict=True, reason='Stage 3: a shared attribute value changes its source')
def test_shared_value_keeps_its_source(db: DatabaseHandler) -> None:
    """
    A value found again on the site still says it came from Telegram
    Значение, встреченное снова на сайте, по-прежнему числится из Telegram
    """
    key = {'attr_name_id': VacancyAttrs.POSITION.attr_id, 'attr_value': 'Developer'}
    value, _ = db.upsert_record(VacancyData, key, {'attr_source_id': MessageSources.TELEGRAM.value})
    db.upsert_record(VacancyData, key, {'attr_source_id': MessageSources.WEB.value})
    assert value.attr_source_id == MessageSources.TELEGRAM.value


@pytest.mark.xfail(strict=True, reason='Stage 3: a reposted address is taken away from the earlier vacancy')
def test_reposted_vacancy_keeps_both_links(db: DatabaseHandler) -> None:
    """
    Two publications of one page both keep the link to it
    Обе публикации одной страницы сохраняют ссылку на нее
    """
    vacancies = []
    for data_hash in ('first', 'second'):
        vacancy, _ = db.upsert_record(Vacancy, {'data_hash': data_hash}, {})
        page, _ = db.upsert_record(VacancyWeb, {'url': 'u'}, {})
        vacancy.vacancy_web.append(page)
        db.session.flush()
        vacancies.append(vacancy)
    db.session.expire_all()
    assert [len(vacancy.vacancy_web) for vacancy in vacancies] == [1, 1]
