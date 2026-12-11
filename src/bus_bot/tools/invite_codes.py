from __future__ import annotations

import argparse
import asyncio

from dotenv import load_dotenv

from bus_bot.adapters.clock import SystemClock
from bus_bot.adapters.db.factory import build_database
from bus_bot.adapters.db.migrations import run_migrations
from bus_bot.config.settings import Settings
from bus_bot.use_cases.invites import GenerateInviteCodesUseCase


async def _generate(settings: Settings, count: int, prune: bool) -> list[str]:
    if settings.db_backend == "sqlite":
        await run_migrations(settings.database_path, settings.timezone)
    db = build_database(settings)
    await db.connect()
    try:
        use_case = GenerateInviteCodesUseCase(db, SystemClock(settings.tz))
        return await use_case(settings.admin_chat_id, count=count, prune=prune)
    finally:
        await db.close()


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Generate invite codes")
    parser.add_argument("--n", type=int, default=10, help="number of codes to generate (default: 10)")
    parser.add_argument(
        "--prune",
        action="store_true",
        help="delete all existing codes, including used ones, before generating new ones",
    )
    args = parser.parse_args()
    if args.n < 1 or args.n > 100:
        parser.error("--n must be between 1 and 100")
    settings = Settings()
    codes = asyncio.run(_generate(settings, args.n, args.prune))
    for code in codes:
        print(code)


if __name__ == "__main__":
    main()
