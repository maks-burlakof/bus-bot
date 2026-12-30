from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import aiosqlite
import pytest

from bus_bot.adapters.db.migrations import LATEST_VERSION, MigrationReport, run_migrations
from bus_bot.adapters.db.migrations import runner as runner_module
from bus_bot.adapters.db.migrations.helpers import column_exists, has_tables, iso, table_exists
from bus_bot.adapters.db.migrations.legacy import legacy_timestamp, load_json_list
from bus_bot.adapters.db.migrations.report import MigrationReport as ReportedMigrationReport
from bus_bot.adapters.db.migrations.schema import (
    ACCESS_SCHEMA_STATEMENTS,
    ATLAS_SCHEMA_STATEMENTS,
    SCHEMA_STATEMENTS,
    TRACKED_RIDE_INDEX_STATEMENTS,
    tracked_rides_table_sql,
)
from bus_bot.adapters.db.migrations.steps import MIGRATION_STEPS
from bus_bot.adapters.db.sqlite import SqliteDatabase
from bus_bot.domain import constants

EXPECTED_TABLES = {
    "users",
    "notify_subscriptions",
    "tracked_rides",
    "search_history",
    "favorite_routes",
    "invite_codes",
    "system_state",
    "feedback_messages",
    "announcements",
    "access_requests",
    "banned_users",
    "atlas_accounts",
    "passenger_profiles",
    "auto_book_orders",
}


def test_migration_report_has_one_contract() -> None:
    assert MigrationReport is ReportedMigrationReport
    report = MigrationReport()
    assert report.applied == []
    assert report.imported_users == 0
    assert report.imported_notify == 0
    assert report.imported_tracks == 0
    assert report.imported_searches == 0
    assert report.imported_invites == 0
    assert report.warnings == []
    assert report.backup_path is None


def test_schema_statements_create_tables_and_domain_defaults() -> None:
    connection = sqlite3.connect(":memory:")
    try:
        for statement in SCHEMA_STATEMENTS + ACCESS_SCHEMA_STATEMENTS + ATLAS_SCHEMA_STATEMENTS:
            connection.execute(statement)
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert tables >= EXPECTED_TABLES
        defaults = {row[1]: row[4] for row in connection.execute("PRAGMA table_info(users)")}
        assert defaults["auto_book_track_limit"] == str(constants.DEFAULT_AUTO_BOOK_TRACK_LIMIT)
        assert defaults["notify_limit"] == str(constants.DEFAULT_NOTIFY_LIMIT)
        assert defaults["track_limit"] == str(constants.DEFAULT_TRACK_LIMIT)
        assert defaults["reminder_hours"] == str(constants.DEFAULT_REMINDER_HOURS)
        assert defaults["timezone"] == f"'{constants.DEFAULT_TIMEZONE}'"
    finally:
        connection.close()


def test_tracked_rides_table_sql_variants() -> None:
    current = tracked_rides_table_sql()
    assert "CREATE TABLE IF NOT EXISTS tracked_rides" in current
    assert "retry_at TEXT" in current
    assert "auto_book_disabled_at TEXT" in current

    legacy = tracked_rides_table_sql(retry_columns=False, if_not_exists=False)
    assert "CREATE TABLE tracked_rides" in legacy
    assert "IF NOT EXISTS" not in legacy
    assert "retry_at" not in legacy
    assert "auto_book_disabled_at" not in legacy
    assert len(TRACKED_RIDE_INDEX_STATEMENTS) == 3


def test_migration_steps_cover_latest_version() -> None:
    assert [step.version for step in MIGRATION_STEPS] == list(range(1, LATEST_VERSION + 1))
    assert len({step.name for step in MIGRATION_STEPS}) == LATEST_VERSION


def test_iso_normalizes_naive_and_aware_datetimes() -> None:
    assert iso(datetime(2026, 1, 2, 3, 4, 5, 123456)) == "2026-01-02T03:04:05.123Z"
    aware = datetime(2026, 1, 2, 5, 4, 5, tzinfo=timezone(timedelta(hours=2)))
    assert iso(aware) == "2026-01-02T03:04:05.000Z"
    assert iso(datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)) == "2026-01-02T03:04:05.000Z"


def test_has_tables_checks_file_and_tables(tmp_path: Path) -> None:
    path = tmp_path / "check.db"
    assert not has_tables(path)
    path.touch()
    assert not has_tables(path)
    connection = sqlite3.connect(path)
    try:
        connection.execute("CREATE TABLE sample (id INTEGER)")
        connection.commit()
    finally:
        connection.close()
    assert has_tables(path)


async def test_table_and_column_exists_queries_schema() -> None:
    connection = await aiosqlite.connect(":memory:")
    try:
        assert not await table_exists(connection, "users")
        await connection.execute("CREATE TABLE users (id INTEGER, name TEXT)")
        assert await table_exists(connection, "users")
        assert await column_exists(connection, "users", "name")
        assert not await column_exists(connection, "users", "missing")
    finally:
        await connection.close()


def test_load_json_list_handles_legacy_payloads() -> None:
    assert load_json_list(b'[{"date": "2027-01-01"}, 1, "x"]') == [{"date": "2027-01-01"}]
    assert load_json_list('{"date": "2027-01-01"}') == []
    assert load_json_list("not-json") == []
    assert load_json_list(None) == []


