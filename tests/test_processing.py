"""
Tests of the processing stages, with Telegram, the mail server and the site replaced by stubs
Тесты этапов обработки: Telegram, почтовый сервер и сайт заменены заглушками
"""

import asyncio
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import aiohttp
import pytest
from sqlalchemy import select

import job_posting_parser as app
from database_handler import DatabaseHandler, RawMessage, Statistic, Vacancy, VacancyWeb


PAGE_URL = 'https://djinni.co/jobs/100001'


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
    assert vacancy.vacancy_web and vacancy.vacancy_web.url == 'https://djinni.co/jobs/817926'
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
    assert vacancy.vacancy_web and vacancy.vacancy_web.url == 'https://djinni.co/jobs/100001'


class FakeSession:
    """
    HTTP session that answers with a prepared status and body, or raises an error
    HTTP-сессия, которая отвечает заданными статусом и телом или бросает ошибку
    """

    def __init__(self, status: int = 200, body: str = '', error: Exception | None = None,
                 location: str = '') -> None:
        """
        Remember the prepared answer
        Запоминает заготовленный ответ
        """
        self.status, self.body, self.error = status, body, error
        self.location = location
        self.requested: list[str] = []

    def get(self, url: str, **_kwargs: Any) -> Any:
        """
        The context manager of a request
        Менеджер контекста запроса
        """
        session = self
        self.requested.append(url)
        # Only the first request is redirected / Перенаправляется только первый запрос
        redirected = bool(self.location) and len(self.requested) == 1

        class Response:
            """
            Prepared response
            Заготовленный ответ
            """
            status = 301 if redirected else session.status
            body = session.body
            headers = {'Location': session.location}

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
    result = asyncio.run(app.fetch_html(cast(Any, session), PAGE_URL))
    assert result['status'] == status
    assert text in result['html']


