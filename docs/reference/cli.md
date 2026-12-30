# CLI commands

Console entry points are declared under `[project.scripts]` in `pyproject.toml`.
Each entry below is one command; the guides show complete tasks with these
commands.

## bot

- **Entry point:** `bus_bot.__main__:main`
- **Aliases:** `uv run python -m bus_bot` and `python main.py`
- **Usage:** `uv run bot`

Starts the Telegram polling bot and, when `SCHEDULER_ENABLED` is true, the
in-process scheduler. It takes no command-line options; configuration comes from
the environment and `.env`. Learn:
[Application lifecycle](../learn/architecture.md#application-lifecycle).

## bot-reminder

- **Entry point:** `bus_bot.workers.reminder:main`
- **Usage:** `uv run bot-reminder --action track`,
  `uv run bot-reminder --action notify`, or
  `uv run bot-reminder --action departures`

Runs one reminder job once and exits.

- `-a`, `--action {track,notify,departures}` — job to run; required.
- `-l`, `--log` — raise the configured log level to `DEBUG` for this run.

It builds the full container, runs startup (including SQLite migrations when
`AUTO_MIGRATE` is true), invokes the job, and shuts down. Learn:
[Track job](../learn/tracking-and-reminders.md#track-job),
[Notify job](../learn/tracking-and-reminders.md#notify-job), and
[Departure reminder](../learn/tracking-and-reminders.md#departure-reminder).

## bot-migrate

- **Entry point:** `bus_bot.tools.migrate:main`
- **Usage:** `uv run bot-migrate --database data/users.db`

Applies SQLite migrations and prints a report: applied versions, backup path,
imported legacy counts, and warning count.

- `--database PATH` — database file; defaults to `DATABASE_PATH` or
  `data/users.db`.
- `--timezone ZONE` — timezone for legacy timestamps; defaults to `TIMEZONE` or
  `Europe/Minsk`.

SQLite only; MongoDB needs no migration runner. Learn:
[Data model](../learn/architecture.md#ports-and-adapters) and the guide
[Migrate a legacy database](../guides/migrate-legacy-database.md).

## bot-invite-codes

- **Entry point:** `bus_bot.tools.invite_codes:main`
- **Usage:** `uv run bot-invite-codes --n 10`

Generates invite codes and prints one per line to stdout.

- `--n N` — number of codes, default 10, allowed 1–100.
- `--prune` — delete every existing code, including used ones, before generating
  a fresh set.

The command reads the same settings as the bot, so required settings must be
available. Learn: [Invite code](../learn/users-and-access.md#invite-code).

## logs

- **Entry point:** `bus_bot.tools.logs:main`
- **Usage:** `uv run logs`, `uv run logs data/logs/bot.jsonl`, or
  `docker compose logs bot | uv run logs --stdin`

Pretty-prints JSONL records as a coloured table. With no path it follows Docker
Compose logs of the `bot` service; a path follows that JSONL file by default.

- positional `path` — JSONL file; `-` reads standard input.
- `--stdin` — read records from standard input.
- `-f`, `--follow` / `--no-follow` — follow output; enabled by default.
- `-n`, `--tail N` — show only the last N lines.
- `--service NAME` — Compose service, default `bot`.
- `--compose-file FILE` — Compose file; repeatable; defaults to `COMPOSE_FILE`.
- `--level LEVEL` — minimum level: `DEBUG`, `INFO`, `WARNING`, `ERROR`,
  `CRITICAL`; default `DEBUG`.
- `--color {auto,always,never}` and `--no-color` — colour control.
- `--width N` — table width; defaults to terminal width or 160 when piped.
- `--timezone ZONE` — timezone for timestamps; defaults to `TIMEZONE` or
  `Europe/Minsk`.
- `--full` — do not truncate long field values.

Learn: [Log viewer](../learn/logging.md#log-viewer).
