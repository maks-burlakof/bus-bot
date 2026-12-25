import asyncio
import logging
import os
import sys
import tempfile
from pathlib import Path

import structlog

from bus_bot.bootstrap import build_container
from bus_bot.config.logging import setup_logging
from bus_bot.config.settings import Settings
from bus_bot.domain.models import SystemStateKey
from bus_bot.drivers.scheduler.runner import ReminderScheduler

logger = structlog.get_logger(__name__)

HEARTBEAT_PATH = Path(os.environ.get("HEARTBEAT_PATH", str(Path(tempfile.gettempdir()) / "bus_bot_heartbeat")))


async def _heartbeat() -> None:
    while True:
        await asyncio.to_thread(HEARTBEAT_PATH.write_text, "ok", encoding="utf-8")
        await asyncio.sleep(15)


async def run() -> bool:
    settings = Settings()
    setup_logging(settings)
    container = await build_container(settings)
    scheduler = ReminderScheduler(container, settings)
    heartbeat_task = asyncio.create_task(_heartbeat())
    await container.startup()
    try:
        me = await container.bot.get_me()
        logger.info("bot.connected", username=me.username, version=settings.environment)
        if settings.scheduler_enabled:
            scheduler.start()
        while not container.shutdown_event.is_set() and not container.restart_event.is_set():
            try:
                await container.dispatcher.start_polling(
                    container.bot,
                    handle_signals=True,
                )
            except Exception as error:
                await container.update_system_state(
                    SystemStateKey.EXCEPTION_TIME,
                    container.clock.now(),
                )
                await container.notify_admin_of_error(error)
                if container.shutdown_event.is_set() or container.restart_event.is_set():
                    break
                await asyncio.sleep(5)
            else:
                break
    finally:
        heartbeat_task.cancel()
        scheduler.shutdown()
        await container.shutdown()
    return container.restart_event.is_set()


def main() -> None:
    while True:
        try:
            should_restart = asyncio.run(run())
        except KeyboardInterrupt:
            return
        if not should_restart:
            return
        logging.shutdown()
        # Replace the current process with a fresh bot process for a clean in-place restart.
        os.execv(sys.executable, [sys.executable, "-m", "bus_bot"])  # noqa: S606


if __name__ == "__main__":
    main()
