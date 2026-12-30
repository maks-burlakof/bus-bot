from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import date, time, timedelta

from bus_bot.adapters.db.sqlite import SqliteDatabase
from bus_bot.adapters.security import FernetTokenCipher
from bus_bot.domain.constants import AUTO_BOOK_RETRY_PAUSE_SECONDS
from bus_bot.domain.errors import AtlasAuthError
from bus_bot.domain.models import (
    AutoBookOrder,
    AutoBookOrderStatus,
    NotifyStatus,
    Ride,
    TelegramProfile,
    TrackedRide,
    TrackStatus,
    User,
    UserRole,
)
from bus_bot.ports.notifier import DeliveryResult
from bus_bot.use_cases.atlas_auth import GetAtlasIdTokenUseCase
from bus_bot.use_cases.auto_book import AutoBookTicketUseCase
from bus_bot.use_cases.departure_reminders import (
    DepartureReminderJobUseCase,
    MarkDepartureReminderSentUseCase,
)
from bus_bot.use_cases.notifications import (
    MarkNotifyNotifiedUseCase,
    NotifyUsersJobUseCase,
)
from bus_bot.use_cases.system import GetSystemStatusUseCase, UpdateSystemStateUseCase
from bus_bot.use_cases.tracking import (
    MarkTrackBookedUseCase,
    MarkTrackFoundUseCase,
    ScheduleTrackRetryUseCase,
    TrackRidesJobUseCase,
)
from bus_bot.workflows import (
    AutoBookTestWorkflow,
    AutoBookWorkflow,
    DepartureReminderJobWorkflow,
    JobFailureHandler,
    NotifyJobWorkflow,
    TrackJobWorkflow,
)
from tests.fakes import (
    FakeAtlasClient,
    FakeRideProvider,
    FixedClock,
    RecordingNotifier,
    make_profile,
    make_ride,
)

CIPHER = FernetTokenCipher("test-key")


async def _create_user(
    db: SqliteDatabase,
    clock: FixedClock,
    *,
    user_id: int = 1001,
) -> TelegramProfile:
    profile = make_profile(user_id=user_id)
    await db.users.create(
        profile,
        role=UserRole.USER,
        timezone="Europe/Minsk",
        now=clock.now(),
    )
    return profile


async def _prepare_auto_book(
    db: SqliteDatabase,
    clock: FixedClock,
    user_id: int,
) -> None:
    await db.users.set_auto_book(user_id, enabled=True, limit=3, now=clock.now())
    await db.atlas_accounts.upsert(
        user_id,
        phone="+375291234567",
        atlas_user_id=1,
        refresh_token=CIPHER.encrypt("refresh-token"),
        now=clock.now(),
    )
    await db.passenger_profiles.save(user_id, "Максим", "Бурлаков", clock.now())


async def _create_track(
    db: SqliteDatabase,
    clock: FixedClock,
    user_id: int,
    *,
    days: int = 1,
    travel_date: date | None = None,
    departure: time = time(4, 30),
    auto_book: bool = False,
) -> TrackedRide:
    when = travel_date if travel_date is not None else clock.today() + timedelta(days=days)
    track = await db.tracks.create(
        user_id,
        when,
        "Витебск",
        "Минск",
        departure,
        clock.now(),
    )
    if auto_book:
        await db.tracks.set_auto_book(track.id, user_id, True, clock.now())
    return track


def _ride() -> Ride:
    return replace(make_ride("04:30", "08:40", 13, 2), ride_id="ride-1", operator_id="652")


def _auto_book_use_case(
    db: SqliteDatabase,
    clock: FixedClock,
    client: FakeAtlasClient,
) -> AutoBookTicketUseCase:
    return AutoBookTicketUseCase(
        db,
        clock,
        client,
        GetAtlasIdTokenUseCase(db, clock, client, CIPHER),
        order_ready_timeout=1,
        order_ready_poll_interval=0,
    )


