"""
Tests of the parsers of email messages
Тесты парсеров писем
"""

from collections.abc import Callable
from email.message import EmailMessage

import pytest

from conftest import JOB_URL, make_tracking_link
from configs.config import MessageTypes, VacancyAttrs as Attr
from parsers import EmailRawParser, EmailVacancyParserVer0, EmailVacancyParserVer1, get_real_url, get_salary

# The parsers cut the address after the number of the vacancy / Парсеры обрезают адрес после номера вакансии
SHORT_URL = 'https://djinni.co/jobs/100001'

CARD_V1 = ('<div class="card"><h3><a href="https://djinni.co/jobs/1-x">Dev</a></h3>'
           '<table><tr><td class="details">{}</td></tr></table></div>')
CARD_V0 = '<table><tr><td style="padding-bottom:24px"><p class="djinni-whois-expanded">{}</p></td></tr></table>'


def test_raw_email(sample: Callable[[str], str]) -> None:
    """
    A letter with vacancies is recognized and its date and HTML are read
    Письмо с вакансиями распознается, читаются его дата и HTML
    """
    letter = EmailMessage()
    letter['From'] = 'jobs@example.com'
    letter['Subject'] = 'Нові вакансії'
    letter['Date'] = 'Fri, 10 Apr 2026 13:51:00 +0300'
    letter.set_content('plain text')
    letter.add_alternative(sample('email_vacancy_v1.html'), subtype='html')
    data = EmailRawParser().parse(email_uid=5, email_body={b'RFC822': letter.as_bytes()})
    assert (data['email_uid'], data['subject']) == (5, 'Нові вакансії')
    assert data['message_type_id'] == MessageTypes.EMAIL_VACANCY.type_id
    assert data['date'].year == 2026
    assert 'Python Developer' in data['html']


def test_new_format(sample: Callable[[str], str]) -> None:
    """
    A vacancy card of the format used after 24.01.2025
    Карточка вакансии в формате после 24.01.2025
    """
    vacancies = EmailVacancyParserVer1().parse(html=sample('email_vacancy_v1.html'))
    assert len(vacancies) == 1
    vacancy = vacancies[0]
    assert vacancy[Attr.POSITION.attr_id] == 'Python Developer (Embedded / Computer Vision)'
    assert vacancy[Attr.URL.attr_id] == SHORT_URL
    assert vacancy[Attr.EXPERIENCE.attr_id] == 2
    assert vacancy[Attr.LINGVO.attr_id] == 'B1'
    assert vacancy[Attr.EMPLOYMENT.attr_id] == 'Full Remote'
    assert vacancy[Attr.CANDIDATE_LOCATIONS.attr_id] == 'Ukraine'
    assert vacancy[Attr.SUBSCRIPTION.attr_id] == 'Python'
    assert vacancy[Attr.JOB_DESC_PREV.attr_id].startswith('Про проєкт')


def test_old_format(sample: Callable[[str], str]) -> None:
    """
    A vacancy card of the format used up to 24.01.2025
    Карточка вакансии в формате до 24.01.2025
    """
    vacancies = EmailVacancyParserVer0().parse(html=sample('email_vacancy_v0.html'))
    assert len(vacancies) == 1
    vacancy = vacancies[0]
    assert vacancy[Attr.POSITION.attr_id] == 'Senior Python Engineer'
    assert vacancy[Attr.COMPANY.attr_id] == 'Adaptiq'
    assert vacancy[Attr.URL.attr_id] == SHORT_URL
    assert (vacancy[Attr.SALARY_FROM.attr_id], vacancy[Attr.SALARY_TO.attr_id]) == (6000, 6800)
    assert vacancy[Attr.LOCATION.attr_id] == 'Польща'
    assert vacancy[Attr.EXPERIENCE.attr_id] == 6
    assert vacancy['message_parsing_error'] is None


def test_real_url_from_tracking_link() -> None:
    """
    The original address is taken out of a tracking link
    Из ссылки отслеживания извлекается исходный адрес
    """
    assert get_real_url(make_tracking_link(JOB_URL)) == SHORT_URL


@pytest.mark.parametrize('text, expected', [('$2000-3000', (2000, 3000)), ('$2500', (2500, 2500)),
                                            ('', (None, None))])
def test_salary(text: str, expected: tuple) -> None:
    """
    A salary range and a single amount
    Зарплатная вилка и одна сумма
    """
    assert get_salary(text) == expected


@pytest.mark.xfail(strict=True, reason='Stage 3: these ways of writing a salary are misread')
@pytest.mark.parametrize('text, expected', [('$1000-$2000', (1000, 2000)), ('$1000–2000', (1000, 2000)),
                                            ('$3,000', (3000, 3000))])
def test_salary_other_spellings(text: str, expected: tuple) -> None:
    """
    Other ways of writing a salary
    Другие способы записи зарплаты
    """
    assert get_salary(text) == expected


@pytest.mark.xfail(strict=True, reason='Stage 3: a relative salary mark "$$" is reported as a lost salary')
def test_relative_salary_mark_is_not_an_error(sample: Callable[[str], str]) -> None:
    """
    The salary level mark is not a salary, so there is nothing to report
    Отметка уровня зарплаты - не зарплата, поэтому сообщать не о чем
    """
    vacancies = EmailVacancyParserVer1().parse(html=sample('email_vacancy_v1.html'))
    assert len(vacancies) == 1
    vacancy = vacancies[0]
    assert vacancy['message_parsing_error'] is None


@pytest.mark.xfail(strict=True, reason='Stage 3: IndexError when a card has fewer than four details')
def test_new_format_with_few_details() -> None:
    """
    A card with only the experience is parsed
    Карточка, где указан только опыт, разбирается
    """
    EmailVacancyParserVer1().parse(html=CARD_V1.format('2 years of experience'))


@pytest.mark.xfail(strict=True, reason='Stage 3: KeyError when a card says only that the company is a product one')
def test_old_format_product_only() -> None:
    """
    A card without a location and experience is parsed
    Карточка без локации и опыта разбирается
    """
    EmailVacancyParserVer0().parse(html=CARD_V0.format('Український продукт'))


@pytest.mark.xfail(strict=True, reason='Stage 3: an undecoded tracking link and a foreign address are kept')
@pytest.mark.parametrize('link', ['https://mandrillapp.com/track/click/1/djinni.co?p=broken',
                                  make_tracking_link('http://127.0.0.1:8080/admin')])
def test_unsafe_link_is_dropped(link: str) -> None:
    """
    Only addresses of djinni.co are kept
    Сохраняются только адреса djinni.co
    """
    assert get_real_url(link) is None
