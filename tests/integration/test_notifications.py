from __future__ import annotations

from datetime import timedelta

from bus_bot.adapters.db.sqlite import SqliteDatabase
from bus_bot.domain.constants import DEFAULT_NOTIFY_LIMIT
from bus_bot.domain.models import NotifyStatus, TelegramProfile
from bus_bot.use_cases.notifications import (
    AddNotifyDateUseCase,
    AddNotifyResult,
    CheckNotifyDateUseCase,
    CheckNotifyResult,
    MarkNotifyNotifiedUseCase,
    NotifyUsersJobUseCase,
    RemoveNotifyDateUseCase,
)
from tests.fakes import FakeRideProvider, FixedClock


async def test_add_notify_date_limits_and_window(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
) -> None:
    use_case = AddNotifyDateUseCase(db, clock)
    for offset in range(DEFAULT_NOTIFY_LIMIT):
        await db.notifications.create(user.user_id, clock.today() + timedelta(days=30 + offset), clock.now())
    outcome = await use_case(user.user_id, clock.today() + timedelta(days=60))
    assert outcome.result is AddNotifyResult.LIMIT_EXCEEDED
    assert outcome.limit == DEFAULT_NOTIFY_LIMIT


async def test_add_notify_date_window(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
) -> None:
    use_case = AddNotifyDateUseCase(db, clock)
    too_close = await use_case(user.user_id, clock.today() + timedelta(days=29))
    assert too_close.result is AddNotifyResult.BUSES_AVAILABLE
    added = await use_case(user.user_id, clock.today() + timedelta(days=30))
    assert added.result is AddNotifyResult.ADDED
    assert added.subscription is not None
    duplicate = await use_case(user.user_id, clock.today() + timedelta(days=30))
    assert duplicate.result is AddNotifyResult.ALREADY_EXISTS


async def test_remove_notify_date(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
) -> None:
    subscription = await db.notifications.create(user.user_id, clock.today() + timedelta(days=30), clock.now())
    use_case = RemoveNotifyDateUseCase(db, clock)
    removed = await use_case(subscription.id, user.user_id)
    assert removed is not None
    assert removed.status is NotifyStatus.CANCELLED
    assert await use_case(subscription.id, user.user_id) is None


async def test_check_notify_date(
    db: SqliteDatabase,
    clock: FixedClock,
    provider: FakeRideProvider,
) -> None:
    use_case = CheckNotifyDateUseCase(provider, check_from="Шумилино", check_to="Минск")
    assert await use_case(clock.today() + timedelta(days=30)) is CheckNotifyResult.AVAILABLE
    provider.rides = []
    assert await use_case(clock.today() + timedelta(days=30)) is CheckNotifyResult.NOT_AVAILABLE


async def test_notify_job_candidates_and_expiry(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
) -> None:
    due = await db.notifications.create(user.user_id, clock.today() + timedelta(days=10), clock.now())
    past = await db.notifications.create(user.user_id, clock.today() - timedelta(days=1), clock.now())
    outcome = await NotifyUsersJobUseCase(db, clock)()
    assert len(outcome.candidates) == 1
    assert outcome.candidates[0].subscription.id == due.id
    assert outcome.expired == 1
    expired = await db.notifications.get(past.id)
    assert expired is not None and expired.status is NotifyStatus.EXPIRED

    await MarkNotifyNotifiedUseCase(db, clock)(due.id)
    notified = await db.notifications.get(due.id)
    assert notified is not None and notified.status is NotifyStatus.NOTIFIED
