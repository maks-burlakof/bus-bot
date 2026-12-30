import json
import logging
import shutil
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import aiosqlite

logger = logging.getLogger(__name__)

LATEST_VERSION = 9
_NOW = "strftime('%Y-%m-%dT%H:%M:%fZ','now')"

_SCHEMA_STATEMENTS: tuple[str, ...] = (
    f"""
    CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY,
        chat_id INTEGER NOT NULL,
        username TEXT,
        first_name TEXT,
        last_name TEXT,
        language_code TEXT,
        is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
        role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
        auto_book_enabled INTEGER NOT NULL DEFAULT 0 CHECK (auto_book_enabled IN (0, 1)),
        auto_book_track_limit INTEGER NOT NULL DEFAULT 10 CHECK (auto_book_track_limit >= 0),
        notify_limit INTEGER NOT NULL DEFAULT 50 CHECK (notify_limit >= 0),
        track_limit INTEGER NOT NULL DEFAULT 10 CHECK (track_limit >= 0),
        reminder_hours INTEGER NOT NULL DEFAULT 3 CHECK (reminder_hours BETWEEN 1 AND 24),
        timezone TEXT NOT NULL DEFAULT 'Europe/Minsk',
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        updated_at TEXT NOT NULL DEFAULT ({_NOW}),
        last_seen_at TEXT
    ) STRICT
    """,
    "CREATE INDEX IF NOT EXISTS idx_users_chat_id ON users(chat_id)",
    "CREATE INDEX IF NOT EXISTS idx_users_active ON users(is_active)",
    f"""
    CREATE TABLE IF NOT EXISTS notify_subscriptions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        travel_date TEXT NOT NULL CHECK (
            travel_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
        ),
        status TEXT NOT NULL DEFAULT 'active'
            CHECK (status IN ('active', 'notified', 'cancelled', 'expired')),
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        notified_at TEXT
    ) STRICT
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_notify_active "
    "ON notify_subscriptions(user_id, travel_date) WHERE status = 'active'",
    "CREATE INDEX IF NOT EXISTS idx_notify_user_status ON notify_subscriptions(user_id, status, travel_date)",
    "CREATE INDEX IF NOT EXISTS idx_notify_due ON notify_subscriptions(travel_date) WHERE status = 'active'",
    f"""
    CREATE TABLE IF NOT EXISTS tracked_rides (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        travel_date TEXT NOT NULL CHECK (
            travel_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
        ),
        city_from TEXT NOT NULL,
        city_to TEXT NOT NULL,
        departure_time TEXT NOT NULL CHECK (
            departure_time GLOB '[0-9][0-9]:[0-9][0-9]'
        ),
        status TEXT NOT NULL DEFAULT 'active'
            CHECK (status IN ('active', 'found', 'booked', 'expired', 'cancelled')),
        checks_count INTEGER NOT NULL DEFAULT 0 CHECK (checks_count >= 0),
        last_checked_at TEXT,
        last_free_seats INTEGER CHECK (last_free_seats IS NULL OR last_free_seats >= 0),
        last_price INTEGER CHECK (last_price IS NULL OR last_price >= 0),
        auto_book INTEGER NOT NULL DEFAULT 0 CHECK (auto_book IN (0, 1)),
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        updated_at TEXT NOT NULL DEFAULT ({_NOW}),
        found_at TEXT,
        retry_at TEXT,
        auto_book_disabled_at TEXT,
        CHECK (city_from <> city_to)
    ) STRICT
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_track_active "
    "ON tracked_rides(user_id, travel_date, city_from, city_to, departure_time) "
    "WHERE status = 'active'",
    "CREATE INDEX IF NOT EXISTS idx_track_user_status ON tracked_rides(user_id, status, travel_date)",
    "CREATE INDEX IF NOT EXISTS idx_track_active_due ON tracked_rides(travel_date) WHERE status = 'active'",
    f"""
    CREATE TABLE IF NOT EXISTS search_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        travel_date TEXT NOT NULL CHECK (
            travel_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
        ),
        city_from TEXT NOT NULL,
        city_to TEXT NOT NULL,
        use_count INTEGER NOT NULL DEFAULT 1 CHECK (use_count > 0),
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        last_used_at TEXT NOT NULL DEFAULT ({_NOW}),
        UNIQUE(user_id, travel_date, city_from, city_to),
        CHECK (city_from <> city_to)
    ) STRICT
    """,
    "CREATE INDEX IF NOT EXISTS idx_search_history_user ON search_history(user_id, last_used_at DESC)",
    f"""
    CREATE TABLE IF NOT EXISTS favorite_routes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        city_from TEXT NOT NULL,
        city_to TEXT NOT NULL,
        label TEXT,
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        UNIQUE(user_id, city_from, city_to),
        CHECK (city_from <> city_to)
    ) STRICT
    """,
    f"""
    CREATE TABLE IF NOT EXISTS invite_codes (
        code TEXT PRIMARY KEY,
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        created_by INTEGER REFERENCES users(user_id) ON DELETE SET NULL,
        used_by INTEGER REFERENCES users(user_id) ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED,
        used_at TEXT,
        revoked_at TEXT,
        CHECK (length(code) BETWEEN 8 AND 64)
    ) STRICT
    """,
    "CREATE INDEX IF NOT EXISTS idx_invite_codes_available "
    "ON invite_codes(code) WHERE used_at IS NULL AND revoked_at IS NULL",
    f"""
    CREATE TABLE IF NOT EXISTS system_state (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at TEXT NOT NULL DEFAULT ({_NOW})
    ) STRICT
    """,
    f"""
    CREATE TABLE IF NOT EXISTS feedback_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        text TEXT NOT NULL CHECK (length(text) > 0),
        status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'sent', 'failed')),
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        forwarded_at TEXT
    ) STRICT
    """,
    "CREATE INDEX IF NOT EXISTS idx_feedback_status ON feedback_messages(status, created_at)",
    f"""
    CREATE TABLE IF NOT EXISTS announcements (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        text TEXT NOT NULL CHECK (length(text) > 0),
        created_by INTEGER REFERENCES users(user_id) ON DELETE SET NULL,
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        sent_count INTEGER NOT NULL DEFAULT 0 CHECK (sent_count >= 0),
        failed_count INTEGER NOT NULL DEFAULT 0 CHECK (failed_count >= 0)
    ) STRICT
    """,
)

