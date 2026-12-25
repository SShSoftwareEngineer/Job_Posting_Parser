"""
One-off Telegram login via QR code to create or renew the session file, for when the login code does not arrive
Разовый вход в Telegram по QR-коду для создания или обновления файла сессии, когда код входа не приходит

Usage / Запуск (from any folder / из любой папки):
    poetry run pip install qrcode
    poetry run python tools/telegram_qr_login.py
Then in the Telegram app: Settings -> Devices -> Link Desktop Device -> scan the QR from the console.
Затем в приложении Telegram: Настройки -> Устройства -> Подключить устройство -> отсканировать QR из консоли.
The cloud (2FA) password, if enabled, is asked in the console and is never stored by this script.
Облачный пароль (2FA), если он включен, запрашивается в консоли, этот скрипт его не сохраняет.
Do not share the QR code or the tg://login link: it is a one-time login to the account.
Не показывайте QR-код и ссылку tg://login никому: это одноразовый вход в аккаунт.
"""

import asyncio
import sys
from getpass import getpass
from pathlib import Path

# The project root must be importable when the script is started as `python tools/telegram_qr_login.py`
# Корень проекта должен быть доступен для импорта при запуске как `python tools/telegram_qr_login.py`
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

# The imports below must follow the `sys.path` change / Импорты ниже должны идти после изменения `sys.path`
# pylint: disable=wrong-import-position
from dotenv import dotenv_values  # noqa: E402
from telethon import TelegramClient  # noqa: E402
from telethon.errors import SessionPasswordNeededError, PasswordHashInvalidError  # noqa: E402
from telethon.tl.types import User  # noqa: E402
from configs.config import GlobalConst  # noqa: E402

# The library is needed only by this script and is installed by hand: it is not declared on purpose
# Библиотека нужна только этому скрипту и ставится вручную: в зависимости намеренно не включена
try:
    # noinspection PyUnusedImports,PyPackageRequirements
    import qrcode
except ImportError:
    sys.exit('Install the QR library first / Сначала установите библиотеку QR:  poetry run pip install qrcode')

MAX_PASSWORD_ATTEMPTS = 3  # Too many wrong passwords cause a temporary Telegram limit / Частые ошибки включают лимит


def read_api_credentials(settings_file: Path) -> tuple[int, str]:
    """
    Read the Telegram API credentials from the settings file
    Читает параметры доступа к Telegram API из файла настроек

    Returns:
        API ID and API hash
    Raises:
        SystemExit: If a value is missing or the API ID is not a number
    """
    settings = dotenv_values(settings_file)
    api_id = settings.get('APP_API_ID') or ''
    api_hash = settings.get('APP_API_HASH') or ''
    if not api_id.isdigit() or not api_hash:
        sys.exit(f'Set APP_API_ID and APP_API_HASH in / Задайте APP_API_ID и APP_API_HASH в {settings_file}')
    return int(api_id), api_hash


def show_qr(url: str) -> None:
    """
    Print the QR code with the login link to the console
    Выводит в консоль QR-код со ссылкой для входа
    """
    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.make()
    qr.print_ascii(invert=True)


async def ask_password(client: TelegramClient) -> None:
    """
    Ask for the cloud password in the console and sign in
    Запрашивает облачный пароль в консоли и выполняет вход

    Raises:
        SystemExit: After several wrong passwords
    """
    for attempt in range(1, MAX_PASSWORD_ATTEMPTS + 1):
        try:
            await client.sign_in(password=getpass('Telegram cloud (2FA) password: '))
            return
        except PasswordHashInvalidError:
            print(f'Wrong password ({attempt}/{MAX_PASSWORD_ATTEMPTS}).')
    sys.exit('Too many wrong passwords, stopping / Слишком много неверных паролей, остановка.')


async def main() -> None:
    """
    Log in by QR code and save the session file
    Выполняет вход по QR-коду и сохраняет файл сессии
    """
    api_id, api_hash = read_api_credentials(PROJECT_ROOT / GlobalConst.private_settings_file)
    # The same session file as the parser uses / Тот же файл сессии, что использует парсер
    client = TelegramClient(str(PROJECT_ROOT / GlobalConst.session_file), api_id, api_hash)
    await client.connect()
    try:
        if await client.is_user_authorized():
            print('Already authorized, nothing to do / Уже авторизован, делать нечего.')
            return
        qr_login = await client.qr_login()
        while True:
            print('\nTelegram app -> Settings -> Devices -> Link Desktop Device -> scan this QR:\n')
            show_qr(qr_login.url)
            try:
                await qr_login.wait(timeout=60)
                break
            except asyncio.TimeoutError:
                await qr_login.recreate()  # The QR expires every ~30-60 s / QR устаревает каждые ~30-60 с
            except SessionPasswordNeededError:
                await ask_password(client)
                break
        me = await client.get_me()
        print('Logged in as / Вход выполнен:', me.first_name if isinstance(me, User) else '',
              '| session saved / сессия сохранена')
    finally:
        # Telethon returns a coroutine here, its annotation says otherwise: a false warning of the IDE
        # Telethon здесь возвращает корутину, в его описании типов иначе: ложное предупреждение IDE
        # noinspection PyUnresolvedReferences
        await client.disconnect()


if __name__ == '__main__':
    asyncio.run(main())
