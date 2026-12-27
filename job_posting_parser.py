"""
Main script for receiving, processing and saving job posting messages from Telegram bot, Email and web site to database
Основной скрипт для получения, обработки и сохранения в БД сообщений о вакансиях из Telegram бота, Email и с сайта
"""

import asyncio
import http
import sys
import urllib.parse
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import Any
import aiohttp
from imapclient import IMAPClient
from sqlalchemy import select, func, or_, and_
from sqlalchemy.exc import SQLAlchemyError
from dotenv import dotenv_values
from telethon import TelegramClient
from tqdm import tqdm
from configs.config import GlobalConst, MessageSources, MessageTypes, VacancyAttrs
from database_handler import db_handler, RawMessage, Statistic, Service, VacancyWeb, Vacancy, VacancyData, \
    VacancyDataLink
import telegram_handler as tg_handler
from email_handler import get_email_list, init_imap_client
from parsers import TgRawParser, TgVacancyParser, TgStatisticParser, EmailRawParser, email_vacancy_parser
from utils import normalize_vacancy_url, vacancy_hash
from web_parser import WebVacancyParser


@contextmanager
def isolated(label: str, messages_counter: Counter) -> Iterator[Counter]:
    """
    Process one item in a savepoint: a failure is printed and counted, the other items are kept
    Обрабатывает один элемент в точке сохранения: сбой выводится и считается, остальные элементы сохраняются

    Args:
        label: What is processed, for the error message
        messages_counter: Counters of the report
    Yields:
        Counter of the item, added to the report only on success
    """

    item_counter: Counter[str] = Counter()
    try:
        with db_handler.session.begin_nested():
            yield item_counter
    except (ArithmeticError, AttributeError, LookupError, TypeError, ValueError, SQLAlchemyError) as err:
        print(f'\n{label}: {type(err).__name__}: {str(err)[:200]}')
        messages_counter.update({'ERRORS': 1})
    else:
        messages_counter.update(item_counter)


def save_attributes(vacancy: Vacancy, attributes: dict, source: MessageSources) -> None:
    """
    Save the attributes of a vacancy and link them to it, the empty ones are skipped.
    The values of the site replace the previous values of the same attributes from the site
    Сохраняет атрибуты вакансии и связывает их с ней, пустые пропускаются.
    Значения с сайта заменяют прежние значения тех же атрибутов с сайта

    Args:
        attributes: Values by attribute ID
        source: Where the values were found
        vacancy: Vacancy the values belong to
    """

    linked = {link.data: link for link in vacancy.data_links}
    found: dict[VacancyData, int] = {}
    for attr_id, attr_value in attributes.items():
        if attr_value is None:
            continue
        # Creating or finding a attribute vacancy object / Создаем или получаем объекты аттрибутов вакансии
        db_attr, _added = db_handler.upsert_record(VacancyData, {'attr_name_id': attr_id, 'attr_value': attr_value}, {})
        found[db_attr] = attr_id
        if db_attr not in linked:
            vacancy.data_links.append(VacancyDataLink(data=db_attr, source_id=source.value))
    if source == MessageSources.WEB:
        for db_attr, link in linked.items():
            if link.source_id == source.value and db_attr not in found and db_attr.attr_name_id in found.values():
                vacancy.data_links.remove(link)


def source_prefix(source: MessageSources) -> str:
    """
    Name of a message source in the report
    Название источника сообщений в отчете
    """

    return 'TG' if source == MessageSources.TELEGRAM else source.name


def save_vacancy(db_raw_message: RawMessage, data_hash: str, parsing_data: dict, source: MessageSources,
                 item_counter: Counter) -> None:
    """
    Save one vacancy of a message with its attributes and the link to its page
    Сохраняет одну вакансию из сообщения с атрибутами и ссылкой на страницу

    Args:
        data_hash: Identifier of the vacancy
        db_raw_message: Message the vacancy is taken from
        item_counter: Counters of the message
        parsing_data: Parsed values by attribute ID and 'message_parsing_error', changed by the function
        source: Telegram or email
    """

    prefix = source_prefix(source)
    url = parsing_data.pop(VacancyAttrs.URL.attr_id, None)
    # Creating or finding a job vacancy object / Создаем или получаем объект вакансии
    db_vacancy, added = db_handler.upsert_record(
        Vacancy, {'data_hash': data_hash}, {'message_parsing_error': parsing_data.pop('message_parsing_error', None)})
    # Updating the vacancy messages counter / Обновляем счетчик сообщений с вакансиями
    item_counter.update({f'{db_raw_message.message_type.name} {'added' if added else 'updated'}': 1})
    db_raw_message.vacancy.append(db_vacancy)
    if url:
        page_added = False
        if db_vacancy.vacancy_web is None:
            db_vacancy.vacancy_web, page_added = db_handler.get_page(url)
            # A new publication of a known address: the page is requested again, the saved one is kept
            # Новая публикация известного адреса: страница запрашивается снова, сохраненная остается
            if not page_added:
                db_vacancy.vacancy_web.status_code = None
        item_counter.update({f'{prefix}_URL {'added' if page_added else 'updated'}': 1})
    save_attributes(db_vacancy, parsing_data, source)