def _auto_book_workflow(
    db: SqliteDatabase,
    clock: FixedClock,
    notifier: RecordingNotifier,
    client: FakeAtlasClient,
    *,
    interval: float = 0.05,
) -> AutoBookWorkflow:
    return AutoBookWorkflow(
        _auto_book_use_case(db, clock, client),
        notifier,
        atlas_base_url="https://atlasbus.by",
        progress_interval_seconds=interval,
    )


def _track_workflow(
    db: SqliteDatabase,
    clock: FixedClock,
    provider: FakeRideProvider,
    notifier: RecordingNotifier,
    auto_book_workflow: AutoBookWorkflow,
) -> TrackJobWorkflow:
    return TrackJobWorkflow(
        update_system_state=UpdateSystemStateUseCase(db, clock),
        clock=clock,
        track_job=TrackRidesJobUseCase(db, clock, provider),
        notifier=notifier,
        auto_book_workflow=auto_book_workflow,
        schedule_track_retry=ScheduleTrackRetryUseCase(db, clock),
        mark_track_found=MarkTrackFoundUseCase(db, clock),
        mark_track_booked=MarkTrackBookedUseCase(db, clock),
    )


def _autobook_test_workflow(
    db: SqliteDatabase,
    clock: FixedClock,
    provider: FakeRideProvider,
    notifier: RecordingNotifier,
    auto_book_workflow: AutoBookWorkflow,
) -> AutoBookTestWorkflow:
    return AutoBookTestWorkflow(
        provider=provider,
        notifier=notifier,
        auto_book_workflow=auto_book_workflow,
        mark_track_found=MarkTrackFoundUseCase(db, clock),
        mark_track_booked=MarkTrackBookedUseCase(db, clock),
    )


async def test_track_job_without_auto_book_marks_found_and_records_state(
    db: SqliteDatabase,
    clock: FixedClock,
    provider: FakeRideProvider,
    notifier: RecordingNotifier,
) -> None:
    profile = await _create_user(db, clock)
    track = await _create_track(db, clock, profile.user_id)
    provider.rides[0] = _ride()
    workflow = _auto_book_workflow(db, clock, notifier, FakeAtlasClient())

    await _track_workflow(db, clock, provider, notifier, workflow)()

    updated = await db.tracks.get(track.id)
    assert updated is not None and updated.status is TrackStatus.FOUND
    assert notifier.seats_auto_book == [False]
    assert notifier.seats_retry == [False]
    assert notifier.auto_book_progress == []
    assert notifier.seats[0][2].startswith("https://atlasbus.by/ticket?")
    state = await GetSystemStatusUseCase(db, clock)()
    assert state.reminder_track_time == clock.now()
    assert state.reminder_track_execution_time >= 0


async def test_track_job_without_permission_does_not_auto_book(
    db: SqliteDatabase,
    clock: FixedClock,
    provider: FakeRideProvider,
    notifier: RecordingNotifier,
) -> None:
    profile = await _create_user(db, clock)
    track = await _create_track(db, clock, profile.user_id, auto_book=True)
    provider.rides[0] = _ride()
    workflow = _auto_book_workflow(db, clock, notifier, FakeAtlasClient())

    await _track_workflow(db, clock, provider, notifier, workflow)()

    updated = await db.tracks.get(track.id)
    assert updated is not None and updated.status is TrackStatus.FOUND
    assert notifier.seats_auto_book == [False]
    assert notifier.auto_book_progress == []


async def test_track_job_delivery_failure_leaves_track_active(
    db: SqliteDatabase,
    clock: FixedClock,
    provider: FakeRideProvider,
    notifier: RecordingNotifier,
) -> None:
    profile = await _create_user(db, clock)
    track = await _create_track(db, clock, profile.user_id)
    provider.rides[0] = _ride()
    notifier.seats_result = DeliveryResult(ok=False, error="blocked")
    workflow = _auto_book_workflow(db, clock, notifier, FakeAtlasClient())

    await _track_workflow(db, clock, provider, notifier, workflow)()

    updated = await db.tracks.get(track.id)
    assert updated is not None and updated.status is TrackStatus.ACTIVE
    assert notifier.seats


