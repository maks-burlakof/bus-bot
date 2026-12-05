from __future__ import annotations

from datetime import UTC
from zoneinfo import ZoneInfo

from bus_bot.adapters.clock import SystemClock, as_clock, utc_now


def test_system_clock() -> None:
    timezone = ZoneInfo("Europe/Minsk")
    clock = SystemClock(timezone)
    assert clock.timezone is timezone
    now = clock.now()
    assert now.tzinfo is not None
    assert clock.today() == now.date()


def test_clock_helpers() -> None:
    clock = as_clock("Europe/Minsk")
    assert clock.timezone.key == "Europe/Minsk"
    assert utc_now().tzinfo is UTC
