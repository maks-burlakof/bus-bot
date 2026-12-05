from datetime import date, datetime
from typing import Protocol
from zoneinfo import ZoneInfo


class Clock(Protocol):
    @property
    def timezone(self) -> ZoneInfo: ...

    def now(self) -> datetime: ...

    def today(self) -> date: ...
