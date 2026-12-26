# Migrate a legacy database

The task: bring an old Bus Bot SQLite database into the current schema.

## Steps

1. Stop the bot if it is running.
2. Put the legacy file at the path the bot will use. For Docker Compose the path
   is `./data/users.db`; for direct runs it is
   [DATABASE_PATH](../reference/configuration.md#database_path) (default
   `data/users.db`).
3. Apply migrations with the [bot-migrate](../reference/cli.md#bot-migrate)
   command:

   ```bash
   uv run bot-migrate --database data/users.db --timezone Europe/Minsk
   ```

   `--database` defaults to [DATABASE_PATH](../reference/configuration.md#database_path)
   or `data/users.db`; `--timezone` defaults to
   [TIMEZONE](../reference/configuration.md#timezone) or `Europe/Minsk`.

4. Read the report printed by the command:

   ```text
   applied=[1, 2, 3, 4, 5, 6, 7]
   backup=/path/users.db.bak-20261226120000000000
   imported users=... notify=... tracks=... searches=... invites=...
   warnings=0
   ```

   Migration 2 imports legacy JSON columns into the normalised tables. A
   timestamped `.bak-...` copy is created before any existing database is
   touched. Running the command again applies nothing.

5. Start the bot:

   ```bash
   docker compose up -d
   # or
   uv run python -m bus_bot
   ```

   With [AUTO_MIGRATE](../reference/configuration.md#auto_migrate) enabled (the
   default), startup also runs the same idempotent migration runner for SQLite.

## Check

The `users`, `notify_subscriptions`, `tracked_rides`, `search_history`,
`invite_codes`, and `system_state` tables contain the imported rows described in
the [data model reference](../reference/data-model.md). Keep the backup until
you have verified the bot.

For schema changes added later, follow
[Add a database migration](add-database-migration.md).
