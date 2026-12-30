import asyncio
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from contextvars import ContextVar
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any

import aiosqlite

from bus_bot.adapters.db.migrations import MigrationReport, run_migrations
from bus_bot.domain.constants import (
    DEFAULT_AUTO_BOOK_TRACK_LIMIT,
    DEFAULT_NOTIFY_LIMIT,
    DEFAULT_REMINDER_HOURS,
    DEFAULT_TIMEZONE,
    DEFAULT_TRACK_LIMIT,
)
from bus_bot.domain.lifecycle import (
    TrackMutation,
    pending_reminder_query,
    plan_track_cleanup,
    reminder_sent_update,
    select_pending_departure_reminders,
    track_auto_book_cutoff,
    track_reactivation,
    track_retry,
    track_status_update,
)
from bus_bot.domain.models import (
    AccessRequest,
    AccessRequestStatus,
    Announcement,
    AtlasAccount,
    AtlasAccountStatus,
    AutoBookOrder,
    AutoBookOrderStatus,
    BannedUser,
    FavoriteRoute,
    FeedbackMessage,
    FeedbackStatus,
    InviteCode,
    NotifyStatus,
    NotifySubscription,
    PassengerProfile,
    SearchHistoryEntry,
    SystemState,
    SystemStateKey,
    TelegramProfile,
    TrackedRide,
    TrackStatus,
    User,
    UserRole,
)

_USER_COLUMNS = (
    "user_id, chat_id, username, first_name, last_name, language_code, "
    "is_active, role, timezone, created_at, updated_at, last_seen_at, "
    "auto_book_enabled, auto_book_track_limit, notify_limit, track_limit, reminder_hours"
)
_NOTIFY_COLUMNS = "id, user_id, travel_date, status, created_at, notified_at"
_TRACK_COLUMNS = (
    "id, user_id, travel_date, city_from, city_to, departure_time, status, "
    "checks_count, last_checked_at, last_free_seats, last_price, created_at, updated_at, found_at, auto_book, "
    "retry_at, auto_book_disabled_at"
)
_SEARCH_COLUMNS = "id, user_id, travel_date, city_from, city_to, use_count, created_at, last_used_at"
_FAVORITE_COLUMNS = "id, user_id, city_from, city_to, label, created_at"
_INVITE_COLUMNS = "code, created_at, created_by, used_by, used_at, revoked_at"
_ACCESS_COLUMNS = "id, user_id, status, created_at, decided_at, decided_by"
_BANNED_COLUMNS = "user_id, banned_at, banned_by"
_ATLAS_ACCOUNT_COLUMNS = "user_id, phone, atlas_user_id, status, created_at, updated_at, verified_at"
_AUTO_BOOK_ORDER_COLUMNS = (
    "id, user_id, track_id, atlas_order_id, ride_id, status, city_from, city_to, "
    "travel_date, departure_time, passenger_name, pickup_stop, discharge_stop, "
    "price, ticket_number, error, created_at, updated_at, reminder_sent_at"
)


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _dt(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _date(value: str) -> date:
    return date.fromisoformat(value)


def _time(value: str) -> time:
    return time.fromisoformat(value)


def _bool(value: int) -> bool:
    return bool(value)


def _sql_value(value: object) -> object:
    if isinstance(value, datetime):
        return _iso(value)
    if isinstance(value, bool):
        return int(value)
    return value


def _sql_set_clause(values: Mapping[str, object]) -> tuple[str, list[object]]:
    assignments: list[str] = []
    params: list[object] = []
    for column, value in values.items():
        assignments.append(f"{column} = ?")
        params.append(_sql_value(value))
    return ", ".join(assignments), params


class SqliteDatabase:
    def __init__(
        self,
        path: Path,
        *,
        timezone: str = DEFAULT_TIMEZONE,
        auto_migrate: bool = True,
    ) -> None:
        self._path = path
        self._timezone = timezone
        self._auto_migrate = auto_migrate
        self._conn: aiosqlite.Connection | None = None
        self._write_lock = asyncio.Lock()
        self._in_transaction: ContextVar[bool] = ContextVar("sqlite_in_transaction", default=False)
        self._users = SqliteUserRepository(self)
        self._invites = SqliteInviteCodeRepository(self)
        self._access_requests = SqliteAccessRequestRepository(self)
        self._banned_users = SqliteBannedUserRepository(self)
        self._notifications = SqliteNotifyRepository(self)
        self._tracks = SqliteTrackRepository(self)
        self._search_history = SqliteSearchHistoryRepository(self)
        self._favorites = SqliteFavoriteRepository(self)
        self._system = SqliteSystemStateRepository(self)
        self._feedback = SqliteFeedbackRepository(self)
        self._announcements = SqliteAnnouncementRepository(self)
        self._atlas_accounts = SqliteAtlasAccountRepository(self)
        self._passenger_profiles = SqlitePassengerProfileRepository(self)
        self._auto_book_orders = SqliteAutoBookOrderRepository(self)

    @property
    def users(self) -> SqliteUserRepository:
        return self._users

    @property
    def invites(self) -> SqliteInviteCodeRepository:
        return self._invites

    @property
    def access_requests(self) -> SqliteAccessRequestRepository:
        return self._access_requests

    @property
    def banned_users(self) -> SqliteBannedUserRepository:
        return self._banned_users

    @property
    def notifications(self) -> SqliteNotifyRepository:
        return self._notifications

    @property
    def tracks(self) -> SqliteTrackRepository:
        return self._tracks

    @property
    def search_history(self) -> SqliteSearchHistoryRepository:
        return self._search_history

    @property
    def favorites(self) -> SqliteFavoriteRepository:
        return self._favorites

    @property
    def system(self) -> SqliteSystemStateRepository:
        return self._system

    @property
    def feedback(self) -> SqliteFeedbackRepository:
        return self._feedback

    @property
    def announcements(self) -> SqliteAnnouncementRepository:
        return self._announcements

    @property
    def atlas_accounts(self) -> SqliteAtlasAccountRepository:
        return self._atlas_accounts

    @property
    def passenger_profiles(self) -> SqlitePassengerProfileRepository:
        return self._passenger_profiles

    @property
    def auto_book_orders(self) -> SqliteAutoBookOrderRepository:
        return self._auto_book_orders

    async def prepare(self) -> MigrationReport | None:
        if not self._auto_migrate:
            return None
        return await run_migrations(self._path, self._timezone)

    async def connect(self) -> None:
        if self._conn is not None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self._path, isolation_level=None)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA foreign_keys = ON")
        await self._conn.execute("PRAGMA journal_mode = WAL")
        await self._conn.execute("PRAGMA synchronous = NORMAL")
        await self._conn.execute("PRAGMA busy_timeout = 5000")
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    def _require_conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise ConnectionError("SQLite connection is not open")
        return self._conn

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> None:
        conn = self._require_conn()
        if self._in_transaction.get():
            await conn.execute(sql, params)
            return
        async with self._write_lock:
            await conn.execute(sql, params)
            await conn.commit()

    async def execute_rowcount(self, sql: str, params: Sequence[Any] = ()) -> int:
        conn = self._require_conn()
        if self._in_transaction.get():
            cursor = await conn.execute(sql, params)
            return int(cursor.rowcount)
        async with self._write_lock:
            cursor = await conn.execute(sql, params)
            await conn.commit()
            return int(cursor.rowcount)

    async def insert(self, sql: str, params: Sequence[Any] = ()) -> int:
        conn = self._require_conn()
        if self._in_transaction.get():
            cursor = await conn.execute(sql, params)
            return int(cursor.lastrowid or 0)
        async with self._write_lock:
            cursor = await conn.execute(sql, params)
            await conn.commit()
            return int(cursor.lastrowid or 0)

    async def executemany(self, sql: str, params: Sequence[Sequence[Any]]) -> None:
        conn = self._require_conn()
        if self._in_transaction.get():
            await conn.executemany(sql, params)
            return
        async with self._write_lock:
            await conn.executemany(sql, params)
            await conn.commit()

    async def fetch_one(self, sql: str, params: Sequence[Any] = ()) -> aiosqlite.Row | None:
        conn = self._require_conn()
        cursor = await conn.execute(sql, params)
        try:
            return await cursor.fetchone()
        finally:
            await cursor.close()

    async def fetch_all(self, sql: str, params: Sequence[Any] = ()) -> list[aiosqlite.Row]:
        conn = self._require_conn()
        cursor = await conn.execute(sql, params)
        try:
            return list(await cursor.fetchall())
        finally:
            await cursor.close()

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[None]:
        if self._in_transaction.get():
            raise RuntimeError("Nested transactions are not supported")
        conn = self._require_conn()
        token = self._in_transaction.set(True)
        try:
            async with self._write_lock:
                await conn.execute("BEGIN IMMEDIATE")
                try:
                    yield
                except BaseException:
                    await conn.rollback()
                    raise
                else:
                    await conn.commit()
        finally:
            self._in_transaction.reset(token)


