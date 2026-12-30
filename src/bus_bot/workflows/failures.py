from __future__ import annotations

import structlog

from bus_bot.domain.models import SystemStateKey
from bus_bot.ports.clock import Clock
from bus_bot.ports.notifier import Notifier
from bus_bot.use_cases.system import UpdateSystemStateUseCase

logger = structlog.get_logger(__name__)


class JobFailureHandler:
    def __init__(
        self,
        *,
        update_system_state: UpdateSystemStateUseCase,
        clock: Clock,
        notifier: Notifier,
    ) -> None:
        self._update_system_state = update_system_state
        self._clock = clock
        self._notifier = notifier

    async def handle_job_failure(self, job: str, error: BaseException) -> None:
        await self._update_system_state(SystemStateKey.EXCEPTION_TIME, self._clock.now())
        logger.exception("job.failed", job=job, error=type(error).__name__)
        await self._notifier.send_admin_message(f"#error job={job} {type(error).__name__}: {error}")

    async def notify_admin_of_error(self, error: BaseException) -> None:
        logger.exception("bot.error", error=type(error).__name__)
        await self._notifier.send_admin_message(f"#error {type(error).__name__}: {error}")
