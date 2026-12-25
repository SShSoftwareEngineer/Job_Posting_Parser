"""
Shared test setup: a temporary database, sample messages and fake tracking links
Общая настройка тестов: временная база данных, образцы сообщений и выдуманные ссылки отслеживания
"""

import base64
import json
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from configs.config import GlobalConst

if TYPE_CHECKING:
    from database_handler import DatabaseHandler

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / 'fixtures'
JOB_URL = 'https://djinni.co/jobs/100001-python-developer/'

# Importing `database_handler` opens the database, so the paths are replaced before any test module imports it
# Импорт `database_handler` открывает базу, поэтому пути подменяются до того, как тестовые модули его импортируют
GlobalConst.database_file = Path(tempfile.mkdtemp(prefix='job-parser-tests-')) / 'import.db'
GlobalConst.parse_config_file = ROOT / 'config.toml'


def make_tracking_link(url: str) -> str:
    """
    Build a fake Mandrill tracking link that wraps the given address
    Создает выдуманную ссылку отслеживания Mandrill, в которую обернут заданный адрес
    """
    payload = json.dumps({'u': 1, 'v': 2, 'p': json.dumps({'url': url, 'id': 'test'})})
    encoded = base64.urlsafe_b64encode(payload.encode('utf-8')).decode('ascii').rstrip('=')
    return f'https://mandrillapp.com/track/click/1/djinni.co?p={encoded}'


@pytest.fixture(name='sample')
def fixture_sample() -> Callable[[str], str]:
    """
    Loader of sample files, with placeholders replaced by fake tracking links
    Загрузчик файлов-образцов с заменой меток на выдуманные ссылки отслеживания
    """

    def load(name: str) -> str:
        """
        Read a sample file
        Читает файл-образец
        """
        text = (FIXTURES / name).read_text(encoding='utf-8')
        for placeholder in ('{{job_link}}', '{{more_link}}', '{{logo_link}}'):
            text = text.replace(placeholder, make_tracking_link(JOB_URL))
        return text

    return load


@pytest.fixture(name='db')
def fixture_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator['DatabaseHandler']:
    """
    A new empty database for one test, used by the shared `db_handler`
    Новая пустая база на один тест, с ней работает общий `db_handler`
    """
    # The import is postponed until the paths above are replaced / Импорт отложен до подмены путей выше
    from database_handler import DatabaseHandler, db_handler  # pylint: disable=import-outside-toplevel

    monkeypatch.setattr(GlobalConst, 'database_file', tmp_path / 'test.db')
    handler = DatabaseHandler()
    monkeypatch.setattr(db_handler, 'engine', handler.engine)
    monkeypatch.setattr(db_handler, 'session', handler.session)
    yield db_handler
    handler.session.close()
    handler.engine.dispose()