_ACCESS_SCHEMA_STATEMENTS: tuple[str, ...] = (
    f"""
    CREATE TABLE IF NOT EXISTS access_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        status TEXT NOT NULL DEFAULT 'pending'
            CHECK (status IN ('pending', 'approved', 'rejected', 'banned')),
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        decided_at TEXT,
        decided_by INTEGER
    ) STRICT
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_access_pending ON access_requests(user_id) WHERE status = 'pending'",
    "CREATE INDEX IF NOT EXISTS idx_access_status ON access_requests(status, created_at)",
    f"""
    CREATE TABLE IF NOT EXISTS banned_users (
        user_id INTEGER PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
        banned_at TEXT NOT NULL DEFAULT ({_NOW}),
        banned_by INTEGER
    ) STRICT
    """,
)

_ATLAS_SCHEMA_STATEMENTS: tuple[str, ...] = (
    f"""
    CREATE TABLE IF NOT EXISTS atlas_accounts (
        user_id INTEGER PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
        phone TEXT NOT NULL,
        atlas_user_id INTEGER,
        refresh_token TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'expired')),
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        updated_at TEXT NOT NULL DEFAULT ({_NOW}),
        verified_at TEXT
    ) STRICT
    """,
    f"""
    CREATE TABLE IF NOT EXISTS passenger_profiles (
        user_id INTEGER PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
        first_name TEXT NOT NULL CHECK (length(first_name) > 0),
        last_name TEXT NOT NULL CHECK (length(last_name) > 0),
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        updated_at TEXT NOT NULL DEFAULT ({_NOW})
    ) STRICT
    """,
    f"""
    CREATE TABLE IF NOT EXISTS auto_book_orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        track_id INTEGER,
        atlas_order_id TEXT NOT NULL,
        ride_id TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('booked', 'cancelled', 'failed')),
        city_from TEXT NOT NULL,
        city_to TEXT NOT NULL,
        travel_date TEXT,
        departure_time TEXT,
        passenger_name TEXT NOT NULL,
        pickup_stop TEXT NOT NULL,
        discharge_stop TEXT NOT NULL,
        price INTEGER NOT NULL DEFAULT 0,
        ticket_number TEXT,
        error TEXT,
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        updated_at TEXT NOT NULL DEFAULT ({_NOW}),
        reminder_sent_at TEXT
    ) STRICT
    """,
    "CREATE INDEX IF NOT EXISTS idx_auto_book_orders_user ON auto_book_orders(user_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_auto_book_orders_track ON auto_book_orders(track_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_auto_book_order ON auto_book_orders(atlas_order_id)",
    "CREATE INDEX IF NOT EXISTS idx_auto_book_reminder "
    "ON auto_book_orders(status, reminder_sent_at, travel_date) WHERE reminder_sent_at IS NULL",
)


@dataclass(slots=True)
class MigrationReport:
    applied: list[int] = field(default_factory=list)
    imported_users: int = 0
    imported_notify: int = 0
    imported_tracks: int = 0
    imported_searches: int = 0
    imported_invites: int = 0
    warnings: list[str] = field(default_factory=list)
    backup_path: Path | None = None


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _legacy_timestamp(value: Any, timezone: ZoneInfo) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone)
    return _iso(parsed)


def _has_tables(path: Path) -> bool:
    if not path.exists() or path.stat().st_size == 0:
        return False
    connection = sqlite3.connect(path)
    try:
        row = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' LIMIT 1"
        ).fetchone()
        return row is not None
    finally:
        connection.close()


async def _table_exists(connection: aiosqlite.Connection, name: str) -> bool:
    cursor = await connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (name,),
    )
    row = await cursor.fetchone()
    await cursor.close()
    return row is not None


async def _column_exists(connection: aiosqlite.Connection, table: str, column: str) -> bool:
    cursor = await connection.execute(f"PRAGMA table_info({table})")
    rows = await cursor.fetchall()
    await cursor.close()
    return any(str(row[1]) == column for row in rows)


async def _apply_schema(connection: aiosqlite.Connection) -> None:
    if await _table_exists(connection, "users") and await _column_exists(connection, "users", "notify_data"):
        await connection.execute("ALTER TABLE users RENAME TO legacy_users")
        if await _table_exists(connection, "invite_codes"):
            await connection.execute("ALTER TABLE invite_codes RENAME TO legacy_invite_codes")
        if await _table_exists(connection, "system"):
            await connection.execute("ALTER TABLE system RENAME TO legacy_system")
    for statement in _SCHEMA_STATEMENTS + _ACCESS_SCHEMA_STATEMENTS + _ATLAS_SCHEMA_STATEMENTS:
        await connection.execute(statement)


def _load_json_list(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    if not isinstance(raw, str):
        return []
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, list):
        return []
    return [item for item in parsed if isinstance(item, dict)]


async def _import_legacy(
    connection: aiosqlite.Connection,
    timezone: ZoneInfo,
    now: datetime,
) -> MigrationReport:
    report = MigrationReport()
    if not await _table_exists(connection, "legacy_users"):
        return report

    stamp = _iso(now)
    cursor = await connection.execute(
        "SELECT user_id, username, chat_id, is_active, level, notify_data, track_data, parse_data FROM legacy_users"
    )
    users = await cursor.fetchall()
    await cursor.close()

    for row in users:
        user_id = int(row[0])
        username = row[1] if row[1] else None
        chat_id = int(row[2]) if row[2] is not None else user_id
        is_active = 1 if int(row[3] or 0) else 0
        role = "admin" if int(row[4] or 1) == 2 else "user"
        await connection.execute(
            "INSERT OR IGNORE INTO users (user_id, chat_id, username, is_active, role, timezone, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, chat_id, username, is_active, role, str(timezone), stamp, stamp),
        )
        report.imported_users += 1

        for item in _load_json_list(row[5]):
            raw_date = item.get("date")
            try:
                travel_date = date.fromisoformat(str(raw_date))
            except TypeError, ValueError:
                report.warnings.append(f"notify date skipped for user {user_id}")
                continue
            cursor = await connection.execute(
                "INSERT OR IGNORE INTO notify_subscriptions "
                "(user_id, travel_date, status, created_at) VALUES (?, ?, 'active', ?)",
                (user_id, travel_date.isoformat(), stamp),
            )
            if cursor.rowcount:
                report.imported_notify += 1
            await cursor.close()

        for item in _load_json_list(row[6]):
            try:
                travel_date = date.fromisoformat(str(item.get("date")))
                departure = time.fromisoformat(str(item.get("time"))[:5])
                city_from = str(item["from"])
                city_to = str(item["to"])
            except KeyError, TypeError, ValueError:
                report.warnings.append(f"track skipped for user {user_id}")
                continue
            status = "active" if int(item.get("is_active") or 0) else "expired"
            checks = int(item.get("passed") or 0)
            cursor = await connection.execute(
                "INSERT OR IGNORE INTO tracked_rides "
                "(user_id, travel_date, city_from, city_to, departure_time, status, checks_count, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    user_id,
                    travel_date.isoformat(),
                    city_from,
                    city_to,
                    departure.strftime("%H:%M"),
                    status,
                    checks,
                    stamp,
                    stamp,
                ),
            )
            if cursor.rowcount:
                report.imported_tracks += 1
            await cursor.close()

        for item in _load_json_list(row[7]):
            try:
                travel_date = date.fromisoformat(str(item.get("date")))
                city_from = str(item["from"])
                city_to = str(item["to"])
            except KeyError, TypeError, ValueError:
                report.warnings.append(f"search skipped for user {user_id}")
                continue
            cursor = await connection.execute(
                "INSERT OR IGNORE INTO search_history "
                "(user_id, travel_date, city_from, city_to, use_count, created_at, last_used_at) "
                "VALUES (?, ?, ?, ?, 1, ?, ?)",
                (user_id, travel_date.isoformat(), city_from, city_to, stamp, stamp),
            )
            if cursor.rowcount:
                report.imported_searches += 1
            await cursor.close()

    if await _table_exists(connection, "legacy_invite_codes"):
        cursor = await connection.execute("SELECT code FROM legacy_invite_codes")
        codes = await cursor.fetchall()
        await cursor.close()
        for (code,) in codes:
            if not code:
                continue
            cursor = await connection.execute(
                "INSERT OR IGNORE INTO invite_codes (code, created_at) VALUES (?, ?)",
                (str(code), stamp),
            )
            if cursor.rowcount:
                report.imported_invites += 1
            await cursor.close()

    if await _table_exists(connection, "legacy_system"):
        cursor = await connection.execute("SELECT * FROM legacy_system LIMIT 1")
        system_row = await cursor.fetchone()
        await cursor.close()
        if system_row is not None:
            columns = (
                "start_time",
                "exception_time",
                "reminder_track_time",
                "reminder_track_execution_time",
                "reminder_notify_time",
            )
            for index, column in enumerate(columns, start=1):
                value = system_row[index]
                if column == "reminder_track_execution_time":
                    text = str(value) if value is not None else "0"
                else:
                    converted = _legacy_timestamp(value, timezone)
                    if converted is None:
                        continue
                    text = converted
                await connection.execute(
                    "INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                    (column, text, stamp),
                )

    for table in ("legacy_users", "legacy_invite_codes", "legacy_system"):
        if await _table_exists(connection, table):
            await connection.execute(f"DROP TABLE {table}")

    return report


async def run_migrations(path: Path, timezone_name: str = "Europe/Minsk") -> MigrationReport:
    path.parent.mkdir(parents=True, exist_ok=True)
    timezone = ZoneInfo(timezone_name)
    report = MigrationReport()
    if _has_tables(path):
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

        if current < 1:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                await _apply_schema(connection)
                await connection.execute(
                    "INSERT INTO schema_migrations (version, name, applied_at) VALUES (1, ?, ?)",
                    ("initial_schema", _iso(datetime.now(UTC))),
                )
                await connection.commit()
            except BaseException:
                await connection.rollback()
                raise
            report.applied.append(1)

        if current < 2:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                now = datetime.now(UTC)
                legacy_report = await _import_legacy(connection, timezone, now)
                report.imported_users = legacy_report.imported_users
                report.imported_notify = legacy_report.imported_notify
                report.imported_tracks = legacy_report.imported_tracks
                report.imported_searches = legacy_report.imported_searches
                report.imported_invites = legacy_report.imported_invites
                report.warnings.extend(legacy_report.warnings)
                await connection.execute(
                    "INSERT INTO schema_migrations (version, name, applied_at) VALUES (2, ?, ?)",
                    ("legacy_import", _iso(now)),
                )
                await connection.commit()
            except BaseException:
                await connection.rollback()
                raise
            report.applied.append(2)

        if current < 3:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                now = datetime.now(UTC)
                for statement in _ACCESS_SCHEMA_STATEMENTS:
                    await connection.execute(statement)
                await connection.execute(
                    "INSERT INTO schema_migrations (version, name, applied_at) VALUES (3, ?, ?)",
                    ("access_requests_and_bans", _iso(now)),
                )
                await connection.commit()
            except BaseException:
                await connection.rollback()
                raise
            report.applied.append(3)

        if current < 4:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                now = datetime.now(UTC)
                if not await _column_exists(connection, "users", "auto_book_enabled"):
                    await connection.execute(
                        "ALTER TABLE users ADD COLUMN auto_book_enabled INTEGER NOT NULL DEFAULT 0 "
                        "CHECK (auto_book_enabled IN (0, 1))"
                    )
                if not await _column_exists(connection, "users", "auto_book_track_limit"):
                    await connection.execute(
                        "ALTER TABLE users ADD COLUMN auto_book_track_limit INTEGER NOT NULL DEFAULT 10 "
                        "CHECK (auto_book_track_limit >= 0)"
                    )
                await connection.execute(
                    "INSERT INTO schema_migrations (version, name, applied_at) VALUES (4, ?, ?)",
                    ("user_autobook_settings", _iso(now)),
                )
                await connection.commit()
            except BaseException:
                await connection.rollback()
                raise
            report.applied.append(4)

        if current < 5:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                now = datetime.now(UTC)
                if await _table_exists(connection, "tracked_rides") and not await _column_exists(
                    connection, "tracked_rides", "auto_book"
                ):
                    await connection.execute("ALTER TABLE tracked_rides RENAME TO tracked_rides_old")
                    await connection.execute(
                        f"""
                        CREATE TABLE tracked_rides (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                            travel_date TEXT NOT NULL CHECK (
                                travel_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
                            ),
                            city_from TEXT NOT NULL,
                            city_to TEXT NOT NULL,
                            departure_time TEXT NOT NULL CHECK (
                                departure_time GLOB '[0-9][0-9]:[0-9][0-9]'
                            ),
                            status TEXT NOT NULL DEFAULT 'active'
                                CHECK (status IN ('active', 'found', 'booked', 'expired', 'cancelled')),
                            checks_count INTEGER NOT NULL DEFAULT 0 CHECK (checks_count >= 0),
                            last_checked_at TEXT,
                            last_free_seats INTEGER CHECK (last_free_seats IS NULL OR last_free_seats >= 0),
                            last_price INTEGER CHECK (last_price IS NULL OR last_price >= 0),
                            auto_book INTEGER NOT NULL DEFAULT 0 CHECK (auto_book IN (0, 1)),
                            created_at TEXT NOT NULL DEFAULT ({_NOW}),
                            updated_at TEXT NOT NULL DEFAULT ({_NOW}),
                            found_at TEXT,
                            CHECK (city_from <> city_to)
                        ) STRICT
                        """
                    )
                    await connection.execute(
                        "INSERT INTO tracked_rides (id, user_id, travel_date, city_from, city_to, departure_time, "
                        "status, checks_count, last_checked_at, last_free_seats, last_price, auto_book, "
                        "created_at, updated_at, found_at) "
                        "SELECT id, user_id, travel_date, city_from, city_to, departure_time, status, "
                        "checks_count, last_checked_at, last_free_seats, last_price, 0, "
                        "created_at, updated_at, found_at FROM tracked_rides_old"
                    )
                    await connection.execute("DROP TABLE tracked_rides_old")
                    await connection.execute(
                        "CREATE UNIQUE INDEX IF NOT EXISTS uq_track_active "
                        "ON tracked_rides(user_id, travel_date, city_from, city_to, departure_time) "
                        "WHERE status = 'active'"
                    )
                    await connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_track_user_status "
                        "ON tracked_rides(user_id, status, travel_date)"
                    )
                    await connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_track_active_due "
                        "ON tracked_rides(travel_date) WHERE status = 'active'"
                    )
                for statement in _ATLAS_SCHEMA_STATEMENTS:
                    await connection.execute(statement)
                await connection.execute(
                    "INSERT INTO schema_migrations (version, name, applied_at) VALUES (5, ?, ?)",
                    ("atlas_autobook", _iso(now)),
                )
                await connection.commit()
            except BaseException:
                await connection.rollback()
                raise
            report.applied.append(5)

        if current < 6:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                now = datetime.now(UTC)
                if not await _column_exists(connection, "users", "notify_limit"):
                    await connection.execute(
                        "ALTER TABLE users ADD COLUMN notify_limit INTEGER NOT NULL DEFAULT 50 "
                        "CHECK (notify_limit >= 0)"
                    )
                if not await _column_exists(connection, "users", "track_limit"):
                    await connection.execute(
                        "ALTER TABLE users ADD COLUMN track_limit INTEGER NOT NULL DEFAULT 10 CHECK (track_limit >= 0)"
                    )
                await connection.execute(
                    "INSERT INTO schema_migrations (version, name, applied_at) VALUES (6, ?, ?)",
                    ("user_action_limits", _iso(now)),
                )
                await connection.commit()
            except BaseException:
                await connection.rollback()
                raise
            report.applied.append(6)

        if current < 7:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                now = datetime.now(UTC)
                await connection.execute("UPDATE users SET auto_book_track_limit = 10 WHERE auto_book_track_limit = 3")
                await connection.execute("UPDATE users SET notify_limit = 50 WHERE notify_limit = 10")
                await connection.execute(
                    "INSERT INTO schema_migrations (version, name, applied_at) VALUES (7, ?, ?)",
                    ("user_limit_defaults", _iso(now)),
                )
                await connection.commit()
            except BaseException:
                await connection.rollback()
                raise
            report.applied.append(7)

        if current < 8:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                now = datetime.now(UTC)
                if await _table_exists(connection, "tracked_rides"):
                    if not await _column_exists(connection, "tracked_rides", "retry_at"):
                        await connection.execute("ALTER TABLE tracked_rides ADD COLUMN retry_at TEXT")
                    if not await _column_exists(connection, "tracked_rides", "auto_book_disabled_at"):
                        await connection.execute("ALTER TABLE tracked_rides ADD COLUMN auto_book_disabled_at TEXT")
                await connection.execute(
                    "INSERT INTO schema_migrations (version, name, applied_at) VALUES (8, ?, ?)",
                    ("track_retry_and_autobook_cutoff", _iso(now)),
                )
                await connection.commit()
            except BaseException:
                await connection.rollback()
                raise
            report.applied.append(8)

        if current < 9:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                now = datetime.now(UTC)
                if not await _column_exists(connection, "users", "reminder_hours"):
                    await connection.execute(
                        "ALTER TABLE users ADD COLUMN reminder_hours INTEGER NOT NULL DEFAULT 3 "
                        "CHECK (reminder_hours BETWEEN 1 AND 24)"
                    )
                if await _table_exists(connection, "auto_book_orders") and not await _column_exists(
                    connection, "auto_book_orders", "reminder_sent_at"
                ):
                    await connection.execute("ALTER TABLE auto_book_orders ADD COLUMN reminder_sent_at TEXT")
                if await _table_exists(connection, "auto_book_orders"):
                    await connection.execute(
                        "CREATE INDEX IF NOT EXISTS idx_auto_book_reminder "
                        "ON auto_book_orders(status, reminder_sent_at, travel_date) "
                        "WHERE reminder_sent_at IS NULL"
                    )
                await connection.execute(
                    "INSERT INTO schema_migrations (version, name, applied_at) VALUES (9, ?, ?)",
                    ("departure_reminders", _iso(now)),
                )
                await connection.commit()
            except BaseException:
                await connection.rollback()
                raise
            report.applied.append(9)

        await connection.execute(f"PRAGMA user_version = {LATEST_VERSION}")
    finally:
        await connection.close()
    return report
