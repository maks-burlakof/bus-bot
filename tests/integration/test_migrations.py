from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from bus_bot.adapters.db.migrations import run_migrations

LEGACY_SCHEMA = """
CREATE TABLE users (
    "user_id" INTEGER PRIMARY KEY NOT NULL UNIQUE,
    "username" TEXT,
    "chat_id" INTEGER NOT NULL,
    "is_active" BOOLEAN NOT NULL CHECK ("is_active" IN (0, 1)),
    "level" INT NOT NULL CHECK ("level" IN (1, 2)),
    "notify_data" JSON,
    "track_data" JSON,
    "parse_data" JSON
);
CREATE TABLE invite_codes ("code" TEXT NOT NULL);
CREATE TABLE system (
    "id" INTEGER NOT NULL UNIQUE DEFAULT 0,
    "start_time" TEXT NOT NULL DEFAULT '2023-12-20 21:10:55',
    "exception_time" TEXT NOT NULL DEFAULT '2023-12-20 21:10:55',
    "reminder_track_time" TEXT NOT NULL DEFAULT '2023-12-20 21:10:55',
    "reminder_track_execution_time" TEXT NOT NULL DEFAULT '0',
    "reminder_notify_time" TEXT NOT NULL DEFAULT '2023-12-20 21:10:55',
    "logs_clear_time" TEXT NOT NULL DEFAULT '2023-12-20 21:10:55'
);
INSERT INTO system DEFAULT VALUES;
"""


def _create_legacy_db(path: Path) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.executescript(LEGACY_SCHEMA)
        notify = json.dumps([{"date": "2027-01-01"}], ensure_ascii=False)
        tracks = json.dumps(
            [
                {
                    "date": "2027-01-02",
                    "from": "Витебск",
                    "to": "Минск",
                    "time": "04:30",
                    "passed": 3,
                    "is_active": 1,
                },
                {
                    "date": "2026-01-01",
                    "from": "Минск",
                    "to": "Витебск",
                    "time": "06:00",
                    "passed": 0,
                    "is_active": 0,
                },
            ],
            ensure_ascii=False,
        )
        searches = json.dumps(
            [{"date": "2026-06-01", "from": "Витебск", "to": "Минск"}],
            ensure_ascii=False,
        )
        connection.execute(
            "INSERT INTO users VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (1001, "tester", 1001, 1, 1, notify, tracks, searches),
        )
        connection.execute(
            "INSERT INTO users VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (1002, None, 1002, 0, 2, "[]", "[]", "not-json"),
        )
        connection.execute("INSERT INTO invite_codes VALUES ('LEGACYCODE123')")
        connection.execute(
            "UPDATE system SET start_time = ?, reminder_track_time = ?, reminder_track_execution_time = ? WHERE id = 0",
            ("2025-10-20 02:00:02", "2025-10-20 02:00:02", "1.5"),
        )
        connection.commit()
    finally:
        connection.close()


async def test_fresh_database_migration(tmp_path: Path) -> None:
    path = tmp_path / "fresh.db"
    report = await run_migrations(path)
    assert report.applied == [1, 2, 3, 4, 5, 6, 7, 8, 9]
    assert report.imported_users == 0
    connection = sqlite3.connect(path)
    try:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert {
            "users",
            "notify_subscriptions",
            "tracked_rides",
            "search_history",
            "favorite_routes",
            "invite_codes",
            "access_requests",
            "banned_users",
            "system_state",
            "feedback_messages",
            "announcements",
            "atlas_accounts",
            "passenger_profiles",
            "auto_book_orders",
            "schema_migrations",
        } <= tables
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 9
        columns = {row[1] for row in connection.execute("PRAGMA table_info(users)")}
        assert {"auto_book_enabled", "auto_book_track_limit", "notify_limit", "track_limit"} <= columns
        track_columns = {row[1] for row in connection.execute("PRAGMA table_info(tracked_rides)")}
        assert {"retry_at", "auto_book_disabled_at"} <= track_columns
        defaults = {row[1]: row[4] for row in connection.execute("PRAGMA table_info(users)")}
        assert defaults["auto_book_enabled"] == "0"
        assert defaults["auto_book_track_limit"] == "10"
        assert defaults["notify_limit"] == "50"
        assert defaults["track_limit"] == "10"
    finally:
        connection.close()

    second = await run_migrations(path)
    assert second.applied == []


