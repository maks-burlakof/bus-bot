# Bus Bot

[![CI](https://github.com/maks-burlakof/bus-bot/actions/workflows/ci.yml/badge.svg)](https://github.com/maks-burlakof/bus-bot/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/maks-burlakof/bus-bot?label=release)](https://github.com/maks-burlakof/bus-bot/releases/latest)
[![Python](https://img.shields.io/badge/python-3.15-3776AB?logo=python&logoColor=white)](https://www.python.org/downloads/)
[![Ruff](https://img.shields.io/badge/linting-ruff-261230)](https://docs.astral.sh/ruff/)
[![mypy](https://img.shields.io/badge/type--checked-mypy-blue)](https://mypy-lang.org/)
[![Docker](https://img.shields.io/badge/ghcr.io-bus--bot-2496ED?logo=docker&logoColor=white)](https://github.com/maks-burlakof/bus-bot/pkgs/container/bus-bot)
[![License](https://img.shields.io/github/license/maks-burlakof/bus-bot)](COPYING)

Telegram bot for [atlasbus.by](https://atlasbus.by) minibus tickets, with route.by as a
fallback. It searches rides, watches for new dates and free seats, and sends a Telegram
notification when something appears.
The project is built with Clean Architecture, aiogram 3, async SQLite or MongoDB,
pydantic-settings, structlog, uv, Docker and GitHub Actions.

## Documentation

- [Auto-book](docs/auto-book.md) — user flow, Atlasbus endpoints, booking flow, data model, configuration, and pitfalls.

## Architecture

```mermaid
flowchart LR
  TG[Telegram] --> D[drivers: aiogram routers]
  D --> UC[use cases]
  UC --> P[ports]
  P --> DB[SQLite / MongoDB adapter]
  P --> RB[atlasbus.by adapter]
  P --> N[Telegram notifier]
  S[APScheduler] --> UC
  W[workers / CLI] --> UC
```

```
src/bus_bot/
  domain/          entities, value objects, errors, constants
  use_cases/       business rules, no framework imports
  ports/           repository, provider and notifier interfaces
  adapters/        SQLite, MongoDB, Atlasbus HTTP clients, aiogram notifier
  drivers/         aiogram routers, keyboards, scheduler
  config/          pydantic-settings, structlog JSON logging
  workers/         one-shot reminder CLI
  tools/           migrations and live smoke test
```

The domain and use-case layers do not import aiogram, aiosqlite or aiohttp. The transport,
database and Telegram are adapters behind ports.

## Features

- dashboard-first Telegram UX: inline control centre, breadcrumbs;
- free-text route search: `Витебск Минск завтра`;
- ride search with prices and free seats;
- reminders when a date appears in the schedule;
- tracking of a specific departure and notification when seats appear;
- auto-book: link an Atlasbus account with an SMS code requested on `atlasbus.by/login` (Atlasbus requires reCAPTCHA for code requests), pick a saved Atlasbus passenger or enter one manually, and let the bot book a tracked departure with cash payment when seats appear;
- favourite routes with quick-pick shortcuts during route selection, and recent search history;
- access requests: an unregistered user asks the admin for access, the admin approves,
  rejects or bans them with one tap;
- registration by an invite code made of three Russian words (`пиво-маршрутка-пятница`);
- banned users are stored separately and the bot ignores their updates completely;
- admin panel: users, ban, invite codes, database view, system status,
  announcements and shutdown;
- one Docker Compose service: polling bot plus in-process scheduler;
- JSON logs to stdout with masking of usernames, names, ids, invite codes and secrets;
- Atlasbus API requests and responses are logged for integration troubleshooting.

## Quick start

### Docker Compose

```bash
cp .env.example .env
# edit BOT_TOKEN and ADMIN_CHAT_ID

docker compose up -d --build
docker compose logs -f bot
```

The bot and the reminder scheduler run in one container. SQLite data lives in `./data`.

To import an existing legacy database, put it at `./data/users.db` before the first start.
The app migrates it automatically and keeps a timestamped backup next to the database.

### Local development

Local development uses SQLite and the Compose services from `docker-compose.dev.yml`:

- `bot` — the bot and scheduler with `src/` bind-mounted;
- `tests` — one-shot pytest, mypy and ruff runner in the same dev image.

Copy `.env.example` to `.env` if it does not exist, then set `BOT_TOKEN` and
`ADMIN_CHAT_ID`, `ENVIRONMENT=development` and `COMPOSE_FILE=docker-compose.dev.yml`.
The local `.env` keeps `DB_BACKEND=sqlite` and `DATABASE_PATH=data/users.db`.

```bash
cp .env.example .env                          # then edit as described above
docker compose up --build bot                 # bot + scheduler
docker compose logs -f bot
docker compose run --rm tests                 # pytest
docker compose run --rm tests mypy src        # typecheck
docker compose run --rm tests ruff check src tests
docker compose run --rm bot bot-migrate       # apply SQLite migrations manually
docker compose down
```

The services run as UID/GID `1000:1000` by default (override `UID`/`GID` if needed) and
store SQLite in `./data` (`./data/users.db`). Logs are written to stdout; use
`docker compose logs -f bot` to read them. `src/` and `tests/` are mounted from the host, so
restart `bot` after code changes (`docker compose restart bot`) and rebuild the image
(`docker compose build`) after changing dependencies in `pyproject.toml` or `uv.lock`.

Alternatively, run the app directly on the host with `uv`:

```bash
uv sync
uv run pre-commit install
uv run python -m bus_bot
```

`uv` installs Python 3.15 from `.python-version` when needed.

## Environment

| Variable | Default | Description |
|---|---|---|
| `BOT_TOKEN` (legacy `TOKEN`) | required | Telegram bot token |
| `ADMIN_CHAT_ID` | required | Telegram chat id of the administrator |
| `DATABASE_PATH` | `data/users.db` | SQLite file path |
| `DB_BACKEND` | `sqlite` | `sqlite` or `mongodb` |
| `MONGODB_URL` | `mongodb://localhost:27017` | MongoDB connection string |
| `MONGODB_DATABASE` | `bus_bot` | MongoDB database name |
| `ROUTEBY_BASE_URL` | `https://atlasbus.by` | primary ride search API base URL |
| `ROUTEBY_FALLBACK_URLS` | `https://route.by` | comma-separated fallback domains |
| `ATLAS_BASE_URL` | `https://atlasbus.by` | Atlasbus API base URL used for account linking and ordering |
| `ATLAS_FIREBASE_API_KEY` | public web key | Firebase Web API key of the Atlasbus project |
| `ATLAS_APP_VERSION` | `2.72.0` | Atlasbus web app version used for the SMS code signature |
| `ATLAS_TOKEN_KEY` | development default | secret used to encrypt stored Atlasbus refresh tokens; set a long random value in production |
| `LOG_LEVEL` | `INFO` | log level |
| `TIMEZONE` | `Europe/Minsk` | application timezone |
| `ENVIRONMENT` | `production` | `development`, `production` or `test` |
| `SCHEDULER_ENABLED` | `true` | run the in-process scheduler |
| `AUTO_MIGRATE` | `true` | migrate the database on startup |
| `NOTIFY_CHECK_FROM` | `Шумилино` | route used by the date check button |
| `NOTIFY_CHECK_TO` | `Минск` | route used by the date check button |
| `NOTIFY_HOUR` | `0` | daily notify job hour |
| `NOTIFY_MINUTE` | `0` | daily notify job minute |
| `TRACK_INTERVAL_SECONDS` | `60` | track job interval |

## Commands

```bash
uv run logs                                        # follow formatted bot logs (Docker Compose)
uv run logs --no-follow -n 100                     # last 100 formatted lines and exit
uv run logs --level WARNING                        # only warnings and errors
uv run logs path/to/app.log                        # JSONL file, followed by default
uv run python -m bus_bot                          # bot + scheduler
uv run python -m bus_bot.workers.reminder -a track
uv run python -m bus_bot.workers.reminder -a notify
uv run python -m bus_bot.tools.migrate --database data/users.db
uv run bot-invite-codes --n 10
uv run bot-invite-codes --n 10 --prune
uv run pytest --cov=bus_bot
uv run mypy src
uv run ruff check src tests
```

The bot also accepts the legacy `python main.py` entry point; it calls the same application.

## Database

SQLite is the default adapter; MongoDB is available through `DB_BACKEND=mongodb`.
Both implement the same `Database` port, so use cases and routers do not change.

The schema is normalised into `users`, `notify_subscriptions`, `tracked_rides`,
`search_history`, `favorite_routes`, `invite_codes`, `access_requests`,
`banned_users`, `system_state`, `feedback_messages` and `announcements`.

- timestamps are stored in UTC;
- travel dates are `YYYY-MM-DD`, departure times are `HH:MM`;
- SQLite foreign keys use `ON DELETE CASCADE`; MongoDB uses application-level checks;
- partial unique indexes prevent duplicate active reminders, tracks and pending access
  requests;
- legacy JSON columns are imported into normalised SQLite tables by migration `2`;
- a backup is created before a legacy import;
- MongoDB uses integer ids from a `counters` collection and creates its indexes on
  connect; multi-document transactions are not used there, so an interrupted
  registration can leave a used code without an active user (rare, acceptable for this
  bot).

SQLite schema is managed by a small versioned migration runner in
`src/bus_bot/adapters/db/migrations.py`. It runs before the app connects and is idempotent.
MongoDB needs no migration runner: collections and indexes are created on startup.

### Invite codes and access flow

Invite codes are three distinct Russian words joined by hyphens. Generate them with
`bot-invite-codes` (one per line, always to stdout) or from the admin panel:

- `--n` sets the number of codes (default `10`, allowed `1..100`);
- `--prune` deletes every existing code, including used ones, and generates a fresh set.

An unregistered user sees three inline buttons: «Я кореш, запросить доступ», «Ввести
пригласительный код» and «Написать админу». A request is stored in `access_requests`
with status `pending`; the admin gets a message with «Разрешить», «Запретить» and
«Запретить и заблокировать». A rejection keeps the user out for 10 minutes, a ban adds
the user to `banned_users` and the bot ignores every later update from them.

## Logging

The app writes JSON logs to stdout only. In Docker Compose use `docker compose logs -f bot`
to read them; container log rotation is configured in `docker-compose.yml`.
Every record contains `timestamp`, `level`, `logger`, `event` and any action-specific
fields such as `user_id`, `travel_date`, `duration_ms` or `error`.
Requests to the Atlasbus website are logged as `atlas.request` / `atlas.response`
(and `provider.request` / `provider.response` for ride search) for integration
troubleshooting.

Sensitive values are masked before rendering:

- `username`, `first_name`, `last_name`, `display_name`: first two characters, then `*`;
- `user_id`, `chat_id`, `admin_chat_id`: last three digits;
- invite codes: first two characters, then `*`;
- tokens, passwords and sessions: `***`.

The bot token is registered as a secret and is redacted from every log message and from
the admin error notification.

For local development, `uv run logs` pretty-prints these JSON records as a coloured table
with time, level, logger, event and details columns. It follows the Docker Compose `bot`
service by default (`-f`/`--follow` is enabled unless `--no-follow` is passed). It also
accepts a JSONL file (`uv run logs path`) or standard input (`uv run logs --stdin`) and
supports `--tail N`, `--level LEVEL`, `--no-color`, `--width`, `--timezone` and `--full`
to disable truncation of long values. Error levels, failed events, error fields, HTTP
error statuses, slow `duration_ms` values and booking events are highlighted.

## Testing

The test suite uses:

- unit tests for value objects, formatters and the natural-language parser;
- integration tests for use cases with a real temporary SQLite database;
- repository and migration tests, including a synthetic legacy database;
- ride search adapter tests against a local aiohttp server;
- aiogram 3.34's built-in `aiogram.test` toolkit for handler flows: a real `Dispatcher`,
  real filters and FSM, fake in-memory Telegram, no network and no bot token.

CI runs `pytest` with coverage and fails under 85%. The MongoDB adapter has an
integration test that is skipped unless `MONGO_TEST_URL` points to a running MongoDB:

```bash
MONGO_TEST_URL=mongodb://localhost:27017 uv run pytest tests/integration/test_mongodb.py
```

### Live Telegram smoke test

`.github/workflows/live-smoke.yml` runs a real end-to-end registration flow against a
dedicated test bot. It runs nightly at 03:00 UTC and on demand; without the secrets it is
skipped with a warning.
Configure these repository secrets:

| Secret | Description |
|---|---|
| `TELEGRAM_TEST_BOT_TOKEN` | token of a disposable test bot |
| `TELEGRAM_API_ID` | Telegram API id from my.telegram.org |
| `TELEGRAM_API_HASH` | Telegram API hash |
| `TELEGRAM_TEST_SESSION` | Telethon `StringSession` of a test user |

Create the session once:

```python
from telethon.sync import TelegramClient
from telethon.sessions import StringSession

with TelegramClient(StringSession(), api_id, api_hash) as client:
    print(client.session.save())
```

The test user must be able to message the test bot. The workflow seeds an invite code,
starts the bot, sends `/start`, `/register` and the code, and asserts the confirmation.

## CI and releases

CI (`.github/workflows/ci.yml`) runs four jobs:

1. `lint` — pre-commit with ruff, formatting and base hooks;
2. `typecheck` — mypy in strict mode for `src`;
3. `test` — pytest with coverage artifacts;
4. `build` — Docker image; on `main` it is pushed to GHCR as
   `sha-<full-sha>` and `main`.

CI runs on pull requests and on pushes to `main` only. A working-branch push is covered by
its pull-request run, so each commit is checked once; superseded pull-request runs are cancelled.

uv, pre-commit environments and Docker layers are cached with GitHub Actions caches.
Dependabot groups all uv updates into one `chore:` pull request labelled `dependencies`;
`CODEOWNERS` automatically requests review from `@maks-burlakof`.

The `Release` workflow is manual. It:

- runs only from `main`;
- verifies that CI for the current commit is completed successfully;
- finds the highest `vMAJOR.MINOR` tag, increments the minor part
  (`v3.0 → v3.1`) and refuses to reuse an existing tag;
- bumps `pyproject.toml` and `uv.lock`, then opens and merges a release pull request;
- runs CI on the merged commit, then tags it and creates a GitHub Release with generated notes;
- retags the CI image by digest as `vX.Y` and `latest` with `docker buildx imagetools`,
  without rebuilding.

The `release` environment can be protected with required reviewers in repository settings.

`main` is protected: pull requests are required, force pushes and deletions are blocked, and
the rules apply to administrators. The release workflow therefore merges its version bump
through a pull request instead of pushing to `main`.

Pull requests are merged with **rebase**, never with merge commits, so `main` keeps a linear
history. The automated release pull request follows the same rule.

## Transport API

The adapter uses `https://atlasbus.by/api/search` by default and can fail over to
`https://route.by`. Both domains currently return the same payload. The base URL and
fallbacks are configurable through environment variables.

## License

GNU General Public License v3. See [COPYING](COPYING).
