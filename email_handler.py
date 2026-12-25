"""
Work with a mailbox over IMAP
Работа с почтовым ящиком по IMAP
"""

from email.header import Header, decode_header
from typing import Any
from imapclient import IMAPClient


def init_imap_client(host: str, port: int, timeout: float, username: str, password: str) -> IMAPClient:
    """
    Create an IMAP client and log in
    Создает IMAP-клиент и выполняет вход

    Args:
        timeout: Connection timeout in seconds
        host: IMAP server
        port: IMAP server port
        username: Mailbox login
        password: Mailbox password
    """

    imap_client = IMAPClient(host=host, port=port, use_uid=True, timeout=timeout)
    imap_client.login(username=username, password=password)
    return imap_client


def decode_email_field(field_value: str | Header | None) -> str:
    """
    Decode an email header field, such as the sender or the subject
    Декодирует поле заголовка письма, например отправителя или тему
    """

    if not field_value:
        return ''
    decoded = ''
    for email_part, encoding in decode_header(field_value):
        if isinstance(email_part, bytes):
            decoded += email_part.decode(encoding or 'utf-8', errors='ignore')
        else:
            decoded += str(email_part)
    return decoded


def get_email_list(imap_client: IMAPClient, folder_name: str, last_date: str) -> dict[int, Any]:
    """
    Fetch the letters of a folder received since the given date
    Получает письма из папки, начиная с заданной даты

    Args:
        last_date: Date in the 'DD-Mon-YYYY' format
        imap_client: Logged in client
        folder_name: Mail folder to read
    Returns:
        Data of each letter by its UID
    """

    with imap_client as client:
        # Read-only: the letters are not marked as read / Только чтение: письма не помечаются прочитанными
        client.select_folder(folder_name, readonly=True)
        # Receiving a list of email UIDs / Получаем список UID писем
        email_uids = client.search(['SINCE', last_date])
        # Receiving the bodies of letters / Получаем тела писем
        emails_list: dict[int, Any] = client.fetch(email_uids, [
            'ENVELOPE',  # From whom, subject, date / От кого, тема, дата
            'FLAGS',  # Flags (read, important, etc.) / Флаги (прочитано, важное и т.д.)
            'RFC822.SIZE',  # Letter size / Размер письма
            'RFC822'  # Body (full letter) / Тело (полное письмо)
        ])
    return emails_list


if __name__ == '__main__':
    pass
