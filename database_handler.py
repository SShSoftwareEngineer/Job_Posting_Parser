"""
Database models and the writing of records into SQLite through SQLAlchemy
Модели базы данных и запись в SQLite через SQLAlchemy
"""

from datetime import datetime
from pathlib import Path
from typing import Any, Optional, Type, TypeVar, List
from sqlalchemy import create_engine, Integer, ForeignKey, Text, String, event, Engine, Connection, inspect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, Session
from configs.config import GlobalConst, TableNames, MessageSources, MessageTypes, VacancyAttrs


class Base(DeclarativeBase):
    """
    A declarative class for creating tables in the database
    Декларативный класс для создания таблиц в базе данных
    """


# TypeVar for model classes, bound to Base / TypeVar для классов моделей, связанных с Base
ModelType = TypeVar('ModelType', bound=Base)

# The vacancy list for the analysis in Excel: one row per vacancy, the values of an attribute in one cell
# Список вакансий для анализа в Excel: одна строка на вакансию, значения атрибута в одной ячейке
_VIEW_COLUMNS = (
    ('position', VacancyAttrs.POSITION), ('location', VacancyAttrs.LOCATION), ('experience', VacancyAttrs.EXPERIENCE),
    ('main_tech', VacancyAttrs.MAIN_TECH), ('tech_stack', VacancyAttrs.TECH_STACK), ('lingvo', VacancyAttrs.LINGVO),
    ('salary_from', VacancyAttrs.SALARY_FROM), ('salary_to', VacancyAttrs.SALARY_TO),
    ('job_desc_prev', VacancyAttrs.JOB_DESC_PREV), ('job_desc', VacancyAttrs.JOB_DESC),
    ('company', VacancyAttrs.COMPANY), ('company_type', VacancyAttrs.COMPANY_TYPE), ('domain', VacancyAttrs.DOMAIN),
    ('offices', VacancyAttrs.OFFICES), ('work_type', VacancyAttrs.EMPLOYMENT),
    ('candidate_locations', VacancyAttrs.CANDIDATE_LOCATIONS), ('subscription', VacancyAttrs.SUBSCRIPTION),
    ('notes', VacancyAttrs.NOTES),
)
VACANCY_FINAL_VIEW = 'vacancy_final'
_VIEW_SELECT = ',\n'.join(
    f"       GROUP_CONCAT(CASE WHEN vd.attr_name_id = {attr.attr_id} THEN vd.attr_value END, "
    f"{'CHAR(10)' if attr == VacancyAttrs.POSITION else chr(39) + ' | ' + chr(39)}) AS {column}"
    for column, attr in _VIEW_COLUMNS)
VACANCY_FINAL_SQL = f'''CREATE VIEW {VACANCY_FINAL_VIEW} AS
SELECT strftime('%d-%m-%Y %H:%M:%S', rm.date) AS date,
{_VIEW_SELECT},
       v.message_parsing_error, v.web_parsing_error
FROM {TableNames.VACANCIES.value} v
         LEFT JOIN {TableNames.RAW_MESSAGES.value} rm ON v.raw_message_id = rm.id
         LEFT JOIN {TableNames.VACANCY_DATA_VACANCIES_LINKS.value} vdvl ON v.id = vdvl.vacancy_id
         LEFT JOIN {TableNames.VACANCY_DATA.value} vd ON vdvl.vacancy_data_id = vd.id
WHERE (rm.date >= '2020-01-01' OR rm.date IS NULL)
GROUP BY v.id, rm.date'''


class VacancyDataLink(Base):
    """
    A model class for the link of a vacancy with an attribute value, many-to-many
    Класс-модель связи вакансии со значением атрибута, многие-ко-многим

    Attributes:
        vacancy_id: link to the vacancy
        vacancy_data_id: link to the attribute value
        source_id: where the value of this vacancy was found first
    """

    __tablename__ = TableNames.VACANCY_DATA_VACANCIES_LINKS.value  # Table name in the database / Имя таблицы
    vacancy_id: Mapped[int] = mapped_column(Integer, ForeignKey(f'{TableNames.VACANCIES.value}.id'),
                                            primary_key=True, index=True)
    vacancy_data_id: Mapped[int] = mapped_column(Integer, ForeignKey(f'{TableNames.VACANCY_DATA.value}.id'),
                                                 primary_key=True, index=True)
    source_id: Mapped[int] = mapped_column(Integer, ForeignKey(f'{TableNames.MESSAGE_SOURCE.value}.id'))
    vacancy: Mapped['Vacancy'] = relationship(back_populates='data_links')
    data: Mapped['VacancyData'] = relationship(back_populates='links')


