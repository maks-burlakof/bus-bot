from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum

from bus_bot.domain.constants import DEFAULT_NOTIFY_LIMIT, NOTIFY_HORIZON_DAYS, TIME_DELTA_DAYS
from bus_bot.domain.models import NotifySubscription, SystemStateKey, User
from bus_bot.ports.clock import Clock
from bus_bot.ports.database import Database
from bus_bot.ports.provider import RideProvider


class AddNotifyResult(StrEnum):
    ADDED = "added"
    LIMIT_EXCEEDED = "limit_exceeded"
    BUSES_AVAILABLE = "buses_available"
    ALREADY_EXISTS = "already_exists"


@dataclass(frozen=True, slots=True)
class AddNotifyOutcome:
    result: AddNotifyResult
    subscription: NotifySubscription | None = None
    limit: int = DEFAULT_NOTIFY_LIMIT


class AddNotifyDateUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(self, user_id: int, travel_date: date) -> AddNotifyOutcome:
        user = await self._db.users.get(user_id)
        limit = user.notify_limit if user is not None else DEFAULT_NOTIFY_LIMIT
        active = await self._db.notifications.list_active(user_id)
        if len(active) >= limit:
            return AddNotifyOutcome(AddNotifyResult.LIMIT_EXCEEDED, limit=limit)
        if (travel_date - self._clock.today()).days <= TIME_DELTA_DAYS:
            return AddNotifyOutcome(AddNotifyResult.BUSES_AVAILABLE, limit=limit)
        if any(item.travel_date == travel_date for item in active):
            return AddNotifyOutcome(AddNotifyResult.ALREADY_EXISTS, limit=limit)
        subscription = await self._db.notifications.create(user_id, travel_date, self._clock.now())
        return AddNotifyOutcome(AddNotifyResult.ADDED, subscription, limit=limit)


class RemoveNotifyDateUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(self, subscription_id: int, user_id: int) -> NotifySubscription | None:
        return await self._db.notifications.cancel(subscription_id, user_id, self._clock.now())


class GetNotifySubscriptionUseCase:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def __call__(self, subscription_id: int, user_id: int) -> NotifySubscription | None:
        subscription = await self._db.notifications.get(subscription_id)
        if subscription is None or subscription.user_id != user_id:
            return None
        return subscription


class ListNotifyDatesUseCase:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def __call__(self, user_id: int) -> list[NotifySubscription]:
        return await self._db.notifications.list_active(user_id)


class CheckNotifyResult(StrEnum):
    AVAILABLE = "available"
    NOT_AVAILABLE = "not_available"


class CheckNotifyDateUseCase:
    def __init__(
        self,
        provider: RideProvider,
        *,
        check_from: str,
        check_to: str,
    ) -> None:
        self._provider = provider
        self._check_from = check_from
        self._check_to = check_to

    async def __call__(self, travel_date: date) -> CheckNotifyResult:
        rides = await self._provider.search(self._check_from, self._check_to, travel_date)
        if rides:
            return CheckNotifyResult.AVAILABLE
        return CheckNotifyResult.NOT_AVAILABLE


@dataclass(frozen=True, slots=True)
class NotifyCandidate:
    user: User
    subscription: NotifySubscription


@dataclass(frozen=True, slots=True)
class NotifyJobOutcome:
    candidates: list[NotifyCandidate]
    expired: int


class NotifyUsersJobUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(self) -> NotifyJobOutcome:
        today = self._clock.today()
        horizon = today + timedelta(days=NOTIFY_HORIZON_DAYS)
        await self._db.system.set(SystemStateKey.REMINDER_NOTIFY_TIME, self._clock.now(), self._clock.now())
        rows = await self._db.notifications.list_due(horizon)
        candidates: list[NotifyCandidate] = []
        expired = 0
        for subscription, user in rows:
            if subscription.travel_date < today:
                await self._db.notifications.expire(subscription.id)
                expired += 1
                continue
            candidates.append(NotifyCandidate(user=user, subscription=subscription))
        return NotifyJobOutcome(candidates=candidates, expired=expired)


class MarkNotifyNotifiedUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(self, subscription_id: int) -> None:
        await self._db.notifications.mark_notified(subscription_id, self._clock.now())
