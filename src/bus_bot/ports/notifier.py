from dataclasses import dataclass
from datetime import date
from typing import Protocol

from bus_bot.domain.models import AutoBookOrder, TrackedRide, User


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    ok: bool
    error: str | None = None
    message_id: int | None = None


class Notifier(Protocol):
    async def send_notify_available(self, user: User, travel_date: date) -> DeliveryResult: ...

    async def send_seats_available(
        self,
        user: User,
        track: TrackedRide,
        ticket_url: str,
        *,
        auto_book: bool = False,
        retry: bool = False,
    ) -> DeliveryResult: ...

    async def send_auto_book_disabled_before_departure(
        self,
        user: User,
        track: TrackedRide,
    ) -> DeliveryResult: ...

    async def send_auto_book_progress(
        self,
        user: User,
        track: TrackedRide,
        elapsed_seconds: int = 0,
    ) -> DeliveryResult: ...

    async def update_auto_book_progress(
        self,
        user: User,
        message_id: int,
        track: TrackedRide,
        elapsed_seconds: int,
    ) -> DeliveryResult: ...

    async def send_auto_book_failure(
        self,
        user: User,
        track: TrackedRide,
        error: str,
        *,
        message_id: int | None = None,
    ) -> DeliveryResult: ...

    async def send_auto_book_success(
        self,
        user: User,
        order: AutoBookOrder,
        order_url: str,
        *,
        message_id: int | None = None,
    ) -> DeliveryResult: ...

    async def send_departure_reminder(
        self,
        user: User,
        order: AutoBookOrder,
        order_url: str,
    ) -> DeliveryResult: ...

    async def send_announcement(self, user: User, text: str) -> DeliveryResult: ...

    async def send_feedback_to_admin(self, user: User, text: str) -> DeliveryResult: ...

    async def send_access_request(self, user: User, request_id: int) -> DeliveryResult: ...

    async def send_admin_message(self, text: str) -> DeliveryResult: ...