class RawMessage(Base):
    """
    A model class for original Telegram messages
    Класс-модель для исходных сообщений Telegram

    Attributes:
        id: database record ID
        date: message date
        message_id: Telegram message ID
        email_uid: Email message UID
        text: message text
        html: message HTML
        raw_parsing_error: error during raw message parsing
        message_source_id: link to the message source
        message_type_id: link to the message type
    """

    __tablename__ = TableNames.RAW_MESSAGES.value  # Table name in the database / Имя таблицы в базе данных
    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    date: Mapped[datetime]
    message_id: Mapped[Optional[int]] = mapped_column(Integer, unique=True, nullable=True)
    email_uid: Mapped[Optional[int]] = mapped_column(Integer, unique=True, nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=True)
    html: Mapped[str] = mapped_column(Text, nullable=True)
    raw_parsing_error: Mapped[str] = mapped_column(String, nullable=True)
    # Relationships to 'Vacancy' table / Связи с таблицей 'Vacancy'
    vacancy: Mapped[List['Vacancy']] = relationship(back_populates='raw_message', cascade='all, delete-orphan')
    # Relationships to 'Statistic' table / Связи с таблицей 'Statistic'
    statistic: Mapped['Statistic'] = relationship(back_populates='raw_message', uselist=False,
                                                  cascade='all, delete-orphan')
    # Relationships to 'Service' table / Связи с таблицей 'Service'
    service: Mapped['Service'] = relationship(back_populates='raw_message', uselist=False, cascade='all, delete-orphan')
    # Relationships to 'MessageSource' table / Связи с таблицей 'MessageSource'
    message_source_id: Mapped[int] = mapped_column(Integer, ForeignKey(f'{TableNames.MESSAGE_SOURCE.value}.id'),
                                                   index=True)
    message_source: Mapped['MessageSource'] = relationship(back_populates='raw_message')
    # Relationships to 'MessageType' table / Связи с таблицей 'MessageType'
    message_type_id: Mapped[int] = mapped_column(Integer, ForeignKey(f'{TableNames.MESSAGE_TYPE.value}.id'),
                                                 index=True)
    message_type: Mapped['MessageType'] = relationship(back_populates='raw_message')


class VacancyData(Base):
    """
    A model class for vacancies data
    Класс-модель для параметров вакансий

    Attributes:
        id: database record ID
        attr_value: attribute value
        attr_name_id: link to the attribute name
    """

    __tablename__ = TableNames.VACANCY_DATA.value  # Table name in the database / Имя таблицы в базе данных
    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    attr_value: Mapped[str] = mapped_column(String, nullable=False)
    # Relationships to 'VacancyAttribute' table / Связи с таблицей 'VacancyAttribute'
    attr_name_id: Mapped[int] = mapped_column(Integer, ForeignKey(f'{TableNames.VACANCY_ATTRS.value}.id'), index=True)
    attr_name: Mapped['VacancyAttribute'] = relationship(back_populates='vacancy_attr')
    # Relationships to 'Vacancy' table, many-to-many / Связи с таблицей 'Vacancy', многие-ко-многим
    links: Mapped[List['VacancyDataLink']] = relationship(back_populates='data')


