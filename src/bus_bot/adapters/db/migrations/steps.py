from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

import aiosqlite

from bus_bot.adapters.db.migrations import schema
from bus_bot.adapters.db.migrations.helpers import column_exists, table_exists
from bus_bot.adapters.db.migrations.legacy import import_legacy
from bus_bot.domain.constants import (
    DEFAULT_AUTO_BOOK_TRACK_LIMIT,
    DEFAULT_NOTIFY_LIMIT,
    DEFAULT_REMINDER_HOURS,
    DEFAULT_TRACK_LIMIT,
)
from bus_bot.ports.database import MigrationReport

_ADD_AUTO_BOOK_ENABLED = (
    "ALTER TABLE users ADD COLUMN auto_book_enabled INTEGER NOT NULL DEFAULT 0 CHECK (auto_book_enabled IN (0, 1))"
)
_ADD_AUTO_BOOK_TRACK_LIMIT = (
    f"ALTER TABLE users ADD COLUMN auto_book_track_limit INTEGER NOT NULL DEFAULT {DEFAULT_AUTO_BOOK_TRACK_LIMIT} "
    "CHECK (auto_book_track_limit >= 0)"
)
_ADD_NOTIFY_LIMIT = (
    f"ALTER TABLE users ADD COLUMN notify_limit INTEGER NOT NULL DEFAULT {DEFAULT_NOTIFY_LIMIT} "
    "CHECK (notify_limit >= 0)"
)
_ADD_TRACK_LIMIT = (
    f"ALTER TABLE users ADD COLUMN track_limit INTEGER NOT NULL DEFAULT {DEFAULT_TRACK_LIMIT} CHECK (track_limit >= 0)"
)
_ADD_REMINDER_HOURS = (
    f"ALTER TABLE users ADD COLUMN reminder_hours INTEGER NOT NULL DEFAULT {DEFAULT_REMINDER_HOURS} "
    "CHECK (reminder_hours BETWEEN 1 AND 24)"
)


@dataclass(slots=True)
class MigrationContext:
    timezone: ZoneInfo
    now: datetime
    report: MigrationReport


