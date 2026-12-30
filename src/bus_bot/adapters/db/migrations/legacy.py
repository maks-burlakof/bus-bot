import json
from datetime import date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

import aiosqlite

from bus_bot.adapters.db.migrations.helpers import iso, table_exists
from bus_bot.ports.database import MigrationReport


def legacy_timestamp(value: Any, timezone: ZoneInfo) -> str | None:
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
    return iso(parsed)


def load_json_list(raw: Any) -> list[dict[str, Any]]:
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


async def import_legacy(
    connection: aiosqlite.Connection,
    timezone: ZoneInfo,
    now: datetime,
) -> MigrationReport:
    report = MigrationReport()
    if not await table_exists(connection, "legacy_users"):
        return report

    stamp = iso(now)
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

        for item in load_json_list(row[5]):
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

        for item in load_json_list(row[6]):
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

        for item in load_json_list(row[7]):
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

    if await table_exists(connection, "legacy_invite_codes"):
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

    if await table_exists(connection, "legacy_system"):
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
                    converted = legacy_timestamp(value, timezone)
                    if converted is None:
                        continue
                    text = converted
                await connection.execute(
                    "INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                    (column, text, stamp),
                )

    for table in ("legacy_users", "legacy_invite_codes", "legacy_system"):
        if await table_exists(connection, table):
            await connection.execute(f"DROP TABLE {table}")

    return report
