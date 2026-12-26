# Quick start: Local development

You will have Bus Bot running directly from the repository with `uv`, using
MongoDB Atlas (`bus_bot_dev` database) and the settings in your local `.env`.

## Prerequisites

- `uv` installed. It installs Python 3.15 from `.python-version` when needed.
- A Telegram bot token from BotFather and the administrator chat id.
- An Atlas cluster connection string with a database user allowed to connect.

## Steps

```bash
cp .env.example .env
# edit BOT_TOKEN, ADMIN_CHAT_ID, MONGODB_URL, and MONGODB_DATABASE=bus_bot_dev
uv sync
uv run pre-commit install
uv run python -m bus_bot
```

The settings you edit are documented in
[BOT_TOKEN](../reference/configuration.md#bot_token),
[ADMIN_CHAT_ID](../reference/configuration.md#admin_chat_id),
[MONGODB_URL](../reference/configuration.md#mongodb_url), and
[MONGODB_DATABASE](../reference/configuration.md#mongodb_database). See
[Run with MongoDB](../guides/run-with-mongodb.md).

## Result

The process writes JSON log records to stdout and starts polling Telegram. Send
[`/start`](../reference/telegram.md#start) to the bot from the administrator
account; the bot answers with the main menu.

The application is also installed as the
[`bot`](../reference/cli.md#bot) console command, so `uv run bot` is equivalent
to `uv run python -m bus_bot`. Local data lives in the `bus_bot_dev` MongoDB
database, and the rotating [log file](../learn/logging.md#log-file) defaults to
`data/logs/bot.jsonl` beside [DATABASE_PATH](../reference/configuration.md#database_path).

Run the checks in [Run tests and type checks](../guides/run-tests-and-checks.md).
For a container-based development setup, see
[Run jobs and debug logs](../guides/run-jobs-and-debug-logs.md).
