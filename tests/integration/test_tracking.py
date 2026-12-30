from __future__ import annotations

from dataclasses import replace
from datetime import time, timedelta

from bus_bot.adapters.db.sqlite import SqliteDatabase
from bus_bot.adapters.security import FernetTokenCipher
from bus_bot.domain.constants import AUTO_BOOK_RETRY_PAUSE_SECONDS, DEFAULT_TRACK_LIMIT
from bus_bot.domain.models import AtlasAccountStatus, TelegramProfile, TrackStatus, UserRole
from bus_bot.use_cases.tracking import (
    AddTrackedRideUseCase,
    AddTrackResult,
    CheckTrackedRideUseCase,
    CheckTrackResult,
    ListTrackedRidesUseCase,
    MarkTrackFoundUseCase,
    PrepareTrackResult,
    PrepareTrackSelectionUseCase,
    ReactivateTrackedRideUseCase,
    ReactivateTrackResult,
    RemoveTrackedRideUseCase,
    ScheduleTrackRetryUseCase,
    TrackRidesJobUseCase,
)
from bus_bot.use_cases.tracking import (
    TestTrackUseCase as RunTestTrackUseCase,
)
from tests.fakes import FakeRideProvider, FixedClock, make_profile


async def test_prepare_track_limit(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
) -> None:
    for offset in range(DEFAULT_TRACK_LIMIT):
        await db.tracks.create(
            user.user_id,
            clock.today() + timedelta(days=offset + 1),
            "Витебск",
            "Минск",
            time(4, 30),
            clock.now(),
        )
    outcome = await PrepareTrackSelectionUseCase(db, clock)(user.user_id)
    assert outcome.result is PrepareTrackResult.LIMIT_EXCEEDED
    assert outcome.limit == DEFAULT_TRACK_LIMIT


async def test_add_track_flow(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
) -> None:
    use_case = AddTrackedRideUseCase(db, clock)
    travel_date = clock.today() + timedelta(days=5)
    seats = await use_case(user.user_id, travel_date, "Витебск", "Минск", time(4, 30), 2)
    assert seats.result is AddTrackResult.SEATS_AVAILABLE
    added = await use_case(user.user_id, travel_date, "Витебск", "Минск", time(4, 30), 0)
    assert added.result is AddTrackResult.ADDED
    assert added.track is not None
    duplicate = await use_case(user.user_id, travel_date, "Витебск", "Минск", time(4, 30), 0)
    assert duplicate.result is AddTrackResult.ALREADY_TRACKED


async def test_add_track_limit_exceeded(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
) -> None:
    stored = await db.users.get(user.user_id)
    assert stored is not None
    await db.users.set_limits(
        user.user_id,
        notify_limit=stored.notify_limit,
        track_limit=1,
        now=clock.now(),
    )
    await db.tracks.create(
        user.user_id,
        clock.today() + timedelta(days=5),
        "Витебск",
        "Минск",
        time(4, 30),
        clock.now(),
    )
    outcome = await AddTrackedRideUseCase(db, clock)(
        user.user_id,
        clock.today() + timedelta(days=6),
        "Витебск",
        "Минск",
        time(4, 30),
        0,
    )
    assert outcome.result is AddTrackResult.LIMIT_EXCEEDED
    assert outcome.limit == 1


async def test_add_track_starts_without_auto_book(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
) -> None:
    await db.users.set_auto_book(user.user_id, enabled=True, limit=2, now=clock.now())
    await db.atlas_accounts.upsert(
        user.user_id,
        phone="+375291234567",
        atlas_user_id=1,
        refresh_token=FernetTokenCipher("test-key").encrypt("refresh-token"),
        now=clock.now(),
    )
    use_case = AddTrackedRideUseCase(db, clock)
    travel_date = clock.today() + timedelta(days=5)
    first = await use_case(user.user_id, travel_date, "Витебск", "Минск", time(4, 30), 0)
    assert first.result is AddTrackResult.ADDED
    assert first.track is not None and not first.track.auto_book
    second = await use_case(user.user_id, travel_date, "Витебск", "Минск", time(6, 0), 0)
    assert second.result is AddTrackResult.ADDED
    assert second.track is not None and not second.track.auto_book


