from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path

from dotenv import load_dotenv

from bus_bot.adapters.db.migrations import run_migrations


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Apply database migrations")
    parser.add_argument("--database", type=Path, default=None)
    parser.add_argument("--timezone", default=None)
    args = parser.parse_args()
    path = args.database or Path(os.environ.get("DATABASE_PATH", "data/users.db"))
    timezone = args.timezone or os.environ.get("TIMEZONE", "Europe/Minsk")
    report = asyncio.run(run_migrations(path, timezone))
    print(f"applied={report.applied}")
    print(f"backup={report.backup_path}")
    print(
        "imported "
        f"users={report.imported_users} "
        f"notify={report.imported_notify} "
        f"tracks={report.imported_tracks} "
        f"searches={report.imported_searches} "
        f"invites={report.imported_invites}"
    )
    print(f"warnings={len(report.warnings)}")


if __name__ == "__main__":
    main()