StepApply = Callable[[aiosqlite.Connection, MigrationContext], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class MigrationStep:
    version: int
    name: str
    apply: StepApply


async def apply_initial_schema(connection: aiosqlite.Connection, context: MigrationContext) -> None:
    if await table_exists(connection, "users") and await column_exists(connection, "users", "notify_data"):
        await connection.execute("ALTER TABLE users RENAME TO legacy_users")
        if await table_exists(connection, "invite_codes"):
            await connection.execute("ALTER TABLE invite_codes RENAME TO legacy_invite_codes")
        if await table_exists(connection, "system"):
            await connection.execute("ALTER TABLE system RENAME TO legacy_system")
    for statement in schema.SCHEMA_STATEMENTS + schema.ACCESS_SCHEMA_STATEMENTS + schema.ATLAS_SCHEMA_STATEMENTS:
        await connection.execute(statement)


async def apply_legacy_import(connection: aiosqlite.Connection, context: MigrationContext) -> None:
    legacy_report = await import_legacy(connection, context.timezone, context.now)
    context.report.imported_users = legacy_report.imported_users
    context.report.imported_notify = legacy_report.imported_notify
    context.report.imported_tracks = legacy_report.imported_tracks
    context.report.imported_searches = legacy_report.imported_searches
    context.report.imported_invites = legacy_report.imported_invites
    context.report.warnings.extend(legacy_report.warnings)


async def apply_access_schema(connection: aiosqlite.Connection, context: MigrationContext) -> None:
    for statement in schema.ACCESS_SCHEMA_STATEMENTS:
        await connection.execute(statement)


async def apply_user_autobook_settings(connection: aiosqlite.Connection, context: MigrationContext) -> None:
    if not await column_exists(connection, "users", "auto_book_enabled"):
        await connection.execute(_ADD_AUTO_BOOK_ENABLED)
    if not await column_exists(connection, "users", "auto_book_track_limit"):
        await connection.execute(_ADD_AUTO_BOOK_TRACK_LIMIT)


async def apply_atlas_autobook(connection: aiosqlite.Connection, context: MigrationContext) -> None:
    if await table_exists(connection, "tracked_rides") and not await column_exists(
        connection, "tracked_rides", "auto_book"
    ):
        await connection.execute("ALTER TABLE tracked_rides RENAME TO tracked_rides_old")
        await connection.execute(schema.tracked_rides_table_sql(retry_columns=False, if_not_exists=False))
        await connection.execute(
            "INSERT INTO tracked_rides (id, user_id, travel_date, city_from, city_to, departure_time, "
            "status, checks_count, last_checked_at, last_free_seats, last_price, auto_book, "
            "created_at, updated_at, found_at) "
            "SELECT id, user_id, travel_date, city_from, city_to, departure_time, status, "
            "checks_count, last_checked_at, last_free_seats, last_price, 0, "
            "created_at, updated_at, found_at FROM tracked_rides_old"
        )
        await connection.execute("DROP TABLE tracked_rides_old")
        for statement in schema.TRACKED_RIDE_INDEX_STATEMENTS:
            await connection.execute(statement)
    for statement in schema.ATLAS_SCHEMA_STATEMENTS:
        await connection.execute(statement)


async def apply_user_action_limits(connection: aiosqlite.Connection, context: MigrationContext) -> None:
    if not await column_exists(connection, "users", "notify_limit"):
        await connection.execute(_ADD_NOTIFY_LIMIT)
    if not await column_exists(connection, "users", "track_limit"):
        await connection.execute(_ADD_TRACK_LIMIT)


async def apply_user_limit_defaults(connection: aiosqlite.Connection, context: MigrationContext) -> None:
    await connection.execute(
        "UPDATE users SET auto_book_track_limit = ? WHERE auto_book_track_limit = 3",
        (DEFAULT_AUTO_BOOK_TRACK_LIMIT,),
    )
    await connection.execute(
        "UPDATE users SET notify_limit = ? WHERE notify_limit = 10",
        (DEFAULT_NOTIFY_LIMIT,),
    )


async def apply_track_retry_and_autobook_cutoff(
    connection: aiosqlite.Connection,
    context: MigrationContext,
) -> None:
    if await table_exists(connection, "tracked_rides"):
        if not await column_exists(connection, "tracked_rides", "retry_at"):
            await connection.execute("ALTER TABLE tracked_rides ADD COLUMN retry_at TEXT")
        if not await column_exists(connection, "tracked_rides", "auto_book_disabled_at"):
            await connection.execute("ALTER TABLE tracked_rides ADD COLUMN auto_book_disabled_at TEXT")


async def apply_departure_reminders(connection: aiosqlite.Connection, context: MigrationContext) -> None:
    if not await column_exists(connection, "users", "reminder_hours"):
        await connection.execute(_ADD_REMINDER_HOURS)
    if await table_exists(connection, "auto_book_orders") and not await column_exists(
        connection, "auto_book_orders", "reminder_sent_at"
    ):
        await connection.execute("ALTER TABLE auto_book_orders ADD COLUMN reminder_sent_at TEXT")
    if await table_exists(connection, "auto_book_orders"):
        await connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_auto_book_reminder "
            "ON auto_book_orders(status, reminder_sent_at, travel_date) "
            "WHERE reminder_sent_at IS NULL"
        )


MIGRATION_STEPS: tuple[MigrationStep, ...] = (
    MigrationStep(1, "initial_schema", apply_initial_schema),
    MigrationStep(2, "legacy_import", apply_legacy_import),
    MigrationStep(3, "access_requests_and_bans", apply_access_schema),
    MigrationStep(4, "user_autobook_settings", apply_user_autobook_settings),
    MigrationStep(5, "atlas_autobook", apply_atlas_autobook),
    MigrationStep(6, "user_action_limits", apply_user_action_limits),
    MigrationStep(7, "user_limit_defaults", apply_user_limit_defaults),
    MigrationStep(8, "track_retry_and_autobook_cutoff", apply_track_retry_and_autobook_cutoff),
    MigrationStep(9, "departure_reminders", apply_departure_reminders),
)
