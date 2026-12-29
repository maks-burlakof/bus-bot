from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from time import perf_counter

from bus_bot.domain.constants import (
    AUTO_BOOK_DISABLE_BEFORE_DEPARTURE_SECONDS,
    AUTO_BOOK_RETRY_PAUSE_SECONDS,
    DEFAULT_TRACK_LIMIT,
    MAX_TRACK_HISTORY,
)
from bus_bot.domain.models import Ride, TrackedRide, TrackedRideView, TrackStatus, User
from bus_bot.ports.clock import Clock
from bus_bot.ports.database import Database
from bus_bot.ports.provider import RideProvider


class PrepareTrackResult(StrEnum):
    READY = "ready"
    LIMIT_EXCEEDED = "limit_exceeded"


@dataclass(frozen=True, slots=True)
class PrepareTrackOutcome:
    result: PrepareTrackResult
    recent: list[TrackedRide]
    limit: int = DEFAULT_TRACK_LIMIT


class PrepareTrackSelectionUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(self, user_id: int) -> PrepareTrackOutcome:
        user = await self._db.users.get(user_id)
        limit = user.track_limit if user is not None else DEFAULT_TRACK_LIMIT
        active = await self._db.tracks.list_active(user_id)
        if len(active) >= limit:
            return PrepareTrackOutcome(PrepareTrackResult.LIMIT_EXCEEDED, [], limit=limit)
        today = self._clock.today()
        await self._db.tracks.cleanup_inactive(user_id, today, MAX_TRACK_HISTORY)
        recent = await self._db.tracks.list_recent_inactive(user_id, today, MAX_TRACK_HISTORY)
        return PrepareTrackOutcome(PrepareTrackResult.READY, recent, limit=limit)


class AddTrackResult(StrEnum):
    ADDED = "added"
    LIMIT_EXCEEDED = "limit_exceeded"
    ALREADY_TRACKED = "already_tracked"
    SEATS_AVAILABLE = "seats_available"


@dataclass(frozen=True, slots=True)
class AddTrackOutcome:
    result: AddTrackResult
    track: TrackedRide | None = None
    limit: int = DEFAULT_TRACK_LIMIT


class AddTrackedRideUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(
        self,
        user_id: int,
        travel_date: date,
        city_from: str,
        city_to: str,
        departure_time: time,
        free_seats_at_selection: int,
    ) -> AddTrackOutcome:
        now = self._clock.now()
        async with self._db.transaction():
            user = await self._db.users.get(user_id)
            limit = user.track_limit if user is not None else DEFAULT_TRACK_LIMIT
            active = await self._db.tracks.list_active(user_id)
            if len(active) >= limit:
                return AddTrackOutcome(AddTrackResult.LIMIT_EXCEEDED, limit=limit)
            if free_seats_at_selection != 0:
                return AddTrackOutcome(AddTrackResult.SEATS_AVAILABLE, limit=limit)
            existing = await self._db.tracks.find_active(
                user_id,
                travel_date,
                city_from,
                city_to,
                departure_time,
            )
            if existing is not None:
                return AddTrackOutcome(AddTrackResult.ALREADY_TRACKED, existing, limit=limit)
            inactive = await self._db.tracks.find_inactive(
                user_id,
                travel_date,
                city_from,
                city_to,
            )
            if inactive is not None:
                await self._db.tracks.delete(inactive.id)
            track = await self._db.tracks.create(
                user_id,
                travel_date,
                city_from,
                city_to,
                departure_time,
                now,
            )
            return AddTrackOutcome(AddTrackResult.ADDED, track, limit=limit)


@dataclass(frozen=True, slots=True)
class RemoveTrackOutcome:
    result: str
    track: TrackedRide | None = None


class RemoveTrackedRideUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(self, track_id: int, user_id: int) -> RemoveTrackOutcome:
        track = await self._db.tracks.get_active(track_id, user_id)
        if track is None:
            return RemoveTrackOutcome("not_found")
        updated = await self._db.tracks.update_status(track_id, TrackStatus.CANCELLED, self._clock.now())
        return RemoveTrackOutcome("removed", updated or track)


class ReactivateTrackResult(StrEnum):
    REACTIVATED = "reactivated"
    NOT_FOUND = "not_found"
    ALREADY_ACTIVE = "already_active"
    LIMIT_EXCEEDED = "limit_exceeded"
    DEPARTED = "departed"


@dataclass(frozen=True, slots=True)
class ReactivateTrackOutcome:
    result: ReactivateTrackResult
    track: TrackedRide | None = None
    limit: int = DEFAULT_TRACK_LIMIT


class ReactivateTrackedRideUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(self, track_id: int, user_id: int) -> ReactivateTrackOutcome:
        now = self._clock.now()
        async with self._db.transaction():
            track = await self._db.tracks.get(track_id)
            if track is None or track.user_id != user_id:
                return ReactivateTrackOutcome(ReactivateTrackResult.NOT_FOUND)
            if track.status is TrackStatus.ACTIVE:
                return ReactivateTrackOutcome(ReactivateTrackResult.ALREADY_ACTIVE, track)
            if track.status not in {TrackStatus.FOUND, TrackStatus.BOOKED, TrackStatus.CANCELLED}:
                return ReactivateTrackOutcome(ReactivateTrackResult.NOT_FOUND, track)
            departure = datetime.combine(
                track.travel_date,
                track.departure_time,
                tzinfo=self._clock.timezone,
            )
            if departure <= now:
                return ReactivateTrackOutcome(ReactivateTrackResult.DEPARTED, track)
            user = await self._db.users.get(user_id)
            limit = user.track_limit if user is not None else DEFAULT_TRACK_LIMIT
            active = await self._db.tracks.list_active(user_id)
            if len(active) >= limit:
                return ReactivateTrackOutcome(ReactivateTrackResult.LIMIT_EXCEEDED, track, limit)
            duplicate = await self._db.tracks.find_active(
                user_id,
                track.travel_date,
                track.city_from,
                track.city_to,
                track.departure_time,
            )
            if duplicate is not None:
                return ReactivateTrackOutcome(ReactivateTrackResult.ALREADY_ACTIVE, duplicate, limit)
            updated = await self._db.tracks.reactivate(track_id, user_id, now)
            if updated is None:
                return ReactivateTrackOutcome(ReactivateTrackResult.NOT_FOUND, track, limit)
            return ReactivateTrackOutcome(ReactivateTrackResult.REACTIVATED, updated, limit)


class ListTrackedRidesUseCase:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def __call__(self, user_id: int) -> list[TrackedRideView]:
        tracks = await self._db.tracks.list_active(user_id)
        views: list[TrackedRideView] = []
        for track in tracks:
            same_count = await self._db.tracks.count_same_route(
                user_id,
                track.travel_date,
                track.city_from,
                track.city_to,
                track.departure_time,
            )
            views.append(TrackedRideView(ride=track, same_count=same_count))
        return views


class CheckTrackResult(StrEnum):
    SEATS_FOUND = "seats_found"
    NO_SEATS = "no_seats"
    NOT_FOUND = "not_found"


@dataclass(frozen=True, slots=True)
class CheckTrackOutcome:
    result: CheckTrackResult
    track: TrackedRide | None = None
    free_seats: int | None = None


class CheckTrackedRideUseCase:
    def __init__(self, db: Database, provider: RideProvider) -> None:
        self._db = db
        self._provider = provider

    async def __call__(self, track_id: int, user_id: int) -> CheckTrackOutcome:
        track = await self._db.tracks.get_active(track_id, user_id)
        if track is None:
            return CheckTrackOutcome(CheckTrackResult.NOT_FOUND)
        free_seats = await self._provider.get_free_seats(
            track.city_from,
            track.city_to,
            track.travel_date,
            track.departure_time,
        )
        if free_seats:
            return CheckTrackOutcome(CheckTrackResult.SEATS_FOUND, track, free_seats)
        return CheckTrackOutcome(CheckTrackResult.NO_SEATS, track)


@dataclass(frozen=True, slots=True)
class TestTrackOutcome:
    track: TrackedRide
    ride: Ride
    execution_time: float
    provider_domain: str
    travel_date: date


TEST_TRACK_SEARCH_DAYS = 30


class TestTrackUseCase:
    def __init__(self, db: Database, clock: Clock, provider: RideProvider) -> None:
        self._db = db
        self._clock = clock
        self._provider = provider

    async def __call__(self, user_id: int, *, auto_book: bool = False) -> TestTrackOutcome | None:
        city_from = "Витебск"
        city_to = "Минск"
        today = self._clock.today()
        for offset in range(TEST_TRACK_SEARCH_DAYS):
            travel_date = today + timedelta(days=offset)
            if await self._db.tracks.find_any(user_id, travel_date, city_from, city_to) is not None:
                continue
            started = perf_counter()
            rides = await self._provider.search(city_from, city_to, travel_date)
            execution_time = round(perf_counter() - started, 2)
            for ride in rides:
                if ride.free_seats == 0:
                    continue
                async with self._db.transaction():
                    track = await self._db.tracks.create(
                        user_id,
                        travel_date,
                        city_from,
                        city_to,
                        ride.departure_time,
                        self._clock.now(),
                    )
                    if auto_book:
                        updated = await self._db.tracks.set_auto_book(
                            track.id,
                            user_id,
                            True,
                            self._clock.now(),
                        )
                        if updated is not None:
                            track = updated
                return TestTrackOutcome(
                    track=track,
                    ride=ride,
                    execution_time=execution_time,
                    provider_domain=self._provider.domain,
                    travel_date=travel_date,
                )
        return None