def test_legacy_timestamp_parses_supported_formats() -> None:
    zone = ZoneInfo("Europe/Minsk")
    assert legacy_timestamp("2025-10-20 02:00:02", zone) == "2025-10-19T23:00:02.000Z"
    assert legacy_timestamp("2025-10-20T02:00:02+03:00", zone) == "2025-10-19T23:00:02.000Z"
    assert legacy_timestamp("bad", zone) is None
    assert legacy_timestamp("", zone) is None
    assert legacy_timestamp(None, zone) is None


async def test_sqlite_prepare_runs_migrations_when_enabled(tmp_path: Path) -> None:
    path = tmp_path / "prepared.db"
    database = SqliteDatabase(path, timezone="Europe/Minsk", auto_migrate=True)
    report = await database.prepare()
    assert report is not None
    assert report.applied == list(range(1, LATEST_VERSION + 1))
    assert path.exists()

    second = await database.prepare()
    assert second is not None
    assert second.applied == []


async def test_sqlite_prepare_skips_migrations_when_disabled(tmp_path: Path) -> None:
    path = tmp_path / "disabled.db"
    database = SqliteDatabase(path, auto_migrate=False)
    assert await database.prepare() is None
    assert not path.exists()


async def test_run_migrations_exposes_same_external_api(tmp_path: Path) -> None:
    path = tmp_path / "api.db"
    report = await run_migrations(path, "Europe/Minsk")
    assert report.applied == list(range(1, LATEST_VERSION + 1))
    assert report.backup_path is None


async def test_run_migrations_v9_adds_reminder_sent_at_and_index(tmp_path: Path) -> None:
    path = tmp_path / "v8.db"
    connection = sqlite3.connect(path)
    try:
        connection.executescript(
            """
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            ) STRICT;
            INSERT INTO schema_migrations VALUES (8, 'track_retry_and_autobook_cutoff', '2026-01-01T00:00:00Z');
            CREATE TABLE users (
                user_id INTEGER PRIMARY KEY,
                reminder_hours INTEGER NOT NULL DEFAULT 3
            );
            CREATE TABLE auto_book_orders (
                id INTEGER PRIMARY KEY,
                status TEXT NOT NULL,
                travel_date TEXT
            );
            """
        )
        connection.commit()
    finally:
        connection.close()

    report = await run_migrations(path)
    assert report.applied == [9]
    connection = sqlite3.connect(path)
    try:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(auto_book_orders)")}
        assert "reminder_sent_at" in columns
        indexes = {row[1] for row in connection.execute("PRAGMA index_list(auto_book_orders)")}
        assert "idx_auto_book_reminder" in indexes
        assert connection.execute("PRAGMA user_version").fetchone()[0] == LATEST_VERSION
    finally:
        connection.close()


async def test_legacy_import_skips_bad_values_and_duplicate_invites(tmp_path: Path) -> None:
    path = tmp_path / "legacy_min.db"
    connection = sqlite3.connect(path)
    try:
        connection.executescript(
            """
            CREATE TABLE users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                chat_id INTEGER NOT NULL,
                is_active BOOLEAN NOT NULL,
                level INT NOT NULL,
                notify_data JSON,
                track_data JSON,
                parse_data JSON
            );
            INSERT INTO users VALUES (1001, NULL, 1001, 1, 1, '[]', '[]', '[]');
            CREATE TABLE invite_codes (code TEXT NOT NULL);
            INSERT INTO invite_codes VALUES ('');
            INSERT INTO invite_codes VALUES ('LEGACYCODE123');
            INSERT INTO invite_codes VALUES ('LEGACYCODE123');
            CREATE TABLE system (
                id INTEGER NOT NULL DEFAULT 0,
                start_time TEXT,
                exception_time TEXT,
                reminder_track_time TEXT,
                reminder_track_execution_time TEXT,
                reminder_notify_time TEXT
            );
            INSERT INTO system VALUES (0, 'not-a-date', NULL, '2025-10-20 02:00:02', NULL, '2025-10-20 02:00:02');
            """
        )
        connection.commit()
    finally:
        connection.close()

    report = await run_migrations(path)
    assert report.imported_users == 1
    assert report.imported_invites == 1
    connection = sqlite3.connect(path)
    try:
        system = {row[0]: row[1] for row in connection.execute("SELECT key, value FROM system_state")}
        assert system["reminder_track_time"] == "2025-10-19T23:00:02.000Z"
        assert system["reminder_track_execution_time"] == "0"
        assert "start_time" not in system
        assert "exception_time" not in system
    finally:
        connection.close()


async def test_sqlite_connect_is_idempotent_and_requires_open_connection(tmp_path: Path) -> None:
    database = SqliteDatabase(tmp_path / "connect.db")
    with pytest.raises(ConnectionError, match="not open"):
        await database.fetch_one("SELECT 1")
    await database.connect()
    await database.connect()
    await database.close()


class _FailingStep:
    version = 1
    name = "failing_step"

    async def apply(self, connection: aiosqlite.Connection, context: object) -> None:
        await connection.execute("CREATE TABLE should_rollback (id INTEGER)")
        raise RuntimeError("boom")


async def test_run_migrations_rolls_back_failed_step(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "failure.db"
    monkeypatch.setattr(runner_module, "MIGRATION_STEPS", (_FailingStep(),))
    with pytest.raises(RuntimeError, match="boom"):
        await runner_module.run_migrations(path)
    connection = sqlite3.connect(path)
    try:
        row = connection.execute("SELECT name FROM sqlite_master WHERE name = 'should_rollback'").fetchone()
        assert row is None
        assert connection.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 0
    finally:
        connection.close()