def _user_from_row(row: aiosqlite.Row) -> User:
    return User(
        user_id=int(row["user_id"]),
        chat_id=int(row["chat_id"]),
        username=row["username"],
        first_name=row["first_name"],
        last_name=row["last_name"],
        language_code=row["language_code"],
        is_active=_bool(int(row["is_active"])),
        role=UserRole(row["role"]),
        timezone=str(row["timezone"]),
        created_at=_dt(row["created_at"]),
        updated_at=_dt(row["updated_at"]),
        last_seen_at=_dt(row["last_seen_at"]) if row["last_seen_at"] else None,
        auto_book_enabled=_bool(int(row["auto_book_enabled"])),
        auto_book_track_limit=int(row["auto_book_track_limit"]),
        notify_limit=int(row["notify_limit"]),
        track_limit=int(row["track_limit"]),
        reminder_hours=int(row["reminder_hours"]),
    )


def _user_from_prefixed(row: aiosqlite.Row, prefix: str) -> User:
    return User(
        user_id=int(row[f"{prefix}user_id"]),
        chat_id=int(row[f"{prefix}chat_id"]),
        username=row[f"{prefix}username"],
        first_name=row[f"{prefix}first_name"],
        last_name=row[f"{prefix}last_name"],
        language_code=row[f"{prefix}language_code"],
        is_active=_bool(int(row[f"{prefix}is_active"])),
        role=UserRole(row[f"{prefix}role"]),
        timezone=str(row[f"{prefix}timezone"]),
        created_at=_dt(row[f"{prefix}created_at"]),
        updated_at=_dt(row[f"{prefix}updated_at"]),
        last_seen_at=_dt(row[f"{prefix}last_seen_at"]) if row[f"{prefix}last_seen_at"] else None,
        auto_book_enabled=_bool(int(row[f"{prefix}auto_book_enabled"])),
        auto_book_track_limit=int(row[f"{prefix}auto_book_track_limit"]),
        notify_limit=int(row[f"{prefix}notify_limit"]),
        track_limit=int(row[f"{prefix}track_limit"]),
        reminder_hours=int(row[f"{prefix}reminder_hours"]),
    )


def _notify_from_row(row: aiosqlite.Row) -> NotifySubscription:
    return NotifySubscription(
        id=int(row["id"]),
        user_id=int(row["user_id"]),
        travel_date=_date(row["travel_date"]),
        status=NotifyStatus(row["status"]),
        created_at=_dt(row["created_at"]),
        notified_at=_dt(row["notified_at"]) if row["notified_at"] else None,
    )


def _notify_from_prefixed(row: aiosqlite.Row, prefix: str) -> NotifySubscription:
    return NotifySubscription(
        id=int(row[f"{prefix}id"]),
        user_id=int(row[f"{prefix}user_id"]),
        travel_date=_date(row[f"{prefix}travel_date"]),
        status=NotifyStatus(row[f"{prefix}status"]),
        created_at=_dt(row[f"{prefix}created_at"]),
        notified_at=_dt(row[f"{prefix}notified_at"]) if row[f"{prefix}notified_at"] else None,
    )


def _track_from_row(row: aiosqlite.Row) -> TrackedRide:
    return TrackedRide(
        id=int(row["id"]),
        user_id=int(row["user_id"]),
        travel_date=_date(row["travel_date"]),
        city_from=str(row["city_from"]),
        city_to=str(row["city_to"]),
        departure_time=_time(row["departure_time"]),
        status=TrackStatus(row["status"]),
        checks_count=int(row["checks_count"]),
        last_checked_at=_dt(row["last_checked_at"]) if row["last_checked_at"] else None,
        last_free_seats=int(row["last_free_seats"]) if row["last_free_seats"] is not None else None,
        last_price=int(row["last_price"]) if row["last_price"] is not None else None,
        created_at=_dt(row["created_at"]),
        updated_at=_dt(row["updated_at"]),
        found_at=_dt(row["found_at"]) if row["found_at"] else None,
        auto_book=_bool(int(row["auto_book"])),
        retry_at=_dt(row["retry_at"]) if row["retry_at"] else None,
        auto_book_disabled_at=_dt(row["auto_book_disabled_at"]) if row["auto_book_disabled_at"] else None,
    )


def _track_from_prefixed(row: aiosqlite.Row, prefix: str) -> TrackedRide:
    return TrackedRide(
        id=int(row[f"{prefix}id"]),
        user_id=int(row[f"{prefix}user_id"]),
        travel_date=_date(row[f"{prefix}travel_date"]),
        city_from=str(row[f"{prefix}city_from"]),
        city_to=str(row[f"{prefix}city_to"]),
        departure_time=_time(row[f"{prefix}departure_time"]),
        status=TrackStatus(row[f"{prefix}status"]),
        checks_count=int(row[f"{prefix}checks_count"]),
        last_checked_at=_dt(row[f"{prefix}last_checked_at"]) if row[f"{prefix}last_checked_at"] else None,
        last_free_seats=(int(row[f"{prefix}last_free_seats"]) if row[f"{prefix}last_free_seats"] is not None else None),
        last_price=int(row[f"{prefix}last_price"]) if row[f"{prefix}last_price"] is not None else None,
        created_at=_dt(row[f"{prefix}created_at"]),
        updated_at=_dt(row[f"{prefix}updated_at"]),
        found_at=_dt(row[f"{prefix}found_at"]) if row[f"{prefix}found_at"] else None,
        auto_book=_bool(int(row[f"{prefix}auto_book"])),
        retry_at=_dt(row[f"{prefix}retry_at"]) if row[f"{prefix}retry_at"] else None,
        auto_book_disabled_at=(
            _dt(row[f"{prefix}auto_book_disabled_at"]) if row[f"{prefix}auto_book_disabled_at"] else None
        ),
    )


def _search_from_row(row: aiosqlite.Row) -> SearchHistoryEntry:
    return SearchHistoryEntry(
        id=int(row["id"]),
        user_id=int(row["user_id"]),
        travel_date=_date(row["travel_date"]),
        city_from=str(row["city_from"]),
        city_to=str(row["city_to"]),
        use_count=int(row["use_count"]),
        created_at=_dt(row["created_at"]),
        last_used_at=_dt(row["last_used_at"]),
    )


def _favorite_from_row(row: aiosqlite.Row) -> FavoriteRoute:
    return FavoriteRoute(
        id=int(row["id"]),
        user_id=int(row["user_id"]),
        city_from=str(row["city_from"]),
        city_to=str(row["city_to"]),
        label=row["label"],
        created_at=_dt(row["created_at"]),
    )


def _invite_from_row(row: aiosqlite.Row) -> InviteCode:
    return InviteCode(
        code=str(row["code"]),
        created_at=_dt(row["created_at"]),
        created_by=int(row["created_by"]) if row["created_by"] is not None else None,
        used_by=int(row["used_by"]) if row["used_by"] is not None else None,
        used_at=_dt(row["used_at"]) if row["used_at"] else None,
        revoked_at=_dt(row["revoked_at"]) if row["revoked_at"] else None,
    )


