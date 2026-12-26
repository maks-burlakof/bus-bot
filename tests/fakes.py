from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from bus_bot.domain.errors import ProviderUnavailableError
from bus_bot.domain.models import AutoBookOrder, Ride, TelegramProfile, TrackedRide, User
from bus_bot.ports.atlas import (
    AtlasOrderRequest,
    AtlasOrderSummary,
    AtlasOrderVerification,
    AtlasRideBookingInfo,
    AtlasStop,
    AtlasTokens,
    AtlasUser,
    SavedPassenger,
    SmsCodeRequested,
)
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
    domain: str = "https://atlasbus.by"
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
        return f"https://atlasbus.by/ticket?from={city_from}&to={city_to}&date={travel_date.isoformat()}"

    async def close(self) -> None:
        return None


@dataclass
class RecordingNotifier:
    notify: list[tuple[User, date]] = field(default_factory=list)
    seats: list[tuple[User, TrackedRide, str]] = field(default_factory=list)
    seats_auto_book: list[bool] = field(default_factory=list)
    auto_book_failures: list[tuple[User, TrackedRide, str]] = field(default_factory=list)
    auto_book_success: list[tuple[User, AutoBookOrder, str]] = field(default_factory=list)
    auto_book_progress: list[tuple[User, TrackedRide, int]] = field(default_factory=list)
    auto_book_progress_updates: list[tuple[User, int, TrackedRide, int]] = field(default_factory=list)
    auto_book_failure_message_ids: list[int | None] = field(default_factory=list)
    auto_book_success_message_ids: list[int | None] = field(default_factory=list)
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
        *,
        auto_book: bool = False,
    ) -> DeliveryResult:
        self.seats.append((user, track, ticket_url))
        self.seats_auto_book.append(auto_book)
        return DeliveryResult(ok=True)

    async def send_auto_book_progress(
        self,
        user: User,
        track: TrackedRide,
        elapsed_seconds: int = 0,
    ) -> DeliveryResult:
        self.auto_book_progress.append((user, track, elapsed_seconds))
        return DeliveryResult(ok=True, message_id=len(self.auto_book_progress))

    async def update_auto_book_progress(
        self,
        user: User,
        message_id: int,
        track: TrackedRide,
        elapsed_seconds: int,
    ) -> DeliveryResult:
        self.auto_book_progress_updates.append((user, message_id, track, elapsed_seconds))
        return DeliveryResult(ok=True, message_id=message_id)

    async def send_auto_book_failure(
        self,
        user: User,
        track: TrackedRide,
        error: str,
        *,
        message_id: int | None = None,
    ) -> DeliveryResult:
        self.auto_book_failures.append((user, track, error))
        self.auto_book_failure_message_ids.append(message_id)
        return DeliveryResult(ok=True, message_id=message_id)

    async def send_auto_book_success(
        self,
        user: User,
        order: AutoBookOrder,
        order_url: str,
        *,
        message_id: int | None = None,
    ) -> DeliveryResult:
        self.auto_book_success.append((user, order, order_url))
        self.auto_book_success_message_ids.append(message_id)
        return DeliveryResult(ok=True, message_id=message_id)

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


