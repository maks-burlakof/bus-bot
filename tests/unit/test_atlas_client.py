from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from typing import Any
from urllib.parse import urlparse

import aiohttp
import pytest

from bus_bot.adapters.atlas.client import AtlasApiClient
from bus_bot.domain.constants import ATLAS_APP_SALT
from bus_bot.domain.errors import (
    AtlasAuthError,
    AtlasError,
    AtlasRateLimitError,
    AtlasSeatTakenError,
    AtlasSessionExpiredError,
)
from bus_bot.ports.atlas import (
    AtlasOrderRequest,
    AtlasOrderVerification,
    AtlasPassengerRequest,
    AtlasRefundAmount,
    AtlasRefundQuote,
    AtlasTicket,
    AtlasTokens,
    SmsCodeRequested,
)

BASE = "https://atlasbus.by"


class FakeResponse:
    def __init__(self, status: int, payload: Any = None, *, text: str | None = None) -> None:
        self.status = status
        if text is not None:
            self._text = text
        elif payload is None:
            self._text = ""
        else:
            self._text = json.dumps(payload)

    async def text(self) -> str:
        return self._text

    async def __aenter__(self) -> FakeResponse:
        return self

    async def __aexit__(self, *args: object) -> bool:
        return False


class FakeSession:
    def __init__(self, handler: Any) -> None:
        self.handler = handler
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def request(self, method: str, url: str, **kwargs: Any) -> FakeResponse:
        self.calls.append((method, url, kwargs))
        result = self.handler(method, url, kwargs)
        if isinstance(result, Exception):
            raise result
        if isinstance(result, FakeResponse):
            return result
        return FakeResponse(result[0], result[1])

    def post(self, url: str, **kwargs: Any) -> FakeResponse:
        return self.request("POST", url, **kwargs)


def _client(handler: Any) -> tuple[AtlasApiClient, FakeSession]:
    session = FakeSession(handler)
    client = AtlasApiClient(BASE, "firebase-key", "2.72.0", session=session)  # type: ignore[arg-type]
    return client, session


async def test_request_code_payload_and_headers() -> None:
    client, session = _client(lambda method, url, kwargs: (201, {"codeLength": 4, "nextMessage": 42}))
    result = await client.request_code("375291234567")
    assert result == SmsCodeRequested(code_length=4, next_message=42)
    method, url, kwargs = session.calls[0]
    assert method == "POST"
    assert url == f"{BASE}/api/auth/code"
    assert kwargs["params"] == {"operatorId": ""}
    body = kwargs["json"]
    assert body["phoneNumber"] == "375291234567"
    assert body["captchaToken"] == ""
    assert body["useFirebase"] is False
    assert body["ts"].endswith("+03:00")
    expected_signature = hashlib.md5(  # noqa: S324 - Atlasbus web protocol requires MD5
        f"375291234567:{body['ts']}:{ATLAS_APP_SALT}:2.72.0".encode()
    ).hexdigest()
    assert body["s"] == expected_signature
    headers = kwargs["headers"]
    assert headers["Accept"] == "application/json, text/plain, */*"
    assert headers["User-Agent"].startswith("Mozilla/5.0")
    assert "Accept-Language" in headers
    assert headers["X-Application-Source"] == "web"
    assert headers["X-Application-Version"] == "2.72.0"
    assert headers["X-SAAS-Partner-Id"] == "atlas"
    assert headers["Origin"] == BASE
    assert headers["Referer"] == f"{BASE}/login"
    assert headers["Sec-Fetch-Site"] == "same-origin"


async def test_rate_limit_and_auth_errors() -> None:
    client, _ = _client(lambda *_: (429, {"nextMessage": 29}))
    with pytest.raises(AtlasRateLimitError) as error:
        await client.request_code("375291234567")
    assert error.value.seconds == 29

    client, _ = _client(lambda *_: (429, {"nextMessage": "12"}))
    with pytest.raises(AtlasRateLimitError) as second:
        await client.request_code("375291234567")
    assert second.value.seconds == 12

    client, _ = _client(lambda *_: (401, {"message": [{"message": "bad code"}]}))
    with pytest.raises(AtlasAuthError):
        await client.verify_code("375291234567", "0000")

    client, _ = _client(lambda *_: (403, {"message": "Forbidden"}))
    with pytest.raises(AtlasSessionExpiredError):
        await client.get_user("token")

    client, _ = _client(lambda *_: (409, {"message": {"message": "seat taken"}}))
    with pytest.raises(AtlasSeatTakenError):
        await client.create_order("token", AtlasOrderRequest(ride_id="r", operator_id="1", passengers=()))

    client, _ = _client(lambda *_: (400, "plain error"))
    with pytest.raises(AtlasError, match="plain error"):
        await client.get_auth_provider("375291234567")

    client, _ = _client(lambda *_: FakeResponse(500, text="not-json"))
    with pytest.raises(AtlasError):
        await client.get_user("token")

    client, _ = _client(lambda *_: aiohttp.ClientError("down"))
    with pytest.raises(AtlasError):
        await client.get_user("token")


