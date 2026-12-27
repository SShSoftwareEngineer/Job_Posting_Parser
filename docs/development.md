# Development guide

## Setup

Python 3.14 or newer and Poetry.

```bash
poetry install --no-root
```

## Running and checks

All commands are run from the project root: the paths in the settings are relative.

| Command | Purpose |
|---|---|
| `poetry run python job_posting_parser.py` | Run the application |
| `poetry run pytest` | Tests |
| `poetry run pytest --cov` | Tests with line coverage |
| `poetry run pylint --recursive=y .` | Lint, including docstring sections |
| `poetry run mypy` | Type check |

GitHub Actions runs pytest, pylint and mypy on Ubuntu and Windows for pull requests and pushes to `master`.

## Configuration

| File | Content | In git |
|---|---|---|
| `configs/config.py` | Paths, timeouts, limits, enumerations | yes |
| `config.toml` | Message signatures, HTML selectors, regular expressions, replacements | yes |
| `configs/.env` | Secrets: Telegram API, mailbox. Sample: `configs/.env.example` | no |
| `configs/.session` | Telegram session | no |

`config.toml` is validated by the Pydantic models of `config_handler.py`. Missing parameters of `.env` are listed at
start.

## Project layout

| File | Responsibility |
|---|---|
| `job_posting_parser.py` | Stages of a run, savepoints, page requests, report |
| `parsers.py` | Parsers of Telegram messages and letters, letter cleaning |
| `web_parser.py` | Parser of vacancy pages |
| `parser_utils.py` | Base class of the parsers, search by selectors, salary, replacements, links, parsing errors |
| `database_handler.py` | SQLAlchemy models, the `vacancy_final` view, writing of records |
| `telegram_handler.py` | Telethon client and reading of the bot chat |
| `email_handler.py` | IMAP connection and reading of the mail folder |
| `config_handler.py` | Models and loading of `config.toml` |
| `utils.py` | Vacancy address, vacancy identifier, conversions |
| `tools/` | One-time scripts |
| `tests/` | pytest tests and sample messages in `tests/fixtures/` |

Importing `database_handler` does not touch the database: `db_handler.open()`, called from `main()`, opens it and
creates the file if there is none. The tests open a temporary file for every test, see `tests/conftest.py`.

## Processing

1. **Telegram.** Messages newer than the last saved one are stored in `raw_messages`, then processed by type: vacancy,
   statistics, service.
2. **Email.** The same for letters. There are two letter formats, the boundary is 24 January 2025
   (`EmailVacancyParserVer0` and `EmailVacancyParserVer1`).
3. **Page download.** Addresses without a status, or with a status other than 200 and 404, are requested one by one,
   with a pause of `request_delay_seconds`. Every page is saved in its own transaction. The download stops at the first
   status 429.
4. **Page parsing.** New and changed pages are parsed, and the attributes are saved to all vacancies of the page. To
   parse older pages again, set `parse_from_date` in `main()`.

Each item is processed inside a savepoint. SQLite transactions are started explicitly, otherwise savepoints do not work
with the driver.

## Database

SQLite, `database/job_archive.db`.

```mermaid
erDiagram
    raw_messages ||--o{ vacancies : contains
    raw_messages ||--o| statistic : contains
    raw_messages ||--o| service : contains
    vacancy_web |o--o{ vacancies : describes
    vacancies ||--o{ vacancy_data_vacancies_links : has
    vacancy_data ||--o{ vacancy_data_vacancies_links : used_in
    vacancy_attrs ||--o{ vacancy_data : names
```

- `vacancy_data` holds each distinct value of an attribute once. The link table also stores the source of the value
  (web, email, Telegram).
- `vacancy_web` holds page versions, so `url` is not unique. A vacancy refers to a version through `vacancy_web_id`.
- `vacancy_final` is recreated from the code each time the database is opened. It is used for exports, so its columns
  should stay the same.

## Tools

**Migration of a database of the previous schema.** The old file is only read, a new one is created:

```bash
poetry run python -m tools.migrate_database <old.db> <new.db>
```

**Telegram login by QR code**, for when the login code does not arrive. It needs the `qrcode` package, which is not
declared as a dependency:

```bash
poetry run pip install qrcode
poetry run python tools/telegram_qr_login.py
```

## Conventions

Comments and docstrings are written in English and Russian, see [docstring-style.md](docstring-style.md). PEP 8, lines
up to 120 characters. Suppressions of linters are used only where unavoidable.