@dataclass
class FakeAtlasClient:
    provider: str = "atlas"
    code_requested: SmsCodeRequested = field(default_factory=lambda: SmsCodeRequested(code_length=4, next_message=30))
    tokens: AtlasTokens = field(default_factory=lambda: AtlasTokens(id_token="id-token", refresh_token="refresh-token"))
    refreshed_tokens: AtlasTokens | None = None
    user: AtlasUser = field(default_factory=lambda: AtlasUser(atlas_user_id=7499803, phone="375256208392"))
    saved_passengers: list[SavedPassenger] = field(default_factory=list)
    booking_info: AtlasRideBookingInfo | None = None
    order_id: str = "atlas-order-1"
    order_summary: AtlasOrderSummary | None = None
    order_summary_responses: list[AtlasOrderSummary] = field(default_factory=list)
    verification: AtlasOrderVerification | None = None
    verification_responses: list[AtlasOrderVerification] = field(default_factory=list)
    request_code_error: Exception | None = None
    verify_error: Exception | None = None
    verify_order_error: Exception | None = None
    refresh_error: Exception | None = None
    booking_error: Exception | None = None
    create_error: Exception | None = None
    confirm_error: Exception | None = None
    get_order_error: Exception | None = None
    cancel_error: Exception | None = None
    calls: list[str] = field(default_factory=list)
    phones_requested: list[str] = field(default_factory=list)
    verified: list[tuple[str, str]] = field(default_factory=list)
    order_requests: list[AtlasOrderRequest] = field(default_factory=list)
    confirmed_orders: list[str] = field(default_factory=list)
    verified_orders: list[str] = field(default_factory=list)
    canceled_orders: list[str] = field(default_factory=list)

    async def get_auth_provider(self, phone: str) -> str:
        self.calls.append("provider")
        return self.provider

    async def request_code(self, phone: str) -> SmsCodeRequested:
        self.calls.append("request_code")
        self.phones_requested.append(phone)
        if self.request_code_error is not None:
            raise self.request_code_error
        return self.code_requested

    async def verify_code(self, phone: str, code: str) -> AtlasTokens:
        self.calls.append("verify_code")
        self.verified.append((phone, code))
        if self.verify_error is not None:
            raise self.verify_error
        return self.tokens

    async def refresh_id_token(self, refresh_token: str) -> AtlasTokens:
        self.calls.append("refresh")
        if self.refresh_error is not None:
            raise self.refresh_error
        if refresh_token != self.tokens.refresh_token and self.refreshed_tokens is None:
            raise AssertionError(f"Unexpected refresh token: {refresh_token}")
        if self.refreshed_tokens is not None:
            return self.refreshed_tokens
        return self.tokens

    async def get_user(self, id_token: str) -> AtlasUser:
        self.calls.append("get_user")
        return self.user

    async def get_saved_passengers(self, id_token: str) -> list[SavedPassenger]:
        self.calls.append("get_saved_passengers")
        return list(self.saved_passengers)

    async def get_booking_info(
        self,
        id_token: str,
        *,
        ride_id: str,
        operator_id: str,
        from_id: str,
        to_id: str,
        travel_date: date,
    ) -> AtlasRideBookingInfo:
        self.calls.append("get_booking_info")
        if self.booking_error is not None:
            raise self.booking_error
        if self.booking_info is not None:
            return self.booking_info
        return AtlasRideBookingInfo(
            ride_id=ride_id,
            operator_id=operator_id,
            book_fields=("phone", "name", "surname"),
            pickup_stops=(AtlasStop(id="pickup-1", name="ЖД Вокзал"),),
            discharge_stops=(AtlasStop(id="drop-1", name="Автовокзал"),),
            seating_required=False,
            seats=(),
            default_ticket_type_code="ticket-type-1",
            price=13,
            payment_types=("cash",),
        )

    async def create_order(self, id_token: str, request: AtlasOrderRequest) -> str:
        self.calls.append("create_order")
        self.order_requests.append(request)
        if self.create_error is not None:
            raise self.create_error
        return self.order_id

    async def confirm_order(self, id_token: str, order_id: str, payment_type: str = "cash") -> None:
        self.calls.append("confirm_order")
        if self.confirm_error is not None:
            raise self.confirm_error
        self.confirmed_orders.append(order_id)

    async def verify_order(self, id_token: str, order_id: str) -> AtlasOrderVerification:
        self.calls.append("verify_order")
        self.verified_orders.append(order_id)
        if self.verify_order_error is not None:
            raise self.verify_order_error
        if self.verification_responses:
            return self.verification_responses.pop(0)
        if self.verification is not None:
            return self.verification
        return AtlasOrderVerification(status="booked", booking_failed=False)

    async def mark_waiting_confirmation(self, id_token: str, order_id: str) -> None:
        self.calls.append("mark_waiting_confirmation")

    async def get_order_summary(self, id_token: str, order_id: str) -> AtlasOrderSummary:
        self.calls.append("get_order_summary")
        if self.get_order_error is not None:
            raise self.get_order_error
        if self.order_summary_responses:
            return self.order_summary_responses.pop(0)
        if self.order_summary is not None:
            return self.order_summary
        return AtlasOrderSummary(
            order_id=order_id,
            ticket_number="ims4:6197792",
            price=13,
            status="booked",
        )

    async def cancel_order(self, id_token: str, order_id: str) -> None:
        self.calls.append("cancel_order")
        if self.cancel_error is not None:
            raise self.cancel_error
        self.canceled_orders.append(order_id)

    async def close(self) -> None:
        return None