def _access_from_row(row: aiosqlite.Row) -> AccessRequest:
    return AccessRequest(
        id=int(row["id"]),
        user_id=int(row["user_id"]),
        status=AccessRequestStatus(row["status"]),
        created_at=_dt(row["created_at"]),
        decided_at=_dt(row["decided_at"]) if row["decided_at"] else None,
        decided_by=int(row["decided_by"]) if row["decided_by"] is not None else None,
    )


def _banned_from_row(row: aiosqlite.Row) -> BannedUser:
    return BannedUser(
        user_id=int(row["user_id"]),
        banned_at=_dt(row["banned_at"]),
        banned_by=int(row["banned_by"]) if row["banned_by"] is not None else None,
    )


class SqliteUserRepository:
    def __init__(self, db: SqliteDatabase) -> None:
        self._db = db

    async def get(self, user_id: int) -> User | None:
        row = await self._db.fetch_one(f"SELECT {_USER_COLUMNS} FROM users WHERE user_id = ?", (user_id,))
        return _user_from_row(row) if row else None

    async def get_by_chat_id(self, chat_id: int) -> User | None:
        row = await self._db.fetch_one(
            f"SELECT {_USER_COLUMNS} FROM users WHERE chat_id = ? ORDER BY updated_at DESC LIMIT 1",
            (chat_id,),
        )
        return _user_from_row(row) if row else None

    async def list_all(self) -> list[User]:
        rows = await self._db.fetch_all(f"SELECT {_USER_COLUMNS} FROM users ORDER BY user_id")
        return [_user_from_row(row) for row in rows]

    async def list_active(self) -> list[User]:
        rows = await self._db.fetch_all(f"SELECT {_USER_COLUMNS} FROM users WHERE is_active = 1 ORDER BY user_id")
        return [_user_from_row(row) for row in rows]

    async def create(
        self,
        profile: TelegramProfile,
        *,
        role: UserRole,
        timezone: str,
        now: datetime,
        is_active: bool = True,
    ) -> User:
        stamp = _iso(now)
        await self._db.execute(
            "INSERT INTO users (user_id, chat_id, username, first_name, last_name, language_code, "
            "is_active, role, timezone, created_at, updated_at, last_seen_at, "
            "auto_book_track_limit, notify_limit, track_limit, reminder_hours) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(user_id) DO NOTHING",
            (
                profile.user_id,
                profile.chat_id,
                profile.username,
                profile.first_name,
                profile.last_name,
                profile.language_code,
                1 if is_active else 0,
                role.value,
                timezone,
                stamp,
                stamp,
                stamp,
                DEFAULT_AUTO_BOOK_TRACK_LIMIT,
                DEFAULT_NOTIFY_LIMIT,
                DEFAULT_TRACK_LIMIT,
                DEFAULT_REMINDER_HOURS,
            ),
        )
        user = await self.get(profile.user_id)
        if user is None:
            raise RuntimeError("Failed to create user")
        return user

    async def update_profile(self, profile: TelegramProfile, now: datetime) -> User | None:
        await self._db.execute(
            "UPDATE users SET chat_id = ?, username = ?, first_name = ?, last_name = ?, "
            "language_code = ?, updated_at = ? WHERE user_id = ?",
            (
                profile.chat_id,
                profile.username,
                profile.first_name,
                profile.last_name,
                profile.language_code,
                _iso(now),
                profile.user_id,
            ),
        )
        return await self.get(profile.user_id)

    async def touch(self, user_id: int, now: datetime) -> None:
        stamp = _iso(now)
        await self._db.execute(
            "UPDATE users SET last_seen_at = ?, updated_at = ? WHERE user_id = ?",
            (stamp, stamp, user_id),
        )

    async def set_active(self, user_id: int, active: bool, now: datetime) -> User | None:
        await self._db.execute(
            "UPDATE users SET is_active = ?, updated_at = ? WHERE user_id = ?",
            (1 if active else 0, _iso(now), user_id),
        )
        return await self.get(user_id)

    async def set_auto_book(
        self,
        user_id: int,
        *,
        enabled: bool,
        limit: int,
        now: datetime,
    ) -> User | None:
        await self._db.execute(
            "UPDATE users SET auto_book_enabled = ?, auto_book_track_limit = ?, updated_at = ? WHERE user_id = ?",
            (1 if enabled else 0, limit, _iso(now), user_id),
        )
        return await self.get(user_id)

    async def set_limits(
        self,
        user_id: int,
        *,
        notify_limit: int,
        track_limit: int,
        now: datetime,
    ) -> User | None:
        await self._db.execute(
            "UPDATE users SET notify_limit = ?, track_limit = ?, updated_at = ? WHERE user_id = ?",
            (notify_limit, track_limit, _iso(now), user_id),
        )
        return await self.get(user_id)

    async def set_reminder_hours(
        self,
        user_id: int,
        *,
        hours: int,
        now: datetime,
    ) -> User | None:
        await self._db.execute(
            "UPDATE users SET reminder_hours = ?, updated_at = ? WHERE user_id = ?",
            (hours, _iso(now), user_id),
        )
        return await self.get(user_id)

    async def count(self) -> int:
        row = await self._db.fetch_one("SELECT COUNT(*) AS count FROM users")
        return int(row["count"]) if row else 0


class SqliteInviteCodeRepository:
    def __init__(self, db: SqliteDatabase) -> None:
        self._db = db

    async def get(self, code: str) -> InviteCode | None:
        row = await self._db.fetch_one(
            f"SELECT {_INVITE_COLUMNS} FROM invite_codes WHERE code = ?",
            (code,),
        )
        return _invite_from_row(row) if row else None

    async def list_available(self) -> list[InviteCode]:
        rows = await self._db.fetch_all(
            f"SELECT {_INVITE_COLUMNS} FROM invite_codes "
            "WHERE used_at IS NULL AND revoked_at IS NULL ORDER BY created_at"
        )
        return [_invite_from_row(row) for row in rows]

    async def create_many(
        self,
        codes: list[str],
        *,
        created_by: int | None,
        now: datetime,
    ) -> None:
        stamp = _iso(now)
        await self._db.executemany(
            "INSERT OR IGNORE INTO invite_codes (code, created_at, created_by) VALUES (?, ?, ?)",
            [(code, stamp, created_by) for code in codes],
        )

    async def mark_used(self, code: str, user_id: int, now: datetime) -> bool:
        count = await self._db.execute_rowcount(
            "UPDATE invite_codes SET used_by = ?, used_at = ? "
            "WHERE code = ? AND used_at IS NULL AND revoked_at IS NULL",
            (user_id, _iso(now), code),
        )
        return count > 0

    async def revoke(self, code: str, now: datetime) -> bool:
        count = await self._db.execute_rowcount(
            "UPDATE invite_codes SET revoked_at = ? WHERE code = ? AND revoked_at IS NULL",
            (_iso(now), code),
        )
        return count > 0

    async def clear(self) -> int:
        return await self._db.execute_rowcount("DELETE FROM invite_codes")

    async def count_available(self) -> int:
        row = await self._db.fetch_one(
            "SELECT COUNT(*) AS count FROM invite_codes WHERE used_at IS NULL AND revoked_at IS NULL"
        )
        return int(row["count"]) if row else 0