async def test_legacy_database_import(tmp_path: Path) -> None:
    path = tmp_path / "legacy.db"
    _create_legacy_db(path)
    report = await run_migrations(path, "Europe/Minsk")
    assert report.applied == [1, 2, 3, 4, 5, 6, 7, 8, 9]
    assert report.backup_path is not None and report.backup_path.exists()
    assert report.imported_users == 2
    assert report.imported_notify == 1
    assert report.imported_tracks == 2
    assert report.imported_searches == 1
    assert report.imported_invites == 1

    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        users = connection.execute("SELECT * FROM users ORDER BY user_id").fetchall()
        assert len(users) == 2
        assert users[0]["role"] == "user"
        assert users[1]["role"] == "admin"
        assert users[0]["username"] == "tester"
        assert users[1]["username"] is None
        assert users[0]["auto_book_enabled"] == 0
        assert users[0]["auto_book_track_limit"] == 10
        assert users[1]["auto_book_enabled"] == 0
        assert users[1]["auto_book_track_limit"] == 10
        assert users[0]["notify_limit"] == 50
        assert users[0]["track_limit"] == 10
        assert users[1]["notify_limit"] == 50
        assert users[1]["track_limit"] == 10

        notify = connection.execute("SELECT * FROM notify_subscriptions").fetchall()
        assert len(notify) == 1
        assert notify[0]["travel_date"] == "2027-01-01"
        assert notify[0]["status"] == "active"

        tracks = connection.execute("SELECT * FROM tracked_rides ORDER BY travel_date").fetchall()
        assert len(tracks) == 2
        assert tracks[0]["status"] == "expired"
        assert tracks[1]["status"] == "active"
        assert tracks[1]["checks_count"] == 3

        searches = connection.execute("SELECT * FROM search_history").fetchall()
        assert len(searches) == 1
        assert searches[0]["use_count"] == 1

        invites = connection.execute("SELECT * FROM invite_codes").fetchall()
        assert len(invites) == 1
        assert invites[0]["code"] == "LEGACYCODE123"

        system = {row["key"]: row["value"] for row in connection.execute("SELECT key, value FROM system_state")}
        assert system["start_time"] == "2025-10-19T23:00:02.000Z"
        assert system["reminder_track_execution_time"] == "1.5"
        assert connection.execute("SELECT name FROM sqlite_master WHERE name = 'legacy_users'").fetchone() is None
    finally:
        connection.close()


async def test_legacy_invalid_rows_and_missing_system(tmp_path: Path) -> None:
    path = tmp_path / "legacy_bad.db"
    connection = sqlite3.connect(path)
    try:
        connection.executescript(LEGACY_SCHEMA.replace("INSERT INTO system DEFAULT VALUES;", ""))
        connection.execute(
            "INSERT INTO users VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                3003,
                "bad",
                3003,
                1,
                1,
                json.dumps([{"date": "bad"}]),
                json.dumps([{"date": "bad"}]),
                json.dumps([{"from": "Витебск"}]),
            ),
        )
        connection.commit()
    finally:
        connection.close()
    report = await run_migrations(path, "Europe/Minsk")
    assert report.imported_users == 1
    assert report.imported_notify == 0
    assert report.imported_tracks == 0
    assert report.imported_searches == 0
    assert report.warnings
    connection = sqlite3.connect(path)
    try:
        assert connection.execute("SELECT COUNT(*) FROM system_state").fetchone()[0] == 0
    finally:
        connection.close()


async def test_v3_database_gets_autobook_columns(tmp_path: Path) -> None:
    path = tmp_path / "v3.db"
    connection = sqlite3.connect(path)
    try:
        connection.executescript(
            """
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            ) STRICT;
            INSERT INTO schema_migrations VALUES (1, 'initial_schema', '2026-01-01T00:00:00Z');
            INSERT INTO schema_migrations VALUES (2, 'legacy_import', '2026-01-01T00:00:00Z');
            INSERT INTO schema_migrations VALUES (3, 'access_requests_and_bans', '2026-01-01T00:00:00Z');
            CREATE TABLE users (
                user_id INTEGER PRIMARY KEY,
                chat_id INTEGER NOT NULL,
                username TEXT,
                first_name TEXT,
                last_name TEXT,
                language_code TEXT,
                is_active INTEGER NOT NULL DEFAULT 1,
                role TEXT NOT NULL DEFAULT 'user',
                timezone TEXT NOT NULL DEFAULT 'Europe/Minsk',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_seen_at TEXT
            ) STRICT;
            INSERT INTO users (user_id, chat_id, created_at, updated_at)
            VALUES (1001, 1001, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            """
        )
        connection.commit()
    finally:
        connection.close()
    report = await run_migrations(path)
    assert report.applied == [4, 5, 6, 7, 8, 9]
    connection = sqlite3.connect(path)
    try:
        row = connection.execute(
            "SELECT auto_book_enabled, auto_book_track_limit, notify_limit, track_limit FROM users WHERE user_id = 1001"
        ).fetchone()
        assert row == (0, 10, 50, 10)
    finally:
        connection.close()


