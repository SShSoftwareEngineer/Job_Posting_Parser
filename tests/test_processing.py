"""
Tests of the processing stages, with Telegram, the mail server and the site replaced by stubs
Тесты этапов обработки: Telegram, почтовый сервер и сайт заменены заглушками
"""

import asyncio
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timezone
from email.message import EmailMessage
from types import SimpleNamespace
from typing import Any, cast

import aiohttp
import pytest
from sqlalchemy import select

import job_posting_parser as app
from database_handler import DatabaseHandler, RawMessage, Statistic, Vacancy, VacancyWeb


def values_of(vacancy: Vacancy) -> set[str]:
    """
    All attribute values of a vacancy
    Все значения атрибутов вакансии
    """
    return {data.attr_value for data in vacancy.vacancy_data}


def process_telegram(db: DatabaseHandler, monkeypatch: pytest.MonkeyPatch, *texts: str) -> Counter:
    """
    Run the Telegram stage on messages with the given texts
    Выполняет этап Telegram на сообщениях с заданными текстами
    """
    messages = [SimpleNamespace(id=number, text=text, date=datetime(2026, 4, number, tzinfo=timezone.utc))
                for number, text in enumerate(texts, start=1)]
    monkeypatch.setattr(app.tg_handler, 'get_new_messages', lambda *args: messages)
    with db.session.begin():
        return app.telegram_messages_processing(cast(Any, None), 'bot', False, Counter())


def test_telegram_stage(db: DatabaseHandler, sample: Callable[[str], str], monkeypatch: pytest.MonkeyPatch) -> None:
    """
    A vacancy and a statistics message are saved with their links
    Вакансия и статистика сохраняются вместе со связями
    """
    report = process_telegram(db, monkeypatch, sample('tg_vacancy.txt'), sample('tg_statistic.txt'))
    assert report['TG_VACANCY added'] == 1
    assert report['TG_STATISTIC added'] == 1
    vacancy = db.session.scalars(select(Vacancy)).one()
    assert {'Playsource', '2000', '3000'} <= values_of(vacancy)
    assert [page.url for page in vacancy.vacancy_web] == ['https://djinni.co/jobs/817926']
    assert db.session.scalars(select(Statistic)).one().candidates_online == 302


