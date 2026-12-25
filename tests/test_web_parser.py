"""
Tests of the parser of vacancy pages
Тесты парсера страниц вакансий
"""

from collections.abc import Callable

import pytest

from configs.config import VacancyAttrs as Attr
from parsers import WebVacancyParser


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


@pytest.mark.xfail(strict=True, reason='Stage 3: the page layout of 2026 has no span in the title')
def test_position(page: dict) -> None:
    """
    The position of the current page layout
    Позиция при нынешней разметке страницы
    """
    assert page[Attr.POSITION.attr_id] == 'Senior Python Developer'


@pytest.mark.xfail(strict=True, reason='Stage 3: the title is glued to the company name')
def test_company(page: dict) -> None:
    """
    The company name without the position
    Название компании без позиции
    """
    assert page[Attr.COMPANY.attr_id] == 'DOIT Software'


@pytest.mark.xfail(strict=True, reason='Stage 3: HTML entities stay in the description')
def test_description(page: dict) -> None:
    """
    The description is plain text
    Описание - обычный текст
    """
    assert page[Attr.JOB_DESC.attr_id] == 'Build & support services.\nPython\nSQL'
