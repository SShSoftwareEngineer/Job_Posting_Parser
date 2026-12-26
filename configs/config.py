"""
Constants of the application: paths, limits and enumerations
Константы приложения: пути, ограничения и перечисления
"""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path


@dataclass
class GlobalConst:
    """
    Paths, limits and other common settings
    Пути, ограничения и другие общие настройки
    """

    private_settings_file = Path(
        'configs') / '.env'  # Confidential data file name / Имя файла с конфиденциальными данными
    database_file = Path('database') / 'job_archive.db'  # SQLite file name / Имя файла SQLite базы данных
    # Telegram session file (a secret) / Файл сессии Telegram (секрет)
    session_file = Path('configs') / '.session'
    parse_config_file = Path('config.toml')  # Configuration data file / Имя файла конфигурации
    timeout_seconds = 10  # Timeout for HTTP requests in seconds / Таймаут для HTTP запросов в секундах
    # Pause between page requests in seconds, so that the site does not block them
    # Пауза между запросами страниц в секундах, чтобы сайт их не блокировал
    request_delay_seconds = 1.0
    # User-Agent for HTTP requests / User-Agent для HTTP запросов
    user_agent = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) '
                  'Chrome/58.0.3029.110 Safari/537.3')
    start_date = datetime(2020, 1, 1)
    max_redirects = 5  # Redirects followed within one vacancy / Переходы в пределах одной вакансии
    # Parameters that must be set in the .env file / Параметры, которые должны быть заданы в файле .env
    required_settings = ('APP_API_ID', 'APP_API_HASH', 'PHONE', 'TELEGRAM_PASSWORD', 'BOT_NAME',
                         'IMAP_HOST', 'IMAP_PORT', 'USERNAME', 'IMAP_PASSWORD', 'FOLDER_NAME')


class MessageSources(Enum):
    """
    Sources of messages
    Источники сообщений
    """
    WEB = 1
    EMAIL = 2
    TELEGRAM = 3


class MessageTypes(Enum):
    """
    Types of messages
    Типы сообщений
    """
    TG_VACANCY = 1, 'tg_vacancy'
    TG_STATISTIC = 2, 'tg_statistic'
    TG_SERVICE = 3, 'tg_service'
    TG_UNKNOWN = 4, 'tg_unknown'
    EMAIL_VACANCY = 5, 'email_vacancy'
    EMAIL_UNKNOWN = 6, 'email_unknown'

    def __init__(self, type_id: int, config_name: str) -> None:
        """
        Split the member value into the ID and the name
        Разделяет значение элемента на ID и имя

        Args:
            config_name: Name of the type in config.toml
        """
        self.type_id = type_id
        self.config_name = config_name

    @classmethod
    def get_message_type_by_config_name(cls, config_name: str) -> 'MessageTypes':
        """
        Find a type by its name in config.toml, TG_UNKNOWN if there is no such name
        Находит тип по имени из config.toml, если такого имени нет - TG_UNKNOWN
        """

        result = MessageTypes.TG_UNKNOWN
        for item in cls:
            if item.config_name == config_name:
                result = item
        return result

    @classmethod
    def get_message_type_id(cls, message_type: 'MessageTypes') -> int:
        """
        ID of a message type
        ID типа сообщения
        """

        result = MessageTypes.TG_UNKNOWN.value[0]
        for item in cls:
            if item.name == message_type.name:
                result = item.value[0]
        return result


class TableNames(Enum):
    """
    Names of the database tables
    Имена таблиц базы данных
    """
    RAW_MESSAGES = 'raw_messages'
    VACANCIES = 'vacancies'
    VACANCY_DATA = 'vacancy_data'
    VACANCY_DATA_VACANCIES_LINKS = 'vacancy_data_vacancies_links'
    VACANCY_ATTRS = 'vacancy_attrs'
    VACANCY_WEB = 'vacancy_web'
    STATISTIC = 'statistic'
    SERVICE = 'service'
    MESSAGE_SOURCE = 'message_sources'
    MESSAGE_TYPE = 'message_types'


class VacancyAttrs(Enum):
    """
    Vacancy attributes: ID and value type
    Атрибуты вакансии: ID и тип значения
    """

    POSITION = 1, 'string'
    LOCATION = 2, 'string'
    EXPERIENCE = 3, 'float'
    MAIN_TECH = 4, 'string'
    TECH_STACK = 5, 'string'
    LINGVO = 6, 'string'
    SALARY_FROM = 7, 'integer'
    SALARY_TO = 8, 'integer'
    JOB_DESC_PREV = 9, 'string'
    COMPANY = 10, 'string'
    COMPANY_TYPE = 11, 'string'
    DOMAIN = 12, 'string'
    OFFICES = 13, 'string'
    EMPLOYMENT = 14, 'string'
    CANDIDATE_LOCATIONS = 15, 'string'
    SUBSCRIPTION = 16, 'string'
    URL = 17, 'string'
    JOB_DESC = 18, 'string'
    NOTES = 19, 'string'

    def __init__(self, attr_id: int, attr_type: str) -> None:
        """
        Split the member value into the ID and the type
        Разделяет значение элемента на ID и тип
        """
        self.attr_id = attr_id
        self.attr_type = attr_type

    @classmethod
    def get_name_by_id(cls, attr_id: int) -> str:
        """
        Name of an attribute in lower case, an empty string if the ID is unknown
        Имя атрибута в нижнем регистре, для неизвестного ID - пустая строка
        """

        result = ''
        for item in cls:
            if item.attr_id == attr_id:
                result = item.name.lower()
        return result


if __name__ == '__main__':
    pass
