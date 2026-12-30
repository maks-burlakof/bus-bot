from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from datetime import date, time, timedelta
from pathlib import Path

import pytest
import pytest_asyncio

from bus_bot.adapters.db.migrations import run_migrations
from bus_bot.adapters.db.mongodb import MongoDatabase
from bus_bot.adapters.db.sqlite import SqliteDatabase
from bus_bot.domain.models import (
    AutoBookOrder,
    AutoBookOrderStatus,
    TelegramProfile,
    TrackedRide,
    TrackStatus,
    UserRole,
)
from bus_bot.ports.database import Database
from tests.fakes import FixedClock, make_profile

MONGO_URL = os.environ.get("MONGO_TEST_URL")

BACKEND_PARAMS = [pytest.param("sqlite", id="sqlite")]
if MONGO_URL:
    BACKEND_PARAMS.append(pytest.param("mongo", id="mongo"))


@pytest_asyncio.fixture(params=BACKEND_PARAMS)
async def contract_db(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[Database]:
    if request.param == "sqlite":
        path = tmp_path / "lifecycle-contract.db"
        await run_migrations(path, "Europe/Minsk")
        sqlite = SqliteDatabase(path)
        await sqlite.connect()
        try:
            yield sqlite
        finally:
            await sqlite.close()
        return

    assert MONGO_URL is not None
    mongo = MongoDatabase(MONGO_URL, f"bus_bot_lifecycle_{uuid.uuid4().hex}")
    await mongo.connect()
    try:
        yield mongo
    finally:
        await mongo.drop()
        await mongo.close()


async def _create_user(
    db: Database,
    clock: FixedClock,
    *,
    user_id: int = 1001,
    active: bool = True,
) -> TelegramProfile:
    profile = make_profile(user_id=user_id, chat_id=user_id)
    await db.users.create(
        profile,
        role=UserRole.USER,
        timezone="Europe/Minsk",
        now=clock.now(),
    )
    if not active:
        await db.users.set_active(user_id, False, clock.now())
    return profile


async def _create_track(
    db: Database,
    clock: FixedClock,
    user_id: int,
    *,
    travel_date: date | None = None,
    departure_time: time = time(4, 30),
    city_from: str = "Витебск",
    city_to: str = "Минск",
) -> TrackedRide:
    return await db.tracks.create(
        user_id,
        travel_date if travel_date is not None else clock.today() + timedelta(days=5),
        city_from,
        city_to,
        departure_time,
        clock.now(),
    )


async def _create_order(
    db: Database,
    clock: FixedClock,
    user_id: int,
    *,
    atlas_order_id: str,
    status: AutoBookOrderStatus = AutoBookOrderStatus.BOOKED,
    travel_date: date | None,
    departure_time: time | None = time(12, 0),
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


async def test_update_status_transitions(contract_db: Database, clock: FixedClock) -> None:
    profile = await _create_user(contract_db, clock)
    found_track = await _create_track(contract_db, clock, profile.user_id)
    booked_track = await _create_track(contract_db, clock, profile.user_id, departure_time=time(6, 0))
    cancelled_track = await _create_track(contract_db, clock, profile.user_id, departure_time=time(8, 0))
    expired_track = await _create_track(contract_db, clock, profile.user_id, departure_time=time(9, 0))

    first = clock.now()
    found = await contract_db.tracks.update_status(found_track.id, TrackStatus.FOUND, first)
    assert found is not None
    assert found.status is TrackStatus.FOUND
    assert found.found_at == first
    assert found.updated_at == first

    second = first + timedelta(minutes=1)
    booked = await contract_db.tracks.update_status(booked_track.id, TrackStatus.BOOKED, second)
    assert booked is not None
    assert booked.status is TrackStatus.BOOKED
    assert booked.found_at == second
    assert booked.updated_at == second

    third = first + timedelta(minutes=2)
    cancelled = await contract_db.tracks.update_status(cancelled_track.id, TrackStatus.CANCELLED, third)
    assert cancelled is not None
    assert cancelled.status is TrackStatus.CANCELLED
    assert cancelled.found_at is None
    assert cancelled.updated_at == third

    fourth = first + timedelta(minutes=3)
    expired = await contract_db.tracks.update_status(expired_track.id, TrackStatus.EXPIRED, fourth)
    assert expired is not None
    assert expired.status is TrackStatus.EXPIRED
    assert expired.found_at is None
    assert expired.updated_at == fourth

    repeated = await contract_db.tracks.update_status(found_track.id, TrackStatus.EXPIRED, fourth)
    assert repeated is None
    stored = await contract_db.tracks.get(found_track.id)
    assert stored is not None and stored.status is TrackStatus.FOUND and stored.found_at == first


async def test_reactivate_from_found_booked_and_cancelled(contract_db: Database, clock: FixedClock) -> None:
    profile = await _create_user(contract_db, clock)
    tracks: dict[TrackStatus, TrackedRide] = {}
    for status, departure_time in (
        (TrackStatus.FOUND, time(4, 30)),
        (TrackStatus.BOOKED, time(6, 0)),
        (TrackStatus.CANCELLED, time(8, 0)),
    ):
        track = await _create_track(contract_db, clock, profile.user_id, departure_time=departure_time)
        await contract_db.tracks.update_check(
            track.id,
            checks_count=3,
            checked_at=clock.now(),
            free_seats=1,
            price=35,
            now=clock.now(),
        )
        updated = await contract_db.tracks.update_status(track.id, status, clock.now())
        assert updated is not None
        tracks[status] = updated

    for track in tracks.values():
        reactivated_at = clock.now() + timedelta(minutes=5)
        reactivated = await contract_db.tracks.reactivate(track.id, profile.user_id, reactivated_at)
        assert reactivated is not None
        assert reactivated.status is TrackStatus.ACTIVE
        assert reactivated.checks_count == 0
        assert reactivated.found_at is None
        assert reactivated.retry_at == reactivated_at
        assert reactivated.updated_at == reactivated_at
        assert await contract_db.tracks.reactivate(track.id, profile.user_id, reactivated_at) is None

    other_user = await _create_user(contract_db, clock, user_id=2002)
    cancelled = tracks[TrackStatus.CANCELLED]
    forbidden = await contract_db.tracks.reactivate(cancelled.id, other_user.user_id, clock.now())
    assert forbidden is None

    expired = await _create_track(contract_db, clock, profile.user_id, departure_time=time(10, 0))
    await contract_db.tracks.update_status(expired.id, TrackStatus.EXPIRED, clock.now())
    assert await contract_db.tracks.reactivate(expired.id, profile.user_id, clock.now()) is None


async def test_schedule_retry_from_active_and_found(contract_db: Database, clock: FixedClock) -> None:
    profile = await _create_user(contract_db, clock)
    active = await _create_track(contract_db, clock, profile.user_id)
    retry_at = clock.now() + timedelta(minutes=5)
    scheduled = await contract_db.tracks.schedule_retry(active.id, retry_at, clock.now())
    assert scheduled is not None
    assert scheduled.status is TrackStatus.ACTIVE
    assert scheduled.retry_at == retry_at
    assert scheduled.updated_at == clock.now()

    found = await _create_track(contract_db, clock, profile.user_id, departure_time=time(6, 0))
    found_at = clock.now() + timedelta(minutes=1)
    updated = await contract_db.tracks.update_status(found.id, TrackStatus.FOUND, found_at)
    assert updated is not None
    retry_time = found_at + timedelta(minutes=5)
    retry = await contract_db.tracks.schedule_retry(found.id, retry_time, retry_time)
    assert retry is not None
    assert retry.status is TrackStatus.ACTIVE
    assert retry.retry_at == retry_time
    assert retry.found_at == found_at
    assert retry.updated_at == retry_time

    cancelled = await _create_track(contract_db, clock, profile.user_id, departure_time=time(8, 0))
    await contract_db.tracks.update_status(cancelled.id, TrackStatus.CANCELLED, clock.now())
    assert await contract_db.tracks.schedule_retry(cancelled.id, retry_time, retry_time) is None
    stored = await contract_db.tracks.get(cancelled.id)
    assert stored is not None and stored.status is TrackStatus.CANCELLED and stored.retry_at is None


async def test_disable_auto_book_for_departure_contract(contract_db: Database, clock: FixedClock) -> None:
    profile = await _create_user(contract_db, clock)
    eligible = await _create_track(contract_db, clock, profile.user_id)
    enabled = await contract_db.tracks.set_auto_book(eligible.id, profile.user_id, True, clock.now())
    assert enabled is not None and enabled.auto_book

    cutoff = clock.now() + timedelta(minutes=2)
    disabled = await contract_db.tracks.disable_auto_book_for_departure(eligible.id, cutoff)
    assert disabled is not None
    assert disabled.status is TrackStatus.ACTIVE
    assert disabled.auto_book is False
    assert disabled.auto_book_disabled_at == cutoff
    assert disabled.updated_at == cutoff

    later = cutoff + timedelta(minutes=1)
    assert await contract_db.tracks.disable_auto_book_for_departure(eligible.id, later) is None
    stored = await contract_db.tracks.get(eligible.id)
    assert stored is not None and stored.auto_book_disabled_at == cutoff and stored.updated_at == cutoff

    reenabled = await contract_db.tracks.set_auto_book(eligible.id, profile.user_id, True, later)
    assert reenabled is not None and reenabled.auto_book
    assert await contract_db.tracks.disable_auto_book_for_departure(eligible.id, later) is None

    without_flag = await _create_track(contract_db, clock, profile.user_id, departure_time=time(6, 0))
    assert await contract_db.tracks.disable_auto_book_for_departure(without_flag.id, cutoff) is None

    cancelled = await _create_track(contract_db, clock, profile.user_id, departure_time=time(8, 0))
    await contract_db.tracks.set_auto_book(cancelled.id, profile.user_id, True, clock.now())
    await contract_db.tracks.update_status(cancelled.id, TrackStatus.CANCELLED, clock.now())
    assert await contract_db.tracks.disable_auto_book_for_departure(cancelled.id, cutoff) is None
    stored_cancelled = await contract_db.tracks.get(cancelled.id)
    assert stored_cancelled is not None and stored_cancelled.auto_book is True
    assert stored_cancelled.auto_book_disabled_at is None


async def test_cleanup_inactive_dedup_and_retention(contract_db: Database, clock: FixedClock) -> None:
    profile = await _create_user(contract_db, clock)
    today = clock.today()
    base = clock.now()

    async def make_track(
        *,
        offset: int,
        travel_date: date,
        city_from: str = "Витебск",
        city_to: str = "Минск",
        departure_time: time = time(4, 30),
        status: TrackStatus | None = TrackStatus.CANCELLED,
    ) -> TrackedRide:
        clock.set(base + timedelta(minutes=offset))
        track = await contract_db.tracks.create(
            profile.user_id,
            travel_date,
            city_from,
            city_to,
            departure_time,
            clock.now(),
        )
        if status is not None:
            await contract_db.tracks.update_status(track.id, status, clock.now())
        return track

    past = await make_track(offset=0, travel_date=today - timedelta(days=1))
    older_duplicate = await make_track(offset=1, travel_date=today + timedelta(days=1))
    newer_duplicate = await make_track(
        offset=2,
        travel_date=today + timedelta(days=1),
        departure_time=time(6, 0),
        status=TrackStatus.EXPIRED,
    )
    keep_d = await make_track(
        offset=3,
        travel_date=today + timedelta(days=2),
        status=TrackStatus.FOUND,
    )
    keep_e = await make_track(
        offset=4,
        travel_date=today + timedelta(days=3),
        city_from="Минск",
        city_to="Витебск",
        status=TrackStatus.BOOKED,
    )
    keep_f = await make_track(
        offset=5,
        travel_date=today + timedelta(days=4),
        city_from="Минск",
        city_to="Витебск",
    )
    active = await make_track(
        offset=6,
        travel_date=today + timedelta(days=5),
        status=None,
    )

    kept = await contract_db.tracks.cleanup_inactive(profile.user_id, today, 2)
    assert [track.id for track in kept] == [keep_f.id, keep_e.id]
    for removed in (past, older_duplicate, newer_duplicate, keep_d):
        assert await contract_db.tracks.get(removed.id) is None
    for remaining in (keep_f, keep_e, active):
        assert await contract_db.tracks.get(remaining.id) is not None
    inactive = await contract_db.tracks.list_inactive(profile.user_id)
    assert [track.id for track in inactive] == [keep_f.id, keep_e.id]
    history = await contract_db.tracks.list_history(profile.user_id, 10)
    assert {track.id for track in history} == {keep_f.id, keep_e.id}


async def test_list_booked_pending_reminders_filters_and_order(
    contract_db: Database,
    clock: FixedClock,
) -> None:
    active_user = await _create_user(contract_db, clock, user_id=1001)
    second_user = await _create_user(contract_db, clock, user_id=1002)
    inactive_user = await _create_user(contract_db, clock, user_id=1003, active=False)
    today = clock.today()

    later_today = await _create_order(
        contract_db,
        clock,
        active_user.user_id,
        atlas_order_id="later-today",
        travel_date=today,
        departure_time=time(15, 0),
    )
    earlier_today = await _create_order(
        contract_db,
        clock,
        second_user.user_id,
        atlas_order_id="earlier-today",
        travel_date=today,
        departure_time=time(12, 0),
    )
    same_time = await _create_order(
        contract_db,
        clock,
        active_user.user_id,
        atlas_order_id="same-time",
        travel_date=today,
        departure_time=time(15, 0),
    )
    tomorrow = await _create_order(
        contract_db,
        clock,
        active_user.user_id,
        atlas_order_id="tomorrow",
        travel_date=today + timedelta(days=1),
        departure_time=time(4, 30),
    )
    await _create_order(
        contract_db,
        clock,
        active_user.user_id,
        atlas_order_id="past",
        travel_date=today - timedelta(days=1),
    )
    await _create_order(
        contract_db,
        clock,
        active_user.user_id,
        atlas_order_id="no-departure",
        travel_date=today,
        departure_time=None,
    )
    await _create_order(
        contract_db,
        clock,
        active_user.user_id,
        atlas_order_id="no-date",
        travel_date=None,
    )
    await _create_order(
        contract_db,
        clock,
        active_user.user_id,
        atlas_order_id="cancelled",
        status=AutoBookOrderStatus.CANCELLED,
        travel_date=today + timedelta(days=1),
    )
    await _create_order(
        contract_db,
        clock,
        active_user.user_id,
        atlas_order_id="failed",
        status=AutoBookOrderStatus.FAILED,
        travel_date=today + timedelta(days=1),
    )
    sent = await _create_order(
        contract_db,
        clock,
        active_user.user_id,
        atlas_order_id="sent",
        travel_date=today + timedelta(days=1),
    )
    marked = await contract_db.auto_book_orders.mark_reminder_sent(sent.id, clock.now())
    assert marked is not None
    await _create_order(
        contract_db,
        clock,
        inactive_user.user_id,
        atlas_order_id="inactive-user",
        travel_date=today,
    )

    pending = await contract_db.auto_book_orders.list_booked_pending_reminders(today)
    assert [order.id for order, _ in pending] == [
        earlier_today.id,
        later_today.id,
        same_time.id,
        tomorrow.id,
    ]
    assert {user.user_id for _, user in pending} == {active_user.user_id, second_user.user_id}
    assert all(user.is_active for _, user in pending)


async def test_mark_reminder_sent_first_call_and_noop(contract_db: Database, clock: FixedClock) -> None:
    profile = await _create_user(contract_db, clock)
    order = await _create_order(
        contract_db,
        clock,
        profile.user_id,
        atlas_order_id="reminder-order",
        travel_date=clock.today() + timedelta(days=1),
    )

    first_at = clock.now() + timedelta(minutes=5)
    marked = await contract_db.auto_book_orders.mark_reminder_sent(order.id, first_at)
    assert marked is not None
    assert marked.reminder_sent_at == first_at
    assert marked.updated_at == first_at

    second_at = first_at + timedelta(minutes=5)
    assert await contract_db.auto_book_orders.mark_reminder_sent(order.id, second_at) is None
    stored = await contract_db.auto_book_orders.get(order.id)
    assert stored is not None
    assert stored.reminder_sent_at == first_at
    assert stored.updated_at == first_at

    assert await contract_db.auto_book_orders.mark_reminder_sent(999999, second_at) is None
