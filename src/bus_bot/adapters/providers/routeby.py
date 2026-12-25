from datetime import date, datetime, time
from typing import Any
from urllib.parse import quote

import aiohttp
import structlog

from bus_bot.domain.cities import find_city
from bus_bot.domain.errors import InvalidInputError, InvalidRideDataError, ProviderUnavailableError
from bus_bot.domain.models import Ride, Stop

logger = structlog.get_logger(__name__)


def _parse_time(value: Any) -> time:
    return datetime.fromisoformat(str(value)).time().replace(microsecond=0)


def _parse_stops(items: Any) -> tuple[Stop, ...]:
    if not isinstance(items, list):
        return ()
    stops: list[Stop] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            stops.append(Stop(name=str(item.get("desc") or ""), time=_parse_time(item["datetime"])))
        except KeyError, TypeError, ValueError:
            continue
    return tuple(stops)


class RouteByRideProvider:
    def __init__(
        self,
        base_url: str,
        fallback_urls: tuple[str, ...] = (),
        *,
        timeout: float = 20.0,
        session: aiohttp.ClientSession | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._fallback_urls = tuple(url.rstrip("/") for url in fallback_urls if url.rstrip("/") != self._base_url)
        self._timeout = timeout
        self._session = session
        self._owns_session = session is None
        self._active_domain = self._base_url

    @property
    def domain(self) -> str:
        return self._active_domain

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self._timeout),
                headers={
                    "User-Agent": "bus-bot/3.1 (+https://github.com/maks-burlakof/bus-bot)",
                    "Accept": "application/json",
                },
            )
        return self._session

    async def _get_json(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        session = await self._get_session()
        last_error: str | None = None
        for base_url in (self._base_url, *self._fallback_urls):
            url = f"{base_url}{path}"
            logger.info("provider.request", base_url=base_url, path=path, params=params)
            try:
                async with session.get(url, params=params) as response:
                    if response.status != 200:
                        last_error = f"HTTP {response.status}"
                        logger.warning(
                            "provider.http_error",
                            base_url=base_url,
                            status=response.status,
                        )
                        continue
                    payload = await response.json(content_type=None)
            except (aiohttp.ClientError, TimeoutError, ValueError) as error:
                last_error = str(error)
                logger.warning(
                    "provider.request_failed",
                    base_url=base_url,
                    error=type(error).__name__,
                )
                continue
            if not isinstance(payload, dict):
                last_error = "invalid payload"
                logger.warning("provider.invalid_payload", base_url=base_url)
                continue
            raw_rides = payload.get("rides")
            logger.info(
                "provider.response",
                base_url=base_url,
                path=path,
                status=200,
                rides=len(raw_rides) if isinstance(raw_rides, list) else None,
            )
            self._active_domain = base_url
            return payload
        raise ProviderUnavailableError(last_error or "provider is unavailable")

    @staticmethod
    def _parse_ride(ride: dict[str, Any]) -> Ride:
        departure = datetime.fromisoformat(str(ride["departure"]))
        arrival = datetime.fromisoformat(str(ride["arrival"]))
        return Ride(
            departure_time=departure.time().replace(microsecond=0),
            arrival_time=arrival.time().replace(microsecond=0),
            price=int(ride.get("price") or 0),
            free_seats=int(ride.get("freeSeats") or 0),
            name=str(ride.get("name") or ""),
            driver=str(ride["driver"]) if ride.get("driver") else None,
            departure_stops=_parse_stops(ride.get("dischargeStops")),
            arrival_stops=_parse_stops(ride.get("pickupStops")),
            status=str(ride.get("status") or ""),
            ride_id=str(ride.get("id") or ride.get("rideId") or ""),
            operator_id=str(ride.get("partner") or ""),
        )

    async def search(self, city_from: str, city_to: str, travel_date: date) -> list[Ride]:
        city_from_item = find_city(city_from)
        city_to_item = find_city(city_to)
        if city_from_item is None or city_to_item is None:
            raise InvalidInputError("unknown city")
        if city_from_item.external_id == city_to_item.external_id:
            raise InvalidInputError("cities must differ")
        payload = await self._get_json(
            "/api/search",
            {
                "from_id": city_from_item.external_id,
                "to_id": city_to_item.external_id,
                "date": travel_date.isoformat(),
                "passengers": "1",
            },
        )
        raw_rides = payload.get("rides")
        if not isinstance(raw_rides, list):
            raise InvalidRideDataError("rides are missing")
        rides: list[Ride] = []
        for raw_ride in raw_rides:
            if not isinstance(raw_ride, dict):
                continue
            try:
                rides.append(self._parse_ride(raw_ride))
            except KeyError, TypeError, ValueError:
                logger.warning("provider.ride_skipped")
        return rides

    async def get_free_seats(
        self,
        city_from: str,
        city_to: str,
        travel_date: date,
        departure_time: time,
    ) -> int | None:
        rides = await self.search(city_from, city_to, travel_date)
        target = departure_time.strftime("%H:%M")
        for ride in rides:
            if ride.departure_time.strftime("%H:%M") == target:
                return ride.free_seats
        return None

    def build_ticket_url(self, city_from: str, city_to: str, travel_date: date) -> str:
        city_from_item = find_city(city_from)
        city_to_item = find_city(city_to)
        if city_from_item is None or city_to_item is None:
            raise InvalidInputError("unknown city")
        path = "/".join(quote(part) for part in ("Маршруты", city_from, city_to))
        return (
            f"{self._active_domain}/{path}?date={travel_date.isoformat()}"
            f"&passengers=1&from={city_from_item.external_id}&to={city_to_item.external_id}"
        )

    async def close(self) -> None:
        if self._session is not None and self._owns_session:
            await self._session.close()
            self._session = None