async def test_track_job_auto_book_success(
    db: SqliteDatabase,
    clock: FixedClock,
    provider: FakeRideProvider,
    notifier: RecordingNotifier,
) -> None:
    profile = await _create_user(db, clock)
    await _prepare_auto_book(db, clock, profile.user_id)
    track = await _create_track(db, clock, profile.user_id, auto_book=True)
    provider.rides[0] = _ride()
    client = FakeAtlasClient()
    workflow = _auto_book_workflow(db, clock, notifier, client)

    await _track_workflow(db, clock, provider, notifier, workflow)()

    updated = await db.tracks.get(track.id)
    assert updated is not None and updated.status is TrackStatus.BOOKED
    assert updated.retry_at is None
    order = await db.auto_book_orders.get_booked_for_track(track.id)
    assert order is not None and order.ticket_number == "ims4:6197792"
    assert client.confirmed_orders == ["atlas-order-1"]
    assert notifier.seats_auto_book == [True]
    assert notifier.seats_retry == [False]
    assert notifier.auto_book_progress and notifier.auto_book_progress[0][2] == 0
    assert notifier.auto_book_progress[0][0].user_id == profile.user_id
    assert notifier.auto_book_progress[0][1].id == track.id
    assert notifier.auto_book_success
    assert notifier.auto_book_success[0][2] == "https://atlasbus.by/order/atlas-order-1"
    assert notifier.auto_book_success_message_ids == [1]


async def test_track_job_auto_book_failure_schedules_retry(
    db: SqliteDatabase,
    clock: FixedClock,
    provider: FakeRideProvider,
    notifier: RecordingNotifier,
) -> None:
    profile = await _create_user(db, clock)
    await _prepare_auto_book(db, clock, profile.user_id)
    track = await _create_track(db, clock, profile.user_id, auto_book=True)
    provider.rides[0] = _ride()
    client = FakeAtlasClient(confirm_error=AtlasAuthError("boom"))
    workflow = _auto_book_workflow(db, clock, notifier, client)

    await _track_workflow(db, clock, provider, notifier, workflow)()

    updated = await db.tracks.get(track.id)
    assert updated is not None and updated.status is TrackStatus.ACTIVE
    assert updated.retry_at == clock.now() + timedelta(seconds=AUTO_BOOK_RETRY_PAUSE_SECONDS)
    assert await db.auto_book_orders.get_booked_for_track(track.id) is None
    assert client.canceled_orders == ["atlas-order-1"]
    assert notifier.auto_book_failures
    assert notifier.auto_book_failures[0][2] == "boom"
    assert notifier.auto_book_failure_message_ids == [1]


async def test_track_job_auto_book_failure_after_failed_seats_delivery(
    db: SqliteDatabase,
    clock: FixedClock,
    provider: FakeRideProvider,
    notifier: RecordingNotifier,
) -> None:
    profile = await _create_user(db, clock)
    await _prepare_auto_book(db, clock, profile.user_id)
    track = await _create_track(db, clock, profile.user_id, auto_book=True)
    provider.rides[0] = _ride()
    notifier.seats_result = DeliveryResult(ok=False, error="blocked")
    client = FakeAtlasClient(confirm_error=AtlasAuthError("boom"))
    workflow = _auto_book_workflow(db, clock, notifier, client)

    await _track_workflow(db, clock, provider, notifier, workflow)()

    updated = await db.tracks.get(track.id)
    assert updated is not None and updated.status is TrackStatus.ACTIVE
    assert updated.retry_at == clock.now() + timedelta(seconds=AUTO_BOOK_RETRY_PAUSE_SECONDS)
    assert notifier.seats
    assert notifier.auto_book_failures
    assert notifier.auto_book_failure_message_ids == [1]