def test_telegram_stage_twice(db: DatabaseHandler, sample: Callable[[str], str],
                              monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Messages received again do not make duplicates
    Повторно полученные сообщения не создают дубликатов
    """
    process_telegram(db, monkeypatch, sample('tg_vacancy.txt'))
    db.session.commit()
    report = process_telegram(db, monkeypatch, sample('tg_vacancy.txt'))
    assert report['TG_VACANCY updated'] == 1
    assert len(db.session.scalars(select(Vacancy)).all()) == 1
    assert len(db.session.scalars(select(RawMessage)).all()) == 1


@pytest.mark.xfail(strict=True, reason='Stage 3: a vacancy without a link rolls back the whole stage')
def test_telegram_vacancy_without_link(db: DatabaseHandler, sample: Callable[[str], str],
                                       monkeypatch: pytest.MonkeyPatch) -> None:
    """
    A vacancy without a link is saved too
    Вакансия без ссылки тоже сохраняется
    """
    text = sample('tg_vacancy.txt').replace('https://djinni.co/jobs/817926\n', '')
    assert process_telegram(db, monkeypatch, text)['TG_VACANCY added'] == 1


@pytest.mark.parametrize('date, name', [('Fri, 10 Apr 2026 13:51:00 +0300', 'email_vacancy_v1.html'),
                                        ('Tue, 10 Dec 2024 13:51:00 +0200', 'email_vacancy_v0.html')])
def test_email_stage(db: DatabaseHandler, sample: Callable[[str], str], monkeypatch: pytest.MonkeyPatch,
                     date: str, name: str) -> None:
    """
    The format of a letter is chosen by its date and the vacancy is saved
    Формат письма выбирается по дате, вакансия сохраняется
    """
    letter = EmailMessage()
    letter['Date'] = date
    letter.set_content('plain text')
    letter.add_alternative(sample(name), subtype='html')
    monkeypatch.setattr(app, 'get_email_list', lambda **kwargs: {1: {b'RFC822': letter.as_bytes()}})
    with db.session.begin():
        report = app.email_messages_processing(cast(Any, None), 'folder', False, Counter())
    assert report['EMAIL_VACANCY added'] == 1
    vacancy = db.session.scalars(select(Vacancy)).one()
    assert [page.url for page in vacancy.vacancy_web] == ['https://djinni.co/jobs/100001']


class FakeSession:
    """
    HTTP session that answers with a prepared status and body, or raises an error
    HTTP-сессия, которая отвечает заданными статусом и телом или бросает ошибку
    """

    def __init__(self, status: int = 200, body: str = '', error: Exception | None = None) -> None:
        """
        Remember the prepared answer
        Запоминает заготовленный ответ
        """
        self.status, self.body, self.error = status, body, error

    def get(self, _url: str, **_kwargs: Any) -> Any:
        """
        The context manager of a request
        Менеджер контекста запроса
        """
        session = self

        class Response:
            """
            Prepared response
            Заготовленный ответ
            """
            status = session.status
            body = session.body

            async def __aenter__(self) -> 'Response':
                """
                Return the response or raise the error
                Возвращает ответ или бросает ошибку
                """
                if session.error:
                    raise session.error
                return self

            async def __aexit__(self, *args: object) -> None:
                """
                Nothing to close
                Закрывать нечего
                """
                return None

            async def text(self) -> str:
                """
                Body of the response
                Тело ответа
                """
                return self.body

        return Response()


@pytest.mark.parametrize('session, status, text', [
    (FakeSession(body=' <p>ok</p> '), 200, '<p>ok</p>'),
    (FakeSession(status=404), 404, 'Error for URL'),
    (FakeSession(error=asyncio.TimeoutError()), 0, 'timeout'),
    (FakeSession(error=aiohttp.ClientError()), 0, 'Client error'),
])
def test_fetch_html(session: FakeSession, status: int, text: str) -> None:
    """
    A page, an error status, a timeout and a client error
    Страница, ошибочный статус, таймаут и ошибка клиента
    """
    result = asyncio.run(app.fetch_html(cast(Any, session), 'u'))
    assert result['status'] == status
    assert text in result['html']


def test_fetching_marks_a_block(db: DatabaseHandler, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    A page saying that the address is blocked is saved with the status 429
    Страница о блокировке адреса сохраняется со статусом 429
    """

    async def fake_fetch_all(urls: list[str]) -> list[dict]:
        """
        Every address is blocked
        Все адреса заблокированы
        """
        return [{'url': url, 'status': 200, 'html': 'Your IP address has been blocked'} for url in urls]

    monkeypatch.setattr(app, 'fetch_all', fake_fetch_all)
    with db.session.begin():
        db.upsert_record(VacancyWeb, {'url': 'u'}, {})
    with db.session.begin():
        app.web_vacancy_fetching(Counter())
    assert db.session.scalars(select(VacancyWeb)).one().status_code == 429


def test_web_stage(db: DatabaseHandler, sample: Callable[[str], str], monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Attributes of a downloaded page are added to the vacancy
    Атрибуты скачанной страницы добавляются к вакансии
    """
    process_telegram(db, monkeypatch, sample('tg_vacancy.txt'))
    db.session.commit()
    with db.session.begin():
        page = db.session.scalars(select(VacancyWeb)).one()
        page.raw_html, page.status_code, page.last_check = sample('web_vacancy.html'), 200, datetime.now()
    with db.session.begin():
        report = app.web_vacancy_parsing(None, Counter())
    assert report['WEB_VACANCY_PARSED'] == 1
    assert {'Energy / Utilities', 'Outstaff'} <= values_of(db.session.scalars(select(Vacancy)).one())
