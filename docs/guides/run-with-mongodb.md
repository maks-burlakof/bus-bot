# Run with MongoDB

The task: store Bus Bot data in MongoDB Atlas for local development and
production. Both adapters implement the same `Database` port; use cases and
Telegram routers do not change.

## Atlas databases

In the Atlas project and cluster, keep two databases:

- `bus-bot-dev` for local development and integration tests;
- `bus_bot` for production.

MongoDB creates a database on the first write. `MongoDatabase.prepare()` and
`MongoDatabase.connect()` ensure every collection and index it needs exists, so
there is no separate schema migration step for MongoDB. SQLite remains
available for importing a legacy backup and for the SQLite migration tests.

## Steps

1. In Atlas, create a database user and allow your current IP address (or
   configure network access for the deployment host). Copy the cluster's
   `mongodb+srv://...` connection string.

2. Point the bot at the database. For local development edit `.env`:

   ```text
   DB_BACKEND=mongodb
   ENVIRONMENT=development
   MONGODB_URL=mongodb+srv://USER:PASSWORD@bus-bot.xxxxx.mongodb.net/?retryWrites=true&w=majority&appName=bus-bot
   MONGODB_DATABASE=bus-bot-dev
   ```

   The settings are documented at
   [DB_BACKEND](../reference/configuration.md#db_backend),
   [MONGODB_URL](../reference/configuration.md#mongodb_url), and
   [MONGODB_DATABASE](../reference/configuration.md#mongodb_database).

   For production, set [MONGODB_DATABASE](../reference/configuration.md#mongodb_database)
   to `bus_bot` in the deployment environment. The production Compose service
   forces [DB_BACKEND](../reference/configuration.md#db_backend), and the
   development Compose service forces the development database name.

3. Start the bot or recreate the Compose service:

   ```bash
   uv run python -m bus_bot
   # or
   docker compose up -d --build
   ```

   MongoDB needs no migration runner. `Database.prepare()` lets the backend
   make storage ready: `MongoDatabase` creates the collections and indexes it
   needs, while the SQLite adapter runs its migration runner.

4. (Optional) Run the MongoDB integration test against the development
   database or a local replica set:

   ```bash
   MONGO_TEST_URL='mongodb+srv://USER:PASSWORD@bus-bot.xxxxx.mongodb.net/?retryWrites=true&w=majority&appName=bus-bot' \
     uv run pytest tests/integration/test_mongodb.py
   ```

   The test uses a unique temporary database name in the cluster and drops it
   afterwards. MongoDB transactions require a replica set. Atlas clusters are
   replica sets; a standalone local `mongod` is not enough for the transaction
   test.

## Transactions and consistency

`MongoDatabase.transaction()` starts a PyMongo session, binds it to the current
task, and opens a multi-document transaction; every repository call in the
context uses that session automatically. Nested transactions raise the same
error as the SQLite adapter.

Transactions protect critical multi-record operations:

- registration: consuming an invite and creating or activating the user;
- invite generation: pruning and creating the new batch;
- access decisions and bans: updating the request, user, and ban record together;
- limits: adding a tracked ride, enabling auto-book on a track, or changing the
  auto-book limit together with disabling excess tracks;
- saving an auto-book order and marking its track `booked`.

External calls to Atlasbus and Telegram stay outside transactions because they
cannot be rolled back. MongoDB's unique and partial unique indexes remain the
last line of defence for duplicate active tracks, notification subscriptions,
access requests, search history, favorite routes, and Atlasbus order ids.

## Check

The bot connects and starts polling; `bot.connected` appears in the logs and
commands such as [`/start`](../reference/telegram.md#start) work as before. The data model is the same set of
entities as the [data model reference](../reference/data-model.md).
