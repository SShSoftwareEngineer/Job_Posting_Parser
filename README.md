# Job Posting Parser

Collects job postings from [Djinni](https://djinni.co) into SQLite, so that the labour market can be analysed later:
requirements, technologies, salaries and other parameters.

Postings arrive as messages of a Telegram bot and as email newsletters. The application parses them, downloads the
vacancy pages and stores everything in one database. The analysis itself is done separately, in a spreadsheet, on an
export of the `vacancy_final` view.

A personal project: a console application for one user. It is not affiliated with Djinni.

## How it works

```mermaid
flowchart LR
    TG[Telegram bot chat] -->|Telethon| P[Message parsers]
    EM[Mail folder] -->|IMAPClient| C[Letter cleaning] --> P
    P -->|vacancies and links| DB[(SQLite)]
    DB -->|addresses to request| F[aiohttp]
    F -->|vacancy pages| DB
    DB -->|saved pages| W[Page parser<br>BeautifulSoup] -->|attributes| DB
    DB --> V[vacancy_final view] --> X[Export and analysis]
```

A run goes through four stages: Telegram, email, downloading of pages, parsing of pages. Each stage is saved in its own
transaction, and a report of counters is printed at the end.

The `vacancy_final` view has one row per vacancy publication: date, position, location, experience, main technology,
tech stack, languages, salary range, short and full description, company, company type, domain, offices, work type,
candidate locations, subscription, notes and parsing errors.

## Design decisions

- **A failure stays local.** Each message and page is processed in a savepoint: an error is printed and counted, the
  other items are kept. The raw message is saved even if its vacancies cannot be parsed.
- **Pages have versions.** Several publications can share one page. If the same address later shows another position or
  company, a new version is created and earlier vacancies keep their page.
- **A saved page is not overwritten by an error.** Only the status code changes.
- **Sources are not mixed.** Each value is linked to a vacancy with its source. If the message and the page disagree,
  the view shows both values.
- **Links are restricted.** They are reduced to `https://djinni.co/jobs/<number>` without parameters. Other domains are
  not requested, including after redirects.
- **Letters are cleaned before saving.** Only vacancy cards with direct links are kept: no unsubscribe links,
  subscription settings or tracking pixels.
- **Mail is opened read-only**, so letters are not marked as read.

## Tech stack

Python 3.14, asyncio, aiohttp, Telethon, IMAPClient, BeautifulSoup with lxml, SQLAlchemy 2, SQLite, Pydantic
(validation of the parsing settings), Poetry, pytest, pylint, mypy, GitHub Actions.

## Getting started

You need Python 3.14 or newer, [Poetry](https://python-poetry.org), Telegram API credentials
([my.telegram.org](https://my.telegram.org)), a chat with the Djinni bot and a mail folder with Djinni newsletters.

```bash
git clone https://github.com/SShSoftwareEngineer/Job_Posting_Parser.git
cd Job_Posting_Parser
poetry install --no-root
```

Copy `configs/.env.example` to `configs/.env` and fill in all the parameters. Then run from the project root:

```bash
poetry run python job_posting_parser.py
```

On the first run Telegram asks for a login code in the console, and messages are collected since 1 January 2020.
The database is created in `database/job_archive.db`. Later runs take only new messages.

Note that the application writes to the database, logs in to your accounts and requests pages from djinni.co.

## Tests

```bash
poetry run pytest --cov
```

102 tests, 86% line coverage of the application and tools (27 December 2026). Telegram, IMAP and HTTP are replaced by
stubs, so no accounts or network are needed. GitHub Actions runs pytest, pylint and mypy on Ubuntu and Windows.

## Known limitations

- Pages are requested one by one with a one second pause, so a large batch takes a while (1,278 pages took 28 minutes
  without a status 429). The limit of the site is not known: at its first status 429 the download stops, and the other
  pages are requested on the next run.
- Parsing depends on the markup of the site and of the letters. When it changes, selectors and rules have to be updated.
- One user, console only.

## Documentation

- [Development guide](docs/development.md): configuration, project layout, database, tools
- [Docstring and comment style](docs/docstring-style.md)
- [Plan and history of the revision](ROADMAP.md) (in Russian)

## How it was built

The idea and the initial version are the author's. Since December 2026 an AI assistant (Claude Code) has been used to
inspect the code, fix errors and extend the project; the decisions stay with the author.

## Author

Sergiy Shypulin: [GitHub](https://github.com/SShSoftwareEngineer),
[LinkedIn](https://linkedin.com/in/sergiy-shypulin)

## License

[MIT](LICENSE)
