from __future__ import annotations

import asyncio
import contextlib
from time import perf_counter
from typing import Protocol

import structlog

from bus_bot.domain.links import atlas_order_url
from bus_bot.domain.models import AutoBookOrder, Ride, TrackedRide, User
from bus_bot.ports.notifier import Notifier
from bus_bot.ports.provider import RideProvider
from bus_bot.use_cases.auto_book import (
    AutoBookTestResult,
    describe_auto_book_error,
)
from bus_bot.use_cases.tracking import (
    MarkTrackBookedUseCase,
    MarkTrackFoundUseCase,
)

logger = structlog.get_logger(__name__)


class AutoBooker(Protocol):
    async def __call__(self, track: TrackedRide, user: User, ride: Ride) -> AutoBookOrder: ...


class AutoBookWorkflow:
    def __init__(
        self,
        auto_book: AutoBooker,
        notifier: Notifier,
        *,
        atlas_base_url: str,
        progress_interval_seconds: float,
    ) -> None:
        self._auto_book = auto_book
        self._notifier = notifier
        self._atlas_base_url = atlas_base_url
        self._progress_interval_seconds = progress_interval_seconds

    async def __call__(
        self,
        track: TrackedRide,
        user: User,
        ride: Ride,
    ) -> AutoBookOrder:
        message_id: int | None = None
        try:
            progress = await self._notifier.send_auto_book_progress(user, track, 0)
        except Exception as error:
            self._log_progress_failure(user, track, error)
        else:
            if progress.ok:
                message_id = progress.message_id
        progress_task: asyncio.Task[None] | None = None
        if message_id is not None:
            progress_task = asyncio.create_task(self._progress_loop(user, track, message_id))
        try:
            try:
                order = await self._auto_book(track, user, ride)
            except Exception as error:
                await self._stop_progress(progress_task)
                progress_task = None
                await self._notifier.send_auto_book_failure(
                    user,
                    track,
                    describe_auto_book_error(error),
                    message_id=message_id,
                )
                raise
            await self._stop_progress(progress_task)
            progress_task = None
            order_url = atlas_order_url(self._atlas_base_url, order.atlas_order_id)
            await self._notifier.send_auto_book_success(
                user,
                order,
                order_url,
                message_id=message_id,
            )
            return order
        finally:
            if progress_task is not None:
                await self._stop_progress(progress_task)

    async def _progress_loop(
        self,
        user: User,
        track: TrackedRide,
        message_id: int,
    ) -> None:
        started = perf_counter()
        interval = max(self._progress_interval_seconds, 0.05)
        while True:
            await asyncio.sleep(interval)
            try:
                result = await self._notifier.update_auto_book_progress(
                    user,
                    message_id,
                    track,
                    int(perf_counter() - started),
                )
            except Exception as error:
                self._log_progress_failure(user, track, error)
                return
            if not result.ok:
                return

    @staticmethod
    def _log_progress_failure(user: User, track: TrackedRide, error: Exception) -> None:
        logger.warning(
            "autobook.progress_failed",
            user_id=user.user_id,
            track_id=track.id,
            error=type(error).__name__,
        )

    @staticmethod
    async def _stop_progress(task: asyncio.Task[None] | None) -> None:
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


class AutoBookTestWorkflow:
    def __init__(
        self,
        *,
        provider: RideProvider,
        notifier: Notifier,
        auto_book_workflow: AutoBookWorkflow,
        mark_track_found: MarkTrackFoundUseCase,
        mark_track_booked: MarkTrackBookedUseCase,
    ) -> None:
        self._provider = provider
        self._notifier = notifier
        self._auto_book_workflow = auto_book_workflow
        self._mark_track_found = mark_track_found
        self._mark_track_booked = mark_track_booked

    async def __call__(
        self,
        user: User,
        track: TrackedRide,
        ride: Ride,
    ) -> AutoBookTestResult:
        ticket_url = self._provider.build_ticket_url(
            track.city_from,
            track.city_to,
            track.travel_date,
        )
        delivery = await self._notifier.send_seats_available(
            user,
            track,
            ticket_url,
            auto_book=True,
        )
        try:
            order = await self._auto_book_workflow(track, user, ride)
        except Exception as error:
            message = describe_auto_book_error(error)
            logger.warning(
                "autobook.test_failed",
                user_id=user.user_id,
                track_id=track.id,
                error=type(error).__name__,
            )
            if delivery.ok:
                await self._mark_track_found(track.id, ride.free_seats, ride.price)
            return AutoBookTestResult(ok=False, error=message)
        await self._mark_track_booked(track.id)
        logger.info(
            "autobook.test_booked",
            user_id=user.user_id,
            track_id=track.id,
            order_id=order.atlas_order_id,
        )
        return AutoBookTestResult(ok=True, order=order)
