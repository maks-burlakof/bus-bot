from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import structlog
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from bus_bot.config.settings import Settings
from bus_bot.domain.constants import DEPARTURE_REMINDER_INTERVAL_SECONDS

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

logger = structlog.get_logger(__name__)


class ReminderScheduler:
    def __init__(self, container: Container, settings: Settings) -> None:
        self._container = container
        self._settings = settings
        self._scheduler = AsyncIOScheduler(timezone=settings.timezone)

    def start(self) -> None:
        now = datetime.now(self._settings.tz)
        self._scheduler.add_job(
            self._track,
            "interval",
            seconds=self._settings.track_interval_seconds,
            id="track",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=30,
            next_run_time=now + timedelta(seconds=5),
        )
        self._scheduler.add_job(
            self._notify,
            CronTrigger(
                hour=self._settings.notify_hour,
                minute=self._settings.notify_minute,
                timezone=self._settings.timezone,
            ),
            id="notify",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
        )
        self._scheduler.add_job(
            self._departure_reminders,
            "interval",
            seconds=DEPARTURE_REMINDER_INTERVAL_SECONDS,
            id="departure_reminders",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=30,
            next_run_time=now + timedelta(seconds=10),
        )
        self._scheduler.start()
        logger.info("scheduler.started")

    def shutdown(self) -> None:
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)
            logger.info("scheduler.stopped")

    async def _track(self) -> None:
        try:
            await self._container.run_track_job()
        except Exception as error:
            logger.exception("job.track_failed", error=type(error).__name__)
            await self._container.handle_job_failure("track", error)

    async def _notify(self) -> None:
        try:
            await self._container.run_notify_job()
        except Exception as error:
            logger.exception("job.notify_failed", error=type(error).__name__)
            await self._container.handle_job_failure("notify", error)

    async def _departure_reminders(self) -> None:
        try:
            await self._container.run_departure_reminder_job()
        except Exception as error:
            logger.exception("job.departure_reminders_failed", error=type(error).__name__)
            await self._container.handle_job_failure("departure_reminders", error)
