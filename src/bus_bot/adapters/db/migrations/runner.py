import logging
import shutil
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import aiosqlite

from bus_bot.adapters.db.migrations.helpers import has_tables, iso
from bus_bot.adapters.db.migrations.schema import LATEST_VERSION
from bus_bot.adapters.db.migrations.steps import MIGRATION_STEPS, MigrationContext
from bus_bot.domain.constants import DEFAULT_TIMEZONE
from bus_bot.ports.database import MigrationReport

logger = logging.getLogger("bus_bot.adapters.db.migrations")


async def run_migrations(path: Path, timezone_name: str = DEFAULT_TIMEZONE) -> MigrationReport:
    path.parent.mkdir(parents=True, exist_ok=True)
    timezone = ZoneInfo(timezone_name)
    report = MigrationReport()
    if has_tables(path):
        backup = path.with_name(f"{path.name}.bak-{datetime.now(UTC):%Y%m%d%H%M%S%f}")
        shutil.copy2(path, backup)
        report.backup_path = backup
        logger.info("database.backup_created", extra={"path": str(backup)})

    connection = await aiosqlite.connect(path, isolation_level=None)
    try:
        await connection.execute("PRAGMA foreign_keys = ON")
        await connection.execute("PRAGMA journal_mode = WAL")
        await connection.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL"
            ") STRICT"
        )
        cursor = await connection.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations")
        row = await cursor.fetchone()
        await cursor.close()
        current = int(row[0]) if row else 0

        for step in MIGRATION_STEPS:
            if current >= step.version:
                continue
            await connection.execute("BEGIN IMMEDIATE")
            try:
                context = MigrationContext(
                    timezone=timezone,
                    now=datetime.now(UTC),
                    report=report,
                )
                await step.apply(connection, context)
                await connection.execute(
                    "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                    (step.version, step.name, iso(context.now)),
                )
                await connection.commit()
            except BaseException:
                await connection.rollback()
                raise
            report.applied.append(step.version)

        await connection.execute(f"PRAGMA user_version = {LATEST_VERSION}")
    finally:
        await connection.close()
    return report
