"""
Tests of the parser of vacancy pages
Тесты парсера страниц вакансий
"""

from collections.abc import Callable

import pytest

from configs.config import VacancyAttrs as Attr
from web_parser import WebVacancyParser


@pytest.fixture(name='page')
def fixture_page(sample: Callable[[str], str]) -> dict:
    """
    The parsing result of the sample page of April 2026
    Результат разбора страницы-образца за апрель 2026
    """
    return WebVacancyParser().parse(html=sample('web_vacancy.html'))


def test_page(page: dict) -> None:
    """
    The requirements and the company features are read from the page
    Со страницы читаются требования и характеристики компании
    """
    assert page[Attr.URL.attr_id] == 'https://djinni.co/jobs/818023'
    assert page[Attr.EXPERIENCE.attr_id] == 5
    assert page[Attr.CANDIDATE_LOCATIONS.attr_id] == 'Countries of Europe or Ukraine'
    assert page[Attr.MAIN_TECH.attr_id] == 'Python'
    assert page[Attr.TECH_STACK.attr_id] == 'Python'
    assert page[Attr.DOMAIN.attr_id] == 'Energy / Utilities'
    assert page[Attr.COMPANY_TYPE.attr_id] == 'Outstaff'
    assert page[Attr.LINGVO.attr_id] == 'B2'
    assert page[Attr.EMPLOYMENT.attr_id] == 'Full Remote, Fulltime'


def test_position_of_the_old_layout() -> None:
    """
    The position of a page where the title is inside a span
    Позиция на странице, где заголовок находится внутри span
    """
    data = WebVacancyParser().parse(html='<h1><span>Python Developer</span></h1>')
    assert data[Attr.POSITION.attr_id] == 'Python Developer'


def test_position(page: dict) -> None:
    """
    The position of the current page layout
    Позиция при нынешней разметке страницы
    """
    assert page[Attr.POSITION.attr_id] == 'Senior Python Developer'


def test_company(page: dict) -> None:
    """
    The company name without the position
    Название компании без позиции
    """
    assert page[Attr.COMPANY.attr_id] == 'DOIT Software'


def test_description(page: dict) -> None:
    """
    The description is plain text
    Описание - обычный текст
    """
    assert page[Attr.JOB_DESC.attr_id] == 'Build & support services.\nPython\nSQL'


@pytest.mark.parametrize('heading', [
    '<h1 class="mb-0">Odoo Developer</h1>',
    '<h1 class="fs-2">Odoo Developer<span class="badge">Offline</span></h1>',
    '<h1><span>Odoo Developer <span class="text-success">$100</span></span></h1>',
])
def test_title_without_company_block(heading: str) -> None:
    """
    Badges and the salary are not the position; the company is taken from the title of the window
    Пометки и зарплата - не позиция; компания берется из заголовка окна
    """
    html = f'<html><head><title>Odoo Developer в Graz.tech – Djinni</title></head><body>{heading}</body></html>'
    data = WebVacancyParser().parse(html=html)
    assert (data[Attr.POSITION.attr_id], data[Attr.COMPANY.attr_id]) == ('Odoo Developer', 'Graz.tech')


@pytest.mark.parametrize('body, reported', [('<p>text</p>', False),
                                            ('<h2>Required skills</h2><table><tr><td></td></tr></table>', True)])
def test_missing_skills_are_reported_only_with_their_block(body: str, reported: bool) -> None:
    """
    A page without a block of skills has nothing to lose
    На странице без блока навыков терять нечего
    """
    data = WebVacancyParser().parse(html=f'<html><body>{body}</body></html>')
    assert ('tech_stack' in str(data['web_parsing_error'])) is reported


@pytest.mark.parametrize('language, level, reported', [('Українська', 'Носій мови', False),
                                                     ('Англійська', 'Немає', True)])
def test_missing_english_is_reported_only_when_stated(language: str, level: str, reported: bool) -> None:
    """
    A page without English has no level to lose; English without a level is reported
    На странице без английского нет уровня, который можно потерять; английский без уровня отмечается
    """
    table = f'<h2>Володіння мовами</h2><table><tr><td>{language}</td><td>{level}</td></tr></table>'
    data = WebVacancyParser().parse(html=f'<html><body>{table}</body></html>')
    assert ('lingvo' in str(data['web_parsing_error'])) is reported