def last_message_date(source: MessageSources, from_first: bool) -> datetime:
    """
    The date from which to receive the messages of a source
    Дата, начиная с которой получать сообщения источника

    Args:
        from_first: Take the start date, not the date of the last saved message
        source: Telegram or email
    Returns:
        Date of the last saved message, the start date if there is none
    """

    stmt = select(func.max(RawMessage.date)).where(RawMessage.message_source_id == source.value)
    last_date = db_handler.session.execute(stmt).scalar()
    if last_date is None or from_first:
        last_date = GlobalConst.start_date
    return last_date


def save_raw_message(parsing_data: dict, key_field: str, source: MessageSources, item_counter: Counter) -> RawMessage:
    """
    Save a message as it was received
    Сохраняет сообщение в том виде, в котором оно получено

    Args:
        item_counter: Counters of the message
        key_field: Field that identifies the message within its source
        parsing_data: Fields of the message, changed by the function
        source: Telegram or email
    Returns:
        The record of the message
    """

    # Removing unnecessary fields from parsing data / Убираем из данных парсинга ненужные поля
    filter_fields = {key_field: parsing_data.pop(key_field)}
    # Saving the raw message to the database / Сохраняем исходное сообщение в базе данных
    db_raw_message, added = db_handler.upsert_record(RawMessage, filter_fields, parsing_data)
    # Updating the message types counter / Обновляем счетчик типов сообщений
    item_counter.update({f'{source_prefix(source)}_RAW {'added' if added else 'updated'}': 1})
    return db_raw_message


def save_vacancies(db_raw_message: RawMessage, parsing_data_list: list[dict], message_key: int | None,
                   source: MessageSources, item_counter: Counter) -> None:
    """
    Save all the vacancies of a message
    Сохраняет все вакансии сообщения

    Args:
        db_raw_message: Message the vacancies are taken from
        item_counter: Counters of the message
        message_key: Identifier of the message within its source
        parsing_data_list: Parsed values of each vacancy
        source: Telegram or email
    """

    for data_number, parsing_data in enumerate(parsing_data_list):
        data_hash = vacancy_hash(db_raw_message.date, message_key, data_number)
        save_vacancy(db_raw_message, data_hash, parsing_data, source, item_counter)


def save_statistic(db_raw_message: RawMessage, item_counter: Counter) -> None:
    """
    Parse and save a message with statistics
    Разбирает и сохраняет сообщение со статистикой
    """

    # Parsing the statistic message / Парсим сообщение со статистикой
    parsing_data = TgStatisticParser().parse(text=db_raw_message.text)
    # Adding a link to the raw message
    # Добавляем связь с исходным сообщением
    parsing_data.update({'raw_message': db_raw_message})
    # Saving the statistic message to the database / Сохраняем сообщение со статистикой в базу данных
    _db_statistic, added = db_handler.upsert_record(Statistic, {'raw_message_id': db_raw_message.id}, parsing_data)
    # Обновляем счетчик типов сообщений / Updating the message types counter
    item_counter.update({f'{db_raw_message.message_type.name} {'added' if added else 'updated'}': 1})


def save_service(db_raw_message: RawMessage, item_counter: Counter) -> None:
    """
    Save a service message
    Сохраняет сервисное сообщение
    """

    # Saving the service message to the database / Сохраняем сервисное сообщение в базу данных
    _db_service, added = db_handler.upsert_record(Service, {'raw_message_id': db_raw_message.id},
                                                  {'text': db_raw_message.text, 'raw_message': db_raw_message})
    # Обновляем счетчик типов сообщений / Updating the message types counter
    item_counter.update({f'{db_raw_message.message_type.name} {'added' if added else 'updated'}': 1})