async def test_auth_provider_and_verify_exchange() -> None:
    def handler(method: str, url: str, kwargs: dict[str, Any]) -> tuple[int, Any]:
        if url.endswith("/api/auth/provider/375291234567"):
            return 200, {"provider": "atlas"}
        if url.endswith("/api/auth"):
            assert kwargs["json"]["smsToken"] == "1234"
            assert kwargs["json"]["phoneNumber"] == "375291234567"
            assert kwargs["json"]["source"] == {"name": "direct", "referrer": ""}
            return 200, {"accessToken": "custom-token", "isNewUser": False}
        if "signInWithCustomToken" in url:
            assert kwargs["json"] == {"token": "custom-token", "returnSecureToken": True}
            return 200, {"idToken": "id-token", "refreshToken": "refresh-token"}
        raise AssertionError(url)

    client, _ = _client(handler)
    assert await client.get_auth_provider("375291234567") == "atlas"
    tokens = await client.verify_code("375291234567", "1234")
    assert tokens == AtlasTokens(id_token="id-token", refresh_token="refresh-token")

    client, _ = _client(lambda *_: (200, {"provider": "atlas"}))
    with pytest.raises(AtlasAuthError):
        await client.verify_code("375291234567", "1234")

    def failing_firebase(*_: Any) -> tuple[int, Any]:
        return 400, {"error": {"message": "INVALID_IDP_RESPONSE"}}

    client, _ = _client(failing_firebase)
    with pytest.raises(AtlasAuthError):
        await client.verify_code("375291234567", "1234")


async def test_refresh_token_and_expired_session() -> None:
    def handler(method: str, url: str, kwargs: dict[str, Any]) -> tuple[int, Any]:
        parsed = urlparse(url)
        assert parsed.scheme == "https"
        assert parsed.hostname == "securetoken.googleapis.com"
        assert parsed.path == "/v1/token"
        assert kwargs["data"] == {"grant_type": "refresh_token", "refresh_token": "old"}
        return 200, {"id_token": "new-id", "refresh_token": "new-refresh"}

    client, _ = _client(handler)
    tokens = await client.refresh_id_token("old")
    assert tokens == AtlasTokens(id_token="new-id", refresh_token="new-refresh")

    client, _ = _client(lambda *_: (400, {"error": {"message": "INVALID_REFRESH_TOKEN"}}))
    with pytest.raises(AtlasSessionExpiredError):
        await client.refresh_id_token("old")

    client, _ = _client(lambda *_: (200, {"refresh_token": "x"}))
    with pytest.raises(AtlasSessionExpiredError):
        await client.refresh_id_token("old")


async def test_user_and_saved_passengers() -> None:
    def handler(method: str, url: str, kwargs: dict[str, Any]) -> tuple[int, Any]:
        if url.endswith("/api/user"):
            assert kwargs["headers"]["Authorization"] == "token"
            return 200, {"id": 7499803, "phoneNumber": "375291234567"}
        if url.endswith("/api/user/documents"):
            return 200, [
                {"id": 1, "name": "Максим", "surname": "Бурлаков"},
                {"id": "bad", "name": "Skip", "surname": "Me"},
                "not-a-dict",
            ]
        raise AssertionError(url)

    client, _ = _client(handler)
    user = await client.get_user("token")
    assert user.atlas_user_id == 7499803
    assert user.phone == "375291234567"
    passengers = await client.get_saved_passengers("token")
    assert [(item.id, item.first_name, item.last_name) for item in passengers] == [(1, "Максим", "Бурлаков")]

    client, _ = _client(lambda *_: (200, ["not-dict"]))
    with pytest.raises(AtlasError):
        await client.get_user("token")

    client, _ = _client(lambda *_: (200, {"not": "list"}))
    assert await client.get_saved_passengers("token") == []


