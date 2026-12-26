# Quick start: Docker Compose

You will have Bus Bot running as one Docker Compose service: it polls Telegram,
runs the background jobs, and stores its database and logs in `./data` on the host.

## Prerequisites

- Docker with the Compose plugin.
- A Telegram bot token from BotFather, stored in [BOT_TOKEN](reference/configuration.md#bot_token).
- The numeric Telegram chat id of the administrator, stored in
  [ADMIN_CHAT_ID](reference/configuration.md#admin_chat_id).

## Steps

```bash
cp .env.example .env
# edit BOT_TOKEN and ADMIN_CHAT_ID in .env
docker compose up -d --build
docker compose logs -f bot
```

## Result

The log stream contains a `bot.connected` event. Send
[`/start`](reference/telegram.md#start) to the bot from the administrator account;
the bot answers with the main menu.

SQLite data is in `./data/users.db`, and the rotating
[log file](learn/logging.md#log-file) is in `./data/logs/bot.jsonl`. Stop the
service with:

```bash
docker compose down
```

Continue with [Local development](quickstart/local-development.md), or read
[How Bus Bot works](learn/index.md).