class SqliteAccessRequestRepository:
    def __init__(self, db: SqliteDatabase) -> None:
        self._db = db

    async def get(self, request_id: int) -> AccessRequest | None:
        row = await self._db.fetch_one(
            f"SELECT {_ACCESS_COLUMNS} FROM access_requests WHERE id = ?",
            (request_id,),
        )
        return _access_from_row(row) if row else None

    async def latest(self, user_id: int) -> AccessRequest | None:
        row = await self._db.fetch_one(
            f"SELECT {_ACCESS_COLUMNS} FROM access_requests "
            "WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT 1",
            (user_id,),
        )
        return _access_from_row(row) if row else None

    async def get_pending(self, user_id: int) -> AccessRequest | None:
        row = await self._db.fetch_one(
            f"SELECT {_ACCESS_COLUMNS} FROM access_requests "
            "WHERE user_id = ? AND status = 'pending' ORDER BY created_at DESC, id DESC LIMIT 1",
            (user_id,),
        )
        return _access_from_row(row) if row else None

    async def list_pending(self) -> list[AccessRequest]:
        rows = await self._db.fetch_all(
            f"SELECT {_ACCESS_COLUMNS} FROM access_requests WHERE status = 'pending' ORDER BY created_at, id",
        )
        return [_access_from_row(row) for row in rows]

    async def list_history(self) -> list[AccessRequest]:
        rows = await self._db.fetch_all(
            f"SELECT {_ACCESS_COLUMNS} FROM access_requests WHERE status != 'pending' "
            "ORDER BY decided_at DESC, id DESC",
        )
        return [_access_from_row(row) for row in rows]

    async def create(self, user_id: int, now: datetime) -> AccessRequest:
        await self._db.execute(
            "INSERT OR IGNORE INTO access_requests (user_id, status, created_at) VALUES (?, 'pending', ?)",
            (user_id, _iso(now)),
        )
        pending = await self.get_pending(user_id)
        if pending is None:
            raise RuntimeError("Failed to create access request")
        return pending

    async def decide(
        self,
        request_id: int,
        status: AccessRequestStatus,
        decided_by: int | None,
        now: datetime,
    ) -> AccessRequest | None:
        count = await self._db.execute_rowcount(
            "UPDATE access_requests SET status = ?, decided_at = ?, decided_by = ? WHERE id = ? AND status = 'pending'",
            (status.value, _iso(now), decided_by, request_id),
        )
        if count == 0:
            return None
        return await self.get(request_id)

    async def approve_rejected(
        self,
        request_id: int,
        decided_by: int | None,
        now: datetime,
    ) -> AccessRequest | None:
        count = await self._db.execute_rowcount(
            "UPDATE access_requests SET status = 'approved', decided_at = ?, decided_by = ? "
            "WHERE id = ? AND status = 'rejected'",
            (_iso(now), decided_by, request_id),
        )
        if count == 0:
            return None
        return await self.get(request_id)

    async def count_pending(self) -> int:
        row = await self._db.fetch_one("SELECT COUNT(*) AS count FROM access_requests WHERE status = 'pending'")
        return int(row["count"]) if row else 0


class SqliteBannedUserRepository:
    def __init__(self, db: SqliteDatabase) -> None:
        self._db = db

    async def get(self, user_id: int) -> BannedUser | None:
        row = await self._db.fetch_one(
            f"SELECT {_BANNED_COLUMNS} FROM banned_users WHERE user_id = ?",
            (user_id,),
        )
        return _banned_from_row(row) if row else None

    async def list_all(self) -> list[BannedUser]:
        rows = await self._db.fetch_all(
            f"SELECT {_BANNED_COLUMNS} FROM banned_users ORDER BY banned_at, user_id",
        )
        return [_banned_from_row(row) for row in rows]

    async def add(self, user_id: int, *, banned_by: int | None, now: datetime) -> BannedUser:
        await self._db.execute(
            "INSERT INTO banned_users (user_id, banned_at, banned_by) VALUES (?, ?, ?) ON CONFLICT(user_id) DO NOTHING",
            (user_id, _iso(now), banned_by),
        )
        banned = await self.get(user_id)
        if banned is None:
            raise RuntimeError("Failed to ban user")
        return banned

    async def remove(self, user_id: int) -> bool:
        count = await self._db.execute_rowcount("DELETE FROM banned_users WHERE user_id = ?", (user_id,))
        return count > 0


class SqliteNotifyRepository:
    def __init__(self, db: SqliteDatabase) -> None:
        self._db = db

    async def get(self, subscription_id: int) -> NotifySubscription | None:
        row = await self._db.fetch_one(
            f"SELECT {_NOTIFY_COLUMNS} FROM notify_subscriptions WHERE id = ?",
            (subscription_id,),
        )
        return _notify_from_row(row) if row else None

    async def list_active(self, user_id: int) -> list[NotifySubscription]:
        rows = await self._db.fetch_all(
            f"SELECT {_NOTIFY_COLUMNS} FROM notify_subscriptions "
            "WHERE user_id = ? AND status = 'active' ORDER BY travel_date",
            (user_id,),
        )
        return [_notify_from_row(row) for row in rows]

    async def get_active_for_date(self, user_id: int, travel_date: date) -> NotifySubscription | None:
        row = await self._db.fetch_one(
            f"SELECT {_NOTIFY_COLUMNS} FROM notify_subscriptions "
            "WHERE user_id = ? AND travel_date = ? AND status = 'active' LIMIT 1",
            (user_id, travel_date.isoformat()),
        )
        return _notify_from_row(row) if row else None

    async def create(self, user_id: int, travel_date: date, now: datetime) -> NotifySubscription:
        subscription_id = await self._db.insert(
            "INSERT INTO notify_subscriptions (user_id, travel_date, status, created_at) VALUES (?, ?, 'active', ?)",
            (user_id, travel_date.isoformat(), _iso(now)),
        )
        subscription = await self.get(subscription_id)
        if subscription is None:
            raise RuntimeError("Failed to create notify subscription")
        return subscription

    async def cancel(self, subscription_id: int, user_id: int, now: datetime) -> NotifySubscription | None:
        row = await self._db.fetch_one(
            f"SELECT {_NOTIFY_COLUMNS} FROM notify_subscriptions WHERE id = ? AND user_id = ? AND status = 'active'",
            (subscription_id, user_id),
        )
        if row is None:
            return None
        await self._db.execute(
            "UPDATE notify_subscriptions SET status = 'cancelled' WHERE id = ?",
            (subscription_id,),
        )
        return await self.get(subscription_id)

    async def mark_notified(self, subscription_id: int, now: datetime) -> None:
        await self._db.execute(
            "UPDATE notify_subscriptions SET status = 'notified', notified_at = ? WHERE id = ? AND status = 'active'",
            (_iso(now), subscription_id),
        )

    async def expire(self, subscription_id: int) -> None:
        await self._db.execute(
            "UPDATE notify_subscriptions SET status = 'expired' WHERE id = ? AND status = 'active'",
            (subscription_id,),
        )

    async def list_due(self, horizon: date) -> list[tuple[NotifySubscription, User]]:
        rows = await self._db.fetch_all(
            "SELECT "
            "n.id AS n_id, n.user_id AS n_user_id, n.travel_date AS n_travel_date, "
            "n.status AS n_status, n.created_at AS n_created_at, n.notified_at AS n_notified_at, "
            "u.user_id AS u_user_id, u.chat_id AS u_chat_id, u.username AS u_username, "
            "u.first_name AS u_first_name, u.last_name AS u_last_name, "
            "u.language_code AS u_language_code, u.is_active AS u_is_active, u.role AS u_role, "
            "u.timezone AS u_timezone, u.created_at AS u_created_at, u.updated_at AS u_updated_at, "
            "u.last_seen_at AS u_last_seen_at, "
            "u.auto_book_enabled AS u_auto_book_enabled, "
            "u.auto_book_track_limit AS u_auto_book_track_limit, "
            "u.notify_limit AS u_notify_limit, u.track_limit AS u_track_limit, "
            "u.reminder_hours AS u_reminder_hours "
            "FROM notify_subscriptions n JOIN users u ON u.user_id = n.user_id "
            "WHERE n.status = 'active' AND n.travel_date <= ? AND u.is_active = 1 "
            "ORDER BY n.travel_date, n.id",
            (horizon.isoformat(),),
        )
        return [(_notify_from_prefixed(row, "n_"), _user_from_prefixed(row, "u_")) for row in rows]

    async def count_active(self) -> int:
        row = await self._db.fetch_one("SELECT COUNT(*) AS count FROM notify_subscriptions WHERE status = 'active'")
        return int(row["count"]) if row else 0