async def test_track_job_cutoff_notification_failure_is_logged(
    db: SqliteDatabase,
    clock: FixedClock,
    provider: FakeRideProvider,
    notifier: RecordingNotifier,
) -> None:
    profile = await _create_user(db, clock)
    await _prepare_auto_book(db, clock, profile.user_id)
    now = clock.now()
    track = await _create_track(
        db,
        clock,
        profile.user_id,
        travel_date=now.date(),
        departure=time(12, 30),
        auto_book=True,
    )
    provider.rides = [make_ride("12:30", "13:00", 35, 0)]
    notifier.auto_book_disabled_result = DeliveryResult(ok=False, error="blocked")
    workflow = _auto_book_workflow(db, clock, notifier, FakeAtlasClient())

    await _track_workflow(db, clock, provider, notifier, workflow)()

    updated = await db.tracks.get(track.id)
    assert updated is not None and updated.status is TrackStatus.ACTIVE
    assert not updated.auto_book
    assert updated.auto_book_disabled_at is not None
    assert len(notifier.auto_book_disabled) == 1


async def test_auto_book_workflow_handles_progress_send_failure(
    db: SqliteDatabase,
    clock: FixedClock,
    notifier: RecordingNotifier,
) -> None:
    profile = await _create_user(db, clock)
    await _prepare_auto_book(db, clock, profile.user_id)
    user = await db.users.get(profile.user_id)
    assert user is not None
    track = await _create_track(db, clock, profile.user_id)
    notifier.auto_book_progress_error = RuntimeError("send failed")
    workflow = _auto_book_workflow(db, clock, notifier, FakeAtlasClient())

    order = await workflow(track, user, _ride())

    assert order.atlas_order_id == "atlas-order-1"
    assert notifier.auto_book_progress
    assert notifier.auto_book_success
    assert notifier.auto_book_success_message_ids == [None]


async def test_auto_book_workflow_skips_progress_when_message_not_delivered(
    db: SqliteDatabase,
    clock: FixedClock,
    notifier: RecordingNotifier,
) -> None:
    profile = await _create_user(db, clock)
    await _prepare_auto_book(db, clock, profile.user_id)
    user = await db.users.get(profile.user_id)
    assert user is not None
    track = await _create_track(db, clock, profile.user_id)
    notifier.auto_book_progress_result = DeliveryResult(ok=False, error="blocked")
    workflow = _auto_book_workflow(db, clock, notifier, FakeAtlasClient())

    order = await workflow(track, user, _ride())

    assert order.atlas_order_id == "atlas-order-1"
    assert notifier.auto_book_progress
    assert notifier.auto_book_progress_updates == []
    assert notifier.auto_book_success_message_ids == [None]


async def test_auto_book_workflow_stops_progress_on_edit_failure(
    db: SqliteDatabase,
    clock: FixedClock,
    notifier: RecordingNotifier,
) -> None:
    profile = await _create_user(db, clock)
    await _prepare_auto_book(db, clock, profile.user_id)
    user = await db.users.get(profile.user_id)
    assert user is not None
    track = await _create_track(db, clock, profile.user_id)
    use_case = _auto_book_use_case(db, clock, FakeAtlasClient())

    async def slow_auto_book(
        track: TrackedRide,
        user: User,
        ride: Ride,
    ) -> AutoBookOrder:
        await asyncio.sleep(0.08)
        return await use_case(track, user, ride)

    notifier.auto_book_progress_update_error = RuntimeError("edit failed")
    workflow = AutoBookWorkflow(
        slow_auto_book,
        notifier,
        atlas_base_url="https://atlasbus.by",
        progress_interval_seconds=0.02,
    )

    order = await workflow(track, user, _ride())

    assert order.atlas_order_id == "atlas-order-1"
    assert notifier.auto_book_progress_updates
    assert notifier.auto_book_success_message_ids == [1]


async def test_auto_book_workflow_stops_progress_on_rejected_edit(
    db: SqliteDatabase,
    clock: FixedClock,
    notifier: RecordingNotifier,
) -> None:
    profile = await _create_user(db, clock)
    await _prepare_auto_book(db, clock, profile.user_id)
    user = await db.users.get(profile.user_id)
    assert user is not None
    track = await _create_track(db, clock, profile.user_id)
    use_case = _auto_book_use_case(db, clock, FakeAtlasClient())

    async def slow_auto_book(
        track: TrackedRide,
        user: User,
        ride: Ride,
    ) -> AutoBookOrder:
        await asyncio.sleep(0.08)
        return await use_case(track, user, ride)

    notifier.auto_book_progress_update_result = DeliveryResult(ok=False, error="blocked")
    workflow = AutoBookWorkflow(
        slow_auto_book,
        notifier,
        atlas_base_url="https://atlasbus.by",
        progress_interval_seconds=0.02,
    )

    order = await workflow(track, user, _ride())

    assert order.atlas_order_id == "atlas-order-1"
    assert notifier.auto_book_progress_updates
    assert notifier.auto_book_success_message_ids == [1]


