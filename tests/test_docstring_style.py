"""
Tests of the docstring style and of the annotations in the application code, see docs/docstring-style.md
Проверка стиля docstring и аннотаций в коде приложения, см. docs/docstring-style.md
"""

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
APP_FILES = sorted(path.relative_to(ROOT).as_posix()
                   for pattern in ('*.py', 'configs/*.py', 'tools/*.py') for path in ROOT.glob(pattern))
SECTIONS = ('Args:', 'Returns:', 'Yields:', 'Raises:', 'Attributes:')
Definition = ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef


def docstring_problems(node: Definition, lines: list[str]) -> list[str]:
    """
    What is wrong with the docstring of a module, a class or a function
    Что не так с docstring модуля, класса или функции
    """
    text = ast.get_docstring(node)
    if text is None:
        return ['no docstring']
    problems = []
    if lines[node.body[0].lineno - 1].strip() != '"""':
        problems.append('the opening quotes are not on their own line')
    if not re.search('[A-Za-z]{3}', text):
        problems.append('no English text')
    if not re.search('[а-яё]{3}', text, flags=re.IGNORECASE):
        problems.append('no Russian text')
    rows = text.split('\n')
    first_section = next((number for number, row in enumerate(rows) if row in SECTIONS), None)
    if first_section is not None and '' in rows[first_section:]:
        problems.append('an empty line between the sections')
    if 'Attributes:' in rows and not isinstance(node, ast.ClassDef):
        problems.append('the Attributes section is only for classes')
    return problems


def annotation_problems(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    """
    Parameters and a return value of a function that have no annotation
    Параметры и возвращаемое значение функции без аннотаций
    """
    args = node.args
    params = [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]
    problems = [f'no annotation of "{param.arg}"' for param in params
                if param and param.annotation is None and param.arg not in ('self', 'cls')]
    if node.returns is None:
        problems.append('no return annotation')
    return problems


@pytest.mark.parametrize('name', APP_FILES)
def test_style(name: str) -> None:
    """
    Every module, class and function follows the style
    Каждый модуль, класс и функция соответствуют стилю
    """
    source = (ROOT / name).read_text(encoding='utf-8')
    lines = source.split('\n')
    problems = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, Definition):
            continue
        found = docstring_problems(node, lines)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            found += annotation_problems(node)
        label = 'module' if isinstance(node, ast.Module) else f'{node.name} (line {node.lineno})'
        problems += [f'{label}: {problem}' for problem in found]
    assert not problems, '\n'.join(problems)