class SqliteTrackRepository:
    def __init__(self, db: SqliteDatabase) -> None:
        self._db = db

    async def get(self, track_id: int) -> TrackedRide | None:
        row = await self._db.fetch_one(
            f"SELECT {_TRACK_COLUMNS} FROM tracked_rides WHERE id = ?",
            (track_id,),
        )
        return _track_from_row(row) if row else None

    async def get_active(self, track_id: int, user_id: int) -> TrackedRide | None:
        row = await self._db.fetch_one(
            f"SELECT {_TRACK_COLUMNS} FROM tracked_rides WHERE id = ? AND user_id = ? AND status = 'active'",
            (track_id, user_id),
        )
        return _track_from_row(row) if row else None

    async def list_active(self, user_id: int) -> list[TrackedRide]:
        rows = await self._db.fetch_all(
            f"SELECT {_TRACK_COLUMNS} FROM tracked_rides "
            "WHERE user_id = ? AND status = 'active' ORDER BY travel_date, departure_time",
            (user_id,),
        )
        return [_track_from_row(row) for row in rows]

    async def list_active_all(self) -> list[tuple[TrackedRide, User]]:
        rows = await self._db.fetch_all(
            "SELECT "
            "t.id AS t_id, t.user_id AS t_user_id, t.travel_date AS t_travel_date, "
            "t.city_from AS t_city_from, t.city_to AS t_city_to, "
            "t.departure_time AS t_departure_time, t.status AS t_status, "
            "t.checks_count AS t_checks_count, t.last_checked_at AS t_last_checked_at, "
            "t.last_free_seats AS t_last_free_seats, t.last_price AS t_last_price, "
            "t.created_at AS t_created_at, t.updated_at AS t_updated_at, t.found_at AS t_found_at, "
            "t.auto_book AS t_auto_book, t.retry_at AS t_retry_at, "
            "t.auto_book_disabled_at AS t_auto_book_disabled_at, "
            "u.user_id AS u_user_id, u.chat_id AS u_chat_id, u.username AS u_username, "
            "u.first_name AS u_first_name, u.last_name AS u_last_name, "
            "u.language_code AS u_language_code, u.is_active AS u_is_active, u.role AS u_role, "
            "u.timezone AS u_timezone, u.created_at AS u_created_at, u.updated_at AS u_updated_at, "
            "u.last_seen_at AS u_last_seen_at, "
            "u.auto_book_enabled AS u_auto_book_enabled, "
            "u.auto_book_track_limit AS u_auto_book_track_limit, "
            "u.notify_limit AS u_notify_limit, u.track_limit AS u_track_limit, "
            "u.reminder_hours AS u_reminder_hours "
            "FROM tracked_rides t JOIN users u ON u.user_id = t.user_id "
            "WHERE t.status = 'active' AND u.is_active = 1 "
            "ORDER BY t.travel_date, t.departure_time, t.id"
        )
        return [(_track_from_prefixed(row, "t_"), _user_from_prefixed(row, "u_")) for row in rows]

    async def find_active(
        self,
        user_id: int,
        travel_date: date,
        city_from: str,
        city_to: str,
        departure_time: time,
    ) -> TrackedRide | None:
        row = await self._db.fetch_one(
            f"SELECT {_TRACK_COLUMNS} FROM tracked_rides "
            "WHERE user_id = ? AND travel_date = ? AND city_from = ? AND city_to = ? "
            "AND departure_time = ? AND status = 'active' LIMIT 1",
            (user_id, travel_date.isoformat(), city_from, city_to, departure_time.strftime("%H:%M")),
        )
        return _track_from_row(row) if row else None

    async def find_inactive(
        self,
        user_id: int,
        travel_date: date,
        city_from: str,
        city_to: str,
    ) -> TrackedRide | None:
        row = await self._db.fetch_one(
            f"SELECT {_TRACK_COLUMNS} FROM tracked_rides "
            "WHERE user_id = ? AND travel_date = ? AND city_from = ? AND city_to = ? "
            "AND status != 'active' ORDER BY created_at DESC, id DESC LIMIT 1",
            (user_id, travel_date.isoformat(), city_from, city_to),
        )
        return _track_from_row(row) if row else None

    async def find_any(
        self,
        user_id: int,
        travel_date: date,
        city_from: str,
        city_to: str,
    ) -> TrackedRide | None:
        row = await self._db.fetch_one(
            f"SELECT {_TRACK_COLUMNS} FROM tracked_rides "
            "WHERE user_id = ? AND travel_date = ? AND city_from = ? AND city_to = ? "
            "ORDER BY created_at DESC, id DESC LIMIT 1",
            (user_id, travel_date.isoformat(), city_from, city_to),
        )
        return _track_from_row(row) if row else None

    async def list_inactive(self, user_id: int) -> list[TrackedRide]:
        rows = await self._db.fetch_all(
            f"SELECT {_TRACK_COLUMNS} FROM tracked_rides "
            "WHERE user_id = ? AND status != 'active' ORDER BY created_at DESC, id DESC",
            (user_id,),
        )
        return [_track_from_row(row) for row in rows]

    async def create(
        self,
        user_id: int,
        travel_date: date,
        city_from: str,
        city_to: str,
        departure_time: time,
        now: datetime,
    ) -> TrackedRide:
        stamp = _iso(now)
        track_id = await self._db.insert(
            "INSERT INTO tracked_rides (user_id, travel_date, city_from, city_to, departure_time, "
            "status, checks_count, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'active', 0, ?, ?)",
            (
                user_id,
                travel_date.isoformat(),
                city_from,
                city_to,
                departure_time.strftime("%H:%M"),
                stamp,
                stamp,
            ),
        )
        track = await self.get(track_id)
        if track is None:
            raise RuntimeError("Failed to create tracked ride")
        return track

    async def update_status(
        self,
        track_id: int,
        status: TrackStatus,
        now: datetime,
    ) -> TrackedRide | None:
        return await self._apply_track_mutation(track_id, track_status_update(status, now))

    async def reactivate(
        self,
        track_id: int,
        user_id: int,
        now: datetime,
    ) -> TrackedRide | None:
        return await self._apply_track_mutation(track_id, track_reactivation(now), user_id=user_id)

    async def schedule_retry(
        self,
        track_id: int,
        retry_at: datetime,
        now: datetime,
    ) -> TrackedRide | None:
        return await self._apply_track_mutation(track_id, track_retry(retry_at, now))

    async def disable_auto_book_for_departure(
        self,
        track_id: int,
        now: datetime,
    ) -> TrackedRide | None:
        return await self._apply_track_mutation(track_id, track_auto_book_cutoff(now))

    async def _apply_track_mutation(
        self,
        track_id: int,
        mutation: TrackMutation,
        *,
        user_id: int | None = None,
    ) -> TrackedRide | None:
        assignments, params = _sql_set_clause(mutation.values)
        status_placeholders = ", ".join("?" for _ in mutation.allowed_statuses)
        conditions = ["id = ?", f"status IN ({status_placeholders})"]
        values: list[object] = [
            *params,
            track_id,
            *(status.value for status in mutation.allowed_statuses),
        ]
        if user_id is not None:
            conditions.append("user_id = ?")
            values.append(user_id)
        if mutation.require_auto_book:
            conditions.append("auto_book = 1")
        if mutation.require_auto_book_disabled_at_unset:
            conditions.append("auto_book_disabled_at IS NULL")
        updated = await self._db.execute_rowcount(
            f"UPDATE tracked_rides SET {assignments} WHERE {' AND '.join(conditions)}",
            values,
        )
        if updated == 0:
            return None
        return await self.get(track_id)

    async def delete(self, track_id: int) -> bool:
        count = await self._db.execute_rowcount("DELETE FROM tracked_rides WHERE id = ?", (track_id,))
        return count > 0

    async def cleanup_inactive(
        self,
        user_id: int,
        today: date,
        max_history: int,
    ) -> list[TrackedRide]:
        rows = await self.list_inactive(user_id)
        plan = plan_track_cleanup(rows, today, max_history)
        for track_id in plan.removed_ids:
            await self._db.execute("DELETE FROM tracked_rides WHERE id = ?", (track_id,))
        return plan.kept

    async def list_recent_inactive(
        self,
        user_id: int,
        today: date,
        limit: int,
    ) -> list[TrackedRide]:
        rows = await self._db.fetch_all(
            f"SELECT {_TRACK_COLUMNS} FROM tracked_rides "
            "WHERE user_id = ? AND status != 'active' AND travel_date >= ? "
            "ORDER BY travel_date, departure_time LIMIT ?",
            (user_id, today.isoformat(), limit),
        )
        return [_track_from_row(row) for row in rows]

    async def update_check(
        self,
        track_id: int,
        *,
        checks_count: int,
        checked_at: datetime,
        free_seats: int | None,
        price: int | None,
        now: datetime,
    ) -> None:
        await self._db.execute(
            "UPDATE tracked_rides SET checks_count = ?, last_checked_at = ?, "
            "last_free_seats = ?, last_price = ?, updated_at = ? WHERE id = ?",
            (checks_count, _iso(checked_at), free_seats, price, _iso(now), track_id),
        )

    async def mark_found(
        self,
        track_id: int,
        *,
        free_seats: int,
        price: int | None,
        now: datetime,
    ) -> None:
        stamp = _iso(now)
        await self._db.execute(
            "UPDATE tracked_rides SET status = 'found', found_at = ?, last_free_seats = ?, "
            "last_price = ?, updated_at = ? WHERE id = ?",
            (stamp, free_seats, price, stamp, track_id),
        )

    async def set_auto_book(
        self,
        track_id: int,
        user_id: int,
        enabled: bool,
        now: datetime,
    ) -> TrackedRide | None:
        updated = await self._db.execute_rowcount(
            "UPDATE tracked_rides SET auto_book = ?, updated_at = ? WHERE id = ? AND user_id = ? AND status = 'active'",
            (1 if enabled else 0, _iso(now), track_id, user_id),
        )
        if updated == 0:
            return None
        return await self.get(track_id)

    async def count_active_auto_book(self, user_id: int) -> int:
        row = await self._db.fetch_one(
            "SELECT COUNT(*) AS count FROM tracked_rides WHERE user_id = ? AND status = 'active' AND auto_book = 1",
            (user_id,),
        )
        return int(row["count"]) if row else 0

    async def count_active(self) -> int:
        row = await self._db.fetch_one("SELECT COUNT(*) AS count FROM tracked_rides WHERE status = 'active'")
        return int(row["count"]) if row else 0

    async def count_same_route(
        self,
        user_id: int,
        travel_date: date,
        city_from: str,
        city_to: str,
        departure_time: time,
    ) -> int:
        row = await self._db.fetch_one(
            "SELECT COUNT(*) AS count FROM tracked_rides "
            "WHERE status = 'active' AND user_id != ? AND travel_date = ? "
            "AND city_from = ? AND city_to = ? AND departure_time = ?",
            (user_id, travel_date.isoformat(), city_from, city_to, departure_time.strftime("%H:%M")),
        )
        return int(row["count"]) if row else 0

    async def list_history(self, user_id: int, limit: int) -> list[TrackedRide]:
        rows = await self._db.fetch_all(
            f"SELECT {_TRACK_COLUMNS} FROM tracked_rides "
            "WHERE user_id = ? AND status != 'active' ORDER BY updated_at DESC LIMIT ?",
            (user_id, limit),
        )
        return [_track_from_row(row) for row in rows]


