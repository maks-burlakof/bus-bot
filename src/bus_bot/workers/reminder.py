import argparse
import asyncio

import structlog

from bus_bot.bootstrap import build_container
from bus_bot.config.logging import setup_logging
from bus_bot.config.settings import Settings

logger = structlog.get_logger(__name__)


async def _run(action: str, settings: Settings) -> None:
    container = await build_container(settings)
    await container.startup()
    try:
        if action == "track":
            await container.run_track_job()
        elif action == "departures":
            await container.run_departure_reminder_job()
        else:
            await container.run_notify_job()
    finally:
        await container.shutdown()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a reminder job once")
    parser.add_argument("-a", "--action", choices=("track", "notify", "departures"), required=True)
    parser.add_argument("-l", "--log", action=argparse.BooleanOptionalAction, default=False)
    args = parser.parse_args()
    settings = Settings()
    if args.log:
        settings = settings.model_copy(update={"log_level": "DEBUG"})
    setup_logging(settings)
    asyncio.run(_run(args.action, settings))


if __name__ == "__main__":
    main()
