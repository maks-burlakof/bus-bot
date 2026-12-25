from dataclasses import dataclass
from enum import StrEnum

from bus_bot.domain.constants import MAX_AUTO_BOOK_TRACK_LIMIT
from bus_bot.domain.models import AccessRequestStatus, TelegramProfile, User, UserRole
from bus_bot.ports.clock import Clock
from bus_bot.ports.database import Database


class StartResult(StrEnum):
    NEW = "new"
    EXISTING = "existing"


@dataclass(frozen=True, slots=True)
class StartOutcome:
    result: StartResult
    user: User


class StartUserUseCase:
    def __init__(
        self,
        db: Database,
        clock: Clock,
        *,
        admin_chat_id: int,
        default_timezone: str,
    ) -> None:
        self._db = db
        self._clock = clock
        self._admin_chat_id = admin_chat_id
        self._default_timezone = default_timezone

    async def __call__(self, profile: TelegramProfile) -> StartOutcome:
        now = self._clock.now()
        is_admin = profile.chat_id == self._admin_chat_id or profile.user_id == self._admin_chat_id
        user = await self._db.users.get(profile.user_id)
        if user is None:
            role = UserRole.ADMIN if is_admin else UserRole.USER
            user = await self._db.users.create(
                profile,
                role=role,
                timezone=self._default_timezone,
                now=now,
                is_active=is_admin,
            )
            return StartOutcome(StartResult.NEW, user)
        updated = await self._db.users.update_profile(profile, now) or user
        if is_admin or updated.role is UserRole.ADMIN:
            activated = await self._db.users.set_active(profile.user_id, True, now)
            updated = activated or updated
        await self._db.users.touch(profile.user_id, now)
        return StartOutcome(StartResult.EXISTING, updated)


class GetUserUseCase:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def __call__(self, user_id: int) -> User | None:
        return await self._db.users.get(user_id)


@dataclass(frozen=True, slots=True)
class AutoBookSettingsOutcome:
    user: User
    disabled_track_ids: tuple[int, ...] = ()


class SetAutoBookSettingsUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(
        self,
        user_id: int,
        *,
        enabled: bool,
        limit: int,
    ) -> AutoBookSettingsOutcome | None:
        if not 0 <= limit <= MAX_AUTO_BOOK_TRACK_LIMIT:
            raise ValueError("auto-book track limit out of range")
        now = self._clock.now()
        updated = await self._db.users.set_auto_book(
            user_id,
            enabled=enabled,
            limit=limit,
            now=now,
        )
        if updated is None:
            return None
        tracks = [track for track in await self._db.tracks.list_active(user_id) if track.auto_book]
        if not enabled:
            to_disable = tracks
        else:
            ordered = sorted(tracks, key=lambda track: track.id)
            keep = {track.id for track in ordered[:limit]}
            to_disable = [track for track in tracks if track.id not in keep]
        for track in to_disable:
            await self._db.tracks.set_auto_book(track.id, user_id, False, now)
        return AutoBookSettingsOutcome(
            user=updated,
            disabled_track_ids=tuple(track.id for track in to_disable),
        )


class IsUserActiveUseCase:
    def __init__(self, db: Database, *, admin_chat_id: int | None = None) -> None:
        self._db = db
        self._admin_chat_id = admin_chat_id

    async def __call__(self, user_id: int) -> bool:
        if self._admin_chat_id is not None and user_id == self._admin_chat_id:
            return True
        user = await self._db.users.get(user_id)
        if user is not None and user.role is UserRole.ADMIN:
            return True
        if await self._db.banned_users.get(user_id) is not None:
            return False
        return bool(user and user.is_active)


class ListUsersUseCase:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def __call__(self) -> list[User]:
        return await self._db.users.list_all()


class BanUserUseCase:
    def __init__(
        self,
        db: Database,
        clock: Clock,
        *,
        admin_chat_id: int | None = None,
    ) -> None:
        self._db = db
        self._clock = clock
        self._admin_chat_id = admin_chat_id

    async def __call__(self, user_id: int, *, banned_by: int | None = None) -> User | None:
        user = await self._db.users.get(user_id)
        if user is None:
            return None
        if user.role is UserRole.ADMIN or user_id == self._admin_chat_id:
            return None
        now = self._clock.now()
        pending = await self._db.access_requests.get_pending(user_id)
        if pending is not None:
            await self._db.access_requests.decide(
                pending.id,
                AccessRequestStatus.BANNED,
                banned_by,
                now,
            )
        await self._db.banned_users.add(user_id, banned_by=banned_by, now=now)
        return await self._db.users.set_active(user_id, False, now)


@dataclass(frozen=True, slots=True)
class Statistics:
    users: int
    notify_dates: int
    tracked_rides: int


class GetStatisticsUseCase:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def __call__(self) -> Statistics:
        return Statistics(
            users=await self._db.users.count(),
            notify_dates=await self._db.notifications.count_active(),
            tracked_rides=await self._db.tracks.count_active(),
        )


@dataclass(frozen=True, slots=True)
class UserOverview:
    notify_dates: int
    tracked_rides: int
    favorites: int


class GetUserOverviewUseCase:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def __call__(self, user_id: int) -> UserOverview:
        return UserOverview(
            notify_dates=len(await self._db.notifications.list_active(user_id)),
            tracked_rides=len(await self._db.tracks.list_active(user_id)),
            favorites=len(await self._db.favorites.list(user_id)),
        )
