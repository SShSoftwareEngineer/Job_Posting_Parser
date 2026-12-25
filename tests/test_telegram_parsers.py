"""
Tests of the parsers of Telegram messages
Тесты парсеров сообщений Telegram
"""

from collections.abc import Callable
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from configs.config import MessageTypes, VacancyAttrs as Attr
from parsers import TgRawParser, TgStatisticParser, TgVacancyParser, tg_detect_message_type


@pytest.mark.parametrize('name, expected', [('tg_vacancy.txt', MessageTypes.TG_VACANCY),
                                            ('tg_statistic.txt', MessageTypes.TG_STATISTIC)])
def test_message_type_of_samples(sample: Callable[[str], str], name: str, expected: MessageTypes) -> None:
    """
    The type of a message is recognized by its text
    Тип сообщения определяется по его тексту
    """
    assert tg_detect_message_type(sample(name)) is expected


@pytest.mark.parametrize('text, expected', [('/start', MessageTypes.TG_SERVICE),
                                            ('Just some long unrelated words', MessageTypes.TG_UNKNOWN)])
def test_message_type_of_other_texts(text: str, expected: MessageTypes) -> None:
    """
    Bot commands are service messages, unfamiliar texts stay unknown
    Команды бота - служебные сообщения, незнакомые тексты остаются неопознанными
    """
    assert tg_detect_message_type(text) is expected


def test_raw_message() -> None:
    """
    A Telegram message object becomes the fields of a raw message record
    Объект сообщения Telegram превращается в поля записи исходного сообщения
    """
    message = SimpleNamespace(id=7, text='/help', date=datetime(2026, 4, 1, tzinfo=timezone.utc))
    data = TgRawParser().parse(message=message)
    assert (data['message_id'], data['text']) == (7, '/help')
    assert data['message_type_id'] == MessageTypes.TG_SERVICE.type_id
    assert 'raw_parsing_error' not in data


def test_vacancy(sample: Callable[[str], str]) -> None:
    """
    All parameters of a vacancy are extracted from the message
    Из сообщения извлекаются все параметры вакансии
    """
    vacancies = TgVacancyParser().parse(text=sample('tg_vacancy.txt'))
    assert len(vacancies) == 1
    vacancy = vacancies[0]
    assert vacancy[Attr.POSITION.attr_id] == 'Middle Backend Engineer'
    assert vacancy[Attr.COMPANY.attr_id] == 'Playsource'
    assert vacancy[Attr.LOCATION.attr_id] == 'Ukraine (Lviv)'
    assert vacancy[Attr.EXPERIENCE.attr_id] == 2
    assert (vacancy[Attr.SALARY_FROM.attr_id], vacancy[Attr.SALARY_TO.attr_id]) == (2000, 3000)
    assert vacancy[Attr.URL.attr_id] == 'https://djinni.co/jobs/817926'
    assert vacancy[Attr.SUBSCRIPTION.attr_id] == 'Python, junior | middle'
    assert vacancy['message_parsing_error'] is None


def test_two_vacancies_in_one_message(sample: Callable[[str], str]) -> None:
    """
    A message with two vacancies is split into two
    Сообщение с двумя вакансиями разделяется на две
    """
    text = sample('tg_vacancy.txt').strip()
    assert len(TgVacancyParser().parse(text=f'{text}\n\n{text}')) == 2


def test_statistic(sample: Callable[[str], str]) -> None:
    """
    All numbers of a statistics message are extracted
    Из сообщения со статистикой извлекаются все числа
    """
    assert TgStatisticParser().parse(text=sample('tg_statistic.txt')) == {
        'vacancies_in_30d': 66, 'candidates_online': 302, 'responses_to_vacancies': 9.2, 'vacancies_per_week': 7,
        'candidates_per_week': 0, 'min_salary': 1500, 'max_salary': 3000}


@pytest.mark.parametrize('parser', [TgVacancyParser(), TgStatisticParser()])
def test_empty_text(parser: TgVacancyParser | TgStatisticParser) -> None:
    """
    An empty text gives an empty result
    Пустой текст дает пустой результат
    """
    assert not parser.parse(text='')


def test_part_of_one_line() -> None:
    """
    A part of a single line does not break the parsing
    Часть из одной строки не ломает разбор
    """
    TgVacancyParser().parse(text='Python Developer\n__Subscription:__ x\n\nHello')


@pytest.mark.parametrize('line, experience', [('__7 years of experience, $4500-5500__', 7),
                                              ('__0.5 years of experience__', 0.5), ('__No experience__', 0)])
def test_experience_without_location(line: str, experience: float) -> None:
    """
    A message without a location gives the experience and no error about the location or an absent salary
    Сообщение без локации дает опыт без ошибки о локации и об отсутствующей зарплате
    """
    text = f'**Developer** в Company\n{line}\nBudget of $100 million\n__Subscription:__ Python'
    vacancy = TgVacancyParser().parse(text=text)[0]
    assert vacancy[Attr.EXPERIENCE.attr_id] == experience
    error = str(vacancy['message_parsing_error'])
    assert 'location' not in error and 'experience' not in error
    assert 'salary' not in error
