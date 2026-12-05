from dataclasses import dataclass
from enum import StrEnum

from bus_bot.domain.models import TelegramProfile, User, UserRole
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
        user = await self._db.users.get(profile.user_id)
        if user is None:
            role = UserRole.ADMIN if profile.chat_id == self._admin_chat_id else UserRole.USER
            user = await self._db.users.create(
                profile,
                role=role,
                timezone=self._default_timezone,
                now=now,
            )
            return StartOutcome(StartResult.NEW, user)
        updated = await self._db.users.update_profile(profile, now)
        await self._db.users.touch(profile.user_id, now)
        return StartOutcome(StartResult.EXISTING, updated or user)


class GetUserUseCase:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def __call__(self, user_id: int) -> User | None:
        return await self._db.users.get(user_id)


class IsUserActiveUseCase:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def __call__(self, user_id: int) -> bool:
        user = await self._db.users.get(user_id)
        return bool(user and user.is_active)


class ListUsersUseCase:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def __call__(self) -> list[User]:
        return await self._db.users.list_all()


class BanUserUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(self, user_id: int) -> User | None:
        return await self._db.users.set_active(user_id, False, self._clock.now())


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
