from dataclasses import dataclass
from datetime import date
from typing import Protocol

from bus_bot.domain.models import AutoBookOrder, TrackedRide, User


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    ok: bool
    error: str | None = None


class Notifier(Protocol):
    async def send_notify_available(self, user: User, travel_date: date) -> DeliveryResult: ...

    async def send_seats_available(
        self,
        user: User,
        track: TrackedRide,
        ticket_url: str,
        *,
        auto_book: bool = False,
    ) -> DeliveryResult: ...

    async def send_auto_book_failure(
        self,
        user: User,
        track: TrackedRide,
        error: str,
    ) -> DeliveryResult: ...

    async def send_auto_book_success(
        self,
        user: User,
        order: AutoBookOrder,
        order_url: str,
    ) -> DeliveryResult: ...

    async def send_announcement(self, user: User, text: str) -> DeliveryResult: ...

    async def send_feedback_to_admin(self, user: User, text: str) -> DeliveryResult: ...

    async def send_access_request(self, user: User, request_id: int) -> DeliveryResult: ...

    async def send_admin_message(self, text: str) -> DeliveryResult: ...