def process_telegram_message(db_raw_message: RawMessage, item_counter: Counter) -> None:
    """
    Parse and save the content of a saved Telegram message
    Разбирает и сохраняет содержимое сохраненного сообщения Telegram
    """

    # Processing the message based on its type / Обрабатываем сообщения в зависимости от их типа
    match db_raw_message.message_type.name:
        case MessageTypes.TG_VACANCY.name:
            # Parsing the vacancy message / Парсим сообщение с вакансией
            parsing_data_list = TgVacancyParser().parse(text=db_raw_message.text)
            save_vacancies(db_raw_message, parsing_data_list, db_raw_message.message_id, MessageSources.TELEGRAM,
                           item_counter)
        case MessageTypes.TG_STATISTIC.name:
            save_statistic(db_raw_message, item_counter)
        case MessageTypes.TG_SERVICE.name:
            save_service(db_raw_message, item_counter)


def process_email_message(db_raw_message: RawMessage, item_counter: Counter) -> None:
    """
    Parse and save the content of a saved letter
    Разбирает и сохраняет содержимое сохраненного письма
    """

    # Processing the message based on its type / Обрабатываем сообщения в зависимости от их типа
    match db_raw_message.message_type.name:
        case MessageTypes.EMAIL_VACANCY.name:
            # Parsing the vacancy message / Парсим сообщение с вакансией
            # The format depends on the date of the letter / Формат зависит от даты письма
            parsing_data_list = email_vacancy_parser(db_raw_message.date).parse(html=db_raw_message.html)
            save_vacancies(db_raw_message, parsing_data_list, db_raw_message.email_uid, MessageSources.EMAIL,
                           item_counter)


def telegram_messages_processing(tg_client: TelegramClient, bot_name: str, from_first: bool,
                                 messages_counter: Counter) -> Counter:
    """
    Receive the new messages of the Telegram bot, parse and save them
    Получает новые сообщения Telegram-бота, разбирает и сохраняет их

    Args:
        from_first: Receive all messages from the start date, not only the new ones
        tg_client: Logged in Telegram client
        bot_name: Bot whose chat is read
        messages_counter: Counters of the report
    Returns:
        The message counter, updated
    """

    # Determine the last Telegram message date in the database / Определяем дату последнего Telegram сообщения в БД
    last_date = last_message_date(MessageSources.TELEGRAM, from_first)
    # Retrieving new messages from the Telegram bot / Получаем новые сообщения из Telegram бота
    print(f'Retrieving new Telegram messages since {last_date.strftime('%d-%b-%Y')}...')
    tg_messages = tg_handler.get_new_messages(tg_client, bot_name, last_date)
    # Updating the message types counter / Обновляем счетчик типов сообщений
    messages_counter[MessageSources.TELEGRAM.name] = len(tg_messages)
    # Processing the received list of messages / Обрабатываем полученный список сообщений
    desc = 'Processing Telegram messages'
    for message in tqdm(tg_messages, total=len(tg_messages), desc=desc, ncols=80 + len(desc)):
        # The raw message is kept even if its content cannot be processed
        # Исходное сообщение сохраняется, даже если его содержимое не удалось обработать
        label, db_raw_message = f'Telegram message {message.id}', None
        with isolated(label, messages_counter) as item_counter:
            # Parsing the raw Telegram message / Парсим исходное сообщение Telegram
            parsing_data = TgRawParser().parse(message=message)
            db_raw_message = save_raw_message(parsing_data, 'message_id', MessageSources.TELEGRAM, item_counter)
        if db_raw_message is None:
            continue
        with isolated(label, messages_counter) as item_counter:
            process_telegram_message(db_raw_message, item_counter)
    return messages_counter