async def test_auto_book_test_workflow_success(
    db: SqliteDatabase,
    clock: FixedClock,
    provider: FakeRideProvider,
    notifier: RecordingNotifier,
) -> None:
    profile = await _create_user(db, clock)
    await _prepare_auto_book(db, clock, profile.user_id)
    user = await db.users.get(profile.user_id)
    assert user is not None
    track = await _create_track(db, clock, profile.user_id, auto_book=True)
    auto_book_workflow = _auto_book_workflow(db, clock, notifier, FakeAtlasClient())
    workflow = _autobook_test_workflow(db, clock, provider, notifier, auto_book_workflow)

    result = await workflow(user, track, _ride())

    assert result.ok and result.order is not None
    assert result.error is None
    updated = await db.tracks.get(track.id)
    assert updated is not None and updated.status is TrackStatus.BOOKED
    assert notifier.seats_auto_book == [True]
    assert notifier.auto_book_success[0][2] == "https://atlasbus.by/order/atlas-order-1"


async def test_auto_book_test_workflow_failure_marks_found_only_when_delivered(
    db: SqliteDatabase,
    clock: FixedClock,
    provider: FakeRideProvider,
    notifier: RecordingNotifier,
) -> None:
    profile = await _create_user(db, clock)
    await _prepare_auto_book(db, clock, profile.user_id)
    user = await db.users.get(profile.user_id)
    assert user is not None
    track = await _create_track(db, clock, profile.user_id, auto_book=True)
    failed_client = FakeAtlasClient(confirm_error=AtlasAuthError("boom"))
    auto_book_workflow = _auto_book_workflow(db, clock, notifier, failed_client)
    workflow = _autobook_test_workflow(db, clock, provider, notifier, auto_book_workflow)

    result = await workflow(user, track, _ride())

    assert not result.ok and result.error == "boom"
    stored = await db.tracks.get(track.id)
    assert stored is not None and stored.status is TrackStatus.FOUND
    assert notifier.auto_book_failures

    second_profile = await _create_user(db, clock, user_id=2002)
    await _prepare_auto_book(db, clock, second_profile.user_id)
    second_user = await db.users.get(second_profile.user_id)
    assert second_user is not None
    second_track = await _create_track(db, clock, second_profile.user_id, days=2, auto_book=True)
    notifier.seats_result = DeliveryResult(ok=False, error="blocked")
    second_workflow = _autobook_test_workflow(db, clock, provider, notifier, auto_book_workflow)

    second_result = await second_workflow(second_user, second_track, _ride())

    assert not second_result.ok and second_result.error == "boom"
    stored_second = await db.tracks.get(second_track.id)
    assert stored_second is not None and stored_second.status is TrackStatus.ACTIVE


async def test_notify_job_workflow_marks_only_delivered_candidates(
    db: SqliteDatabase,
    clock: FixedClock,
    notifier: RecordingNotifier,
) -> None:
    profile = await _create_user(db, clock)
    due = await db.notifications.create(profile.user_id, clock.today() + timedelta(days=10), clock.now())
    past = await db.notifications.create(profile.user_id, clock.today() - timedelta(days=1), clock.now())
    workflow = NotifyJobWorkflow(
        notify_job=NotifyUsersJobUseCase(db, clock),
        notifier=notifier,
        mark_notify_notified=MarkNotifyNotifiedUseCase(db, clock),
    )

    await workflow()

    notified = await db.notifications.get(due.id)
    assert notified is not None and notified.status is NotifyStatus.NOTIFIED
    expired = await db.notifications.get(past.id)
    assert expired is not None and expired.status is NotifyStatus.EXPIRED
    assert len(notifier.notify) == 1

    second_profile = await _create_user(db, clock, user_id=2002)
    failed = await db.notifications.create(
        second_profile.user_id,
        clock.today() + timedelta(days=11),
        clock.now(),
    )
    notifier.notify_result = DeliveryResult(ok=False, error="blocked")

    await workflow()

    still_active = await db.notifications.get(failed.id)
    assert still_active is not None and still_active.status is NotifyStatus.ACTIVE
    assert len(notifier.notify) == 2

    notifier.notify_result = None
    await workflow()
    retried = await db.notifications.get(failed.id)
    assert retried is not None and retried.status is NotifyStatus.NOTIFIED