async def test_add_track_does_not_enable_auto_book_without_active_account(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
) -> None:
    use_case = AddTrackedRideUseCase(db, clock)
    travel_date = clock.today() + timedelta(days=5)
    disabled = await use_case(user.user_id, travel_date, "Витебск", "Минск", time(4, 30), 0)
    assert disabled.track is not None and not disabled.track.auto_book

    await db.users.set_auto_book(user.user_id, enabled=True, limit=2, now=clock.now())
    no_account = await use_case(user.user_id, travel_date, "Витебск", "Минск", time(6, 0), 0)
    assert no_account.track is not None and not no_account.track.auto_book

    await db.atlas_accounts.upsert(
        user.user_id,
        phone="+375291234567",
        atlas_user_id=1,
        refresh_token=FernetTokenCipher("test-key").encrypt("refresh-token"),
        now=clock.now(),
    )
    await db.atlas_accounts.set_status(user.user_id, AtlasAccountStatus.EXPIRED, clock.now())
    expired = await use_case(user.user_id, travel_date, "Витебск", "Минск", time(7, 0), 0)
    assert expired.track is not None and not expired.track.auto_book


async def test_add_track_replaces_inactive_duplicate(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
) -> None:
    travel_date = clock.today() + timedelta(days=5)
    old = await db.tracks.create(
        user.user_id,
        travel_date,
        "Витебск",
        "Минск",
        time(4, 30),
        clock.now(),
    )
    await db.tracks.update_status(old.id, TrackStatus.EXPIRED, clock.now())
    outcome = await AddTrackedRideUseCase(db, clock)(
        user.user_id,
        travel_date,
        "Витебск",
        "Минск",
        time(4, 30),
        0,
    )
    assert outcome.result is AddTrackResult.ADDED
    assert await db.tracks.get(old.id) is None


async def test_remove_track(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
) -> None:
    track = await db.tracks.create(
        user.user_id,
        clock.today() + timedelta(days=5),
        "Витебск",
        "Минск",
        time(4, 30),
        clock.now(),
    )
    outcome = await RemoveTrackedRideUseCase(db, clock)(track.id, user.user_id)
    assert outcome.result == "removed"
    updated = await db.tracks.get(track.id)
    assert updated is not None and updated.status is TrackStatus.CANCELLED
    missing = await RemoveTrackedRideUseCase(db, clock)(track.id, user.user_id)
    assert missing.result == "not_found"


async def test_list_tracks_same_count(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
) -> None:
    other = await db.users.create(
        make_profile(user_id=2002, username="other"),
        role=UserRole.USER,
        timezone="Europe/Minsk",
        now=clock.now(),
    )
    travel_date = clock.today() + timedelta(days=5)
    for profile in (user, other):
        await db.tracks.create(
            profile.user_id,
            travel_date,
            "Витебск",
            "Минск",
            time(4, 30),
            clock.now(),
        )
    views = await ListTrackedRidesUseCase(db)(user.user_id)
    assert len(views) == 1
    assert views[0].same_count == 1


async def test_check_track(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
    provider: FakeRideProvider,
) -> None:
    track = await db.tracks.create(
        user.user_id,
        clock.today() + timedelta(days=5),
        "Витебск",
        "Минск",
        time(4, 30),
        clock.now(),
    )
    use_case = CheckTrackedRideUseCase(db, provider)
    no_seats = await use_case(track.id, user.user_id)
    assert no_seats.result is CheckTrackResult.NO_SEATS

    provider.rides[0] = replace(provider.rides[0], free_seats=2)
    found = await use_case(track.id, user.user_id)
    assert found.result is CheckTrackResult.SEATS_FOUND
    assert found.free_seats == 2

    missing = await use_case(999999, user.user_id)
    assert missing.result is CheckTrackResult.NOT_FOUND


