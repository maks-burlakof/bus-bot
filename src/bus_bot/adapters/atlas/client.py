from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import aiohttp
import structlog

from bus_bot.domain.constants import ATLAS_APP_SALT
from bus_bot.domain.errors import (
    AtlasAuthError,
    AtlasError,
    AtlasRateLimitError,
    AtlasSeatTakenError,
    AtlasSessionExpiredError,
)
from bus_bot.ports.atlas import (
    AtlasBus,
    AtlasOrder,
    AtlasOrderRequest,
    AtlasOrderSummary,
    AtlasOrderVerification,
    AtlasRefundAmount,
    AtlasRefundQuote,
    AtlasRideBookingInfo,
    AtlasRideDetails,
    AtlasRouteStop,
    AtlasStop,
    AtlasTicket,
    AtlasTokens,
    AtlasUser,
    SavedPassenger,
    SmsCodeRequested,
)

logger = structlog.get_logger(__name__)
_LONG_DIGITS = re.compile(r"\d{7,}")
_WEB_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36"
)


def _log_url(url: str) -> str:
    return _LONG_DIGITS.sub(lambda match: f"***{match.group(0)[-2:]}", url)


@dataclass(frozen=True, slots=True)
class _RideStop:
    stop: AtlasStop
    important: bool
    timestamp: float
    boarding_available: bool
    alighting_available: bool
    index: int


def _error_message(payload: Any, default: str) -> str:
    if isinstance(payload, dict):
        message = payload.get("message")
        if isinstance(message, str):
            return message
        if isinstance(message, list):
            parts: list[str] = []
            for item in message:
                if isinstance(item, dict):
                    parts.append(str(item.get("message") or item))
                else:
                    parts.append(str(item))
            if parts:
                return "; ".join(parts)
        if isinstance(message, dict):
            inner = message.get("message")
            if inner:
                return str(inner)
            return str(message)
    if isinstance(payload, str) and payload:
        return payload[:300]
    return default


