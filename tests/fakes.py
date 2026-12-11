from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from bus_bot.domain.errors import ProviderUnavailableError
from bus_bot.domain.models import Ride, TelegramProfile, TrackedRide, User
from bus_bot.ports.notifier import DeliveryResult


class FixedClock:
    def __init__(self, now: datetime | None = None) -> None:
        self._now = now or datetime(2026, 12, 5, 12, 0, tzinfo=ZoneInfo("Europe/Minsk"))

    @property
    def timezone(self) -> ZoneInfo:
        return ZoneInfo("Europe/Minsk")

    def now(self) -> datetime:
        return self._now

    def today(self) -> date:
        return self._now.date()

    def set(self, now: datetime) -> None:
        self._now = now


def make_profile(
    user_id: int = 1001,
    chat_id: int | None = None,
    username: str | None = "tester",
    first_name: str | None = "Test",
    last_name: str | None = "User",
) -> TelegramProfile:
    return TelegramProfile(
        user_id=user_id,
        chat_id=chat_id if chat_id is not None else user_id,
        username=username,
        first_name=first_name,
        last_name=last_name,
        language_code="ru",
    )


def make_ride(
    departure: str = "04:30",
    arrival: str = "08:40",
    price: int = 35,
    free_seats: int = 0,
) -> Ride:
    return Ride(
        departure_time=time.fromisoformat(departure),
        arrival_time=time.fromisoformat(arrival),
        price=price,
        free_seats=free_seats,
        name="Test ride",
        driver=None,
        departure_stops=(),
        arrival_stops=(),
        status="sale",
    )


@dataclass
class FakeRideProvider:
    domain: str = "https://route.by"
    rides: list[Ride] = field(default_factory=lambda: [make_ride(), make_ride("06:00", "10:10", 40, 2)])
    fail: bool = False
    searches: list[tuple[str, str, date]] = field(default_factory=list)

    async def search(self, city_from: str, city_to: str, travel_date: date) -> list[Ride]:
        self.searches.append((city_from, city_to, travel_date))
        if self.fail:
            raise ProviderUnavailableError("test failure")
        return list(self.rides)

    async def get_free_seats(
        self,
        city_from: str,
        city_to: str,
        travel_date: date,
        departure_time: time,
    ) -> int | None:
        if self.fail:
            raise ProviderUnavailableError("test failure")
        target = departure_time.strftime("%H:%M")
        for ride in self.rides:
            if ride.departure_time.strftime("%H:%M") == target:
                return ride.free_seats
        return None

    def build_ticket_url(self, city_from: str, city_to: str, travel_date: date) -> str:
        return f"https://route.by/ticket?from={city_from}&to={city_to}&date={travel_date.isoformat()}"

    async def close(self) -> None:
        return None


@dataclass
class RecordingNotifier:
    notify: list[tuple[User, date]] = field(default_factory=list)
    seats: list[tuple[User, TrackedRide, str]] = field(default_factory=list)
    announcements: list[tuple[User, str]] = field(default_factory=list)
    feedback: list[tuple[User, str]] = field(default_factory=list)
    access: list[tuple[User, int]] = field(default_factory=list)
    admin: list[str] = field(default_factory=list)

    async def send_notify_available(self, user: User, travel_date: date) -> DeliveryResult:
        self.notify.append((user, travel_date))
        return DeliveryResult(ok=True)

    async def send_seats_available(
        self,
        user: User,
        track: TrackedRide,
        ticket_url: str,
    ) -> DeliveryResult:
        self.seats.append((user, track, ticket_url))
        return DeliveryResult(ok=True)

    async def send_announcement(self, user: User, text: str) -> DeliveryResult:
        self.announcements.append((user, text))
        return DeliveryResult(ok=True)

    async def send_feedback_to_admin(self, user: User, text: str) -> DeliveryResult:
        self.feedback.append((user, text))
        return DeliveryResult(ok=True)

    async def send_access_request(self, user: User, request_id: int) -> DeliveryResult:
        self.access.append((user, request_id))
        return DeliveryResult(ok=True)

    async def send_admin_message(self, text: str) -> DeliveryResult:
        self.admin.append(text)
        return DeliveryResult(ok=True)
