from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from bus_bot.domain.models import AutoBookOrder, User
from bus_bot.ports.clock import Clock
from bus_bot.ports.database import Database


@dataclass(frozen=True, slots=True)
class DepartureReminderCandidate:
    user: User
    order: AutoBookOrder


@dataclass(frozen=True, slots=True)
class DepartureReminderJobOutcome:
    candidates: list[DepartureReminderCandidate]


class DepartureReminderJobUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(self) -> DepartureReminderJobOutcome:
        now = self._clock.now()
        today = self._clock.today()
        rows = await self._db.auto_book_orders.list_booked_pending_reminders(today)
        candidates: list[DepartureReminderCandidate] = []
        for order, user in rows:
            if order.travel_date is None or order.departure_time is None:
                continue
            departure = datetime.combine(
                order.travel_date,
                order.departure_time,
                tzinfo=self._clock.timezone,
            )
            if departure <= now:
                continue
            reminder_at = departure - timedelta(hours=user.reminder_hours)
            if now >= reminder_at:
                candidates.append(DepartureReminderCandidate(user=user, order=order))
        return DepartureReminderJobOutcome(candidates=candidates)


class MarkDepartureReminderSentUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(self, order_id: int) -> AutoBookOrder | None:
        return await self._db.auto_book_orders.mark_reminder_sent(order_id, self._clock.now())