@dataclass(frozen=True, slots=True)
class TrackNotification:
    user: User
    track: TrackedRide
    ride: Ride
    ticket_url: str
    free_seats: int
    price: int | None
    retry: bool = False


@dataclass(frozen=True, slots=True)
class AutoBookDisabledNotification:
    user: User
    track: TrackedRide


@dataclass(frozen=True, slots=True)
class TrackJobOutcome:
    notifications: list[TrackNotification]
    checked: int
    expired: int
    auto_book_disabled: list[AutoBookDisabledNotification] = field(default_factory=list)


class TrackRidesJobUseCase:
    def __init__(self, db: Database, clock: Clock, provider: RideProvider) -> None:
        self._db = db
        self._clock = clock
        self._provider = provider

    async def __call__(self) -> TrackJobOutcome:
        now = self._clock.now()
        rows = await self._db.tracks.list_active_all()
        cache: dict[tuple[date, str, str], list[Ride] | None] = {}
        notifications: list[TrackNotification] = []
        auto_book_disabled: list[AutoBookDisabledNotification] = []
        checked = 0
        expired = 0
        cutoff = timedelta(seconds=AUTO_BOOK_DISABLE_BEFORE_DEPARTURE_SECONDS)
        for track, user in rows:
            ride_datetime = datetime.combine(
                track.travel_date,
                track.departure_time,
                tzinfo=self._clock.timezone,
            )
            if ride_datetime < now:
                await self._db.tracks.update_status(track.id, TrackStatus.EXPIRED, now)
                expired += 1
                continue
            if track.retry_at is not None and track.retry_at > now:
                continue
            days_delta = (ride_datetime - now).days
            checks = track.checks_count
            should_check = True
            if days_delta >= 1:
                if days_delta == 1:
                    frequency = 2
                elif days_delta <= 5:
                    frequency = 4
                else:
                    frequency = 8
                if checks < frequency:
                    await self._db.tracks.update_check(
                        track.id,
                        checks_count=checks + 1,
                        checked_at=now,
                        free_seats=track.last_free_seats,
                        price=track.last_price,
                        now=now,
                    )
                    should_check = False
                else:
                    checks = 0
            if not should_check:
                continue
            key = (track.travel_date, track.city_from, track.city_to)
            if key not in cache:
                try:
                    cache[key] = await self._provider.search(
                        track.city_from,
                        track.city_to,
                        track.travel_date,
                    )
                except Exception:
                    cache[key] = None
            rides = cache[key]
            target = track.departure_time.strftime("%H:%M")
            ride = (
                next(
                    (item for item in rides if item.departure_time.strftime("%H:%M") == target),
                    None,
                )
                if rides is not None
                else None
            )
            free_seats = ride.free_seats if ride else None
            price = ride.price if ride else None
            await self._db.tracks.update_check(
                track.id,
                checks_count=checks,
                checked_at=now,
                free_seats=free_seats,
                price=price,
                now=now,
            )
            checked += 1
            if ride is not None and ride.free_seats:
                notifications.append(
                    TrackNotification(
                        user=user,
                        track=track,
                        ride=ride,
                        ticket_url=self._provider.build_ticket_url(
                            track.city_from,
                            track.city_to,
                            track.travel_date,
                        ),
                        free_seats=ride.free_seats,
                        price=ride.price,
                        retry=track.retry_at is not None,
                    )
                )
                continue
            if (
                rides is not None
                and track.auto_book
                and track.auto_book_disabled_at is None
                and user.auto_book_enabled
                and ride_datetime - now < cutoff
            ):
                updated = await self._db.tracks.disable_auto_book_for_departure(track.id, now)
                if updated is not None:
                    auto_book_disabled.append(AutoBookDisabledNotification(user=user, track=updated))
        return TrackJobOutcome(
            notifications=notifications,
            checked=checked,
            expired=expired,
            auto_book_disabled=auto_book_disabled,
        )


class MarkTrackFoundUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(self, track_id: int, free_seats: int, price: int | None) -> None:
        await self._db.tracks.mark_found(
            track_id,
            free_seats=free_seats,
            price=price,
            now=self._clock.now(),
        )


class MarkTrackBookedUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(self, track_id: int) -> None:
        await self._db.tracks.update_status(track_id, TrackStatus.BOOKED, self._clock.now())


class ScheduleTrackRetryUseCase:
    def __init__(
        self,
        db: Database,
        clock: Clock,
        *,
        pause_seconds: int = AUTO_BOOK_RETRY_PAUSE_SECONDS,
    ) -> None:
        self._db = db
        self._clock = clock
        self._pause_seconds = pause_seconds

    async def __call__(self, track_id: int) -> TrackedRide | None:
        now = self._clock.now()
        retry_at = now + timedelta(seconds=self._pause_seconds)
        return await self._db.tracks.schedule_retry(track_id, retry_at, now)