class Vacancy(Base):
    """
    A model class for vacancy messages
    Класс-модель для сообщений о вакансиях

    Attributes:
        id: database record ID
        data_hash: hash of parameters as vacancy identifier
        message_parsing_error: service parameters used for parsing debugging
        web_parsing_error: service parameters used for parsing debugging
        raw_message_id: link to the original message
        vacancy_web_id: link to the page on the site, several publications may share one page
    """

    __tablename__ = TableNames.VACANCIES.value  # Table name in the database / Имя таблицы в базе данных
    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    # Hash parameters as a vacancy identifier / Hash параметров как идентификатор вакансии
    data_hash: Mapped[str] = mapped_column(String, nullable=True)
    # Service parameters used for parsing debugging / Служебные параметры, используемые при отладке парсинга
    message_parsing_error: Mapped[str] = mapped_column(String, nullable=True)
    web_parsing_error: Mapped[str] = mapped_column(String, nullable=True)
    # Relationships to 'RawMessage' table / Связи с таблицей 'RawMessage'
    raw_message_id: Mapped[int] = mapped_column(Integer, ForeignKey(f'{TableNames.RAW_MESSAGES.value}.id'), index=True,
                                                nullable=True)
    raw_message: Mapped['RawMessage'] = relationship(back_populates='vacancy')
    # Relationships to 'VacancyWeb' table / Связи с таблицей 'VacancyWeb'
    vacancy_web_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey(f'{TableNames.VACANCY_WEB.value}.id'),
                                                          index=True, nullable=True)
    vacancy_web: Mapped[Optional['VacancyWeb']] = relationship(back_populates='vacancies')
    # Relationships to 'VacancyData' table, many-to-many / Связи с таблицей 'VacancyData', многие-ко-многим
    data_links: Mapped[List['VacancyDataLink']] = relationship(back_populates='vacancy', cascade='all, delete-orphan')

    @property
    def vacancy_data(self) -> List['VacancyData']:
        """
        Attribute values of the vacancy
        Значения атрибутов вакансии
        """
        return [link.data for link in self.data_links]


class Statistic(Base):
    """
    A model class for statistics messages
    Класс-модель для сообщений со статистикой

    Attributes:
        id: database record ID
        vacancies_in_30d: number of vacancies in the last 30 days
        candidates_online: number of candidates online
        min_salary: minimum salary
        max_salary: maximum salary
        responses_to_vacancies: number of responses to vacancies
        vacancies_per_week: number of vacancies per week
        candidates_per_week: number of candidates per week
        stat_parsing_error: error during statistics parsing
        raw_message_id: link to the original message
    """

    __tablename__ = TableNames.STATISTIC.value  # Table name in the database / Имя таблицы в базе данных
    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    vacancies_in_30d: Mapped[int] = mapped_column(Integer, nullable=True)
    candidates_online: Mapped[int] = mapped_column(Integer, nullable=True)
    min_salary: Mapped[int] = mapped_column(Integer, nullable=True)
    max_salary: Mapped[int] = mapped_column(Integer, nullable=True)
    responses_to_vacancies: Mapped[int] = mapped_column(Integer, nullable=True)
    vacancies_per_week: Mapped[int] = mapped_column(Integer, nullable=True)
    candidates_per_week: Mapped[int] = mapped_column(Integer, nullable=True)
    stat_parsing_error: Mapped[str] = mapped_column(String, nullable=True)
    # Relationships to 'RawMessage' table / Связи с таблицей 'RawMessage'
    raw_message_id: Mapped[int] = mapped_column(Integer,
                                                ForeignKey(f'{TableNames.RAW_MESSAGES.value}.id', ondelete='CASCADE'),
                                                index=True, unique=True)
    raw_message: Mapped['RawMessage'] = relationship(back_populates='statistic')


class Service(Base):
    """
    A model class for service messages
    Класс-модель для служебных сообщений

    Attributes:
        id: database record ID
        text: service message text
        raw_message_id: link to the original message
    """

    __tablename__ = TableNames.SERVICE.value  # Table name in the database / Имя таблицы в базе данных
    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Relationships to 'RawMessage' table / Связи с таблицей 'RawMessage'
    raw_message_id: Mapped[int] = mapped_column(Integer,
                                                ForeignKey(f'{TableNames.RAW_MESSAGES.value}.id', ondelete='CASCADE'),
                                                index=True, unique=True)
    raw_message: Mapped['RawMessage'] = relationship(back_populates='service')


class VacancyWeb(Base):
    """
    Class model for job vacancy pages on the website; one address has several versions if its vacancy was replaced
    Класс-модель страниц вакансий на сайте; у адреса несколько версий, если вакансию по нему заменили

    Attributes:
        id: database record ID
        url: vacancy URL
        raw_html: raw HTML content of the vacancy page
        last_check: datetime of the last URL check
        status_code: HTTP status code of the last request
        parsing_date: datetime of parsing
    """

    __tablename__ = TableNames.VACANCY_WEB.value  # Table name in the database / Имя таблицы в базе данных
    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    url: Mapped[str] = mapped_column(String, nullable=False)
    raw_html: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    last_check: Mapped[Optional[datetime]]
    status_code: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    parsing_date: Mapped[Optional[datetime]]
    # Relationships to 'Vacancy' table / Связи с таблицей 'Vacancy'
    vacancies: Mapped[List['Vacancy']] = relationship(back_populates='vacancy_web')