async def test_booking_info_parsing() -> None:
    seen: list[dict[str, Any]] = []

    def handler(method: str, url: str, kwargs: dict[str, Any]) -> tuple[int, Any]:
        seen.append(kwargs["params"])
        if url.endswith("/ride-info"):
            return 200, {
                "price": 13,
                "bookFields": ["phone", "name", "surname"],
                "paymentTypes": ["cash", "card"],
                "seatingRequired": True,
                "pickupStops": [{"id": "p1", "desc": "ЖД Вокзал"}],
                "dischargeStops": [
                    {"id": "d1", "desc": "АЗС"},
                    {"id": "d2", "desc": "Автовокзал"},
                ],
            }
        if url.endswith("/book-params"):
            return 200, {
                "seats": [{"code": "18"}, {"number": 19}],
                "ticketTypes": [
                    [
                        {"code": "child", "price": 6.5},
                        {"code": "adult", "price": 13, "isDefault": True},
                    ]
                ],
            }
        raise AssertionError(url)

    client, session = _client(handler)
    info = await client.get_booking_info(
        "token",
        ride_id="ims4:abc:1",
        operator_id="652",
        from_id="c621986",
        to_id="c625743",
        travel_date=date(2027, 1, 6),
    )
    assert info.book_fields == ("phone", "name", "surname")
    assert [stop.id for stop in info.pickup_stops] == ["p1"]
    assert [stop.id for stop in info.discharge_stops] == ["d1", "d2"]
    assert info.seating_required is True
    assert info.seats == ("18", "19")
    assert info.default_ticket_type_code == "adult"
    assert info.price == 13
    assert info.payment_types == ("cash", "card")
    assert seen[0]["from_id"] == "c621986"
    assert seen[1]["fromStopId"] == "p1"
    assert seen[1]["toStopId"] == "d2"
    assert "ims4%3Aabc%3A1" in session.calls[0][1]

    def empty_handler(method: str, url: str, kwargs: dict[str, Any]) -> tuple[int, Any]:
        if url.endswith("/ride-info"):
            return 200, {"price": None, "pickupStops": [], "dischargeStops": []}
        return 200, {"ticketTypes": [{"code": "flat", "price": 10}]}

    client, _ = _client(empty_handler)
    info = await client.get_booking_info(
        "token",
        ride_id="r",
        operator_id="1",
        from_id="a",
        to_id="b",
        travel_date=date(2027, 1, 6),
    )
    assert info.default_ticket_type_code == "flat"
    assert info.price == 10
    assert info.seats == ()

    client, _ = _client(lambda *_: (200, "not-dict"))
    with pytest.raises(AtlasError):
        await client.get_booking_info(
            "token",
            ride_id="r",
            operator_id="1",
            from_id="a",
            to_id="b",
            travel_date=date(2027, 1, 6),
        )


async def test_booking_info_selects_stops_like_site() -> None:
    seen: list[dict[str, Any]] = []

    def handler(method: str, url: str, kwargs: dict[str, Any]) -> tuple[int, Any]:
        if url.endswith("/ride-info"):
            return 200, {
                "price": 20,
                "bookFields": ["phone", "name", "surname"],
                "paymentTypes": ["cash"],
                "pickupStops": [
                    {"id": "p-early", "desc": "Ранняя", "important": False, "datetime": "2027-01-06T03:45:00"},
                    {"id": "p-main", "desc": "Главная", "important": True, "datetime": "2027-01-06T04:30:00"},
                    {"id": "p-late", "desc": "Поздняя", "important": False, "datetime": "2027-01-06T04:45:00"},
                ],
                "dischargeStops": [
                    {"id": "d-mid", "desc": "Промежуточная", "important": False, "datetime": "2027-01-06T07:00:00"},
                    {"id": "d-main", "desc": "Главная", "important": True, "datetime": "2027-01-06T08:40:00"},
                    {"id": "d-late", "desc": "Поздняя", "important": False, "datetime": "2027-01-06T09:10:00"},
                ],
            }
        if url.endswith("/book-params"):
            seen.append(kwargs["params"])
            return 200, {"seats": [], "ticketTypes": [{"code": "adult", "price": 20, "isDefault": True}]}
        raise AssertionError(url)

    client, _ = _client(handler)
    info = await client.get_booking_info(
        "token",
        ride_id="r",
        operator_id="1",
        from_id="a",
        to_id="b",
        travel_date=date(2027, 1, 6),
    )
    assert info.pickup_stops[0].id == "p-main"
    assert info.discharge_stops[-1].id == "d-main"
    assert seen == [
        {
            "from_id": "a",
            "to_id": "b",
            "date": "2027-01-06",
            "operatorId": "1",
            "fromStopId": "p-main",
            "toStopId": "d-main",
        }
    ]