class SqliteSearchHistoryRepository:
    def __init__(self, db: SqliteDatabase) -> None:
        self._db = db

    async def list_recent(self, user_id: int, limit: int) -> list[SearchHistoryEntry]:
        rows = await self._db.fetch_all(
            f"SELECT {_SEARCH_COLUMNS} FROM search_history "
            "WHERE user_id = ? ORDER BY last_used_at DESC, id DESC LIMIT ?",
            (user_id, limit),
        )
        return [_search_from_row(row) for row in rows]

    async def upsert(
        self,
        user_id: int,
        travel_date: date,
        city_from: str,
        city_to: str,
        now: datetime,
    ) -> SearchHistoryEntry:
        stamp = _iso(now)
        await self._db.execute(
            "INSERT INTO search_history (user_id, travel_date, city_from, city_to, use_count, "
            "created_at, last_used_at) VALUES (?, ?, ?, ?, 1, ?, ?) "
            "ON CONFLICT(user_id, travel_date, city_from, city_to) DO UPDATE SET "
            "use_count = search_history.use_count + 1, last_used_at = excluded.last_used_at",
            (user_id, travel_date.isoformat(), city_from, city_to, stamp, stamp),
        )
        row = await self._db.fetch_one(
            f"SELECT {_SEARCH_COLUMNS} FROM search_history "
            "WHERE user_id = ? AND travel_date = ? AND city_from = ? AND city_to = ?",
            (user_id, travel_date.isoformat(), city_from, city_to),
        )
        if row is None:
            raise RuntimeError("Failed to upsert search history")
        return _search_from_row(row)

    async def cleanup(self, user_id: int, today: date, keep_stored: int) -> None:
        await self._db.execute(
            "DELETE FROM search_history WHERE user_id = ? AND travel_date < ?",
            (user_id, today.isoformat()),
        )
        await self._db.execute(
            "DELETE FROM search_history WHERE user_id = ? AND id NOT IN ("
            "SELECT id FROM search_history WHERE user_id = ? "
            "ORDER BY last_used_at DESC, id DESC LIMIT ?)",
            (user_id, user_id, keep_stored),
        )


class SqliteFavoriteRepository:
    def __init__(self, db: SqliteDatabase) -> None:
        self._db = db

    async def list(self, user_id: int) -> list[FavoriteRoute]:
        rows = await self._db.fetch_all(
            f"SELECT {_FAVORITE_COLUMNS} FROM favorite_routes WHERE user_id = ? ORDER BY created_at DESC, id DESC",
            (user_id,),
        )
        return [_favorite_from_row(row) for row in rows]

    async def get(self, favorite_id: int) -> FavoriteRoute | None:
        row = await self._db.fetch_one(
            f"SELECT {_FAVORITE_COLUMNS} FROM favorite_routes WHERE id = ?",
            (favorite_id,),
        )
        return _favorite_from_row(row) if row else None

    async def add(
        self,
        user_id: int,
        city_from: str,
        city_to: str,
        label: str | None,
        now: datetime,
    ) -> FavoriteRoute:
        await self._db.execute(
            "INSERT INTO favorite_routes (user_id, city_from, city_to, label, created_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(user_id, city_from, city_to) DO UPDATE SET label = excluded.label",
            (user_id, city_from, city_to, label, _iso(now)),
        )
        row = await self._db.fetch_one(
            f"SELECT {_FAVORITE_COLUMNS} FROM favorite_routes WHERE user_id = ? AND city_from = ? AND city_to = ?",
            (user_id, city_from, city_to),
        )
        if row is None:
            raise RuntimeError("Failed to add favorite route")
        return _favorite_from_row(row)

    async def remove(self, favorite_id: int, user_id: int) -> bool:
        count = await self._db.execute_rowcount(
            "DELETE FROM favorite_routes WHERE id = ? AND user_id = ?",
            (favorite_id, user_id),
        )
        return count > 0

    async def exists(self, user_id: int, city_from: str, city_to: str) -> bool:
        row = await self._db.fetch_one(
            "SELECT 1 AS present FROM favorite_routes WHERE user_id = ? AND city_from = ? AND city_to = ?",
            (user_id, city_from, city_to),
        )
        return row is not None


class SqliteSystemStateRepository:
    def __init__(self, db: SqliteDatabase) -> None:
        self._db = db

    async def get(self, now: datetime) -> SystemState:
        rows = await self._db.fetch_all("SELECT key, value FROM system_state")
        values = {str(row["key"]): str(row["value"]) for row in rows}
        fallback = _iso(now)

        def timestamp(key: SystemStateKey) -> datetime:
            return _dt(values.get(key.value, fallback))

        execution = values.get(SystemStateKey.REMINDER_TRACK_EXECUTION_TIME.value, "0")
        try:
            execution_time = float(execution)
        except ValueError:
            execution_time = 0.0

        return SystemState(
            start_time=timestamp(SystemStateKey.START_TIME),
            exception_time=timestamp(SystemStateKey.EXCEPTION_TIME),
            reminder_track_time=timestamp(SystemStateKey.REMINDER_TRACK_TIME),
            reminder_track_execution_time=execution_time,
            reminder_notify_time=timestamp(SystemStateKey.REMINDER_NOTIFY_TIME),
        )

    async def set(self, key: SystemStateKey, value: str | float | datetime, now: datetime) -> None:
        if isinstance(value, datetime):
            text = _iso(value)
        elif isinstance(value, float):
            text = str(value)
        else:
            text = value
        await self._db.execute(
            "INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (key.value, text, _iso(now)),
        )

    async def ensure_defaults(self, now: datetime) -> None:
        stamp = _iso(now)
        for key in SystemStateKey:
            value = "0" if key is SystemStateKey.REMINDER_TRACK_EXECUTION_TIME else stamp
            await self._db.execute(
                "INSERT OR IGNORE INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                (key.value, value, stamp),
            )


