from __future__ import annotations

from datetime import date, time, timedelta

import pytest

from bus_bot.adapters.db.sqlite import SqliteDatabase
from bus_bot.domain.constants import DEFAULT_REMINDER_HOURS, REMINDER_HOUR_OPTIONS
from bus_bot.domain.models import AutoBookOrder, AutoBookOrderStatus, TelegramProfile, UserRole
from bus_bot.use_cases.departure_reminders import (
    DepartureReminderJobUseCase,
    MarkDepartureReminderSentUseCase,
)
from bus_bot.use_cases.users import SetReminderHoursUseCase
from tests.fakes import FixedClock, make_profile


async def _create_order(
    db: SqliteDatabase,
    clock: FixedClock,
    user_id: int,
    *,
    travel_date: date,
    departure_time: time,
    status: AutoBookOrderStatus = AutoBookOrderStatus.BOOKED,
    atlas_order_id: str = "atlas-order-1",
) -> AutoBookOrder:
    return await db.auto_book_orders.create(
        user_id,
        track_id=None,
        atlas_order_id=atlas_order_id,
        ride_id="ride-1",
        status=status,
        city_from="Витебск",
        city_to="Минск",
        travel_date=travel_date,
        departure_time=departure_time,
        passenger_name="Test User",
        pickup_stop="ЖД Вокзал",
        discharge_stop="Автовокзал",
        price=13,
        ticket_number="ims4:123456",
        error=None,
        now=clock.now(),
    )


async def test_set_reminder_hours_options_and_validation(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
) -> None:
    stored = await db.users.get(user.user_id)
    assert stored is not None
    assert stored.reminder_hours == DEFAULT_REMINDER_HOURS == 3

    use_case = SetReminderHoursUseCase(db, clock)
    for hours in REMINDER_HOUR_OPTIONS:
        updated = await use_case(user.user_id, hours)
        assert updated is not None
        assert updated.reminder_hours == hours

    for invalid in (0, 2, 25):
        with pytest.raises(ValueError):
            await use_case(user.user_id, invalid)
    stored = await db.users.get(user.user_id)
    assert stored is not None and stored.reminder_hours == REMINDER_HOUR_OPTIONS[-1]


async def test_departure_reminder_job_due_window_and_once(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
) -> None:
    today = clock.today()
    due = await _create_order(
        db,
        clock,
        user.user_id,
        travel_date=today,
        departure_time=time(15, 0),
        atlas_order_id="due",
    )
    later = await _create_order(
        db,
        clock,
        user.user_id,
        travel_date=today,
        departure_time=time(16, 1),
        atlas_order_id="later",
    )
    departed = await _create_order(
        db,
        clock,
        user.user_id,
        travel_date=today,
        departure_time=time(11, 0),
        atlas_order_id="departed",
    )
    await _create_order(
        db,
        clock,
        user.user_id,
        travel_date=today,
        departure_time=time(14, 0),
        status=AutoBookOrderStatus.CANCELLED,
        atlas_order_id="cancelled",
    )

    second_profile = make_profile(user_id=2002, username="second")
    await db.users.create(
        second_profile,
        role=UserRole.USER,
        timezone="Europe/Minsk",
        now=clock.now(),
    )
    await db.users.set_active(second_profile.user_id, False, clock.now())
    await _create_order(
        db,
        clock,
        second_profile.user_id,
        travel_date=today,
        departure_time=time(15, 0),
        atlas_order_id="inactive-user",
    )

    job = DepartureReminderJobUseCase(db, clock)
    outcome = await job()
    assert [candidate.order.id for candidate in outcome.candidates] == [due.id]
    assert outcome.candidates[0].user.user_id == user.user_id
    assert departed.id not in {candidate.order.id for candidate in outcome.candidates}

    mark = MarkDepartureReminderSentUseCase(db, clock)
    marked = await mark(due.id)
    assert marked is not None and marked.reminder_sent_at == clock.now()
    assert (await job()).candidates == []

    clock.set(clock.now() + timedelta(hours=1, minutes=1))
    outcome = await job()
    assert [candidate.order.id for candidate in outcome.candidates] == [later.id]


async def test_departure_reminder_job_uses_user_setting(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
) -> None:
    await SetReminderHoursUseCase(db, clock)(user.user_id, 1)
    order = await _create_order(
        db,
        clock,
        user.user_id,
        travel_date=clock.today(),
        departure_time=time(13, 30),
    )
    job = DepartureReminderJobUseCase(db, clock)
    assert (await job()).candidates == []

    clock.set(clock.now() + timedelta(minutes=30))
    outcome = await job()
    assert [candidate.order.id for candidate in outcome.candidates] == [order.id]
