# Architecture

Bus Bot keeps its business rules independent of Telegram, the database, and the
ride websites. External systems can change; the rules that decide what a user
may do and when to notify them stay in the middle and remain testable without
network access.

## Layers

| Layer | Path | Owns |
| --- | --- | --- |
| Domain | `src/bus_bot/domain/` | Entities, value objects, statuses, errors, constants, and the city list |
| Use cases | `src/bus_bot/use_cases/` | One action or rule each; no aiogram, aiohttp, or database imports |
| Workflows | `src/bus_bot/workflows/` | Job orchestration: notification delivery, marks, retries, system state, auto-book progress and test, failure handling |
| Ports | `src/bus_bot/ports/` | Protocols for the database, ride provider, notifier, clock, token cipher, and Atlasbus client |
| Adapters | `src/bus_bot/adapters/` | SQLite, MongoDB, Atlasbus HTTP, route provider HTTP, aiogram notifier, clock, Fernet cipher |
| Drivers | `src/bus_bot/drivers/` | aiogram routers, keyboards, screens, FSM states, and the scheduler |
| Configuration | `src/bus_bot/config/` | Pydantic settings and structlog setup |
| Entry points | `src/bus_bot/__main__.py`, `workers/`, `tools/` | Bot process, one-shot workers, migrations, invite codes, and the log viewer |

Domain, use-case, and workflow modules do not import aiogram, aiosqlite, pymongo,
or aiohttp. The transport, database, and Telegram are adapters behind ports;
job workflows depend on use cases, ports, and settings values.

## Ports and adapters

