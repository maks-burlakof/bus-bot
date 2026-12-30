from __future__ import annotations

from time import perf_counter

import structlog

from bus_bot.domain.models import SystemStateKey
from bus_bot.ports.clock import Clock
from bus_bot.ports.notifier import Notifier
from bus_bot.use_cases.system import UpdateSystemStateUseCase
from bus_bot.use_cases.tracking import (
    MarkTrackBookedUseCase,
    MarkTrackFoundUseCase,
    ScheduleTrackRetryUseCase,
    TrackRidesJobUseCase,
)
from bus_bot.workflows.autobook import AutoBookWorkflow

logger = structlog.get_logger(__name__)


class TrackJobWorkflow:
    def __init__(
        self,
        *,
        update_system_state: UpdateSystemStateUseCase,
        clock: Clock,
        track_job: TrackRidesJobUseCase,
        notifier: Notifier,
        auto_book_workflow: AutoBookWorkflow,
        schedule_track_retry: ScheduleTrackRetryUseCase,
        mark_track_found: MarkTrackFoundUseCase,
        mark_track_booked: MarkTrackBookedUseCase,
    ) -> None:
        self._update_system_state = update_system_state
        self._clock = clock
        self._track_job = track_job
        self._notifier = notifier
        self._auto_book_workflow = auto_book_workflow
        self._schedule_track_retry = schedule_track_retry
        self._mark_track_found = mark_track_found
        self._mark_track_booked = mark_track_booked

    async def __call__(self) -> None:
        started = perf_counter()
        await self._update_system_state(SystemStateKey.REMINDER_TRACK_TIME, self._clock.now())
        try:
            outcome = await self._track_job()
            sent = 0
            booked = 0
            failed = 0
            auto_book_disabled = 0
            for notification in outcome.notifications:
                auto_book = notification.track.auto_book and notification.user.auto_book_enabled
                delivery = await self._notifier.send_seats_available(
                    notification.user,
                    notification.track,
                    notification.ticket_url,
                    auto_book=auto_book,
                    retry=auto_book and notification.retry,
                )
                if auto_book:
                    try:
                        await self._auto_book_workflow(
                            notification.track,
                            notification.user,
                            notification.ride,
                        )
                    except Exception as error:
                        logger.warning(
                            "autobook.failed",
                            user_id=notification.user.user_id,
                            track_id=notification.track.id,
                            error=type(error).__name__,
                        )
                        failed += 1
                        await self._schedule_track_retry(notification.track.id)
                        if delivery.ok:
                            sent += 1
                        continue
                    await self._mark_track_booked(notification.track.id)
                    booked += 1
                    continue
                if delivery.ok:
                    await self._mark_track_found(
                        notification.track.id,
                        notification.free_seats,
                        notification.price,
                    )
                    sent += 1
            for disabled in outcome.auto_book_disabled:
                delivery = await self._notifier.send_auto_book_disabled_before_departure(
                    disabled.user,
                    disabled.track,
                )
                if delivery.ok:
                    auto_book_disabled += 1
                else:
                    logger.warning(
                        "track.autobook_cutoff_notify_failed",
                        user_id=disabled.user.user_id,
                        track_id=disabled.track.id,
                    )
            duration = round(perf_counter() - started, 2)
            logger.info(
                "job.track_completed",
                checked=outcome.checked,
                expired=outcome.expired,
                sent=sent,
                booked=booked,
                autobook_failed=failed,
                autobook_disabled=auto_book_disabled,
                duration_ms=int(duration * 1000),
            )
            if duration > 55:
                logger.warning("job.track_slow", duration_ms=int(duration * 1000))
        finally:
            duration = round(perf_counter() - started, 2)
            await self._update_system_state(
                SystemStateKey.REMINDER_TRACK_EXECUTION_TIME,
                duration,
            )
