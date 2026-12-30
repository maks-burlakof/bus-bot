# Run jobs and debug logs

The task: trigger a reminder job manually and find out what happened in the
logs.

## Steps

1. Run one job once from the command line:

   ```bash
   uv run bot-reminder --action track
   uv run bot-reminder --action notify
   uv run bot-reminder --action departures
   ```

   Add `--log` to raise the configured level to `DEBUG` for that run. The
   command starts the container, runs startup (storage preparation, including
   SQLite migrations when [AUTO_MIGRATE](../reference/configuration.md#auto_migrate)
   is enabled), invokes the job, and shuts down. See
   [bot-reminder](../reference/cli.md#bot-reminder).

2. Follow the logs. For Docker Compose use either Compose directly or the
   [logs](../reference/cli.md#logs) viewer:

   ```bash
   docker compose logs -f bot
   uv run logs --tail 100
   ```

   The viewer defaults to the Compose bot service. For a local JSONL file:

   ```bash
   uv run logs data/logs/bot.jsonl --no-follow --level WARNING
   uv run logs data/logs/bot.jsonl --full
   ```

   The file location comes from [LOG_FILE](../reference/configuration.md#log_file)
   or defaults to `data/logs/bot.jsonl` beside
   [DATABASE_PATH](../reference/configuration.md#database_path).

3. Read the events that match the job. Track runs log `job.track_completed`,
   `job.track_slow`, `job.track_failed`, and `provider.request` /
   `provider.response` events. Notify runs log `job.notify_completed` and
   `job.notify_failed`. Departure reminder runs log
   `job.departure_reminders_completed` and
   `job.departure_reminders_failed`. A failed run also records `exception_time`
   and sends an error to the administrator. See [Logging](../learn/logging.md)
   and the event list described in
   [Track job](../learn/tracking-and-reminders.md#track-job),
   [Notify job](../learn/tracking-and-reminders.md#notify-job), and
   [Departure reminder](../learn/tracking-and-reminders.md#departure-reminder).

4. For Atlasbus failures, follow the troubleshooting section in
   [Auto-book](../auto-book.md#troubleshooting). For a slow job inspect
   `duration_ms`; the track job logs a warning above 55 seconds.

## Check

The one-shot command exits cleanly, and `job.track_completed`,
`job.notify_completed`, or `job.departure_reminders_completed` appears in the
viewer with the expected checked/sent/expired or candidate counts.
For a permanent schedule change edit
[TRACK_INTERVAL_SECONDS](../reference/configuration.md#track_interval_seconds),
[NOTIFY_HOUR](../reference/configuration.md#notify_hour), or
[NOTIFY_MINUTE](../reference/configuration.md#notify_minute) and restart the bot.