| Port | Adapter used by default | Chosen by |
| --- | --- | --- |
| `Database` | `MongoDatabase` (default) or `SqliteDatabase` | [DB_BACKEND](../reference/configuration.md#db_backend) |
| `RideProvider` | `RouteByRideProvider` | [ROUTEBY_BASE_URL](../reference/configuration.md#routeby_base_url), [ROUTEBY_FALLBACK_URLS](../reference/configuration.md#routeby_fallback_urls) |
| `Notifier` | `AiogramNotifier` | Always Telegram |
| `Clock` | `SystemClock` | [TIMEZONE](../reference/configuration.md#timezone) |
| `TokenCipher` | `FernetTokenCipher` | [ATLAS_TOKEN_KEY](../reference/configuration.md#atlas_token_key) |
| `AtlasClient` | `AtlasApiClient` | [ATLAS_BASE_URL](../reference/configuration.md#atlas_base_url) |

The MongoDB adapter connects to [MONGODB_URL](../reference/configuration.md#mongodb_url)
and [MONGODB_DATABASE](../reference/configuration.md#mongodb_database); it is
the default for local development and production. The SQLite adapter stores
data in [DATABASE_PATH](../reference/configuration.md#database_path) and remains
for legacy imports and SQLite tests. Both implement the same repositories and
own storage preparation through `Database.prepare()`: SQLite runs the migration
runner when [AUTO_MIGRATE](../reference/configuration.md#auto_migrate) is
enabled and returns its `MigrationReport`, while MongoDB ensures its collections
and indexes exist. The SQLite migration code lives under
`src/bus_bot/adapters/db/migrations/` in focused modules for schema definitions,
per-version steps, legacy import, report, helpers, and the runner. See the
[data model](../reference/data-model.md) for the persisted entities.
Backend-neutral **Tracked ride** and **Auto-book order** lifecycle rules —
transition guards, stamped fields, inactive history retention, and
**Departure reminder** eligibility — live in
`src/bus_bot/domain/lifecycle.py`; both adapters apply those rules over their
storage primitives.

`Database.transaction()` is implemented by both adapters. The MongoDB adapter
binds a PyMongo session to the current task and opens a multi-document
transaction, so critical multi-record changes are atomic. External HTTP and
Telegram calls never run inside a transaction. Details are in
[Run with MongoDB](../guides/run-with-mongodb.md#transactions-and-consistency).

The ride provider and Atlasbus client both use
[REQUEST_TIMEOUT_SECONDS](../reference/configuration.md#request_timeout_seconds)
for HTTP requests. The Atlasbus client also reads
[ATLAS_FIREBASE_API_KEY](../reference/configuration.md#atlas_firebase_api_key)
and [ATLAS_APP_VERSION](../reference/configuration.md#atlas_app_version); the
[Auto-book](../auto-book.md) page teaches how those pieces fit together.

## Application lifecycle

`Settings` loads environment variables and an optional `.env` file. `build_container`
wires the use cases, workflows, adapters, notifier, and aiogram dispatcher into one
`Container` in `src/bus_bot/bootstrap.py`. The container is stored in the dispatcher
data and passed to handlers as `container`. Job orchestration lives in
`src/bus_bot/workflows/`; `Container` keeps thin `run_*` entry points that delegate
to those workflow modules, which depend on use cases, ports, and settings values
instead of Telegram types.

Startup does the following:

1. Call `Database.prepare()` so the backend adapter makes storage ready:
   SQLite runs the migration runner when
   [AUTO_MIGRATE](../reference/configuration.md#auto_migrate) is enabled (and
   startup logs `database.migrated` with the returned `MigrationReport`);
   MongoDB ensures its collections and indexes.
2. Connect the database and initialize the `system_state` row.
3. Start a heartbeat task that writes the current time to
   [HEARTBEAT_PATH](../reference/configuration.md#heartbeat_path) every 15 seconds.
   The container healthcheck compares that timestamp with the current time.
4. Connect to Telegram with [BOT_TOKEN](../reference/configuration.md#bot_token) and
   log `bot.connected`.
5. Start the [scheduler](#scheduler) when
   [SCHEDULER_ENABLED](../reference/configuration.md#scheduler_enabled) is true.
6. Poll Telegram updates until the shutdown or restart event is set. Unexpected
   polling errors are logged and forwarded to [ADMIN_CHAT_ID](../reference/configuration.md#admin_chat_id).

Shutdown closes the Atlasbus client, provider session, database, and Telegram
session. A restart request from an administrator makes the main loop replace the
process with a fresh `python -m bus_bot` process; a shutdown request stops the
loop cleanly. [Logging](logging.md) describes the records written during all of
these steps.

## Production deployment

Production runs one container on a Debian VPS next to other projects. A
**Release** is a version `vX.Y` published by the Release workflow with an
annotated tag, a GitHub Release, and a GHCR image. A **Production deployment**
rolls one Release out to the VPS: the Deploy workflow renders runtime
configuration from GitHub Repository Secrets and Variables, pulls the release
image by tag, replaces the Compose service, and checks the Docker healthcheck,
the `bot.connected` and `scheduler.started` startup events, and a stability
window. A failed rollout is a **Rollback**: the previous image and configuration
are restored and the GitHub Deployment in the `production` environment is marked
failed. Rollback does not restore database data. Old bus-bot images are removed
from the host after a successful deployment; older images remain in GHCR for
manual redeployment. The operator steps and failure scenarios are in
[Deploy and upgrade](../guides/deploy-and-upgrade.md).

## Scheduler

`ReminderScheduler` in `src/bus_bot/drivers/scheduler/runner.py` runs three jobs
in the bot process with APScheduler:

- an interval track job that starts five seconds after startup and repeats every
  [TRACK_INTERVAL_SECONDS](../reference/configuration.md#track_interval_seconds)
  seconds;
- an interval departure reminder job that starts ten seconds after startup and
  repeats every 60 seconds (`DEPARTURE_REMINDER_INTERVAL_SECONDS`);
- a cron notify job that runs daily at
  [NOTIFY_HOUR](../reference/configuration.md#notify_hour) and
  [NOTIFY_MINUTE](../reference/configuration.md#notify_minute) in
  [TIMEZONE](../reference/configuration.md#timezone).

All jobs allow one running instance and coalesce missed runs. The track and
notify jobs record their execution in `system_state`. A job failure writes
`exception_time` and sends an error message to the administrator. The workflows
that perform these jobs live in `src/bus_bot/workflows/`: `TrackJobWorkflow`,
`NotifyJobWorkflow`, `DepartureReminderJobWorkflow`, `AutoBookTestWorkflow`,
`AutoBookWorkflow` for auto-book progress presentation, and `JobFailureHandler`
for failure reporting. The job rules themselves are taught in
[Tracking and reminders](tracking-and-reminders.md). The same jobs can be run
once from the command line with the [bot-reminder](../reference/cli.md#bot-reminder)
entry point.
