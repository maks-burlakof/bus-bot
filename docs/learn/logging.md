# Logging

Bus Bot writes structured logs so an operator can follow one Telegram update,
one provider request, or one booking attempt. Logs also contain user data, so the
logger masks or redacts sensitive values before a record leaves the process.

## Structured log

The application uses structlog and writes one JSON object per line. Every record
contains `timestamp` (ISO UTC), `level`, `logger`, and `event`, plus contextual
fields. Middleware binds `service`, `update_id`, `user_id`, and `chat_id` for the
duration of an update; use cases add fields such as `travel_date`, `duration_ms`,
`provider`, or `error`.

The root level is [LOG_LEVEL](../reference/configuration.md#log_level). The
`aiogram`, `aiohttp.access`, and `apscheduler` loggers are kept at `WARNING` so
their routine output does not drown the bot's own events. Every record is written
to stdout and to the rotating [log file](#log-file).

## Log masking

Sensitive fields are masked by key name before serialization:

- `username`, `first_name`, `last_name`, `full_name`, `display_name`, `name`,
  `firstname`, `lastname`, and `surname` keep the first characters of each word
  and replace the rest with `*`;
- `user_id`, `chat_id`, `admin_chat_id`, `used_by`, and `created_by` become `***`
  plus the last three digits, or `***` when the value has three digits or fewer;
- `code` and `invite_code` keep the first two characters and replace the rest
  with `*`;
- `token`, `bot_token`, `password`, `secret`, `session`, `api_hash`,
  `accesstoken`, `idtoken`, `refreshtoken`, and `smstoken` become `***`;
- `phone`, `phone_number`, and `phonenumber` become `***` plus the last two
  digits;
- `email` keeps the first two characters of the local part and replaces the rest
  with `***`.

In addition, the bot token from [BOT_TOKEN](../reference/configuration.md#bot_token)
is registered as a secret at startup. Every string value in every log record and
in the error notification sent to the administrator has registered secrets
replaced with `***`, even when they appear inside a longer message.

## Log file

The file path is [LOG_FILE](../reference/configuration.md#log_file) when set. When
it is unset, the path is `logs/bot.jsonl` next to the directory of
[DATABASE_PATH](../reference/configuration.md#database_path): the default
`data/users.db` therefore writes `data/logs/bot.jsonl`. In Docker Compose the
database is `/data/users.db` and the host directory `./data` is mounted at
`/data`, so the host file is `./data/logs/bot.jsonl`.

The file handler rotates at 5 MiB and keeps three backups. If the directory or
file cannot be opened, the bot logs one warning and continues with stdout only.
The file is always UTF-8 JSONL, the same format as stdout.

## Log viewer

The [logs](../reference/cli.md#logs) console command turns JSONL records into a
coloured table with time, level, logger, event, and detail columns. With no path
argument it follows Docker Compose logs for the bot service; pass a path to
read a JSONL file, or `--stdin` to read a pipe. Useful flags include
`--no-follow`, `--tail N`, `--level WARNING`, `--no-color`, `--width`,
`--timezone`, and `--full` to disable truncation. Failed events, error fields,
HTTP error statuses, slow durations, and booking events are highlighted.

The admin panel also reads the tail of the same log file through a read-only
Telegram screen; see [Admin and feedback](admin.md#admin-panel). For Atlasbus
event-specific troubleshooting, see
[Auto-book troubleshooting](../auto-book.md#troubleshooting).