def test_fetching_marks_a_block(db: DatabaseHandler, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    A page saying that the address is blocked is saved with the status 429
    Страница о блокировке адреса сохраняется со статусом 429
    """

    async def blocked(_session: Any, url: str) -> dict:
        """
        Every address is blocked
        Все адреса заблокированы
        """
        return {'url': url, 'status': 200, 'html': 'Your IP address has been blocked'}

    monkeypatch.setattr(app, 'fetch_html', blocked)
    with db.session.begin():
        db.upsert_record(VacancyWeb, {'url': PAGE_URL}, {})
    app.web_vacancy_fetching(Counter())
    assert db.session.scalars(select(VacancyWeb)).one().status_code == 429


def add_pages(db: DatabaseHandler, number: int) -> None:
    """
    Save addresses of pages that have not been received
    Сохраняет адреса еще не полученных страниц
    """
    with db.session.begin():
        for page_number in range(number):
            db.upsert_record(VacancyWeb, {'url': f'https://djinni.co/jobs/{100001 + page_number}'}, {})


def statuses(db: DatabaseHandler) -> list[int | None]:
    """
    Status codes of the saved pages in the order of their creation
    Коды ответа сохраненных страниц в порядке создания
    """
    with db.session.begin():
        return list(db.session.scalars(select(VacancyWeb.status_code).order_by(VacancyWeb.id)))


def test_fetching_stops_at_429(db: DatabaseHandler, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    After a refusal of the site the other pages are not requested
    После отказа сайта остальные страницы не запрашиваются
    """
    requested: list[str] = []

    async def limited(_session: Any, url: str) -> dict:
        """
        Only the first request is answered
        Отвечает только на первый запрос
        """
        requested.append(url)
        return {'url': url, 'status': 200 if len(requested) == 1 else 429, 'html': '<p>page</p>'}

    monkeypatch.setattr(app, 'fetch_html', limited)
    add_pages(db, 3)
    report = app.web_vacancy_fetching(Counter())
    assert (len(requested), report['WEB_URL left for later']) == (2, 1)
    assert statuses(db) == [200, 429, None]


def test_received_pages_survive_an_interruption(db: DatabaseHandler, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    A page is saved before the next one is requested, with a pause between the requests
    Страница сохраняется до запроса следующей, между запросами пауза
    """
    pauses: list[float] = []

    async def pause(seconds: float) -> None:
        """
        Remember the pause instead of waiting
        Запоминает паузу вместо ожидания
        """
        pauses.append(seconds)

    async def interrupted(_session: Any, url: str) -> dict:
        """
        The second request is interrupted
        Второй запрос прерывается
        """
        if pauses:
            raise RuntimeError('interrupted')
        return {'url': url, 'status': 200, 'html': '<p>page</p>'}

    monkeypatch.setattr(app.asyncio, 'sleep', pause)
    monkeypatch.setattr(app.GlobalConst, 'request_delay_seconds', 1.0)
    monkeypatch.setattr(app, 'fetch_html', interrupted)
    add_pages(db, 2)
    with pytest.raises(RuntimeError):
        app.web_vacancy_fetching(Counter())
    assert (pauses, statuses(db)) == ([1.0], [200, None])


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


@pytest.mark.parametrize('location, status, requests', [
    ('/jobs/100001-python-developer/', 200, 2),
    ('/jobs/', 301, 1),
    ('/jobs/200002/', 301, 1),
    ('http://127.0.0.1:8080/jobs/100001', 301, 1),
    ('https://example.com/jobs/100001', 301, 1),
])
def test_fetch_follows_only_the_same_vacancy(location: str, status: int, requests: int) -> None:
    """
    A redirect is followed only to the same vacancy of djinni.co
    Переход по перенаправлению выполняется только на ту же вакансию djinni.co
    """
    session = FakeSession(body='page', location=location)
    result = asyncio.run(app.fetch_html(cast(Any, session), PAGE_URL))
    assert (result['status'], len(session.requested)) == (status, requests)


def test_saved_page_is_not_replaced_by_an_error(db: DatabaseHandler, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    A page that is gone keeps its saved HTML and gets the new status
    Исчезнувшая страница сохраняет HTML и получает новый код ответа
    """

    async def gone(_session: Any, url: str) -> dict:
        """
        Every page is gone
        Все страницы исчезли
        """
        return {'url': url, 'status': 404, 'html': 'Error'}

    monkeypatch.setattr(app, 'fetch_html', gone)
    with db.session.begin():
        db.upsert_record(VacancyWeb, {'url': PAGE_URL}, {'raw_html': '<p>saved</p>'})
    app.web_vacancy_fetching(Counter())
    page = db.session.scalars(select(VacancyWeb)).one()
    assert (page.status_code, page.raw_html) == (404, '<p>saved</p>')


def test_failed_message_does_not_lose_the_others(db: DatabaseHandler, sample: Callable[[str], str],
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    """
    A failure keeps the raw message and the other messages
    Сбой сохраняет исходное сообщение и остальные сообщения
    """

    def broken(*_args: Any, **_kwargs: Any) -> dict:
        """
        A parser with an error
        Парсер с ошибкой
        """
        raise ValueError('broken parser')

    monkeypatch.setattr(app.TgStatisticParser, 'parse', broken)
    report = process_telegram(db, monkeypatch, sample('tg_statistic.txt'), sample('tg_vacancy.txt'))
    assert (report['ERRORS'], report['TG_VACANCY added'], report['TG_RAW added']) == (1, 1, 2)
    assert len(db.session.scalars(select(RawMessage)).all()) == 2
    assert len(db.session.scalars(select(Vacancy)).all()) == 1


def test_missing_settings_are_listed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    All the missing parameters are named at once
    Все недостающие параметры называются сразу
    """
    settings_file = tmp_path / '.env'
    settings_file.write_text('PHONE=1\n', encoding='utf-8')
    monkeypatch.setattr(app.GlobalConst, 'private_settings_file', settings_file)
    with pytest.raises(SystemExit, match='APP_API_ID.*FOLDER_NAME'):
        app.load_private_settings()


PAGE = ('<html><head><title>{0} в Company – Djinni</title></head><body><h1>{0}</h1>'
        '<div class="job-post__description">{1}</div></body></html>')


def fetch_and_parse(db: DatabaseHandler, monkeypatch: pytest.MonkeyPatch, html: str) -> Counter:
    """
    Run the stages of the site, every request answering with the page
    Выполняет этапы сайта, на каждый запрос отвечает заданная страница
    """

    async def same_page(_session: Any, url: str) -> dict:
        """
        The same page for every address
        Одна и та же страница для любого адреса
        """
        return {'url': url, 'status': 200, 'html': html}

    monkeypatch.setattr(app, 'fetch_html', same_page)
    db.session.commit()
    report = app.web_vacancy_fetching(Counter())
    with db.session.begin():
        app.web_vacancy_parsing(None, report)
    return report


@pytest.mark.parametrize('title, versions', [('Python Developer', 1), ('Java Developer', 2)])
def test_reposted_address(db: DatabaseHandler, sample: Callable[[str], str], monkeypatch: pytest.MonkeyPatch,
                          title: str, versions: int) -> None:
    """
    The page of the same vacancy is updated, another vacancy at the address gets a new version
    Страница той же вакансии обновляется, другая вакансия по адресу получает новую версию
    """
    message = sample('tg_vacancy.txt')
    process_telegram(db, monkeypatch, message)
    fetch_and_parse(db, monkeypatch, PAGE.format('Python Developer', 'first text'))
    process_telegram(db, monkeypatch, message, message)
    report = fetch_and_parse(db, monkeypatch, PAGE.format(title, 'second text'))
    pages = db.session.scalars(select(VacancyWeb).order_by(VacancyWeb.id)).all()
    assert (len(pages), report['WEB_URL new version']) == (versions, versions - 1)
    old, new = db.session.scalars(select(Vacancy).order_by(Vacancy.id)).all()
    assert new.vacancy_web is pages[-1] and old.vacancy_web is pages[0]
    assert 'second text' in values_of(new)
    # The earlier publication keeps its page if the address shows another vacancy
    # Прежняя публикация сохраняет свою страницу, если по адресу другая вакансия
    assert ('first text' in values_of(old)) == (versions == 2)