class SqliteFeedbackRepository:
    def __init__(self, db: SqliteDatabase) -> None:
        self._db = db

    async def create(self, user_id: int, text: str, now: datetime) -> FeedbackMessage:
        stamp = _iso(now)
        feedback_id = await self._db.insert(
            "INSERT INTO feedback_messages (user_id, text, status, created_at) VALUES (?, ?, 'new', ?)",
            (user_id, text, stamp),
        )
        return FeedbackMessage(
            id=feedback_id,
            user_id=user_id,
            text=text,
            status=FeedbackStatus.NEW,
            created_at=now,
            forwarded_at=None,
        )

    async def update_status(
        self,
        feedback_id: int,
        status: FeedbackStatus,
        now: datetime,
    ) -> None:
        await self._db.execute(
            "UPDATE feedback_messages SET status = ?, forwarded_at = ? WHERE id = ?",
            (status.value, _iso(now) if status is FeedbackStatus.SENT else None, feedback_id),
        )

    async def list_recent(self, limit: int) -> list[FeedbackMessage]:
        rows = await self._db.fetch_all(
            "SELECT id, user_id, text, status, created_at, forwarded_at "
            "FROM feedback_messages ORDER BY created_at DESC, id DESC LIMIT ?",
            (limit,),
        )
        return [
            FeedbackMessage(
                id=int(row["id"]),
                user_id=int(row["user_id"]),
                text=str(row["text"]),
                status=FeedbackStatus(row["status"]),
                created_at=_dt(row["created_at"]),
                forwarded_at=_dt(row["forwarded_at"]) if row["forwarded_at"] else None,
            )
            for row in rows
        ]


class SqliteAnnouncementRepository:
    def __init__(self, db: SqliteDatabase) -> None:
        self._db = db

    async def create(self, text: str, created_by: int | None, now: datetime) -> Announcement:
        announcement_id = await self._db.insert(
            "INSERT INTO announcements (text, created_by, created_at) VALUES (?, ?, ?)",
            (text, created_by, _iso(now)),
        )
        return Announcement(
            id=announcement_id,
            text=text,
            created_by=created_by,
            created_at=now,
            sent_count=0,
            failed_count=0,
        )

    async def update_counts(self, announcement_id: int, sent: int, failed: int) -> None:
        await self._db.execute(
            "UPDATE announcements SET sent_count = ?, failed_count = ? WHERE id = ?",
            (sent, failed, announcement_id),
        )


def _atlas_account_from_row(row: aiosqlite.Row) -> AtlasAccount:
    return AtlasAccount(
        user_id=int(row["user_id"]),
        phone=str(row["phone"]),
        atlas_user_id=int(row["atlas_user_id"]) if row["atlas_user_id"] is not None else None,
        status=AtlasAccountStatus(row["status"]),
        created_at=_dt(row["created_at"]),
        updated_at=_dt(row["updated_at"]),
        verified_at=_dt(row["verified_at"]) if row["verified_at"] else None,
    )


def _passenger_profile_from_row(row: aiosqlite.Row) -> PassengerProfile:
    return PassengerProfile(
        user_id=int(row["user_id"]),
        first_name=str(row["first_name"]),
        last_name=str(row["last_name"]),
        created_at=_dt(row["created_at"]),
        updated_at=_dt(row["updated_at"]),
    )


def _auto_book_order_from_row(row: aiosqlite.Row) -> AutoBookOrder:
    return AutoBookOrder(
        id=int(row["id"]),
        user_id=int(row["user_id"]),
        track_id=int(row["track_id"]) if row["track_id"] is not None else None,
        atlas_order_id=str(row["atlas_order_id"]),
        ride_id=str(row["ride_id"]),
        status=AutoBookOrderStatus(row["status"]),
        city_from=str(row["city_from"]),
        city_to=str(row["city_to"]),
        travel_date=_date(row["travel_date"]) if row["travel_date"] else None,
        departure_time=_time(row["departure_time"]) if row["departure_time"] else None,
        passenger_name=str(row["passenger_name"]),
        pickup_stop=str(row["pickup_stop"]),
        discharge_stop=str(row["discharge_stop"]),
        price=int(row["price"]),
        ticket_number=row["ticket_number"],
        error=row["error"],
        created_at=_dt(row["created_at"]),
        updated_at=_dt(row["updated_at"]),
        reminder_sent_at=_dt(row["reminder_sent_at"]) if row["reminder_sent_at"] else None,
    )


def _auto_book_order_from_prefixed(row: aiosqlite.Row, prefix: str) -> AutoBookOrder:
    return AutoBookOrder(
        id=int(row[f"{prefix}id"]),
        user_id=int(row[f"{prefix}user_id"]),
        track_id=int(row[f"{prefix}track_id"]) if row[f"{prefix}track_id"] is not None else None,
        atlas_order_id=str(row[f"{prefix}atlas_order_id"]),
        ride_id=str(row[f"{prefix}ride_id"]),
        status=AutoBookOrderStatus(row[f"{prefix}status"]),
        city_from=str(row[f"{prefix}city_from"]),
        city_to=str(row[f"{prefix}city_to"]),
        travel_date=_date(row[f"{prefix}travel_date"]) if row[f"{prefix}travel_date"] else None,
        departure_time=_time(row[f"{prefix}departure_time"]) if row[f"{prefix}departure_time"] else None,
        passenger_name=str(row[f"{prefix}passenger_name"]),
        pickup_stop=str(row[f"{prefix}pickup_stop"]),
        discharge_stop=str(row[f"{prefix}discharge_stop"]),
        price=int(row[f"{prefix}price"]),
        ticket_number=row[f"{prefix}ticket_number"],
        error=row[f"{prefix}error"],
        created_at=_dt(row[f"{prefix}created_at"]),
        updated_at=_dt(row[f"{prefix}updated_at"]),
        reminder_sent_at=_dt(row[f"{prefix}reminder_sent_at"]) if row[f"{prefix}reminder_sent_at"] else None,
    )


class SqliteAtlasAccountRepository:
    def __init__(self, db: SqliteDatabase) -> None:
        self._db = db

    async def get(self, user_id: int) -> AtlasAccount | None:
        row = await self._db.fetch_one(
            f"SELECT {_ATLAS_ACCOUNT_COLUMNS} FROM atlas_accounts WHERE user_id = ?",
            (user_id,),
        )
        return _atlas_account_from_row(row) if row else None

    async def get_refresh_token(self, user_id: int) -> str | None:
        row = await self._db.fetch_one(
            "SELECT refresh_token FROM atlas_accounts WHERE user_id = ?",
            (user_id,),
        )
        return str(row["refresh_token"]) if row else None

    async def upsert(
        self,
        user_id: int,
        *,
        phone: str,
        atlas_user_id: int | None,
        refresh_token: str,
        now: datetime,
    ) -> AtlasAccount:
        stamp = _iso(now)
        await self._db.execute(
            "INSERT INTO atlas_accounts "
            "(user_id, phone, atlas_user_id, refresh_token, status, created_at, updated_at, verified_at) "
            "VALUES (?, ?, ?, ?, 'active', ?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET phone = excluded.phone, "
            "atlas_user_id = excluded.atlas_user_id, refresh_token = excluded.refresh_token, "
            "status = 'active', updated_at = excluded.updated_at, verified_at = excluded.verified_at",
            (user_id, phone, atlas_user_id, refresh_token, stamp, stamp, stamp),
        )
        account = await self.get(user_id)
        if account is None:
            raise RuntimeError("Failed to save atlas account")
        return account

    async def update_tokens(
        self,
        user_id: int,
        *,
        refresh_token: str,
        atlas_user_id: int | None,
        now: datetime,
    ) -> AtlasAccount | None:
        await self._db.execute(
            "UPDATE atlas_accounts SET refresh_token = ?, atlas_user_id = COALESCE(?, atlas_user_id), "
            "updated_at = ? WHERE user_id = ?",
            (refresh_token, atlas_user_id, _iso(now), user_id),
        )
        return await self.get(user_id)

    async def set_status(
        self,
        user_id: int,
        status: AtlasAccountStatus,
        now: datetime,
    ) -> AtlasAccount | None:
        await self._db.execute(
            "UPDATE atlas_accounts SET status = ?, updated_at = ? WHERE user_id = ?",
            (status.value, _iso(now), user_id),
        )
        return await self.get(user_id)

    async def delete(self, user_id: int) -> bool:
        count = await self._db.execute_rowcount("DELETE FROM atlas_accounts WHERE user_id = ?", (user_id,))
        return count > 0


