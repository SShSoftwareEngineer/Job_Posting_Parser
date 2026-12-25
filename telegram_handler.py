"""
Work with Telegram through Telethon on an own event loop
Работа с Telegram через Telethon в собственном цикле событий
"""

from asyncio import new_event_loop, set_event_loop, all_tasks, gather
from datetime import datetime
from sys import maxsize
from typing import Any
from telethon import TelegramClient
from telethon.tl.custom import Message
from configs.config import GlobalConst


def init_tg_client(api_id: int, api_hash: str, phone: str, password: str | None = None) -> TelegramClient:
    """
    Create a Telegram client and log in, asking for the login code in the console if there is no session yet
    Создает клиент Telegram и выполняет вход, без готовой сессии запрашивает в консоли код входа

    Args:
        password: Cloud (2FA) password, if it is enabled
        api_id: Telegram API ID
        api_hash: Telegram API hash
        phone: Phone number of the account
    """
    return TelegramClient(str(GlobalConst.session_file), api_id, api_hash).start(phone, password)


def get_new_messages(tg_client: TelegramClient, bot_name: str, last_date: datetime) -> list[Message]:
    """
    Fetch the messages of the bot chat that are newer than the given date, the oldest first
    Получает сообщения чата с ботом новее заданной даты, начиная с самых старых
    """
    # Get the bot ID / Получаем ID бота
    bot = loop.run_until_complete(tg_client.get_entity(bot_name))
    # Filter for fetching the messages / Параметры фильтра для получения сообщений
    message_filters: dict[str, Any] = {'entity': bot.id, 'reverse': True, 'wait_time': 0.1}
    # The minimal date is set through message IDs / Минимальная дата задается через id сообщений
    message_filters['min_id'] = 0
    message_filters['max_id'] = maxsize
    if last_date is not None:
        message_from = loop.run_until_complete(tg_client.get_messages(entity=bot.id, offset_date=last_date, limit=1))
        message_filters['min_id'] = message_from[0].id if message_from else 0
    # Get the new messages / Получаем новые сообщения из чата
    message_list: list[Message] = loop.run_until_complete(tg_client.get_messages(**message_filters))
    return message_list


async def disconnect_client(tg_client: TelegramClient) -> None:
    """
    Disconnect the client if it is connected
    Отключает клиент, если он подключен
    """
    if tg_client.is_connected():
        await tg_client.disconnect()


def cleanup_loop(tg_client: TelegramClient) -> None:
    """
    Disconnect the client, cancel the pending tasks and close the event loop; errors are only printed
    Отключает клиент, отменяет незавершенные задачи и закрывает цикл событий; ошибки только выводятся
    """
    try:
        # Disconnect the client / Отключаем клиент
        if not loop.is_closed():
            loop.run_until_complete(disconnect_client(tg_client))
        # Cancel the pending tasks / Отменяем незавершенные задачи
        if not loop.is_closed():
            pending = all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(gather(*pending, return_exceptions=True))
        # Close the loop / Закрываем цикл
        if not loop.is_closed():
            loop.close()
    except Exception as e:  # pylint: disable=broad-exception-caught
        print(f"Telegram client and loop cleanup error: {e}")


# Create and set the event loop / Создаем и сохраняем цикл событий
loop = new_event_loop()
set_event_loop(loop)
if __name__ == '__main__':
    pass
