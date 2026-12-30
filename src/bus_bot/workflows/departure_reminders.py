from __future__ import annotations

from time import perf_counter

import structlog

from bus_bot.domain.links import atlas_order_url
from bus_bot.ports.notifier import Notifier
from bus_bot.use_cases.departure_reminders import (
    DepartureReminderJobUseCase,
    MarkDepartureReminderSentUseCase,
)

logger = structlog.get_logger(__name__)


class DepartureReminderJobWorkflow:
    def __init__(
        self,
        *,
        departure_reminder_job: DepartureReminderJobUseCase,
        notifier: Notifier,
        mark_departure_reminder_sent: MarkDepartureReminderSentUseCase,
        atlas_base_url: str,
    ) -> None:
        self._departure_reminder_job = departure_reminder_job
        self._notifier = notifier
        self._mark_departure_reminder_sent = mark_departure_reminder_sent
        self._atlas_base_url = atlas_base_url

    async def __call__(self) -> None:
        started = perf_counter()
        outcome = await self._departure_reminder_job()
        sent = 0
        for candidate in outcome.candidates:
            order_url = atlas_order_url(self._atlas_base_url, candidate.order.atlas_order_id)
            delivery = await self._notifier.send_departure_reminder(
                candidate.user,
                candidate.order,
                order_url,
            )
            if delivery.ok:
                await self._mark_departure_reminder_sent(candidate.order.id)
                sent += 1
        logger.info(
            "job.departure_reminders_completed",
            candidates=len(outcome.candidates),
            sent=sent,
            duration_ms=int((perf_counter() - started) * 1000),
        )
