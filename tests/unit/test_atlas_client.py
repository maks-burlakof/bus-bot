from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any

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
        assert "securetoken.googleapis.com" in url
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
