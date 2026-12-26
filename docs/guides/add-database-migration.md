# Add a database migration

The task: add a schema change to SQLite and keep the MongoDB adapter and data
model documentation in sync.

## Steps

1. Open `src/bus_bot/adapters/db/migrations.py` and increment
   `LATEST_VERSION` from `7` to the next number.

2. Add a guarded block at the end of `run_migrations`, after the last
   `if current < 7:` block. The existing blocks follow the same shape:

   ```text
   if current < 8:
       BEGIN IMMEDIATE
       apply idempotent SQL (CREATE TABLE IF NOT EXISTS, ALTER TABLE only when
       _table_exists / _column_exists says the change is missing)
       INSERT INTO schema_migrations (version, name, applied_at) VALUES (8, ..., ...)
       COMMIT on success; ROLLBACK and re-raise on error
       report.applied.append(8)
   ```

   The block must be safe to run on a fresh database and after an interrupted
   attempt. Use `_table_exists` and `_column_exists` before `ALTER TABLE`.
   Append new tables to the constants near the top of the file when they are
   created in migration 1.

3. Update the rest of the stack for the new schema. Add or change fields in the
   domain model, repository port, SQLite repository, and the MongoDB adapter so
   both backends expose the same behavior. MongoDB has no migration runner;
   create new collections and indexes in its `connect()` path. If the change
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