def email_messages_processing(imap_client: IMAPClient, folder_name: str, from_first: bool,
                              messages_counter: Counter) -> Counter:
    """
    Receive the new letters of the mail folder, parse and save them
    Получает новые письма из папки почты, разбирает и сохраняет их

    Args:
        from_first: Receive all letters from the start date, not only the new ones
        imap_client: Logged in IMAP client
        folder_name: Mail folder to read
        messages_counter: Counters of the report
    Returns:
        The message counter, updated
    """

    # Processing the received list of messages / Обрабатываем полученный список сообщений

    # Determine the last Email message date in the database / Определяем дату последнего Email сообщения в базе данных
    last_date = last_message_date(MessageSources.EMAIL, from_first)
    # Retrieving new email messages / Получаем новые сообщения электронной почты
    print(f'Retrieving new Email messages since {last_date.strftime('%d-%b-%Y')}...')
    email_messages = get_email_list(imap_client=imap_client, folder_name=folder_name,
                                    last_date=last_date.strftime('%d-%b-%Y'))
    # Обновляем счетчик типов сообщений / Updating the message types counter
    messages_counter[MessageSources.EMAIL.name] = len(email_messages)
    # Processing the received list of messages / Обрабатываем полученный список сообщений
    desc = 'Processing Email messages'
    for email_uid, message in tqdm(email_messages.items(), desc=desc, ncols=80 + len(desc)):
        # The raw message is kept even if its content cannot be processed
        # Исходное сообщение сохраняется, даже если его содержимое не удалось обработать
        label, db_raw_message = f'Email UID {email_uid}', None
        with isolated(label, messages_counter) as item_counter:
            # Parsing the raw Email message / Парсим исходное Email сообщение
            raw_parsing_data = EmailRawParser().parse(email_uid=email_uid, email_body=message)
            db_raw_message = save_raw_message(raw_parsing_data, 'email_uid', MessageSources.EMAIL, item_counter)
        if db_raw_message is None:
            continue
        with isolated(label, messages_counter) as item_counter:
            process_email_message(db_raw_message, item_counter)
    return messages_counter


async def request_page(session: aiohttp.ClientSession, url: str) -> tuple[int, str]:
    """
    Request a page, following only the redirects that stay on the same vacancy
    Запрашивает страницу, переходя только по перенаправлениям в пределах той же вакансии

    Returns:
        The status and the page, or the description of the failure
    """

    address, status = url, 0
    for _ in range(GlobalConst.max_redirects + 1):
        async with session.get(address, timeout=aiohttp.ClientTimeout(total=GlobalConst.timeout_seconds),
                               allow_redirects=False) as response:
            status = response.status
            if status == http.HTTPStatus.OK:
                return status, (await response.text()).strip()
            if not 300 <= status < 400:
                return status, f'Error for URL {url}: {status}'
            address = urllib.parse.urljoin(address, response.headers.get('Location', ''))
        vacancy_url = normalize_vacancy_url(address)
        if not address.startswith('https://') or vacancy_url is None or vacancy_url != normalize_vacancy_url(url):
            break
    return status, f'Error for URL {url}: redirected away from the vacancy'


async def fetch_html(session: aiohttp.ClientSession, url: str) -> dict:
    """
    Get the HTML of one page, errors are returned instead of raised
    Получает HTML одной страницы, ошибки возвращаются, а не выбрасываются

    Returns:
        'url', 'status' (0 if there was no response) and 'html' (the page or the error message)
    """

    result: dict[str, Any] = {'url': url}
    try:
        status, html_content = await request_page(session, url)
        result.update({'status': status, 'html': html_content})
    except (aiohttp.ClientConnectorError, aiohttp.ServerTimeoutError, asyncio.TimeoutError) as e:
        result.update({'status': 0, 'html': f'Connection error/timeout: {type(e).__name__}'})
    except aiohttp.ClientError as e:
        # Catches all HTTP-specific errors aiohttp / Ловит все HTTP-специфичные ошибки aiohttp
        result.update({'status': 0, 'html': f'Client error fetching URL {url}: {type(e).__name__}'})
    except Exception as e:  # pylint: disable=broad-exception-caught
        result.update({'status': 0, 'html': f'Unknown error fetching URL {url}: {type(e).__name__}'})
    return result


async def fetch_pages(urls: Sequence[str], handle: Callable[[dict], bool]) -> None:
    """
    Request pages one by one with a pause between them and hand over every answer at once
    Запрашивает страницы по одной с паузой между запросами и сразу передает каждый ответ

    Args:
        handle: Takes a result of `fetch_html`, False stops the requests
        urls: Addresses of the pages
    """

    async with aiohttp.ClientSession(headers={'User-Agent': GlobalConst.user_agent}) as http_session:
        for number, url in enumerate(urls):
            if number:
                await asyncio.sleep(GlobalConst.request_delay_seconds)
            if not handle(await fetch_html(http_session, url)):
                break


def describes_other_vacancy(saved_html: str, received_html: str) -> bool:
    """
    Whether the position or the company of a received page differ from the saved one
    Отличаются ли позиция или компания на полученной странице от сохраненной
    """

    saved, received = (WebVacancyParser().parse(html=page) for page in (saved_html, received_html))
    return any(str(saved.get(attr.attr_id, '')).casefold() != str(received.get(attr.attr_id, '')).casefold()
               for attr in (VacancyAttrs.POSITION, VacancyAttrs.COMPANY))