async def test_track_job_found_and_expired(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
    provider: FakeRideProvider,
) -> None:
    provider.rides[0] = replace(provider.rides[0], free_seats=2)
    active = await db.tracks.create(
        user.user_id,
        clock.today() + timedelta(days=1),
        "Витебск",
        "Минск",
        time(4, 30),
        clock.now(),
    )
    expired = await db.tracks.create(
        user.user_id,
        clock.today() - timedelta(days=1),
        "Витебск",
        "Минск",
        time(5, 30),
        clock.now(),
    )
    outcome = await TrackRidesJobUseCase(db, clock, provider)()
    assert len(outcome.notifications) == 1
    assert outcome.expired == 1
    assert outcome.notifications[0].track.id == active.id
    expired_track = await db.tracks.get(expired.id)
    assert expired_track is not None and expired_track.status is TrackStatus.EXPIRED

    await MarkTrackFoundUseCase(db, clock)(
        active.id,
        outcome.notifications[0].free_seats,
        outcome.notifications[0].price,
    )
    found = await db.tracks.get(active.id)
    assert found is not None and found.status is TrackStatus.FOUND


async def test_track_job_skips_far_dates(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
    provider: FakeRideProvider,
) -> None:
    await db.tracks.create(
        user.user_id,
        clock.today() + timedelta(days=10),
        "Витебск",
        "Минск",
        time(4, 30),
        clock.now(),
    )
    use_case = TrackRidesJobUseCase(db, clock, provider)
    for _ in range(8):
        await use_case()
    assert provider.searches == []
    await use_case()
    assert len(provider.searches) == 1


async def test_track_job_spreads_checks_by_days_ahead(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
    provider: FakeRideProvider,
) -> None:
    provider.rides = [replace(provider.rides[0], free_seats=0)]
    tomorrow_date = clock.today() + timedelta(days=1)
    tomorrow = await db.tracks.create(
        user.user_id,
        tomorrow_date,
        "Витебск",
        "Минск",
        time(23, 59),
        clock.now(),
    )
    later_date = clock.today() + timedelta(days=3)
    later = await db.tracks.create(
        user.user_id,
        later_date,
        "Витебск",
        "Минск",
        time(6, 0),
        clock.now(),
    )
    use_case = TrackRidesJobUseCase(db, clock, provider)
    await use_case()
    await use_case()
    assert provider.searches == []
    stored_tomorrow = await db.tracks.get(tomorrow.id)
    assert stored_tomorrow is not None and stored_tomorrow.checks_count == 2
    stored_later = await db.tracks.get(later.id)
    assert stored_later is not None and stored_later.checks_count == 2

    await use_case()
    assert provider.searches == [("Витебск", "Минск", tomorrow_date)]
    stored_later = await db.tracks.get(later.id)
    assert stored_later is not None and stored_later.checks_count == 3

    await use_case()
    assert len(provider.searches) == 1
    await use_case()
    assert provider.searches == [
        ("Витебск", "Минск", tomorrow_date),
        ("Витебск", "Минск", later_date),
    ]


async def test_track_job_keeps_track_active_when_provider_fails(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
    provider: FakeRideProvider,
) -> None:
    provider.fail = True
    track = await db.tracks.create(
        user.user_id,
        clock.today(),
        "Витебск",
        "Минск",
        time(23, 59),
        clock.now(),
    )
    outcome = await TrackRidesJobUseCase(db, clock, provider)()
    assert outcome.notifications == []
    assert outcome.checked == 1
    stored = await db.tracks.get(track.id)
    assert stored is not None and stored.status is TrackStatus.ACTIVE