class MessageSource(Base):
    """
    A model class for message sources
    Класс-модель (справочник) для источников сообщений

    Attributes:
        id: database record ID
        name: source name
    """

    __tablename__ = TableNames.MESSAGE_SOURCE.value  # Table name in the database / Имя таблицы в базе данных
    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    # Relationships to 'RawMessage' table / Связи с таблицей 'RawMessage'
    raw_message: Mapped[List['RawMessage']] = relationship(back_populates='message_source')


class MessageType(Base):
    """
    A model class for message types
    Класс-модель (справочник) для типов сообщений

    Attributes:
        id: database record ID
        name: type name
    """

    __tablename__ = TableNames.MESSAGE_TYPE.value  # Table name in the database / Имя таблицы в базе данных
    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    # Relationships to 'raw_messages' table / Связи с таблицей 'raw_messages'
    raw_message: Mapped[List['RawMessage']] = relationship(back_populates='message_type')


class VacancyAttribute(Base):
    """
    A model class for vacancy attributes names
    Класс-модель (справочник) для названий атрибутов вакансий

    Attributes:
        id: database record ID
        name: vacancy attribute name
        type: vacancy attribute type
    """

    __tablename__ = TableNames.VACANCY_ATTRS.value  # Table name in the database / Имя таблицы в базе данных
    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String, unique=True)
    type: Mapped[str] = mapped_column(String)
    # Relationships to 'VacancyData' table / Связи с таблицей 'VacancyData'
    vacancy_attr: Mapped[List['VacancyData']] = relationship(back_populates='attr_name')