def save_page(url: str, status: int, html: str, item_counter: Counter) -> None:
    """
    Save the answer to a page request. A saved page is replaced only by a page of the same vacancy;
    if the address shows another one, a new version is created for the publications not parsed yet
    Сохраняет ответ на запрос страницы. Сохраненная страница заменяется только страницей той же вакансии;
    если по адресу другая, создается новая версия для еще не разобранных публикаций

    Args:
        html: The page or the description of the failure
        item_counter: Counters of the page
        status: Status of the answer
        url: Address of the vacancy
    """

    page, added = db_handler.get_page(url)
    item_counter.update({f'WEB_URL {'added' if added else 'updated'}': 1})
    received = status == http.HTTPStatus.OK
    if received and page.raw_html and describes_other_vacancy(page.raw_html, html):
        # The old version keeps the page received earlier / Старая версия сохраняет полученную раньше страницу
        page.status_code = http.HTTPStatus.OK
        new_page = VacancyWeb(url=url)
        db_handler.session.add(new_page)
        for vacancy in list(page.vacancies):
            if all(link.source_id != MessageSources.WEB.value for link in vacancy.data_links):
                vacancy.vacancy_web = new_page
        page = new_page
        item_counter.update({'WEB_URL new version': 1})
    page.status_code, page.last_check = status, datetime.now()
    if received:
        page.raw_html, page.parsing_date = html, None
    else:
        item_counter.update({'WEB_URL not received': 1})


def web_vacancy_fetching(messages_counter: Counter) -> Counter:
    """
    Download the vacancy pages that have not been received yet. Every page is saved in its own transaction,
    the download stops when the site refuses further requests
    Скачивает страницы вакансий, которые еще не получены. Каждая страница сохраняется своей транзакцией,
    загрузка прекращается, когда сайт отказывает в следующих запросах

    Returns:
        The message counter, updated
    """

    # Retrieving URLs of vacancies that need to be checked / Получаем URL вакансий, которые нужно проверить
    print('Retrieving URLs of vacancies that need to be checked')
    stmt = select(VacancyWeb.url).where(or_(VacancyWeb.status_code.is_(None),
                                            VacancyWeb.status_code.notin_([http.HTTPStatus.NOT_FOUND,
                                                                           http.HTTPStatus.OK])), ).distinct()
    # Only addresses of vacancies are requested / Запрашиваются только адреса вакансий
    with db_handler.session.begin():
        urls = [url for url in db_handler.session.execute(stmt).scalars().all() if normalize_vacancy_url(url) == url]
    desc = 'Downloading vacancy pages'
    with tqdm(total=len(urls), desc=desc, ncols=80 + len(desc)) as progress:

        def save_answer(web_vacancy: dict) -> bool:
            """
            Save one answer, False if the site refuses further requests
            Сохраняет один ответ, False - если сайт отказывает в следующих запросах
            """
            # Replace status code for blocked requests with 429
            # Заменяем код статус для заблокированных запросов на 429
            if 'Your IP address' in web_vacancy['html'] and 'has been blocked' in web_vacancy['html']:
                web_vacancy['status'] = http.HTTPStatus.TOO_MANY_REQUESTS  # 429 IP blocked
            with db_handler.session.begin():
                with isolated(f'Web page {web_vacancy['url']}', messages_counter) as item_counter:
                    save_page(web_vacancy['url'], web_vacancy['status'], web_vacancy['html'], item_counter)
            progress.update()
            return bool(web_vacancy['status'] != http.HTTPStatus.TOO_MANY_REQUESTS)

        # Retrieving HTML of vacancy pages / Получаем HTML страниц вакансий
        asyncio.run(fetch_pages(urls, save_answer))
        # The pages not requested stay for the next run / Незапрошенные страницы остаются на следующий запуск
        if left := len(urls) - progress.n:
            messages_counter.update({'WEB_URL left for later': left})
    return messages_counter


