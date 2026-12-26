from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Protocol


@dataclass(frozen=True, slots=True)
class SmsCodeRequested:
    code_length: int
    next_message: int


@dataclass(frozen=True, slots=True)
class AtlasTokens:
    id_token: str
    refresh_token: str


@dataclass(frozen=True, slots=True)
class AtlasUser:
    atlas_user_id: int
    phone: str


@dataclass(frozen=True, slots=True)
class SavedPassenger:
    id: int
    first_name: str
    last_name: str


@dataclass(frozen=True, slots=True)
class AtlasStop:
    id: str
    name: str


@dataclass(frozen=True, slots=True)
class AtlasRideBookingInfo:
    ride_id: str
    operator_id: str
    book_fields: tuple[str, ...]
    pickup_stops: tuple[AtlasStop, ...]
    discharge_stops: tuple[AtlasStop, ...]
    seating_required: bool
    seats: tuple[str, ...]
    default_ticket_type_code: str
    price: int
    payment_types: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AtlasPassengerRequest:
    id: int
    first_name: str
    last_name: str
    phone: str
    pickup_stop_id: str
    discharge_stop_id: str
    ticket_type_code: str


@dataclass(frozen=True, slots=True)
class AtlasOrderRequest:
    ride_id: str
    operator_id: str
    passengers: tuple[AtlasPassengerRequest, ...]
    seat_codes: tuple[str, ...] = ()
    save_personal_data: bool = True


@dataclass(frozen=True, slots=True)
class AtlasOrderSummary:
    order_id: str
    ticket_number: str | None
    price: int | None
    status: str


@dataclass(frozen=True, slots=True)
class AtlasOrderVerification:
    status: str
    booking_failed: bool


class AtlasClient(Protocol):
    async def get_auth_provider(self, phone: str) -> str: ...

    async def request_code(self, phone: str) -> SmsCodeRequested: ...

    async def verify_code(self, phone: str, code: str) -> AtlasTokens: ...

    async def refresh_id_token(self, refresh_token: str) -> AtlasTokens: ...

    async def get_user(self, id_token: str) -> AtlasUser: ...

    async def get_saved_passengers(self, id_token: str) -> list[SavedPassenger]: ...

    async def get_booking_info(
        self,
        id_token: str,
        *,
        ride_id: str,
        operator_id: str,
        from_id: str,
        to_id: str,
        travel_date: date,
    ) -> AtlasRideBookingInfo: ...

    async def create_order(self, id_token: str, request: AtlasOrderRequest) -> str: ...

    async def confirm_order(self, id_token: str, order_id: str, payment_type: str = "cash") -> None: ...

    async def verify_order(self, id_token: str, order_id: str) -> AtlasOrderVerification: ...

    async def mark_waiting_confirmation(self, id_token: str, order_id: str) -> None: ...

    async def get_order_summary(self, id_token: str, order_id: str) -> AtlasOrderSummary: ...

    async def cancel_order(self, id_token: str, order_id: str) -> None: ...

    async def close(self) -> None: ...
