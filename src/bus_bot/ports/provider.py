from datetime import date, time
from typing import Protocol

from bus_bot.domain.models import Ride


class RideProvider(Protocol):
    @property
    def domain(self) -> str: ...

    async def search(self, city_from: str, city_to: str, travel_date: date) -> list[Ride]: ...

    async def get_free_seats(
        self,
        city_from: str,
        city_to: str,
        travel_date: date,
        departure_time: time,
    ) -> int | None: ...

    def build_ticket_url(self, city_from: str, city_to: str, travel_date: date) -> str: ...

    async def close(self) -> None: ...