class DatabaseHandler:
    """
    Connection to the database and the writing of records
    Подключение к базе данных и запись в нее

    Attributes:
        engine: SQLAlchemy engine
        session: SQLAlchemy session
    """

    engine: Engine
    session: Session

    def close(self) -> None:
        """
        Close the session and release the database file
        Закрывает сессию и освобождает файл базы
        """

        self.session.close()
        self.engine.dispose()

    def upsert_record(self, model_class: Type[ModelType],
                      filter_fields: dict[str, Any],
                      update_fields: dict[str, Any]) -> tuple[ModelType, bool]:
        """
        Find a record by the filter fields and update it, or create a new one, in any model
        Находит запись по полям фильтра и обновляет ее или создает новую, для любой модели

        Args:
        model_class: Model to search in or to create
            filter_fields: Fields to search by; a new record is always created if empty
            update_fields: Fields to set in the found or in the new record
        Returns:
            The record and True if it was created, False if it already existed
        """

        # Checking the record for existence / Проверяем запись на существование
        existing = self.session.query(model_class).filter_by(**filter_fields).first()
        if filter_fields and existing:
            # Updating an existing record / Обновляем существующую запись
            for key, value in update_fields.items():
                if hasattr(existing, key):
                    setattr(existing, key, value)
            added = False
        else:
            # Create a new record / Создаем новую запись
            existing = model_class(**{**filter_fields, **update_fields})
            self.session.add(existing)
            self.session.flush()  # Get the autoincrement ID / Получаем автоинкрементный ID
            added = True
        return existing, added

    def latest_page(self, url: str) -> Optional[VacancyWeb]:
        """
        The newest version of the page with the address
        Самая новая версия страницы с этим адресом
        """

        return self.session.query(VacancyWeb).filter_by(url=url).order_by(VacancyWeb.id.desc()).first()

    def get_page(self, url: str) -> tuple[VacancyWeb, bool]:
        """
        Find the newest version of the page or create the record
        Находит самую новую версию страницы или создает запись

        Returns:
            The page and True if it was created
        """

        if page := self.latest_page(url):
            return page, False
        page = VacancyWeb(url=url)
        self.session.add(page)
        self.session.flush()
        return page, True

    def check_schema(self) -> None:
        """
        Refuse to work with a database of the previous schema, before anything is written to it
        Отказывается работать с базой прежней схемы до того, как в нее что-то записано

        Raises:
            SystemExit: If the database has to be migrated
        """

        inspector = inspect(self.engine)
        table = TableNames.VACANCIES.value
        if inspector.has_table(table) and 'vacancy_web_id' not in {c['name'] for c in inspector.get_columns(table)}:
            raise SystemExit(f'{self.engine.url.database}: old database schema, run / старая схема базы, выполните: '
                             f'python -m tools.migrate_database <old.db> <new.db>')

    @staticmethod
    def setup_database_connection(engine: Engine) -> None:
        """
        Set the SQLite options for every new connection and start the transactions explicitly
        Задает параметры SQLite для каждого нового подключения и начинает транзакции явно
        """

        # SQLite database setting / Параметры базы данных SQLite
        @event.listens_for(engine, "connect")
        def set_sqlite_pragma(dbapi_conn: Any, _: Any) -> None:
            """
            Run the PRAGMA statements on a new connection
            Выполняет команды PRAGMA на новом подключении
            """
            # "_" used instead of the optional connection_record parameter
            # "_" используется вместо необязательного параметра connection_record
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")  # Enabling foreign key constraints
            cursor.execute("PRAGMA journal_mode=WAL")  # Write-Ahead Logging
            cursor.execute("PRAGMA synchronous=NORMAL")  # Faster recording
            cursor.execute("PRAGMA cache_size=-64000")  # 64MB cache
            cursor.execute("PRAGMA temp_store=MEMORY")  # Temporary data in RAM
            cursor.close()
            # The driver does not start transactions itself, otherwise savepoints do not work
            # Драйвер не начинает транзакции сам, иначе не работают точки сохранения
            dbapi_conn.isolation_level = None
            # # Registering user functions in SQLite / Регистрируем пользовательские функции в SQLite
            # dbapi_conn.create_function("vac_attr", 1, get_vacancy_attr)

        @event.listens_for(engine, "begin")
        def begin_transaction(connection: Connection) -> None:
            """
            Start a transaction
            Начинает транзакцию
            """
            connection.exec_driver_sql("BEGIN")

    def open(self, database_file: Path | None = None) -> None:
        """
        Open the database, create the missing tables and fill in the reference tables
        Открывает базу, создает недостающие таблицы и заполняет справочники

        Args:
            database_file: SQLite file, the one from the settings if not given
        """

        # Connecting to the database. Creating and setup a database connection and constants tables
        # Создаем соединение с базой данных и настраиваем его, а также таблицы-справочники констант
        # The directory is not in git, create it on the first run / Каталога нет в git, создаем при первом запуске
        database_file = database_file or GlobalConst.database_file
        database_file.parent.mkdir(exist_ok=True)
        self.engine = create_engine(f'sqlite:///{database_file}')
        self.setup_database_connection(self.engine)

        # Creating tables in the database if they do not exist. Crating session
        # Создаем таблицы в базе данных, если они отсутствуют. Создаем сессию
        self.check_schema()
        Base.metadata.create_all(self.engine)
        with self.engine.begin() as connection:
            connection.exec_driver_sql(f'DROP VIEW IF EXISTS {VACANCY_FINAL_VIEW}')
            connection.exec_driver_sql(VACANCY_FINAL_SQL)
        self.session = Session(self.engine)

        # We update or create static reference tables / Обновляем или создаем статические таблицы-справочники

        # Sources of messages table / Таблица-справочник "Источники сообщений"
        for message_source in MessageSources:
            self.upsert_record(MessageSource, {'id': message_source.value},
                               {'name': message_source.name})
        # Types of messages table / Таблица-справочник "Типы сообщений"
        for message_type in MessageTypes:
            self.upsert_record(MessageType, {'id': message_type.type_id},
                               {'name': message_type.name})
        self.session.commit()
        # Job attributes table / Таблица-справочник "Атрибуты вакансий"
        for parameter in VacancyAttrs:
            self.upsert_record(VacancyAttribute, {'id': parameter.attr_id},
                               {'name': parameter.name, 'type': parameter.attr_type})
        self.session.commit()


# The shared handler, `open` is called before the work / Общий обработчик, перед работой вызывается `open`
db_handler = DatabaseHandler()

if __name__ == '__main__':
    pass