async def test_reactivate_track_from_found_booked_and_cancelled(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
) -> None:
    travel_date = clock.today() + timedelta(days=5)
    found = await db.tracks.create(
        user.user_id,
        travel_date,
        "Витебск",
        "Минск",
        time(4, 30),
        clock.now(),
    )
    await MarkTrackFoundUseCase(db, clock)(found.id, 2, 35)
    booked = await db.tracks.create(
        user.user_id,
        travel_date,
        "Витебск",
        "Минск",
        time(6, 0),
        clock.now(),
    )
    await db.tracks.update_status(booked.id, TrackStatus.BOOKED, clock.now())
    cancelled = await db.tracks.create(
        user.user_id,
        travel_date,
        "Витебск",
        "Минск",
        time(8, 0),
        clock.now(),
    )
    await db.tracks.update_status(cancelled.id, TrackStatus.CANCELLED, clock.now())

    use_case = ReactivateTrackedRideUseCase(db, clock)
    for track in (found, booked, cancelled):
        outcome = await use_case(track.id, user.user_id)
        assert outcome.result is ReactivateTrackResult.REACTIVATED
        assert outcome.track is not None
        assert outcome.track.status is TrackStatus.ACTIVE
        assert outcome.track.retry_at is not None
        again = await use_case(track.id, user.user_id)
        assert again.result is ReactivateTrackResult.ALREADY_ACTIVE

    departed_track = await db.tracks.create(
        user.user_id,
        clock.today() - timedelta(days=1),
        "Витебск",
        "Минск",
        time(9, 0),
        clock.now(),
    )
    await db.tracks.update_status(departed_track.id, TrackStatus.CANCELLED, clock.now())
    departed = await use_case(departed_track.id, user.user_id)
    assert departed.result is ReactivateTrackResult.DEPARTED

    expired_track = await db.tracks.create(
        user.user_id,
        travel_date,
        "Витебск",
        "Минск",
        time(10, 0),
        clock.now(),
    )
    await db.tracks.update_status(expired_track.id, TrackStatus.EXPIRED, clock.now())
    expired = await use_case(expired_track.id, user.user_id)
    assert expired.result is ReactivateTrackResult.NOT_FOUND

    assert (await use_case(999999, user.user_id)).result is ReactivateTrackResult.NOT_FOUND
    assert (await use_case(found.id, 999999)).result is ReactivateTrackResult.NOT_FOUND


async def test_reactivate_track_limit_and_duplicate(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
) -> None:
    travel_date = clock.today() + timedelta(days=5)
    current = await db.users.get(user.user_id)
    assert current is not None
    await db.users.set_limits(
        user.user_id,
        notify_limit=current.notify_limit,
        track_limit=1,
        now=clock.now(),
    )
    await db.tracks.create(
        user.user_id,
        travel_date,
        "Витебск",
        "Минск",
        time(4, 30),
        clock.now(),
    )
    limited_track = await db.tracks.create(
        user.user_id,
        travel_date,
        "Витебск",
        "Минск",
        time(6, 0),
        clock.now(),
    )
    await db.tracks.update_status(limited_track.id, TrackStatus.FOUND, clock.now())
    use_case = ReactivateTrackedRideUseCase(db, clock)
    limited = await use_case(limited_track.id, user.user_id)
    assert limited.result is ReactivateTrackResult.LIMIT_EXCEEDED
    assert limited.limit == 1

    other = await db.users.create(
        make_profile(user_id=2002, username="other"),
        role=UserRole.USER,
        timezone="Europe/Minsk",
        now=clock.now(),
    )
    duplicate = await db.tracks.create(
        other.user_id,
        travel_date,
        "Витебск",
        "Минск",
        time(6, 0),
        clock.now(),
    )
    await db.tracks.update_status(duplicate.id, TrackStatus.FOUND, clock.now())
    active_duplicate = await db.tracks.create(
        other.user_id,
        travel_date,
        "Витебск",
        "Минск",
        time(6, 0),
        clock.now(),
    )
    duplicate_outcome = await use_case(duplicate.id, other.user_id)
    assert duplicate_outcome.result is ReactivateTrackResult.ALREADY_ACTIVE
    assert duplicate_outcome.track is not None
    assert duplicate_outcome.track.id == active_duplicate.id


async def test_track_job_pauses_retry_and_flags_retry_notification(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
    provider: FakeRideProvider,
) -> None:
    provider.rides[0] = replace(provider.rides[0], free_seats=2)
    track = await db.tracks.create(
        user.user_id,
        clock.today() + timedelta(days=1),
        "Витебск",
        "Минск",
        time(4, 30),
        clock.now(),
    )
    scheduled = await ScheduleTrackRetryUseCase(db, clock)(track.id)
    assert scheduled is not None and scheduled.status is TrackStatus.ACTIVE
    assert scheduled.retry_at is not None

    outcome = await TrackRidesJobUseCase(db, clock, provider)()
    assert outcome.notifications == []
    assert provider.searches == []

    clock.set(clock.now() + timedelta(seconds=AUTO_BOOK_RETRY_PAUSE_SECONDS + 1))
    outcome = await TrackRidesJobUseCase(db, clock, provider)()
    assert len(outcome.notifications) == 1
    assert outcome.notifications[0].retry is True
    assert outcome.notifications[0].track.id == track.id


