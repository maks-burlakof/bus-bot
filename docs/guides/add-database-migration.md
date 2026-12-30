# Add a database migration

The task: add a schema change to SQLite and keep the MongoDB adapter and data
model documentation in sync.

## Steps

1. Open `src/bus_bot/adapters/db/migrations/schema.py` and increment
   `LATEST_VERSION` to the next number.

   Schema definitions live in `SCHEMA_STATEMENTS`, `ACCESS_SCHEMA_STATEMENTS`,
   and `ATLAS_SCHEMA_STATEMENTS`; add tables and indexes created in migration 1
   there. Default limits, reminder hours, and the default timezone come from
   `src/bus_bot/domain/constants.py`; reference those constants in the DDL
   instead of repeating literal values.

2. Add one `MigrationStep` to `MIGRATION_STEPS` in
   `src/bus_bot/adapters/db/migrations/steps.py`. Each step receives the
   connection and a `MigrationContext`; the runner wraps it in `BEGIN
   IMMEDIATE`, records the `schema_migrations` row and appends the version to
   `report.applied`, committing on success and rolling back on error:

   ```text
   version 8, name "your_change", step function:
       apply idempotent SQL (CREATE TABLE IF NOT EXISTS, ALTER TABLE only when
       helpers.table_exists / helpers.column_exists says the change is missing)
   ```

   The step must be safe to run on a fresh database and after an interrupted
   attempt. Use `helpers.table_exists` and `helpers.column_exists` before
   `ALTER TABLE`. Legacy JSON import lives in `legacy.py`; the report type is
   the `MigrationReport` contract in `src/bus_bot/ports/database.py` (re-exported
   from `migrations/report.py`).

3. Update the rest of the stack for the new schema. Add or change fields in the
   domain model, repository port, SQLite repository, and the MongoDB adapter so
   both backends expose the same behavior. MongoDB has no migration runner;
   create new collections and indexes in `MongoDatabase._ensure_schema()`, which
   is reached through `Database.prepare()` and `connect()`. If the change
   updates several records together, use `Database.transaction()` so both
   adapters stay atomic.

4. Update the affected table entry in
   [Data model](../reference/data-model.md) and add a test in
   `tests/integration/test_migrations.py` that asserts the new version is
   applied and the change is idempotent.

5. Run the migration tests and commands:

   ```bash
   uv run pytest tests/integration/test_migrations.py
   uv run bot-migrate --database /tmp/migration-check.db
   ```

## Check

A fresh database has `schema_migrations` rows 1 through the new version, a
second run applies no versions, and a legacy database from
`tests/integration/test_migrations.py` still migrates without warnings. The
MongoDB integration test in `tests/integration/test_mongodb.py` covers the new
field when `MONGO_TEST_URL` is set.

For the architecture behind the two adapters, see
[Ports and adapters](../learn/architecture.md#ports-and-adapters). For applying
migrations to an existing file, see
[Migrate a legacy database](migrate-legacy-database.md).
