# Deploy and upgrade

The task: run Bus Bot in production with Docker Compose, then update it without
losing data.

## First deployment

1. Clone the repository on the host and create `.env`:

   ```bash
   cp .env.example .env
   ```

   Set [BOT_TOKEN](../reference/configuration.md#bot_token),
   [ADMIN_CHAT_ID](../reference/configuration.md#admin_chat_id), and a long
   random [ATLAS_TOKEN_KEY](../reference/configuration.md#atlas_token_key). Set
   [TIMEZONE](../reference/configuration.md#timezone) for the scheduler if
   needed. Keep [DATABASE_PATH](../reference/configuration.md#database_path) at
   the Compose value `/data/users.db` unless you change the volume.

2. Start the service:

   ```bash
   docker compose up -d --build
   docker compose ps
   docker compose logs -f bot
   ```

   One service runs the polling bot, the in-process scheduler, and SQLite in the
   mounted `./data` directory. The container logs are rotated by Compose; the
   application also writes its rotating JSONL [log file](../learn/logging.md#log-file)
   in `./data/logs/bot.jsonl`.

3. Verify the healthcheck and the startup events. `bot.connected` and
   `scheduler.started` must appear in the logs, and `docker compose ps` must
   report the container healthy. The healthcheck reads
   [HEARTBEAT_PATH](../reference/configuration.md#heartbeat_path), which the
   Docker runtime sets to `/tmp/bus_bot_heartbeat`.

## Upgrade

1. Back up the data directory:

   ```bash
   cp -a data "data.bak-$(date +%Y%m%d%H%M%S)"
   ```

2. Update the source and rebuild:

   ```bash
   git pull --ff-only
   docker compose up -d --build
   ```

   With [AUTO_MIGRATE](../reference/configuration.md#auto_migrate) enabled,
   SQLite migrations run during startup. For an explicit migration, use
   [bot-migrate](../reference/cli.md#bot-migrate); see
   [Migrate a legacy database](migrate-legacy-database.md).

3. Watch the logs and confirm the version and `database.migrated` event when a
   migration applied.

## Rollback

Stop the service, restore the latest data directory from the backup, check out
the previous release, and rebuild:

```bash
docker compose down
rm -rf data
cp -a data.bak-YYYYMMDDHHMMSS data
git checkout <previous-release-tag>
docker compose up -d --build
```

Only restore a backup made before the upgrade; do not point an older binary at a
newer schema. SQLite compaction and backups are operator responsibilities; the
bot creates its own backup before a legacy import and on the migration runner
path.

See the release process in [Release a version](release-a-version.md) and the
runtime concepts in [Architecture](../learn/architecture.md#application-lifecycle).
