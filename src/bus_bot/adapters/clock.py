from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from bus_bot.ports.clock import Clock


class SystemClock:
    def __init__(self, timezone: ZoneInfo) -> None:
        self._timezone = timezone

    @property
    def timezone(self) -> ZoneInfo:
        return self._timezone

    def now(self) -> datetime:
        return datetime.now(self._timezone)

    def today(self) -> date:
        return self.now().date()


def utc_now() -> datetime:
    return datetime.now(UTC)


def as_clock(timezone: str) -> Clock:
    return SystemClock(ZoneInfo(timezone))
