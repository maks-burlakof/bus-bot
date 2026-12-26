# Configure the bot

The task: change Bus Bot settings without editing source code. Settings come
from environment variables and an optional `.env` file; every entry is defined in
the [configuration reference](../reference/configuration.md).

## Steps

1. Copy the template if `.env` does not exist:

   ```bash
   cp .env.example .env
   ```

2. Set the required Telegram values: [BOT_TOKEN](../reference/configuration.md#bot_token)
   and [ADMIN_CHAT_ID](../reference/configuration.md#admin_chat_id). Set
   [TIMEZONE](../reference/configuration.md#timezone) if the bot does not run in
   Europe/Minsk.

3. Configure MongoDB Atlas. The default backend is MongoDB: set
   [MONGODB_URL](../reference/configuration.md#mongodb_url) to the cluster SRV
   URI and [MONGODB_DATABASE](../reference/configuration.md#mongodb_database) to
   `bus-bot-dev` for local development or `bus_bot` for production. See
   [Run with MongoDB](run-with-mongodb.md). SQLite remains selectable with
   [DB_BACKEND](../reference/configuration.md#db_backend) and
   [DATABASE_PATH](../reference/configuration.md#database_path) for legacy
   imports and tests.

4. Set [LOG_LEVEL](../reference/configuration.md#log_level) and optionally
   [LOG_FILE](../reference/configuration.md#log_file). Set
   [ATLAS_TOKEN_KEY](../reference/configuration.md#atlas_token_key) to a long
   random value in production.

5. Apply the settings. For local development restart `uv run python -m bus_bot`;
   for Docker Compose recreate the service:

   ```bash
   docker compose up -d --build
   docker compose logs -f bot
   ```

The Docker Compose file sets the container database path to `/data/users.db`
and the host mount `./data:/data`; it also sets `TZ` for the process. The
application uses [TIMEZONE](../reference/configuration.md#timezone) for its own
clock and scheduler.

## Check

The startup log contains `bot.connected` and `scheduler.started` (when the
scheduler is enabled). Invalid or missing settings stop startup with a validation
error. For log-level details see [Logging](../learn/logging.md).
