from __future__ import annotations

from time import perf_counter

import structlog

from bus_bot.ports.notifier import Notifier
from bus_bot.use_cases.notifications import (
    MarkNotifyNotifiedUseCase,
    NotifyUsersJobUseCase,
)

logger = structlog.get_logger(__name__)


class NotifyJobWorkflow:
    def __init__(
        self,
        *,
        notify_job: NotifyUsersJobUseCase,
        notifier: Notifier,
        mark_notify_notified: MarkNotifyNotifiedUseCase,
    ) -> None:
        self._notify_job = notify_job
        self._notifier = notifier
        self._mark_notify_notified = mark_notify_notified

    async def __call__(self) -> None:
        started = perf_counter()
        outcome = await self._notify_job()
        sent = 0
        for candidate in outcome.candidates:
            delivery = await self._notifier.send_notify_available(
                candidate.user,
                candidate.subscription.travel_date,
            )
            if delivery.ok:
                await self._mark_notify_notified(candidate.subscription.id)
                sent += 1
        logger.info(
            "job.notify_completed",
            candidates=len(outcome.candidates),
            sent=sent,
            expired=outcome.expired,
            duration_ms=int((perf_counter() - started) * 1000),
        )