async def test_booking_info_shifts_unavailable_stops() -> None:
    seen: list[dict[str, Any]] = []

    def handler(method: str, url: str, kwargs: dict[str, Any]) -> tuple[int, Any]:
        if url.endswith("/ride-info"):
            return 200, {
                "price": 20,
                "bookFields": ["phone", "name", "surname"],
                "paymentTypes": ["cash"],
                "pickupStops": [
                    {"id": "p-before", "desc": "До", "important": False, "datetime": "2027-01-06T04:00:00"},
                    {
                        "id": "p-main",
                        "desc": "Главная",
                        "important": True,
                        "datetime": "2027-01-06T04:30:00",
                        "boardingAvailable": False,
                    },
                    {"id": "p-next", "desc": "Следующая", "important": False, "datetime": "2027-01-06T04:45:00"},
                ],
                "dischargeStops": [
                    {"id": "d-prev", "desc": "До", "important": False, "datetime": "2027-01-06T08:00:00"},
                    {
                        "id": "d-main",
                        "desc": "Главная",
                        "important": True,
                        "datetime": "2027-01-06T08:40:00",
                        "alightingAvailable": False,
                    },
                    {"id": "d-after", "desc": "После", "important": False, "datetime": "2027-01-06T09:00:00"},
                ],
            }
        if url.endswith("/book-params"):
            seen.append(kwargs["params"])
            return 200, {"ticketTypes": [{"code": "adult", "price": 20, "isDefault": True}]}
        raise AssertionError(url)

    client, _ = _client(handler)
    info = await client.get_booking_info(
        "token",
        ride_id="r",
        operator_id="1",
        from_id="a",
        to_id="b",
        travel_date=date(2027, 1, 6),
    )
    assert info.pickup_stops[0].id == "p-next"
    assert info.discharge_stops[-1].id == "d-prev"
    assert seen[0]["fromStopId"] == "p-next"
    assert seen[0]["toStopId"] == "d-prev"


async def test_order_lifecycle_methods() -> None:
    calls: list[tuple[str, str, Any]] = []

    def handler(method: str, url: str, kwargs: dict[str, Any]) -> tuple[int, Any]:
        calls.append((method, url, kwargs.get("json")))
        if method == "POST" and url.endswith("/api/orders"):
            return 201, {"orderId": "order-1"}
        if method == "POST" and url.endswith("/api/v2/orders/order-1/verify"):
            return 200, {"status": "booked", "bookingFailed": False}
        if url.endswith("/confirm"):
            return 201, {"success": True}
        if url.endswith("/updateStatus/waiting_confirmation"):
            return 201, {"success": True}
        if url.endswith("/api/orders/order-1/cancel"):
            return 201, {"success": True}
        if url.endswith("/api/v2/orders/order-1"):
            return 200, {
                "status": "booked",
                "price": "13",
                "tickets": [{"id": "ims4:6197792"}],
            }
        raise AssertionError(url)

    client, _ = _client(handler)
    request = AtlasOrderRequest(
        ride_id="ride-1",
        operator_id="652",
        passengers=(
            AtlasPassengerRequest(
                id=0,
                first_name="Максим",
                last_name="Бурлаков",
                phone="375291234567",
                pickup_stop_id="p1",
                discharge_stop_id="d1",
                ticket_type_code="adult",
            ),
        ),
        seat_codes=("18",),
    )
    assert await client.create_order("token", request) == "order-1"
    body = calls[0][2]
    assert body["rideId"] == "ride-1"
    assert body["savePersonalData"] is True
    assert body["seatCodes"] == ["18"]
    assert body["isRoundTrip"] is False
    assert body["passengers"][0]["firstName"] == "Максим"
    assert body["passengers"][0]["phone"] == "375291234567"
    assert body["passengers"][0]["seatCode"] == 0
    assert "cookieConsent" in body and "attribution" in body

    verification = await client.verify_order("token", "order-1")
    assert verification == AtlasOrderVerification(status="booked", booking_failed=False)
    assert calls[1][0] == "POST"
    assert calls[1][1] == f"{BASE}/api/v2/orders/order-1/verify"
    assert calls[1][2] is None
    await client.confirm_order("token", "order-1")
    assert calls[2][2] == {"paymentType": "cash"}
    await client.confirm_order("token", "order-1", payment_type="card")
    assert calls[3][2] == {"paymentType": "card"}
    await client.mark_waiting_confirmation("token", "order-1")
    assert calls[4][2] == {"updateTickets": True}
    summary = await client.get_order_summary("token", "order-1")
    assert summary.ticket_number == "ims4:6197792"
    assert summary.price == 13
    assert summary.status == "booked"
    await client.cancel_order("token", "order-1")
    assert calls[6][1].endswith("/api/orders/order-1/cancel")

    client, _ = _client(lambda *_: (200, {"status": "booking-refused", "bookingFailed": True}))
    verification = await client.verify_order("token", "order-1")
    assert verification == AtlasOrderVerification(status="booking-refused", booking_failed=True)

    def number_fallback(method: str, url: str, kwargs: dict[str, Any]) -> tuple[int, Any]:
        return 200, {"tickets": [{"data": {"number": "123"}}], "price": None, "status": "active"}

    client, _ = _client(number_fallback)
    summary = await client.get_order_summary("token", "order-1")
    assert summary.ticket_number == "123"
    assert summary.price is None
    assert summary.status == "active"

    client, _ = _client(lambda *_: (200, {}))
    with pytest.raises(AtlasError):
        await client.create_order("token", request)

    client, _ = _client(lambda *_: (200, "not-dict"))
    summary = await client.get_order_summary("token", "order-1")
    assert summary.status == "unknown"
    verification = await client.verify_order("token", "order-1")
    assert verification == AtlasOrderVerification(status="unknown", booking_failed=False)
    await client.close()


