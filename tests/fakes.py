from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from bus_bot.domain.errors import ProviderUnavailableError
from bus_bot.domain.models import AutoBookOrder, Ride, TelegramProfile, TrackedRide, User
from bus_bot.ports.atlas import (
    AtlasBus,
    AtlasOrder,
    AtlasOrderRequest,
    AtlasOrderSummary,
    AtlasOrderVerification,
    AtlasRefundAmount,
    AtlasRefundQuote,
    AtlasRideBookingInfo,
    AtlasRideDetails,
    AtlasRouteStop,
    AtlasStop,
    AtlasTicket,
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
    seats_retry: list[bool] = field(default_factory=list)
    auto_book_disabled: list[tuple[User, TrackedRide]] = field(default_factory=list)
    auto_book_failures: list[tuple[User, TrackedRide, str]] = field(default_factory=list)
    auto_book_success: list[tuple[User, AutoBookOrder, str]] = field(default_factory=list)
    departures: list[tuple[User, AutoBookOrder, str]] = field(default_factory=list)
    auto_book_progress: list[tuple[User, TrackedRide, int]] = field(default_factory=list)
    auto_book_progress_updates: list[tuple[User, int, TrackedRide, int]] = field(default_factory=list)
    auto_book_failure_message_ids: list[int | None] = field(default_factory=list)
    auto_book_success_message_ids: list[int | None] = field(default_factory=list)
    announcements: list[tuple[User, str]] = field(default_factory=list)
    feedback: list[tuple[User, str]] = field(default_factory=list)
    access: list[tuple[User, int]] = field(default_factory=list)
    admin: list[str] = field(default_factory=list)
    notify_result: DeliveryResult | None = None
    seats_result: DeliveryResult | None = None
    auto_book_disabled_result: DeliveryResult | None = None
    auto_book_progress_result: DeliveryResult | None = None
    auto_book_progress_update_result: DeliveryResult | None = None
    auto_book_failure_result: DeliveryResult | None = None
    auto_book_success_result: DeliveryResult | None = None
    departure_result: DeliveryResult | None = None
    admin_result: DeliveryResult | None = None
    auto_book_progress_error: Exception | None = None
    auto_book_progress_update_error: Exception | None = None

    async def send_notify_available(self, user: User, travel_date: date) -> DeliveryResult:
        self.notify.append((user, travel_date))
        return self.notify_result if self.notify_result is not None else DeliveryResult(ok=True)

    async def send_seats_available(
        self,
        user: User,
        track: TrackedRide,
        ticket_url: str,
        *,
        auto_book: bool = False,
        retry: bool = False,
    ) -> DeliveryResult:
        self.seats.append((user, track, ticket_url))
        self.seats_auto_book.append(auto_book)
        self.seats_retry.append(retry)
        return self.seats_result if self.seats_result is not None else DeliveryResult(ok=True)

    async def send_auto_book_disabled_before_departure(
        self,
        user: User,
        track: TrackedRide,
    ) -> DeliveryResult:
        self.auto_book_disabled.append((user, track))
        return self.auto_book_disabled_result if self.auto_book_disabled_result is not None else DeliveryResult(ok=True)

    async def send_auto_book_progress(
        self,
        user: User,
        track: TrackedRide,
        elapsed_seconds: int = 0,
    ) -> DeliveryResult:
        self.auto_book_progress.append((user, track, elapsed_seconds))
        if self.auto_book_progress_error is not None:
            raise self.auto_book_progress_error
        if self.auto_book_progress_result is not None:
            return self.auto_book_progress_result
        return DeliveryResult(ok=True, message_id=len(self.auto_book_progress))

    async def update_auto_book_progress(
        self,
        user: User,
        message_id: int,
        track: TrackedRide,
        elapsed_seconds: int,
    ) -> DeliveryResult:
        self.auto_book_progress_updates.append((user, message_id, track, elapsed_seconds))
        if self.auto_book_progress_update_error is not None:
            raise self.auto_book_progress_update_error
        if self.auto_book_progress_update_result is not None:
            return self.auto_book_progress_update_result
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
        if self.auto_book_failure_result is not None:
            return self.auto_book_failure_result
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
        if self.auto_book_success_result is not None:
            return self.auto_book_success_result
        return DeliveryResult(ok=True, message_id=message_id)

    async def send_departure_reminder(
        self,
        user: User,
        order: AutoBookOrder,
        order_url: str,
    ) -> DeliveryResult:
        self.departures.append((user, order, order_url))
        return self.departure_result if self.departure_result is not None else DeliveryResult(ok=True)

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
        return self.admin_result if self.admin_result is not None else DeliveryResult(ok=True)


def make_atlas_order(order_id: str = "order-1", **overrides: object) -> AtlasOrder:
    order = _default_atlas_order(order_id)
    return replace(order, **overrides)  # type: ignore[arg-type]


def _default_atlas_order(order_id: str) -> AtlasOrder:
    return AtlasOrder(
        order_id=order_id,
        status="active",
        ride_id="ride-1",
        city_from="Витебск",
        city_to="Минск",
        pickup_stop="ЖД Вокзал",
        discharge_stop="Автовокзал",
        departure=datetime(2026, 12, 30, 4, 30),
        arrival=datetime(2026, 12, 30, 8, 40),
        price=13,
        currency="BYN",
        payment_method="cash",
        tickets=(
            AtlasTicket(
                id="ims4:6197792",
                number="6197792",
                passenger_name="Максим Бурлаков",
                seat="",
                ticket_type="Взрослый",
                status="active",
                price=13,
                paid=0,
                refunded=0,
                url="https://atlasbus.by/ticket/example",
            ),
        ),
        route_name="Витебск — Минск",
        carrier_name="ООО ЮнибусБел",
        bus=AtlasBus(mark="GAZ", model="AR65R52", reg="BB 4857-7", color="Белый"),
        created_at=datetime(2026, 12, 20, 12, 0),
        driver_phone="+375291112233",
    )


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
    list_orders_error: Exception | None = None
    order_detail_error: Exception | None = None
    ride_error: Exception | None = None
    refund_error: Exception | None = None
    cancel_ticket_error: Exception | None = None
    orders: list[AtlasOrder] = field(default_factory=list)
    order_details: dict[str, AtlasOrder] = field(default_factory=dict)
    ride_details: AtlasRideDetails | None = None
    refund_quotes: dict[str, AtlasRefundQuote] = field(default_factory=dict)
    calls: list[str] = field(default_factory=list)
    phones_requested: list[str] = field(default_factory=list)
    verified: list[tuple[str, str]] = field(default_factory=list)
    order_requests: list[AtlasOrderRequest] = field(default_factory=list)
    confirmed_orders: list[str] = field(default_factory=list)
    verified_orders: list[str] = field(default_factory=list)
    canceled_orders: list[str] = field(default_factory=list)
    canceled_tickets: list[str] = field(default_factory=list)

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

    async def list_orders(
        self,
        id_token: str,
        *,
        limit: int = 25,
        offset: int = 0,
        kind: str = "upcoming",
    ) -> list[AtlasOrder]:
        self.calls.append("list_orders")
        if self.list_orders_error is not None:
            raise self.list_orders_error
        return self.orders[offset : offset + limit]

    async def get_order(self, id_token: str, order_id: str) -> AtlasOrder:
        self.calls.append("get_order")
        if self.order_detail_error is not None:
            raise self.order_detail_error
        order = self.order_details.get(order_id) or _default_atlas_order(order_id)
        if order.order_id in self.canceled_orders:
            return replace(
                order,
                status="cancelled",
                tickets=tuple(replace(ticket, status="cancelled") for ticket in order.tickets),
            )
        if self.canceled_tickets:
            tickets = tuple(
                replace(ticket, status="cancelled") if ticket.id in self.canceled_tickets else ticket
                for ticket in order.tickets
            )
            if tickets != order.tickets:
                active = [ticket for ticket in tickets if ticket.status not in {"cancelled", "expired"}]
                return replace(order, status="cancelled" if not active else order.status, tickets=tickets)
        return order

    async def get_order_ride(self, id_token: str, order_id: str) -> AtlasRideDetails:
        self.calls.append("get_order_ride")
        if self.ride_error is not None:
            raise self.ride_error
        if self.ride_details is not None:
            return self.ride_details
        return AtlasRideDetails(
            route_name="Витебск — Минск",
            carrier_name="ООО ЮнибусБел",
            carrier_phones=("+375290000000",),
            legal_name="ООО ЮнибусБел",
            legal_address="Минск",
            bus=AtlasBus(mark="GAZ", model="AR65R52", reg="BB 4857-7", color="Белый"),
            stops=(
                AtlasRouteStop(name="ЖД Вокзал", city="Витебск", datetime=datetime(2026, 12, 30, 4, 30)),
                AtlasRouteStop(name="Автовокзал", city="Минск", datetime=datetime(2026, 12, 30, 8, 40)),
            ),
            refund_conditions="<ul><li>Возврат по правилам перевозчика</li></ul>",
            luggage_rules="",
            animals_rules="",
        )

    async def get_refund_quote(self, id_token: str, ticket_id: str) -> AtlasRefundQuote:
        self.calls.append("get_refund_quote")
        if self.refund_error is not None:
            raise self.refund_error
        if ticket_id in self.refund_quotes:
            return self.refund_quotes[ticket_id]
        return AtlasRefundQuote(
            available=True,
            amounts=(AtlasRefundAmount(price=13, payment_type="cash"),),
        )

    async def cancel_ticket(self, id_token: str, ticket_id: str) -> None:
        self.calls.append("cancel_ticket")
        if self.cancel_ticket_error is not None:
            raise self.cancel_ticket_error
        self.canceled_tickets.append(ticket_id)

    async def close(self) -> None:
        return None