async def test_track_job_disables_autobook_before_departure_without_seats(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
    provider: FakeRideProvider,
) -> None:
    await db.users.set_auto_book(user.user_id, enabled=True, limit=3, now=clock.now())
    provider.rides = [replace(provider.rides[0], departure_time=time(12, 30), free_seats=0)]
    track = await db.tracks.create(
        user.user_id,
        clock.today(),
        "Витебск",
        "Минск",
        time(12, 30),
        clock.now(),
    )
    await db.tracks.set_auto_book(track.id, user.user_id, True, clock.now())
    far_track = await db.tracks.create(
        user.user_id,
        clock.today(),
        "Витебск",
        "Минск",
        time(14, 30),
        clock.now(),
    )
    await db.tracks.set_auto_book(far_track.id, user.user_id, True, clock.now())

    outcome = await TrackRidesJobUseCase(db, clock, provider)()
    assert len(outcome.auto_book_disabled) == 1
    assert outcome.auto_book_disabled[0].track.id == track.id
    updated = await db.tracks.get(track.id)
    assert updated is not None
    assert updated.status is TrackStatus.ACTIVE
    assert updated.auto_book is False
    assert updated.auto_book_disabled_at is not None
    far = await db.tracks.get(far_track.id)
    assert far is not None and far.auto_book is True and far.auto_book_disabled_at is None

    second = await TrackRidesJobUseCase(db, clock, provider)()
    assert second.auto_book_disabled == []


async def test_track_job_keeps_autobook_before_departure_when_seat_available(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
    provider: FakeRideProvider,
) -> None:
    await db.users.set_auto_book(user.user_id, enabled=True, limit=3, now=clock.now())
    provider.rides = [replace(provider.rides[0], departure_time=time(12, 30), free_seats=1)]
    track = await db.tracks.create(
        user.user_id,
        clock.today(),
        "Витебск",
        "Минск",
        time(12, 30),
        clock.now(),
    )
    await db.tracks.set_auto_book(track.id, user.user_id, True, clock.now())

    outcome = await TrackRidesJobUseCase(db, clock, provider)()
    assert len(outcome.notifications) == 1
    assert outcome.auto_book_disabled == []
    stored = await db.tracks.get(track.id)
    assert stored is not None and stored.auto_book is True
    assert stored.auto_book_disabled_at is None


async def test_test_track(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
    provider: FakeRideProvider,
) -> None:
    provider.rides[1] = replace(provider.rides[1], free_seats=2)
    outcome = await RunTestTrackUseCase(db, clock, provider)(user.user_id)
    assert outcome is not None
    assert outcome.track.status is TrackStatus.ACTIVE
    assert outcome.ride.free_seats == 2


async def test_test_track_returns_none_without_free_seats(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
    provider: FakeRideProvider,
) -> None:
    provider.rides = [replace(ride, free_seats=0) for ride in provider.rides]
    outcome = await RunTestTrackUseCase(db, clock, provider)(user.user_id)
    assert outcome is None


async def test_test_track_searches_beyond_first_days(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
    provider: FakeRideProvider,
) -> None:
    for offset in range(5):
        await db.tracks.create(
            user.user_id,
            clock.today() + timedelta(days=offset),
            "Витебск",
            "Минск",
            time(4, 30),
            clock.now(),
        )
    expected_date = clock.today() + timedelta(days=5)
    outcome = await RunTestTrackUseCase(db, clock, provider)(user.user_id)
    assert outcome is not None
    assert outcome.travel_date == expected_date
    assert outcome.ride.free_seats == 2
    assert provider.searches == [("Витебск", "Минск", expected_date)]