async def test_orders_tickets_and_ride_methods() -> None:
    order_payload = {
        "id": "order-1",
        "status": "active",
        "rideId": "ims4:abc:621986:625743",
        "createdAt": "2026-12-20T12:00:00.000Z",
        "price": 13,
        "paymentMethod": "cash",
        "pickupStop": {"desc": "ЖД Вокзал", "city": "Шумилино", "datetime": "2027-01-06T06:52:00"},
        "dischargeStop": {"desc": "Автовокзал", "city": "Минск", "datetime": "2027-01-06T08:40:00"},
        "tripSummary": {
            "rideId": "ims4:abc",
            "routeName": "Шумилино — Минск",
            "currency": "BYN",
            "carrier": {"name": "ООО Перевозчик"},
            "bus": {"mark": "GAZ", "model": "AR65", "reg": "BB 1234-7", "color": {"name": "Белый"}},
            "from": {"desc": "Шумилино"},
            "to": {"desc": "Минск"},
            "driver": {"phone": "+375291112233"},
        },
        "tickets": [
            {
                "id": "ims4:6197792",
                "status": "active",
                "price": 13,
                "paid": 0,
                "refunded": 0,
                "url": "https://atlasbus.by/ticket/abc",
                "data": {"number": "6197792"},
                "passenger": {
                    "firstName": "Иван",
                    "lastName": "Иванов",
                    "seat": "5",
                    "ticketType": "Взрослый",
                },
            }
        ],
    }
    ride_payload = {
        "routeName": "Шумилино — Минск",
        "carrier": "ООО Перевозчик",
        "carrier_phones": ["+375290000000", "+375290000001"],
        "legal": {
            "name": "ООО Перевозчик",
            "address": "Минск",
            "supportPhones": ["+375290000000", "+375290000002"],
        },
        "bus": {"mark": "GAZ", "model": "AR65", "reg": "BB 1234-7", "color": {"name": "Белый"}},
        "refundConditions": "<ul><li>Возврат</li></ul>",
        "luggage": {"available": True, "description": "Багаж"},
        "animals": {"available": False, "description": "Нельзя"},
        "rideStops": {
            "Витебск": [{"desc": "ЖД Вокзал", "city": "Витебск", "datetime": "2027-01-06T06:52:00"}],
            "Минск": [{"desc": "Автовокзал", "city": "Минск", "datetime": "2027-01-06T08:40:00"}],
        },
    }
    calls: list[tuple[str, str, dict[str, Any]]] = []

    def handler(method: str, url: str, kwargs: dict[str, Any]) -> tuple[int, Any]:
        calls.append((method, url, kwargs))
        if method == "GET" and url.endswith("/api/v2/orders"):
            return 200, {"orders": [order_payload]}
        if method == "GET" and url.endswith("/api/v2/orders/order-1"):
            return 200, order_payload
        if method == "GET" and url.endswith("/api/v2/orders/order-1/ride"):
            return 200, ride_payload
        if method == "GET" and url.endswith("/api/tickets/ims4%3A6197792/calc-refund"):
            return 200, {"available": True, "amount": [{"price": 13, "paymentType": "cash"}]}
        if method == "POST" and url.endswith("/api/tickets/ims4%3A6197792/cancel"):
            return 201, {"success": True}
        raise AssertionError(url)

    client, _ = _client(handler)
    orders = await client.list_orders("token", limit=6, offset=5, kind="upcoming")
    assert len(orders) == 1
    order = orders[0]
    assert order.order_id == "order-1"
    assert order.status == "active"
    assert order.payment_method == "cash"
    assert order.city_from == "Шумилино"
    assert order.city_to == "Минск"
    assert order.pickup_stop == "ЖД Вокзал"
    assert order.discharge_stop == "Автовокзал"
    assert order.departure == datetime(2027, 1, 6, 6, 52)
    assert order.arrival == datetime(2027, 1, 6, 8, 40)
    assert order.price == 13
    assert order.currency == "BYN"
    assert order.route_name == "Шумилино — Минск"
    assert order.carrier_name == "ООО Перевозчик"
    assert order.driver_phone == "+375291112233"
    assert order.bus is not None
    assert (order.bus.mark, order.bus.model, order.bus.reg, order.bus.color) == (
        "GAZ",
        "AR65",
        "BB 1234-7",
        "Белый",
    )
    assert order.tickets == (
        AtlasTicket(
            id="ims4:6197792",
            number="6197792",
            passenger_name="Иван Иванов",
            seat="5",
            ticket_type="Взрослый",
            status="active",
            price=13,
            paid=0,
            refunded=0,
            url="https://atlasbus.by/ticket/abc",
        ),
    )
    assert calls[0][0] == "GET"
    assert calls[0][1] == f"{BASE}/api/v2/orders"
    assert calls[0][2]["params"] == {
        "limit": "6",
        "offset": "5",
        "type": "upcoming",
        "orderBy": "asc",
    }
    assert calls[0][2]["headers"]["Authorization"] == "token"

    await client.list_orders("token", kind="history")
    assert calls[1][2]["params"]["type"] == "all"
    assert calls[1][2]["params"]["orderBy"] == "desc"

    fetched = await client.get_order("token", "order-1")
    assert fetched.order_id == "order-1"
    assert calls[2][1] == f"{BASE}/api/v2/orders/order-1"

    ride = await client.get_order_ride("token", "order-1")
    assert ride.route_name == "Шумилино — Минск"
    assert ride.carrier_name == "ООО Перевозчик"
    assert ride.carrier_phones == ("+375290000000", "+375290000001", "+375290000002")
    assert (ride.legal_name, ride.legal_address) == ("ООО Перевозчик", "Минск")
    assert ride.bus is not None and ride.bus.reg == "BB 1234-7"
    assert [(stop.city, stop.name, stop.datetime) for stop in ride.stops] == [
        ("Витебск", "ЖД Вокзал", datetime(2027, 1, 6, 6, 52)),
        ("Минск", "Автовокзал", datetime(2027, 1, 6, 8, 40)),
    ]
    assert ride.refund_conditions == "<ul><li>Возврат</li></ul>"
    assert ride.luggage_rules == "Багаж"
    assert ride.animals_rules == ""
    assert calls[3][1] == f"{BASE}/api/v2/orders/order-1/ride"

    quote = await client.get_refund_quote("token", "ims4:6197792")
    assert quote == AtlasRefundQuote(
        available=True,
        amounts=(AtlasRefundAmount(price=13, payment_type="cash"),),
    )
    assert calls[4][1] == f"{BASE}/api/tickets/ims4%3A6197792/calc-refund"

    await client.cancel_ticket("token", "ims4:6197792")
    assert calls[5][0] == "POST"
    assert calls[5][1] == f"{BASE}/api/tickets/ims4%3A6197792/cancel"

    client, _ = _client(lambda *_: (200, {"orders": "bad"}))
    assert await client.list_orders("token") == []
    client, _ = _client(lambda *_: (200, "bad"))
    assert await client.get_refund_quote("token", "t") == AtlasRefundQuote(available=False, amounts=())
    with pytest.raises(AtlasError):
        await client.get_order("token", "order-1")