def web_vacancy_parsing(from_date: datetime | None, messages_counter: Counter) -> Counter:
    """
    Parse the downloaded vacancy pages and save their attributes to all the vacancies of each page
    Разбирает скачанные страницы вакансий и сохраняет атрибуты всем вакансиям каждой страницы

    Args:
        from_date: Also parse again the pages of vacancies received since this date
        messages_counter: Counters of the report
    Returns:
        The message counter, updated
    """

    stale = [VacancyWeb.parsing_date.is_(None), VacancyWeb.parsing_date < VacancyWeb.last_check]
    if from_date is not None:
        stale.append(VacancyWeb.vacancies.any(Vacancy.raw_message.has(RawMessage.date >= from_date)))
    stmt = (select(VacancyWeb).where(and_(VacancyWeb.status_code == http.HTTPStatus.OK, or_(*stale)))
            .order_by(VacancyWeb.id))
    pages = db_handler.session.scalars(stmt).all()
    desc = 'Processing Website job posting'
    for page in tqdm(pages, desc=desc, ncols=80 + len(desc)):
        with isolated(f'Web page {page.url}', messages_counter) as item_counter:
            parsing_data = WebVacancyParser().parse(html=page.raw_html)
            # The parsing results are recorded separately in the vacancy table
            # Результаты парсинга записываем отдельно в таблицу вакансий
            error = parsing_data.pop('web_parsing_error', None)
            # The address is already known from the message, the page does not change it
            # Адрес уже известен из сообщения, страница его не меняет
            parsing_data.pop(VacancyAttrs.URL.attr_id, None)
            for vacancy in page.vacancies:
                vacancy.web_parsing_error = error
                save_attributes(vacancy, parsing_data, MessageSources.WEB)
                item_counter.update({'WEB_VACANCY_PARSED': 1})
            page.parsing_date = datetime.now()
    return messages_counter


def load_private_settings() -> dict[str, str]:
    """
    Read the confidential parameters and check that all the required ones are set
    Читает конфиденциальные параметры и проверяет, что заданы все обязательные

    Raises:
        SystemExit: With the list of the missing parameters
    """

    settings = {name: value for name, value in dotenv_values(GlobalConst.private_settings_file).items() if value}
    if missing := [name for name in GlobalConst.required_settings if name not in settings]:
        sys.exit(f'Set in {GlobalConst.private_settings_file} / Задайте в файле настроек: {', '.join(missing)}')
    return settings


def main() -> None:
    """
    Run all stages: Telegram, email, the site, and print the report
    Выполняет все этапы: Telegram, почта, сайт, и выводит отчет
    """

    # Loading confidential Telegram API parameters / Загрузка конфиденциальных параметров Telegram API
    private_settings = load_private_settings()
    # Opening the database before any login, so that its problems show up at once
    # База открывается до входа куда-либо, чтобы ее проблемы были видны сразу
    db_handler.open()
    # Initializing the message counter for all types / Инициализация счетчика сообщений всех типов
    messages_counter: Counter[str] = Counter()

    # Creating a client for working with Telegram / Создание клиента для работы с Telegram
    tg_client = tg_handler.init_tg_client(int(private_settings['APP_API_ID']), private_settings['APP_API_HASH'],
                                          private_settings['PHONE'], private_settings['TELEGRAM_PASSWORD'])
    # Retrieving, processing and saving to database new Telegram messages
    # Получение, обработка и сохранение в базе данных новых сообщений Telegram
    with db_handler.session.begin():
        messages_counter = telegram_messages_processing(tg_client, private_settings['BOT_NAME'], False,
                                                        messages_counter)
    tg_handler.cleanup_loop(tg_client)

    # Creating a client for working with IMAP / Создание клиента для работы с IMAP
    imap_client = init_imap_client(private_settings['IMAP_HOST'], int(private_settings['IMAP_PORT']), 10,
                                   private_settings['USERNAME'], private_settings['IMAP_PASSWORD'])
    # Retrieving, processing and saving to database new Email messages
    # Получение, обработка и сохранение в базе данных новых Email сообщений
    with db_handler.session.begin():
        messages_counter = email_messages_processing(imap_client, private_settings['FOLDER_NAME'], False,
                                                     messages_counter)

    # Receiving, processing, and storing new job postings from the website in the database
    # Получение, обработка и сохранение в базе данных новых сообщений о вакансиях с сайта
    messages_counter = web_vacancy_fetching(messages_counter)
    with db_handler.session.begin():
        parse_from_date = None
        # Set a date to parse the pages again / Для повторного разбора страниц задать дату
        # parse_from_date = datetime(2020, 1, 1)
        messages_counter = web_vacancy_parsing(from_date=parse_from_date, messages_counter=messages_counter)

    print()
    print('   Report:')
    for item in sorted(messages_counter.items()):
        print(f'{item[0]:21} {item[1]}')


if __name__ == '__main__':
    main()