async def test_departure_reminder_job_workflow_delivers_once(
    db: SqliteDatabase,
    clock: FixedClock,
    notifier: RecordingNotifier,
) -> None:
    profile = await _create_user(db, clock)
    now = clock.now()
    order = await db.auto_book_orders.create(
        profile.user_id,
        track_id=None,
        atlas_order_id="atlas-order-reminder",
        ride_id="ride-1",
        status=AutoBookOrderStatus.BOOKED,
        city_from="Витебск",
        city_to="Минск",
        travel_date=now.date(),
        departure_time=time(15, 0),
        passenger_name="Максим Бурлаков",
        pickup_stop="ЖД Вокзал",
        discharge_stop="Автовокзал",
        price=13,
        ticket_number="ims4:6197792",
        error=None,
        now=now,
    )
    workflow = DepartureReminderJobWorkflow(
        departure_reminder_job=DepartureReminderJobUseCase(db, clock),
        notifier=notifier,
        mark_departure_reminder_sent=MarkDepartureReminderSentUseCase(db, clock),
        atlas_base_url="https://atlasbus.by/",
    )

    await workflow()

    assert len(notifier.departures) == 1
    assert notifier.departures[0][2] == "https://atlasbus.by/order/atlas-order-reminder"
    stored = await db.auto_book_orders.get(order.id)
    assert stored is not None and stored.reminder_sent_at == now

    second = await db.auto_book_orders.create(
        profile.user_id,
        track_id=None,
        atlas_order_id="atlas-order-reminder-2",
        ride_id="ride-2",
        status=AutoBookOrderStatus.BOOKED,
        city_from="Витебск",
        city_to="Минск",
        travel_date=now.date(),
        departure_time=time(14, 30),
        passenger_name="Максим Бурлаков",
        pickup_stop="ЖД Вокзал",
        discharge_stop="Автовокзал",
        price=13,
        ticket_number="ims4:6197793",
        error=None,
        now=now,
    )
    notifier.departure_result = DeliveryResult(ok=False, error="blocked")
    await workflow()
    failed = await db.auto_book_orders.get(second.id)
    assert failed is not None and failed.reminder_sent_at is None
    assert len(notifier.departures) == 2

    notifier.departure_result = None
    await workflow()
    retried = await db.auto_book_orders.get(second.id)
    assert retried is not None and retried.reminder_sent_at == now
    assert len(notifier.departures) == 3


async def test_job_failure_handler_updates_state_and_notifies_admin(
    db: SqliteDatabase,
    clock: FixedClock,
    notifier: RecordingNotifier,
) -> None:
    handler = JobFailureHandler(
        update_system_state=UpdateSystemStateUseCase(db, clock),
        clock=clock,
        notifier=notifier,
    )

    await handler.handle_job_failure("track", RuntimeError("boom"))

    state = await GetSystemStatusUseCase(db, clock)()
    assert state.exception_time == clock.now()
    assert notifier.admin == ["#error job=track RuntimeError: boom"]

    clock.set(clock.now() + timedelta(minutes=1))
    await handler.notify_admin_of_error(ValueError("bad"))

    assert notifier.admin[-1] == "#error ValueError: bad"
    unchanged = await GetSystemStatusUseCase(db, clock)()
    assert unchanged.exception_time == state.exception_time