class AtlasApiClient:
    def __init__(
        self,
        base_url: str,
        firebase_api_key: str,
        app_version: str,
        *,
        timeout: float = 20.0,
        session: aiohttp.ClientSession | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._firebase_api_key = firebase_api_key
        self._app_version = app_version
        self._timeout = timeout
        self._session = session
        self._owns_session = session is None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self._timeout),
            )
        return self._session

    def _headers(
        self,
        id_token: str | None = None,
        *,
        auth_endpoint: bool = False,
    ) -> dict[str, str]:
        referer = f"{self._base_url}/login" if auth_endpoint else f"{self._base_url}/"
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
            "User-Agent": _WEB_USER_AGENT,
            "sec-ch-ua": '"Not;A=Brand";v="8", "Chromium";v="150"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Linux"',
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
            "X-Application-Source": "web",
            "X-Application-Version": self._app_version,
            "X-SAAS-Partner-Id": "atlas",
            "Origin": self._base_url,
            "Referer": referer,
        }
        if id_token:
            headers["Authorization"] = id_token
        return headers

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        json: Any = None,
        id_token: str | None = None,
        auth_endpoint: bool = False,
    ) -> Any:
        session = await self._get_session()
        url = f"{self._base_url}{path}"
        log_url = _log_url(url)
        logger.info(
            "atlas.request",
            method=method,
            url=log_url,
            params=params,
            body=json,
        )
        try:
            async with session.request(
                method,
                url,
                params=params,
                json=json,
                headers=self._headers(id_token, auth_endpoint=auth_endpoint),
            ) as response:
                status = response.status
                text = await response.text()
        except (aiohttp.ClientError, TimeoutError) as error:
            logger.warning(
                "atlas.request_failed",
                method=method,
                url=log_url,
                error=type(error).__name__,
                detail=str(error),
            )
            raise AtlasError("Сервис Atlasbus недоступен") from error
        payload: Any
        try:
            payload = await self._decode(text)
        except ValueError:
            payload = None
        logger.info(
            "atlas.response",
            method=method,
            url=log_url,
            status=status,
            body=payload if payload is not None else text[:500],
        )
        if status == 429:
            seconds = 30
            if isinstance(payload, dict):
                raw = payload.get("nextMessage")
                if isinstance(raw, int | float) or (isinstance(raw, str) and raw.isdigit()):
                    seconds = int(raw)
            raise AtlasRateLimitError(seconds)
        if status in {401, 403}:
            message = _error_message(payload, "Atlasbus отклонил авторизацию")
            if auth_endpoint:
                raise AtlasAuthError(message)
            raise AtlasSessionExpiredError(message)
        if status == 409:
            raise AtlasSeatTakenError(_error_message(payload, "Место уже занято"))
        if status >= 400:
            message = _error_message(payload, f"Atlasbus вернул ошибку {status}")
            if auth_endpoint:
                raise AtlasAuthError(message)
            raise AtlasError(message)
        return payload

    @staticmethod
    async def _decode(text: str) -> Any:
        import json as json_module

        return json_module.loads(text) if text else {}

    async def _firebase_post(
        self,
        url: str,
        *,
        json: dict[str, Any] | None = None,
        data: dict[str, str] | None = None,
        expired_on_error: bool = True,
    ) -> dict[str, Any]:
        session = await self._get_session()
        try:
            async with session.post(url, json=json, data=data, headers={"Accept": "application/json"}) as response:
                status = response.status
                text = await response.text()
        except (aiohttp.ClientError, TimeoutError) as error:
            logger.warning(
                "atlas.firebase_request_failed",
                error=type(error).__name__,
                detail=str(error),
            )
            raise AtlasError("Сервис авторизации Atlasbus недоступен") from error
        try:
            payload = await self._decode(text)
        except ValueError:
            payload = None
        logger.info("atlas.firebase_response", status=status)
        if status >= 400:
            message = _error_message(payload, "Ошибка авторизации Firebase")
            logger.warning("atlas.firebase_error", status=status, message=message)
            if expired_on_error:
                raise AtlasSessionExpiredError(message)
            raise AtlasAuthError(message)
        if not isinstance(payload, dict):
            raise AtlasError("Некорректный ответ авторизации Firebase")
        return payload

    async def get_auth_provider(self, phone: str) -> str:
        payload = await self._request_json("GET", f"/api/auth/provider/{quote(phone)}", auth_endpoint=True)
        if not isinstance(payload, dict):
            raise AtlasAuthError("Не удалось определить способ входа")
        return str(payload.get("provider") or "")

    async def request_code(self, phone: str) -> SmsCodeRequested:
        now = datetime.now(ZoneInfo("Europe/Minsk")).replace(microsecond=0)
        ts = now.isoformat(timespec="seconds")
        signature = hashlib.md5(  # noqa: S324 - Atlasbus web protocol requires MD5
            f"{phone}:{ts}:{ATLAS_APP_SALT}:{self._app_version}".encode()
        ).hexdigest()
        payload = await self._request_json(
            "POST",
            "/api/auth/code",
            params={"operatorId": ""},
            json={
                "captchaToken": "",
                "phoneNumber": phone,
                "useFirebase": False,
                "ts": ts,
                "s": signature,
            },
            auth_endpoint=True,
        )
        if not isinstance(payload, dict):
            raise AtlasAuthError("Некорректный ответ при запросе кода")
        return SmsCodeRequested(
            code_length=int(payload.get("codeLength") or 4),
            next_message=int(payload.get("nextMessage") or 0),
        )

    async def _sign_in_with_custom_token(self, custom_token: str) -> AtlasTokens:
        url = (
            "https://identitytoolkit.googleapis.com/v1/accounts:signInWithCustomToken"
            f"?key={quote(self._firebase_api_key)}"
        )
        payload = await self._firebase_post(
            url,
            json={"token": custom_token, "returnSecureToken": True},
            expired_on_error=False,
        )
        id_token = str(payload.get("idToken") or "")
        refresh_token = str(payload.get("refreshToken") or "")
        if not id_token or not refresh_token:
            raise AtlasAuthError("Firebase не вернул токены")
        return AtlasTokens(id_token=id_token, refresh_token=refresh_token)

    async def verify_code(self, phone: str, code: str) -> AtlasTokens:
        payload = await self._request_json(
            "POST",
            "/api/auth",
            json={
                "smsToken": code,
                "phoneNumber": phone,
                "source": {"name": "direct", "referrer": ""},
            },
            auth_endpoint=True,
        )
        if not isinstance(payload, dict) or not payload.get("accessToken"):
            raise AtlasAuthError("Неверный код из SMS")
        return await self._sign_in_with_custom_token(str(payload["accessToken"]))

    async def refresh_id_token(self, refresh_token: str) -> AtlasTokens:
        url = f"https://securetoken.googleapis.com/v1/token?key={quote(self._firebase_api_key)}"
        payload = await self._firebase_post(
            url,
            data={"grant_type": "refresh_token", "refresh_token": refresh_token},
        )
        id_token = str(payload.get("id_token") or "")
        rotated = str(payload.get("refresh_token") or refresh_token)
        if not id_token:
            raise AtlasSessionExpiredError("Firebase не вернул id_token")
        return AtlasTokens(id_token=id_token, refresh_token=rotated)

    async def get_user(self, id_token: str) -> AtlasUser:
        payload = await self._request_json("GET", "/api/user", id_token=id_token)
        if not isinstance(payload, dict):
            raise AtlasError("Некорректный профиль Atlasbus")
        return AtlasUser(
            atlas_user_id=int(payload.get("id") or 0),
            phone=str(payload.get("phoneNumber") or ""),
        )

    async def get_saved_passengers(self, id_token: str) -> list[SavedPassenger]:
        payload = await self._request_json("GET", "/api/user/documents", id_token=id_token)
        if not isinstance(payload, list):
            return []
        passengers: list[SavedPassenger] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            try:
                passengers.append(
                    SavedPassenger(
                        id=int(item.get("id") or 0),
                        first_name=str(item.get("name") or ""),
                        last_name=str(item.get("surname") or ""),
                    )
                )
            except TypeError, ValueError:
                continue
        return passengers

    @staticmethod
    def _parse_stop_options(value: Any) -> list[_RideStop]:
        if not isinstance(value, list):
            return []
        options: list[_RideStop] = []
        for index, item in enumerate(value):
            if not isinstance(item, dict) or not item.get("id"):
                continue
            timestamp = 0.0
            raw_datetime = item.get("datetime")
            if isinstance(raw_datetime, str):
                try:
                    parsed = datetime.fromisoformat(raw_datetime)
                except ValueError:
                    parsed = None
                if parsed is not None:
                    if parsed.tzinfo is None:
                        parsed = parsed.replace(tzinfo=UTC)
                    timestamp = parsed.timestamp()
            options.append(
                _RideStop(
                    stop=AtlasStop(id=str(item["id"]), name=str(item.get("desc") or "")),
                    important=bool(item.get("important")),
                    timestamp=timestamp,
                    boarding_available=item.get("boardingAvailable") is not False,
                    alighting_available=item.get("alightingAvailable") is not False,
                    index=index,
                )
            )
        return options

    @staticmethod
    def _sorted_stop_options(options: list[_RideStop]) -> list[_RideStop]:
        return sorted(options, key=lambda option: (option.timestamp, option.index))

    @classmethod
    def _default_pickup_stop(cls, options: list[_RideStop]) -> AtlasStop | None:
        if not options:
            return None
        ordered = cls._sorted_stop_options(options)
        important = [option for option in ordered if option.important]
        chosen = important[0] if important else options[0]
        if chosen.boarding_available:
            return chosen.stop
        later = [
            option
            for option in ordered
            if option is not chosen and option.timestamp >= chosen.timestamp and option.boarding_available
        ]
        return (later[0] if later else chosen).stop

    @classmethod
    def _default_discharge_stop(cls, options: list[_RideStop]) -> AtlasStop | None:
        if not options:
            return None
        ordered = cls._sorted_stop_options(options)
        important = [option for option in ordered if option.important]
        chosen = important[-1] if important else options[-1]
        if chosen.alighting_available:
            return chosen.stop
        earlier = [
            option
            for option in ordered
            if option is not chosen and option.timestamp <= chosen.timestamp and option.alighting_available
        ]
        return (earlier[-1] if earlier else chosen).stop

    @staticmethod
    def _prioritize_stop(
        stops: tuple[AtlasStop, ...],
        chosen: AtlasStop | None,
        *,
        first: bool,
    ) -> tuple[AtlasStop, ...]:
        if chosen is None:
            return stops
        rest = tuple(stop for stop in stops if stop.id != chosen.id)
        return (chosen, *rest) if first else (*rest, chosen)

    async def get_booking_info(
        self,
        id_token: str,
        *,
        ride_id: str,
        operator_id: str,
        from_id: str,
        to_id: str,
        travel_date: date,
    ) -> AtlasRideBookingInfo:
        encoded = quote(ride_id, safe="")
        base_params = {
            "from_id": from_id,
            "to_id": to_id,
            "date": travel_date.isoformat(),
            "operatorId": operator_id,
        }
        ride_info = await self._request_json(
            "GET",
            f"/api/rides/{encoded}/ride-info",
            params=base_params,
            id_token=id_token,
        )
        if not isinstance(ride_info, dict):
            raise AtlasError("Не удалось получить информацию о рейсе")
        pickup_options = self._parse_stop_options(ride_info.get("pickupStops"))
        discharge_options = self._parse_stop_options(ride_info.get("dischargeStops"))
        pickup_stops = self._prioritize_stop(
            tuple(option.stop for option in pickup_options),
            self._default_pickup_stop(pickup_options),
            first=True,
        )
        discharge_stops = self._prioritize_stop(
            tuple(option.stop for option in discharge_options),
            self._default_discharge_stop(discharge_options),
            first=False,
        )
        params = dict(base_params)
        if pickup_stops:
            params["fromStopId"] = pickup_stops[0].id
        if discharge_stops:
            params["toStopId"] = discharge_stops[-1].id
        book_params = await self._request_json(
            "GET",
            f"/api/rides/{encoded}/book-params",
            params=params,
            id_token=id_token,
        )
        if not isinstance(book_params, dict):
            book_params = {}
        seats_raw = book_params.get("seats")
        seats: list[str] = []
        if isinstance(seats_raw, list):
            for item in seats_raw:
                if isinstance(item, dict):
                    code = item.get("code") or item.get("number")
                    if code is not None and str(code):
                        seats.append(str(code))
                elif item is not None and str(item):
                    seats.append(str(item))
        ticket_types = book_params.get("ticketTypes")
        options: list[dict[str, Any]] = []
        if isinstance(ticket_types, list) and ticket_types:
            first = ticket_types[0]
            if isinstance(first, list):
                options = [item for item in first if isinstance(item, dict)]
            else:
                options = [item for item in ticket_types if isinstance(item, dict)]
        default_type = next((item for item in options if item.get("isDefault")), options[0] if options else {})
        default_code = str(default_type.get("code") or "")
        price_raw = ride_info.get("price")
        if price_raw is None:
            price_raw = default_type.get("price") or default_type.get("onlinePrice") or 0
        try:
            price = int(float(price_raw or 0))
        except TypeError, ValueError:
            price = 0
        book_fields_raw = ride_info.get("bookFields") or book_params.get("bookFields") or []
        payment_raw = ride_info.get("paymentTypes") or []
        return AtlasRideBookingInfo(
            ride_id=ride_id,
            operator_id=operator_id,
            book_fields=tuple(str(item) for item in book_fields_raw) if isinstance(book_fields_raw, list) else (),
            pickup_stops=pickup_stops,
            discharge_stops=discharge_stops,
            seating_required=bool(ride_info.get("seatingRequired")),
            seats=tuple(seats),
            default_ticket_type_code=default_code,
            price=price,
            payment_types=tuple(str(item) for item in payment_raw) if isinstance(payment_raw, list) else (),
        )

    async def create_order(self, id_token: str, request: AtlasOrderRequest) -> str:
        now = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        passengers = [
            {
                "id": passenger.id,
                "dischargeStopId": passenger.discharge_stop_id,
                "firstName": passenger.first_name,
                "lastName": passenger.last_name,
                "phone": passenger.phone,
                "pickupStopId": passenger.pickup_stop_id,
                "seatCode": 0,
                "ticketTypeCode": passenger.ticket_type_code,
                "subject": "",
                "baggageCount": 0,
            }
            for passenger in request.passengers
        ]
        payload = await self._request_json(
            "POST",
            "/api/orders",
            json={
                "passengers": passengers,
                "rideId": request.ride_id,
                "savePersonalData": request.save_personal_data,
                "seatCodes": list(request.seat_codes),
                "isRoundTrip": False,
                "attribution": {"touches": [{"ts": now, "landingPath": "/"}]},
                "cookieConsent": {"state": "necessary_only", "at": now},
            },
            id_token=id_token,
        )
        if not isinstance(payload, dict) or not payload.get("orderId"):
            raise AtlasError("Atlasbus не вернул номер заказа")
        return str(payload["orderId"])

    async def confirm_order(self, id_token: str, order_id: str, payment_type: str = "cash") -> None:
        await self._request_json(
            "POST",
            f"/api/orders/{quote(order_id, safe='')}/confirm",
            json={"paymentType": payment_type},
            id_token=id_token,
        )

    async def verify_order(self, id_token: str, order_id: str) -> AtlasOrderVerification:
        payload = await self._request_json(
            "POST",
            f"/api/v2/orders/{quote(order_id, safe='')}/verify",
            id_token=id_token,
        )
        if not isinstance(payload, dict):
            return AtlasOrderVerification(status="unknown", booking_failed=False)
        return AtlasOrderVerification(
            status=str(payload.get("status") or "unknown"),
            booking_failed=bool(payload.get("bookingFailed")),
        )

    async def mark_waiting_confirmation(self, id_token: str, order_id: str) -> None:
        await self._request_json(
            "POST",
            f"/api/orders/{quote(order_id, safe='')}/updateStatus/waiting_confirmation",
            json={"updateTickets": True},
            id_token=id_token,
        )

    async def get_order_summary(self, id_token: str, order_id: str) -> AtlasOrderSummary:
        payload = await self._request_json(
            "GET",
            f"/api/v2/orders/{quote(order_id, safe='')}",
            id_token=id_token,
        )
        if not isinstance(payload, dict):
            return AtlasOrderSummary(order_id=order_id, ticket_number=None, price=None, status="unknown")
        ticket_number: str | None = None
        tickets = payload.get("tickets")
        if isinstance(tickets, list):
            for ticket in tickets:
                if isinstance(ticket, dict):
                    raw = ticket.get("id")
                    if not raw and isinstance(ticket.get("data"), dict):
                        raw = ticket["data"].get("number")
                    if raw:
                        ticket_number = str(raw)
                        break
        price_raw = payload.get("price")
        try:
            price = int(float(price_raw)) if price_raw is not None else None
        except TypeError, ValueError:
            price = None
        return AtlasOrderSummary(
            order_id=order_id,
            ticket_number=ticket_number,
            price=price,
            status=str(payload.get("status") or "unknown"),
        )

    @staticmethod
    def _as_int(value: Any) -> int:
        try:
            return int(float(value)) if value is not None else 0
        except TypeError, ValueError:
            return 0

    @staticmethod
    def _parse_datetime(value: Any) -> datetime | None:
        if not isinstance(value, str) or not value:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed.replace(tzinfo=None)

    @staticmethod
    def _parse_bus(raw: Any) -> AtlasBus | None:
        if not isinstance(raw, dict):
            return None
        color_raw = raw.get("color")
        if isinstance(color_raw, dict):
            color = str(color_raw.get("name") or color_raw.get("code") or "")
        else:
            color = str(color_raw or "")
        bus = AtlasBus(
            mark=str(raw.get("mark") or ""),
            model=str(raw.get("model") or ""),
            reg=str(raw.get("reg") or ""),
            color=color,
        )
        if not any((bus.mark, bus.model, bus.reg, bus.color)):
            return None
        return bus

    @staticmethod
    def _rule_text(raw: Any) -> str:
        if not isinstance(raw, dict) or not raw.get("available"):
            return ""
        return str(raw.get("description") or "")

    @staticmethod
    def _as_dict(value: Any) -> dict[str, Any]:
        return value if isinstance(value, dict) else {}

    @classmethod
    def _as_phone(cls, value: Any) -> str | None:
        if isinstance(value, str):
            text = value.strip()
            if text and any(char.isdigit() for char in text):
                return text
            return None
        if isinstance(value, dict):
            for key in ("phone", "phoneNumber", "phone_number", "mobile", "number"):
                phone = cls._as_phone(value.get(key))
                if phone is not None:
                    return phone
            return None
        if isinstance(value, list):
            for item in value:
                phone = cls._as_phone(item)
                if phone is not None:
                    return phone
        return None

    @classmethod
    def _parse_driver_phone(cls, payload: dict[str, Any], trip: dict[str, Any]) -> str | None:
        keys = (
            "driverPhone",
            "driver_phone",
            "driverPhoneNumber",
            "driver_phone_number",
            "driver",
        )
        for container in (payload, trip):
            for key in keys:
                if key not in container:
                    continue
                phone = cls._as_phone(container.get(key))
                if phone is not None:
                    return phone
        return None

    @classmethod
    def _parse_order(cls, payload: dict[str, Any]) -> AtlasOrder:
        pickup_raw = cls._as_dict(payload.get("pickupStop"))
        discharge_raw = cls._as_dict(payload.get("dischargeStop"))
        trip = cls._as_dict(payload.get("tripSummary"))
        from_raw = cls._as_dict(trip.get("from"))
        to_raw = cls._as_dict(trip.get("to"))
        carrier_raw = cls._as_dict(trip.get("carrier"))
        tickets: list[AtlasTicket] = []
        raw_tickets = payload.get("tickets")
        if isinstance(raw_tickets, list):
            for raw in raw_tickets:
                if not isinstance(raw, dict):
                    continue
                passenger = cls._as_dict(raw.get("passenger"))
                ticket_data = cls._as_dict(raw.get("data"))
                number_raw = ticket_data.get("number") or raw.get("id")
                first_name = str(passenger.get("firstName") or "")
                last_name = str(passenger.get("lastName") or "")
                ticket_id = str(raw.get("id") or "")
                if not ticket_id:
                    continue
                tickets.append(
                    AtlasTicket(
                        id=ticket_id,
                        number=str(number_raw) if number_raw is not None and str(number_raw) else None,
                        passenger_name=" ".join(part for part in (first_name, last_name) if part).strip(),
                        seat=str(passenger.get("seat") or ""),
                        ticket_type=str(passenger.get("ticketType") or ""),
                        status=str(raw.get("status") or ""),
                        price=cls._as_int(raw.get("price")),
                        paid=cls._as_int(raw.get("paid")),
                        refunded=cls._as_int(raw.get("refunded")),
                        url=str(raw.get("url")) if raw.get("url") else None,
                    )
                )
        payment_raw = payload.get("paymentMethod")
        departure = cls._parse_datetime(pickup_raw.get("datetime")) or cls._parse_datetime(payload.get("departure"))
        arrival = cls._parse_datetime(discharge_raw.get("datetime")) or cls._parse_datetime(payload.get("arrival"))
        return AtlasOrder(
            order_id=str(payload.get("id") or ""),
            status=str(payload.get("status") or "unknown"),
            ride_id=str(payload.get("rideId") or trip.get("rideId") or ""),
            city_from=str(pickup_raw.get("city") or from_raw.get("desc") or ""),
            city_to=str(discharge_raw.get("city") or to_raw.get("desc") or ""),
            pickup_stop=str(pickup_raw.get("desc") or ""),
            discharge_stop=str(discharge_raw.get("desc") or ""),
            departure=departure,
            arrival=arrival,
            price=cls._as_int(payload.get("price")),
            currency=str(trip.get("currency") or "BYN"),
            payment_method=str(payment_raw) if payment_raw else None,
            tickets=tuple(tickets),
            route_name=str(trip.get("routeName") or trip.get("name") or ""),
            carrier_name=str(carrier_raw.get("name") or trip.get("carrier") or ""),
            bus=cls._parse_bus(trip.get("bus")),
            created_at=cls._parse_datetime(payload.get("createdAt")),
            driver_phone=cls._parse_driver_phone(payload, trip),
        )

    @classmethod
    def _parse_ride_details(cls, payload: Any) -> AtlasRideDetails:
        if not isinstance(payload, dict):
            raise AtlasError("Не удалось получить информацию о рейсе")
        legal = cls._as_dict(payload.get("legal"))
        freighter = cls._as_dict(payload.get("freighter"))
        phones: list[str] = []
        for raw_phones in (payload.get("carrier_phones"), legal.get("supportPhones")):
            if isinstance(raw_phones, list):
                for item in raw_phones:
                    phone = str(item or "").strip()
                    if phone and phone not in phones:
                        phones.append(phone)
        stops: list[AtlasRouteStop] = []
        ride_stops = payload.get("rideStops")
        if isinstance(ride_stops, dict):
            for city, items in ride_stops.items():
                if not isinstance(items, list):
                    continue
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    stops.append(
                        AtlasRouteStop(
                            name=str(item.get("desc") or ""),
                            city=str(item.get("city") or city),
                            datetime=cls._parse_datetime(item.get("datetime")),
                        )
                    )
        if not stops:
            for list_key in ("pickupStops", "dischargeStops"):
                items = payload.get(list_key)
                if not isinstance(items, list):
                    continue
                for item in items:
                    if isinstance(item, dict):
                        stops.append(
                            AtlasRouteStop(
                                name=str(item.get("desc") or ""),
                                city=str(item.get("city") or ""),
                                datetime=cls._parse_datetime(item.get("datetime")),
                            )
                        )
        seen: set[tuple[str, str, datetime | None]] = set()
        unique_stops: list[AtlasRouteStop] = []
        for stop in stops:
            stop_key = (stop.city, stop.name, stop.datetime)
            if stop_key in seen:
                continue
            seen.add(stop_key)
            unique_stops.append(stop)
        unique_stops.sort(key=lambda stop: (stop.datetime is None, stop.datetime or datetime.max))
        return AtlasRideDetails(
            route_name=str(payload.get("routeName") or payload.get("name") or ""),
            carrier_name=str(payload.get("carrier") or legal.get("name") or freighter.get("name") or ""),
            carrier_phones=tuple(phones),
            legal_name=str(legal.get("name") or ""),
            legal_address=str(legal.get("address") or ""),
            bus=cls._parse_bus(payload.get("bus")),
            stops=tuple(unique_stops),
            refund_conditions=str(payload.get("refundConditions") or ""),
            luggage_rules=cls._rule_text(payload.get("luggage")),
            animals_rules=cls._rule_text(payload.get("animals")),
        )

    async def list_orders(
        self,
        id_token: str,
        *,
        limit: int = 25,
        offset: int = 0,
        kind: str = "upcoming",
    ) -> list[AtlasOrder]:
        api_type = "upcoming" if kind == "upcoming" else "all"
        order_by = "asc" if kind == "upcoming" else "desc"
        payload = await self._request_json(
            "GET",
            "/api/v2/orders",
            params={
                "limit": str(limit),
                "offset": str(offset),
                "type": api_type,
                "orderBy": order_by,
            },
            id_token=id_token,
        )
        raw_orders = payload.get("orders") if isinstance(payload, dict) else None
        if not isinstance(raw_orders, list):
            return []
        orders: list[AtlasOrder] = []
        for item in raw_orders:
            if not isinstance(item, dict):
                continue
            order = self._parse_order(item)
            if order.order_id:
                orders.append(order)
        return orders

    async def get_order(self, id_token: str, order_id: str) -> AtlasOrder:
        payload = await self._request_json(
            "GET",
            f"/api/v2/orders/{quote(order_id, safe='')}",
            id_token=id_token,
        )
        if not isinstance(payload, dict):
            raise AtlasError("Не удалось получить заказ Atlasbus")
        order = self._parse_order(payload)
        if not order.order_id:
            raise AtlasError("Atlasbus не вернул номер заказа")
        return order

    async def get_order_ride(self, id_token: str, order_id: str) -> AtlasRideDetails:
        payload = await self._request_json(
            "GET",
            f"/api/v2/orders/{quote(order_id, safe='')}/ride",
            id_token=id_token,
        )
        return self._parse_ride_details(payload)

    async def get_refund_quote(self, id_token: str, ticket_id: str) -> AtlasRefundQuote:
        payload = await self._request_json(
            "GET",
            f"/api/tickets/{quote(ticket_id, safe='')}/calc-refund",
            id_token=id_token,
        )
        if not isinstance(payload, dict):
            return AtlasRefundQuote(available=False, amounts=())
        amounts: list[AtlasRefundAmount] = []
        raw_amounts = payload.get("amount")
        if isinstance(raw_amounts, list):
            for item in raw_amounts:
                if isinstance(item, dict):
                    amounts.append(
                        AtlasRefundAmount(
                            price=self._as_int(item.get("price")),
                            payment_type=str(item.get("paymentType") or ""),
                        )
                    )
        return AtlasRefundQuote(available=bool(payload.get("available")), amounts=tuple(amounts))

    async def cancel_order(self, id_token: str, order_id: str) -> None:
        await self._request_json(
            "POST",
            f"/api/orders/{quote(order_id, safe='')}/cancel",
            id_token=id_token,
        )

    async def cancel_ticket(self, id_token: str, ticket_id: str) -> None:
        await self._request_json(
            "POST",
            f"/api/tickets/{quote(ticket_id, safe='')}/cancel",
            id_token=id_token,
        )

    async def close(self) -> None:
        if self._session is not None and self._owns_session:
            await self._session.close()
            self._session = None