async def test_v4_database_migrates_tracked_rides_for_autobook(tmp_path: Path) -> None:
    path = tmp_path / "v4.db"
    connection = sqlite3.connect(path)
    try:
        connection.executescript(
            """
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            ) STRICT;
            INSERT INTO schema_migrations VALUES (1, 'initial_schema', '2026-01-01T00:00:00Z');
            INSERT INTO schema_migrations VALUES (2, 'legacy_import', '2026-01-01T00:00:00Z');
            INSERT INTO schema_migrations VALUES (3, 'access_requests_and_bans', '2026-01-01T00:00:00Z');
            INSERT INTO schema_migrations VALUES (4, 'user_autobook_settings', '2026-01-01T00:00:00Z');
            CREATE TABLE users (
                user_id INTEGER PRIMARY KEY,
                chat_id INTEGER NOT NULL,
                username TEXT,
                first_name TEXT,
                last_name TEXT,
                language_code TEXT,
                is_active INTEGER NOT NULL DEFAULT 1,
                role TEXT NOT NULL DEFAULT 'user',
                auto_book_enabled INTEGER NOT NULL DEFAULT 0,
                auto_book_track_limit INTEGER NOT NULL DEFAULT 3,
                timezone TEXT NOT NULL DEFAULT 'Europe/Minsk',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_seen_at TEXT
            ) STRICT;
            INSERT INTO users (user_id, chat_id, created_at, updated_at)
            VALUES (1001, 1001, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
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
                    CHECK (status IN ('active', 'found', 'expired', 'cancelled')),
                checks_count INTEGER NOT NULL DEFAULT 0 CHECK (checks_count >= 0),
                last_checked_at TEXT,
                last_free_seats INTEGER CHECK (last_free_seats IS NULL OR last_free_seats >= 0),
                last_price INTEGER CHECK (last_price IS NULL OR last_price >= 0),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                found_at TEXT,
                CHECK (city_from <> city_to)
            ) STRICT;
            CREATE UNIQUE INDEX uq_track_active
            ON tracked_rides(user_id, travel_date, city_from, city_to, departure_time)
            WHERE status = 'active';
            CREATE INDEX idx_track_user_status ON tracked_rides(user_id, status, travel_date);
            CREATE INDEX idx_track_active_due ON tracked_rides(travel_date) WHERE status = 'active';
            INSERT INTO tracked_rides (user_id, travel_date, city_from, city_to, departure_time,
                status, created_at, updated_at)
            VALUES (1001, '2027-01-06', 'Шумилино', 'Минск', '06:52', 'active',
                '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            """
        )
        connection.commit()
    finally:
        connection.close()

    report = await run_migrations(path)
    assert report.applied == [5, 6, 7, 8, 9]
    connection = sqlite3.connect(path)
    try:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(tracked_rides)")}
        assert "auto_book" in columns
        row = connection.execute("SELECT status, auto_book, city_from FROM tracked_rides WHERE id = 1").fetchone()
        assert row == ("active", 0, "Шумилино")
        connection.execute("UPDATE tracked_rides SET status = 'booked', auto_book = 1 WHERE id = 1")
        row = connection.execute("SELECT status, auto_book FROM tracked_rides WHERE id = 1").fetchone()
        assert row == ("booked", 1)
        user_row = connection.execute(
            "SELECT auto_book_track_limit, notify_limit, track_limit FROM users WHERE user_id = 1001"
        ).fetchone()
        assert user_row == (10, 50, 10)
        tables = {item[0] for item in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert {"atlas_accounts", "passenger_profiles", "auto_book_orders"} <= tables
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 9
    finally:
        connection.close()


async def test_v6_database_gets_new_default_limits(tmp_path: Path) -> None:
    path = tmp_path / "v6.db"
    connection = sqlite3.connect(path)
    try:
        connection.executescript(
            """
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            ) STRICT;
            INSERT INTO schema_migrations VALUES (1, 'initial_schema', '2026-01-01T00:00:00Z');
            INSERT INTO schema_migrations VALUES (2, 'legacy_import', '2026-01-01T00:00:00Z');
            INSERT INTO schema_migrations VALUES (3, 'access_requests_and_bans', '2026-01-01T00:00:00Z');
            INSERT INTO schema_migrations VALUES (4, 'user_autobook_settings', '2026-01-01T00:00:00Z');
            INSERT INTO schema_migrations VALUES (5, 'atlas_autobook', '2026-01-01T00:00:00Z');
            INSERT INTO schema_migrations VALUES (6, 'user_action_limits', '2026-01-01T00:00:00Z');
            CREATE TABLE users (
                user_id INTEGER PRIMARY KEY,
                auto_book_track_limit INTEGER NOT NULL DEFAULT 3,
                notify_limit INTEGER NOT NULL DEFAULT 10,
                track_limit INTEGER NOT NULL DEFAULT 10
            ) STRICT;
            INSERT INTO users VALUES (1001, 3, 10, 10);
            INSERT INTO users VALUES (1002, 5, 7, 4);
            """
        )
        connection.commit()
    finally:
        connection.close()

    report = await run_migrations(path)
    assert report.applied == [7, 8, 9]
    connection = sqlite3.connect(path)
    try:
        rows = connection.execute(
            "SELECT user_id, auto_book_track_limit, notify_limit, track_limit FROM users ORDER BY user_id"
        ).fetchall()
        assert rows == [(1001, 10, 50, 10), (1002, 5, 7, 4)]
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 9
    finally:
        connection.close()


async def test_v7_database_gets_track_retry_columns(tmp_path: Path) -> None:
    path = tmp_path / "v7.db"
    connection = sqlite3.connect(path)
    try:
        connection.executescript(
            """
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            ) STRICT;
            INSERT INTO schema_migrations VALUES (1, 'initial_schema', '2026-01-01T00:00:00Z');
            INSERT INTO schema_migrations VALUES (2, 'legacy_import', '2026-01-01T00:00:00Z');
            INSERT INTO schema_migrations VALUES (3, 'access_requests_and_bans', '2026-01-01T00:00:00Z');
            INSERT INTO schema_migrations VALUES (4, 'user_autobook_settings', '2026-01-01T00:00:00Z');
            INSERT INTO schema_migrations VALUES (5, 'atlas_autobook', '2026-01-01T00:00:00Z');
            INSERT INTO schema_migrations VALUES (6, 'user_action_limits', '2026-01-01T00:00:00Z');
            INSERT INTO schema_migrations VALUES (7, 'user_limit_defaults', '2026-01-01T00:00:00Z');
            CREATE TABLE users (
                user_id INTEGER PRIMARY KEY,
                chat_id INTEGER NOT NULL,
                username TEXT,
                first_name TEXT,
                last_name TEXT,
                language_code TEXT,
                is_active INTEGER NOT NULL DEFAULT 1,
                role TEXT NOT NULL DEFAULT 'user',
                auto_book_enabled INTEGER NOT NULL DEFAULT 0,
                auto_book_track_limit INTEGER NOT NULL DEFAULT 10,
                notify_limit INTEGER NOT NULL DEFAULT 50,
                track_limit INTEGER NOT NULL DEFAULT 10,
                timezone TEXT NOT NULL DEFAULT 'Europe/Minsk',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_seen_at TEXT
            ) STRICT;
            INSERT INTO users (user_id, chat_id, created_at, updated_at)
            VALUES (1001, 1001, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            CREATE TABLE tracked_rides (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                travel_date TEXT NOT NULL,
                city_from TEXT NOT NULL,
                city_to TEXT NOT NULL,
                departure_time TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                checks_count INTEGER NOT NULL DEFAULT 0,
                last_checked_at TEXT,
                last_free_seats INTEGER,
                last_price INTEGER,
                auto_book INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                found_at TEXT,
                CHECK (city_from <> city_to)
            ) STRICT;
            INSERT INTO tracked_rides (user_id, travel_date, city_from, city_to, departure_time,
                status, created_at, updated_at)
            VALUES (1001, '2027-01-06', 'Шумилино', 'Минск', '06:52', 'active',
                '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            """
        )
        connection.commit()
    finally:
        connection.close()

    report = await run_migrations(path)
    assert report.applied == [8, 9]
    connection = sqlite3.connect(path)
    try:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(tracked_rides)")}
        assert {"retry_at", "auto_book_disabled_at"} <= columns
        row = connection.execute("SELECT retry_at, auto_book_disabled_at FROM tracked_rides WHERE id = 1").fetchone()
        assert row == (None, None)
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 9
    finally:
        connection.close()
