from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from time import perf_counter

from bus_bot.domain.constants import DEFAULT_TRACK_LIMIT, MAX_TRACK_HISTORY
from bus_bot.domain.models import AtlasAccountStatus, Ride, TrackedRide, TrackedRideView, TrackStatus, User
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
            if await self._auto_book_by_default(user):
                updated = await self._db.tracks.set_auto_book(track.id, user_id, True, now)
                if updated is not None:
                    track = updated
            return AddTrackOutcome(AddTrackResult.ADDED, track, limit=limit)

    async def _auto_book_by_default(self, user: User | None) -> bool:
        if user is None or not user.auto_book_enabled:
            return False
        account = await self._db.atlas_accounts.get(user.user_id)
        if account is None or account.status is not AtlasAccountStatus.ACTIVE:
            return False
        active_auto_book = await self._db.tracks.count_active_auto_book(user.user_id)
        return active_auto_book < user.auto_book_track_limit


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


@dataclass(frozen=True, slots=True)
class TrackJobOutcome:
    notifications: list[TrackNotification]
    checked: int
    expired: int


class TrackRidesJobUseCase:
    def __init__(self, db: Database, clock: Clock, provider: RideProvider) -> None:
        self._db = db
        self._clock = clock
        self._provider = provider

    async def __call__(self) -> TrackJobOutcome:
        now = self._clock.now()
        rows = await self._db.tracks.list_active_all()
        cache: dict[tuple[date, str, str], list[Ride]] = {}
        notifications: list[TrackNotification] = []
        checked = 0
        expired = 0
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
                    cache[key] = []
            target = track.departure_time.strftime("%H:%M")
            ride = next(
                (item for item in cache[key] if item.departure_time.strftime("%H:%M") == target),
                None,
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
                    )
                )
        return TrackJobOutcome(notifications=notifications, checked=checked, expired=expired)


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