class SqlitePassengerProfileRepository:
    def __init__(self, db: SqliteDatabase) -> None:
        self._db = db

    async def get(self, user_id: int) -> PassengerProfile | None:
        row = await self._db.fetch_one(
            "SELECT user_id, first_name, last_name, created_at, updated_at FROM passenger_profiles WHERE user_id = ?",
            (user_id,),
        )
        return _passenger_profile_from_row(row) if row else None

    async def save(
        self,
        user_id: int,
        first_name: str,
        last_name: str,
        now: datetime,
    ) -> PassengerProfile:
        stamp = _iso(now)
        await self._db.execute(
            "INSERT INTO passenger_profiles (user_id, first_name, last_name, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(user_id) DO UPDATE SET first_name = excluded.first_name, "
            "last_name = excluded.last_name, updated_at = excluded.updated_at",
            (user_id, first_name, last_name, stamp, stamp),
        )
        profile = await self.get(user_id)
        if profile is None:
            raise RuntimeError("Failed to save passenger profile")
        return profile

    async def delete(self, user_id: int) -> bool:
        count = await self._db.execute_rowcount(
            "DELETE FROM passenger_profiles WHERE user_id = ?",
            (user_id,),
        )
        return count > 0


class SqliteAutoBookOrderRepository:
    def __init__(self, db: SqliteDatabase) -> None:
        self._db = db

    async def create(
        self,
        user_id: int,
        *,
        track_id: int | None,
        atlas_order_id: str,
        ride_id: str,
        status: AutoBookOrderStatus,
        city_from: str,
        city_to: str,
        travel_date: date | None,
        departure_time: time | None,
        passenger_name: str,
        pickup_stop: str,
        discharge_stop: str,
        price: int,
        ticket_number: str | None,
        error: str | None,
        now: datetime,
    ) -> AutoBookOrder:
        stamp = _iso(now)
        order_id = await self._db.insert(
            "INSERT INTO auto_book_orders (user_id, track_id, atlas_order_id, ride_id, status, "
            "city_from, city_to, travel_date, departure_time, passenger_name, pickup_stop, "
            "discharge_stop, price, ticket_number, error, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                user_id,
                track_id,
                atlas_order_id,
                ride_id,
                status.value,
                city_from,
                city_to,
                travel_date.isoformat() if travel_date else None,
                departure_time.strftime("%H:%M") if departure_time else None,
                passenger_name,
                pickup_stop,
                discharge_stop,
                price,
                ticket_number,
                error,
                stamp,
                stamp,
            ),
        )
        order = await self.get(order_id)
        if order is None:
            raise RuntimeError("Failed to create auto-book order")
        return order

    async def get(self, order_id: int) -> AutoBookOrder | None:
        row = await self._db.fetch_one(
            f"SELECT {_AUTO_BOOK_ORDER_COLUMNS} FROM auto_book_orders WHERE id = ?",
            (order_id,),
        )
        return _auto_book_order_from_row(row) if row else None

    async def update_status(
        self,
        order_id: int,
        status: AutoBookOrderStatus,
        *,
        ticket_number: str | None = None,
        error: str | None = None,
        now: datetime,
    ) -> AutoBookOrder | None:
        await self._db.execute(
            "UPDATE auto_book_orders SET status = ?, ticket_number = COALESCE(?, ticket_number), "
            "error = ?, updated_at = ? WHERE id = ?",
            (status.value, ticket_number, error, _iso(now), order_id),
        )
        return await self.get(order_id)

    async def get_booked_for_track(self, track_id: int) -> AutoBookOrder | None:
        row = await self._db.fetch_one(
            f"SELECT {_AUTO_BOOK_ORDER_COLUMNS} FROM auto_book_orders "
            "WHERE track_id = ? AND status = 'booked' ORDER BY id DESC LIMIT 1",
            (track_id,),
        )
        return _auto_book_order_from_row(row) if row else None

    async def get_by_atlas_order_id(self, user_id: int, atlas_order_id: str) -> AutoBookOrder | None:
        row = await self._db.fetch_one(
            f"SELECT {_AUTO_BOOK_ORDER_COLUMNS} FROM auto_book_orders "
            "WHERE user_id = ? AND atlas_order_id = ? ORDER BY id DESC LIMIT 1",
            (user_id, atlas_order_id),
        )
        return _auto_book_order_from_row(row) if row else None

    async def list_booked_pending_reminders(self, today: date) -> list[tuple[AutoBookOrder, User]]:
        query = pending_reminder_query(today)
        rows = await self._db.fetch_all(
            "SELECT "
            "o.id AS o_id, o.user_id AS o_user_id, o.track_id AS o_track_id, "
            "o.atlas_order_id AS o_atlas_order_id, o.ride_id AS o_ride_id, o.status AS o_status, "
            "o.city_from AS o_city_from, o.city_to AS o_city_to, o.travel_date AS o_travel_date, "
            "o.departure_time AS o_departure_time, o.passenger_name AS o_passenger_name, "
            "o.pickup_stop AS o_pickup_stop, o.discharge_stop AS o_discharge_stop, o.price AS o_price, "
            "o.ticket_number AS o_ticket_number, o.error AS o_error, o.created_at AS o_created_at, "
            "o.updated_at AS o_updated_at, o.reminder_sent_at AS o_reminder_sent_at, "
            "u.user_id AS u_user_id, u.chat_id AS u_chat_id, u.username AS u_username, "
            "u.first_name AS u_first_name, u.last_name AS u_last_name, "
            "u.language_code AS u_language_code, u.is_active AS u_is_active, u.role AS u_role, "
            "u.timezone AS u_timezone, u.created_at AS u_created_at, u.updated_at AS u_updated_at, "
            "u.last_seen_at AS u_last_seen_at, "
            "u.auto_book_enabled AS u_auto_book_enabled, "
            "u.auto_book_track_limit AS u_auto_book_track_limit, "
            "u.notify_limit AS u_notify_limit, u.track_limit AS u_track_limit, "
            "u.reminder_hours AS u_reminder_hours "
            "FROM auto_book_orders o JOIN users u ON u.user_id = o.user_id "
            "WHERE o.status = ? AND o.reminder_sent_at IS NULL AND o.travel_date >= ?",
            (query.status.value, query.min_travel_date.isoformat()),
        )
        pairs = [(_auto_book_order_from_prefixed(row, "o_"), _user_from_prefixed(row, "u_")) for row in rows]
        return select_pending_departure_reminders(pairs, today)

    async def mark_reminder_sent(self, order_id: int, now: datetime) -> AutoBookOrder | None:
        assignments, params = _sql_set_clause(reminder_sent_update(now))
        updated = await self._db.execute_rowcount(
            f"UPDATE auto_book_orders SET {assignments} WHERE id = ? AND reminder_sent_at IS NULL",
            [*params, order_id],
        )
        if updated == 0:
            return None
        return await self.get(order_id)
