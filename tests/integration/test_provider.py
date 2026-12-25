from __future__ import annotations

from datetime import date, time

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from bus_bot.adapters.providers.routeby import RouteByRideProvider
from bus_bot.domain.errors import InvalidInputError, InvalidRideDataError, ProviderUnavailableError


def _payload() -> dict:
    return {
        "rides": [
            {
                "id": "ims4:uuid-1:1:c620127:c625144",
                "rideId": "ims4:uuid-1",
                "partner": "652",
                "departure": "2026-12-06T04:30:00",
                "arrival": "2026-12-06T08:40:00",
                "price": 35,
                "freeSeats": 2,
                "name": "Витебск - Минск",
                "driver": None,
                "status": "sale",
                "dischargeStops": [{"desc": "Автовокзал", "datetime": "2026-12-06T08:40:00"}],
                "pickupStops": [{"desc": "ост. Короткевича", "datetime": "2026-12-06T04:30:00"}],
            }
        ]
    }


async def _start_server(status: int, payload: dict) -> tuple[TestServer, TestClient]:
    async def handler(request: web.Request) -> web.Response:
        return web.json_response(payload, status=status)

    app = web.Application()
    app.router.add_get("/api/search", handler)
    server = TestServer(app)
    client = TestClient(server)
    await client.start_server()
    return server, client


async def test_search_parses_rides() -> None:
    server, client = await _start_server(200, _payload())
    provider = RouteByRideProvider(str(server.make_url("")), session=client.session)
    try:
        rides = await provider.search("Витебск", "Минск", date(2026, 12, 6))
        assert len(rides) == 1
        ride = rides[0]
        assert ride.departure_time.strftime("%H:%M") == "04:30"
        assert ride.arrival_time.strftime("%H:%M") == "08:40"
        assert ride.price == 35
        assert ride.free_seats == 2
        assert ride.driver is None
        assert ride.ride_id == "ims4:uuid-1:1:c620127:c625144"
        assert ride.operator_id == "652"
        assert ride.departure_stops[0].name == "Автовокзал"
        assert await provider.get_free_seats("Витебск", "Минск", date(2026, 12, 6), ride.departure_time) == 2
        assert "from=c620127" in provider.build_ticket_url("Витебск", "Минск", date(2026, 12, 6))
    finally:
        await client.close()


async def test_fallback_on_server_error() -> None:
    first, first_client = await _start_server(500, {})
    second, second_client = await _start_server(200, _payload())
    provider = RouteByRideProvider(
        str(first.make_url("")),
        (str(second.make_url("")),),
        session=first_client.session,
    )
    try:
        rides = await provider.search("Витебск", "Минск", date(2026, 12, 6))
        assert len(rides) == 1
        assert provider.domain == str(second.make_url("")).rstrip("/")
    finally:
        await first_client.close()
        await second_client.close()


async def test_provider_errors() -> None:
    server, client = await _start_server(200, {"rides": "broken"})
    provider = RouteByRideProvider(str(server.make_url("")), session=client.session)
    try:
        with pytest.raises(InvalidRideDataError):
            await provider.search("Витебск", "Минск", date(2026, 12, 6))
    finally:
        await client.close()

    server, client = await _start_server(500, {})
    provider = RouteByRideProvider(str(server.make_url("")), session=client.session)
    try:
        with pytest.raises(ProviderUnavailableError):
            await provider.search("Витебск", "Минск", date(2026, 12, 6))
    finally:
        await client.close()

    provider = RouteByRideProvider("https://route.by")
    try:
        with pytest.raises(InvalidInputError):
            await provider.search("Неизвестный", "Минск", date(2026, 12, 6))
    finally:
        await provider.close()


async def test_get_free_seats_missing_time() -> None:
    server, client = await _start_server(200, _payload())
    provider = RouteByRideProvider(str(server.make_url("")), session=client.session)
    try:
        assert await provider.get_free_seats("Витебск", "Минск", date(2026, 12, 6), time(23, 59)) is None
    finally:
        await client.close()


async def test_invalid_ride_is_skipped() -> None:
    server, client = await _start_server(200, {"rides": [{"departure": "broken"}]})
    provider = RouteByRideProvider(str(server.make_url("")), session=client.session)
    try:
        assert await provider.search("Витебск", "Минск", date(2026, 12, 6)) == []
    finally:
        await client.close()


async def test_json_error_is_reported() -> None:
    async def handler(request: web.Request) -> web.Response:
        return web.Response(text="not json", content_type="text/plain")

    app = web.Application()
    app.router.add_get("/api/search", handler)
    server = TestServer(app)
    client = TestClient(server)
    await client.start_server()
    provider = RouteByRideProvider(str(server.make_url("")), session=client.session)
    try:
        with pytest.raises(ProviderUnavailableError):
            await provider.search("Витебск", "Минск", date(2026, 12, 6))
    finally:
        await client.close()


async def test_network_error() -> None:
    provider = RouteByRideProvider("http://127.0.0.1:1", timeout=1)
    try:
        with pytest.raises(ProviderUnavailableError):
            await provider.search("Витебск", "Минск", date(2026, 12, 6))
    finally:
        await provider.close()
