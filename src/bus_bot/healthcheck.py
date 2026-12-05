from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

HEARTBEAT_PATH = Path(os.environ.get("HEARTBEAT_PATH", str(Path(tempfile.gettempdir()) / "bus_bot_heartbeat")))


def main() -> None:
    if not HEARTBEAT_PATH.exists():
        sys.exit(1)
    age = time.time() - HEARTBEAT_PATH.stat().st_mtime
    if age > 120:
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
