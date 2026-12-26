# Configuration

Settings are loaded by `Settings` in `src/bus_bot/config/settings.py` from
environment variables and an optional `.env` file. Each entry below is one
setting; the [configuration guide](../guides/configure-the-bot.md) shows how to
apply them.

## BOT_TOKEN

- **Type:** secret string
- **Default:** required
- **Alias:** `TOKEN`

Telegram bot token from BotFather. Startup registers it as a log secret so it is
redacted everywhere. Learn: [Application lifecycle](../learn/architecture.md#application-lifecycle).

## ADMIN_CHAT_ID

- **Type:** integer
- **Default:** required
- **Alias:** `ADMIN_ID`

Telegram chat id of the administrator. The matching user is always active, has
role `admin`, receives error and access notifications, and is protected from
bans. Learn: [Admin](../learn/users-and-access.md#admin).

## DATABASE_PATH

- **Type:** path
- **Default:** `data/users.db`

SQLite database file used when `DB_BACKEND=sqlite` (legacy imports and SQLite
tests); its parent directory also contains the default log directory. Learn:
[Ports and adapters](../learn/architecture.md#ports-and-adapters).

## LOG_FILE

- **Type:** path or empty
- **Default:** unset, which resolves to `logs/bot.jsonl` beside the database
  directory

Path of the rotating JSONL log file. Set it to override the default derived from
`DATABASE_PATH`; see [Log file](../learn/logging.md#log-file).

## DB_BACKEND

- **Type:** `sqlite` or `mongodb`
- **Default:** `mongodb`

Database adapter selected at startup. Production and local development use
MongoDB Atlas; `sqlite` remains for legacy imports and SQLite tests. Learn:
[Ports and adapters](../learn/architecture.md#ports-and-adapters). See also
[Run with MongoDB](../guides/run-with-mongodb.md).

## MONGODB_URL

- **Type:** string
- **Default:** `mongodb://localhost:27017`

MongoDB connection string used when `DB_BACKEND=mongodb`. Point it at the
Atlas cluster SRV URI in development and production. MongoDB transactions need
a replica set; Atlas provides one. Learn:
[Ports and adapters](../learn/architecture.md#ports-and-adapters).

## MONGODB_DATABASE

- **Type:** string
- **Default:** `bus_bot`

MongoDB database name used when `DB_BACKEND=mongodb`. Use `bus-bot-dev` for
local development and `bus_bot` for production. Learn:
[Ports and adapters](../learn/architecture.md#ports-and-adapters).

## ROUTEBY_BASE_URL

- **Type:** URL string
- **Default:** `https://atlasbus.by`

Primary base URL for ride search requests. Learn:
[Ride provider](../learn/ride-search.md#ride-provider).

## ROUTEBY_FALLBACK_URLS

- **Type:** comma-separated URL list
- **Default:** `https://route.by`

Fallback base URLs tried in order when the primary ride search domain fails.
Learn: [Ride provider](../learn/ride-search.md#ride-provider).

## ATLAS_BASE_URL

- **Type:** URL string
- **Default:** `https://atlasbus.by`

Base URL for Atlasbus account, ride-info, order, verify, confirm, and cancel
requests. Learn: [Atlasbus API](../auto-book.md#atlasbus-api).

## ATLAS_FIREBASE_API_KEY

- **Type:** string
- **Default:** Atlasbus web Firebase API key built into the app

Firebase Web API key used to exchange Atlasbus custom tokens and refresh tokens.
Learn: [Atlasbus API](../auto-book.md#atlasbus-api).

## ATLAS_APP_VERSION

- **Type:** string
- **Default:** `2.72.0`

Atlasbus web application version sent in headers and used in the auth signature.
Learn: [Atlasbus API](../auto-book.md#atlasbus-api).

## ATLAS_TOKEN_KEY

- **Type:** secret string
- **Default:** development placeholder

Fernet key material that encrypts stored Atlasbus refresh tokens. Set a long
random value in production. Learn:
[Data model](../auto-book.md#data-model).

## LOG_LEVEL

- **Type:** `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL`
- **Default:** `INFO`

Minimum level written to stdout and the log file; unknown values fall back to
`INFO`. Learn: [Structured log](../learn/logging.md#structured-log).

## TIMEZONE

- **Type:** IANA timezone name
- **Default:** `Europe/Minsk`

Timezone used for the application clock, users' default timezone, the scheduler,
and log timestamps in the admin UI. Learn: [Scheduler](../learn/architecture.md#scheduler).

## ENVIRONMENT

- **Type:** `development`, `production`, or `test`
- **Default:** `production`

Deployment label reported by the bot at startup. Learn:
[Application lifecycle](../learn/architecture.md#application-lifecycle).

## NOTIFY_CHECK_FROM

- **Type:** city name
- **Default:** `Шумилино`

Origin city used by the notify subscription check button. Learn:
[Notify subscription](../learn/tracking-and-reminders.md#notify-subscription).

## NOTIFY_CHECK_TO

- **Type:** city name
- **Default:** `Минск`

Destination city used by the notify subscription check button. Learn:
[Notify subscription](../learn/tracking-and-reminders.md#notify-subscription).

## SCHEDULER_ENABLED

- **Type:** boolean
- **Default:** `true`

Whether the in-process scheduler starts with the bot. Learn:
[Scheduler](../learn/architecture.md#scheduler).

## AUTO_MIGRATE

- **Type:** boolean
- **Default:** `true`

Whether SQLite migrations run automatically during startup. Ignored for
MongoDB, which creates collections and indexes on connect. Learn:
[Application lifecycle](../learn/architecture.md#application-lifecycle).

## REQUEST_TIMEOUT_SECONDS

- **Type:** float
- **Default:** `20.0`

HTTP timeout for ride provider and Atlasbus requests. Learn:
[Ride provider](../learn/ride-search.md#ride-provider).

## NOTIFY_HOUR

- **Type:** integer 0–23
- **Default:** `0`

Hour of the daily notify job in `TIMEZONE`. Learn:
[Scheduler](../learn/architecture.md#scheduler).

## NOTIFY_MINUTE

- **Type:** integer 0–59
- **Default:** `0`

Minute of the daily notify job in `TIMEZONE`. Learn:
[Scheduler](../learn/architecture.md#scheduler).

## TRACK_INTERVAL_SECONDS

- **Type:** integer seconds
- **Default:** `60`

Interval of the track job. Learn:
[Track job](../learn/tracking-and-reminders.md#track-job).

## AUTOBOOK_ORDER_READY_TIMEOUT_SECONDS

- **Type:** float seconds
- **Default:** `300.0`

Maximum wait for a ticket after `POST /api/orders`. Learn:
[Booking flow](../auto-book.md#booking-flow).

## AUTOBOOK_ORDER_READY_POLL_INTERVAL_SECONDS

- **Type:** float seconds
- **Default:** `5.0`

Delay between `verify` and order summary polls while waiting for a ticket. Learn:
[Booking flow](../auto-book.md#booking-flow).

## AUTOBOOK_PROGRESS_INTERVAL_SECONDS

- **Type:** float seconds
- **Default:** `15.0`

Interval between Telegram progress message edits during a booking. Learn:
[User flow](../auto-book.md#user-flow).

## HEARTBEAT_PATH

- **Type:** path
- **Default:** `<system temp directory>/bus_bot_heartbeat`

File rewritten every 15 seconds by the bot and checked by
`python -m bus_bot.healthcheck`. The Docker runtime sets it to
`/tmp/bus_bot_heartbeat`. It is read directly from the environment by the
process, not through `Settings`, so a `.env` entry is only visible when the
environment loader exports it. Learn:
[Application lifecycle](../learn/architecture.md#application-lifecycle).
