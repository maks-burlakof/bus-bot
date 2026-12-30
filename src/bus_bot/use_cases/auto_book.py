from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from enum import StrEnum

import structlog

from bus_bot.domain.cities import find_city
from bus_bot.domain.errors import (
    AtlasNotLinkedError,
    AtlasRateLimitError,
    AtlasSeatTakenError,
    AtlasSessionExpiredError,
    AutoBookError,
    AutoBookNotAllowedError,
    DomainError,
    InvalidInputError,
)
from bus_bot.domain.models import (
    AtlasAccount,
    AtlasAccountStatus,
    AutoBookOrder,
    AutoBookOrderStatus,
    PassengerProfile,
    Ride,
    TrackedRide,
    TrackStatus,
    User,
)
from bus_bot.domain.phone import phone_digits
from bus_bot.ports.atlas import (
    AtlasClient,
    AtlasOrderRequest,
    AtlasOrderSummary,
    AtlasPassengerRequest,
    SavedPassenger,
)
from bus_bot.ports.clock import Clock
from bus_bot.ports.database import Database
from bus_bot.use_cases.atlas_auth import ExpireAtlasAccountUseCase, GetAtlasIdTokenUseCase
from bus_bot.use_cases.orders import is_order_cancellable

logger = structlog.get_logger(__name__)


class AutoBookToggleResult(StrEnum):
    ENABLED = "enabled"
    DISABLED = "disabled"
    NOT_FOUND = "not_found"
    NOT_ALLOWED = "not_allowed"
    LIMIT_EXCEEDED = "limit_exceeded"
    NEEDS_ACCOUNT = "needs_account"
    NEEDS_PROFILE = "needs_profile"
    ALREADY_ENABLED = "already_enabled"
    ALREADY_DISABLED = "already_disabled"


@dataclass(frozen=True, slots=True)
class AutoBookToggleOutcome:
    result: AutoBookToggleResult
    track: TrackedRide | None = None
    limit: int | None = None


@dataclass(frozen=True, slots=True)
class AutoBookOverview:
    user: User
    account: AtlasAccount | None
    profile: PassengerProfile | None
    active_tracks: int


@dataclass(frozen=True, slots=True)
class AutoBookTestResult:
    ok: bool
    order: AutoBookOrder | None = None
    error: str | None = None


class GetAutoBookOverviewUseCase:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def __call__(self, user_id: int) -> AutoBookOverview | None:
        user = await self._db.users.get(user_id)
        if user is None:
            return None
        return AutoBookOverview(
            user=user,
            account=await self._db.atlas_accounts.get(user_id),
            profile=await self._db.passenger_profiles.get(user_id),
            active_tracks=await self._db.tracks.count_active_auto_book(user_id),
        )


class GetAutoBookOrderUseCase:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def __call__(self, user_id: int, atlas_order_id: str) -> AutoBookOrder | None:
        return await self._db.auto_book_orders.get_by_atlas_order_id(user_id, atlas_order_id)


class GetAutoBookOrderByIdUseCase:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def __call__(self, order_id: int, user_id: int) -> AutoBookOrder | None:
        order = await self._db.auto_book_orders.get(order_id)
        if order is None or order.user_id != user_id:
            return None
        return order


class ListSavedPassengersUseCase:
    def __init__(
        self,
        db: Database,
        clock: Clock,
        client: AtlasClient,
        get_id_token: GetAtlasIdTokenUseCase,
    ) -> None:
        self._db = db
        self._clock = clock
        self._client = client
        self._get_id_token = get_id_token

    async def __call__(self, user_id: int) -> list[SavedPassenger]:
        try:
            id_token = await self._get_id_token(user_id)
            return await self._client.get_saved_passengers(id_token)
        except AtlasSessionExpiredError:
            await ExpireAtlasAccountUseCase(self._db, self._clock)(user_id)
            raise


class SetPassengerProfileUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(self, user_id: int, first_name: str, last_name: str) -> PassengerProfile:
        first = first_name.strip()
        last = last_name.strip()
        if not first or not last or len(first) > 64 or len(last) > 64:
            raise InvalidInputError("Имя и фамилия должны быть заполнены")
        return await self._db.passenger_profiles.save(
            user_id,
            first,
            last,
            self._clock.now(),
        )


class SetTrackAutoBookUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(self, user_id: int, track_id: int, enabled: bool) -> AutoBookToggleOutcome:
        now = self._clock.now()
        async with self._db.transaction():
            track = await self._db.tracks.get_active(track_id, user_id)
            if track is None:
                return AutoBookToggleOutcome(AutoBookToggleResult.NOT_FOUND)
            if not enabled:
                if not track.auto_book:
                    return AutoBookToggleOutcome(AutoBookToggleResult.ALREADY_DISABLED, track)
                updated = await self._db.tracks.set_auto_book(track_id, user_id, False, now)
                return AutoBookToggleOutcome(AutoBookToggleResult.DISABLED, updated or track)
            user = await self._db.users.get(user_id)
            if user is None:
                return AutoBookToggleOutcome(AutoBookToggleResult.NOT_FOUND)
            if not user.auto_book_enabled:
                return AutoBookToggleOutcome(AutoBookToggleResult.NOT_ALLOWED, track)
            if track.auto_book:
                return AutoBookToggleOutcome(AutoBookToggleResult.ALREADY_ENABLED, track)
            active = await self._db.tracks.count_active_auto_book(user_id)
            if active >= user.auto_book_track_limit:
                return AutoBookToggleOutcome(
                    AutoBookToggleResult.LIMIT_EXCEEDED,
                    track,
                    user.auto_book_track_limit,
                )
            account = await self._db.atlas_accounts.get(user_id)
            if account is None or account.status is not AtlasAccountStatus.ACTIVE:
                return AutoBookToggleOutcome(AutoBookToggleResult.NEEDS_ACCOUNT, track)
            profile = await self._db.passenger_profiles.get(user_id)
            if profile is None:
                return AutoBookToggleOutcome(AutoBookToggleResult.NEEDS_PROFILE, track)
            updated = await self._db.tracks.set_auto_book(track_id, user_id, True, now)
            return AutoBookToggleOutcome(AutoBookToggleResult.ENABLED, updated or track)


class AutoBookTicketUseCase:
    def __init__(
        self,
        db: Database,
        clock: Clock,
        client: AtlasClient,
        get_id_token: GetAtlasIdTokenUseCase,
        *,
        order_ready_timeout: float = 300.0,
        order_ready_poll_interval: float = 5.0,
    ) -> None:
        self._db = db
        self._clock = clock
        self._client = client
        self._get_id_token = get_id_token
        self._order_ready_timeout = order_ready_timeout
        self._order_ready_poll_interval = order_ready_poll_interval

    async def _wait_for_order_ready(self, id_token: str, order_id: str) -> AtlasOrderSummary:
        deadline = time.monotonic() + self._order_ready_timeout
        started = time.monotonic()
        while True:
            verification = await self._client.verify_order(id_token, order_id)
            if verification.booking_failed or verification.status in {
                "booking-refused",
                "booking-failed",
                "error",
                "cancelled",
                "expired",
            }:
                logger.warning(
                    "autobook.booking_failed",
                    order_id=order_id,
                    status=verification.status,
                )
                raise AutoBookError("Atlasbus не смог оформить бронирование")
            summary = await self._client.get_order_summary(id_token, order_id)
            if summary.ticket_number is not None:
                logger.info(
                    "autobook.order_ready",
                    order_id=order_id,
                    waited_ms=int((time.monotonic() - started) * 1000),
                )
                return summary
            if summary.status in {"error", "cancelled", "expired"}:
                raise AutoBookError("Atlasbus не смог оформить бронирование")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                logger.warning(
                    "autobook.order_not_ready",
                    order_id=order_id,
                    status=summary.status,
                )
                raise AutoBookError("Atlasbus не подтвердил бронирование вовремя")
            await asyncio.sleep(min(self._order_ready_poll_interval, remaining))

    async def __call__(self, track: TrackedRide, user: User, ride: Ride) -> AutoBookOrder:
        if not user.auto_book_enabled:
            raise AutoBookNotAllowedError("Автобронирование отключено администратором")
        profile = await self._db.passenger_profiles.get(user.user_id)
        if profile is None:
            raise AutoBookError("Не указан пассажир для автобронирования")
        account = await self._db.atlas_accounts.get(user.user_id)
        if account is None or account.status is not AtlasAccountStatus.ACTIVE:
            raise AtlasNotLinkedError("Аккаунт Atlasbus не привязан")
        if not ride.ride_id or not ride.operator_id:
            raise AutoBookError("Не удалось определить рейс для автобронирования")
        city_from = find_city(track.city_from)
        city_to = find_city(track.city_to)
        if city_from is None or city_to is None:
            raise AutoBookError("Маршрут не поддерживается для автобронирования")
        try:
            id_token = await self._get_id_token(user.user_id)
            info = await self._client.get_booking_info(
                id_token,
                ride_id=ride.ride_id,
                operator_id=ride.operator_id,
                from_id=city_from.external_id,
                to_id=city_to.external_id,
                travel_date=track.travel_date,
            )
            unsupported = set(info.book_fields) - {"phone", "name", "surname"}
            if unsupported:
                raise AutoBookError("Для этого рейса нужны дополнительные данные пассажира")
            if "cash" not in info.payment_types:
                raise AutoBookError("Оплата наличными недоступна для этого рейса")
            if not info.pickup_stops or not info.discharge_stops:
                raise AutoBookError("Не найдены остановки рейса")
            if not info.default_ticket_type_code:
                raise AutoBookError("Не найден тариф для бронирования")
            pickup = info.pickup_stops[0]
            discharge = info.discharge_stops[-1]
            saved = await self._client.get_saved_passengers(id_token)
            matched = next(
                (
                    item
                    for item in saved
                    if item.first_name.casefold() == profile.first_name.casefold()
                    and item.last_name.casefold() == profile.last_name.casefold()
                ),
                None,
            )
            passenger_created = matched is None
            if matched is not None:
                passenger_id = matched.id
                first_name = matched.first_name or profile.first_name
                last_name = matched.last_name or profile.last_name
            else:
                passenger_id = 0
                first_name = profile.first_name.capitalize()
                last_name = profile.last_name.capitalize()
            seat_codes: tuple[str, ...] = ()
            if info.seating_required:
                if not info.seats:
                    raise AutoBookError("Нет свободных мест для автобронирования")
                seat_codes = (info.seats[0],)
            request = AtlasOrderRequest(
                ride_id=ride.ride_id,
                operator_id=ride.operator_id,
                passengers=(
                    AtlasPassengerRequest(
                        id=passenger_id,
                        first_name=first_name,
                        last_name=last_name,
                        phone=phone_digits(account.phone),
                        pickup_stop_id=pickup.id,
                        discharge_stop_id=discharge.id,
                        ticket_type_code=info.default_ticket_type_code,
                    ),
                ),
                seat_codes=seat_codes,
            )
            order_id = await self._client.create_order(id_token, request)
            try:
                await self._wait_for_order_ready(id_token, order_id)
                await self._client.confirm_order(id_token, order_id, "cash")
                await self._client.mark_waiting_confirmation(id_token, order_id)
                summary = await self._client.get_order_summary(id_token, order_id)
                now = self._clock.now()
                async with self._db.transaction():
                    order = await self._db.auto_book_orders.create(
                        user.user_id,
                        track_id=track.id,
                        atlas_order_id=order_id,
                        ride_id=ride.ride_id,
                        status=AutoBookOrderStatus.BOOKED,
                        city_from=track.city_from,
                        city_to=track.city_to,
                        travel_date=track.travel_date,
                        departure_time=track.departure_time,
                        passenger_name=f"{first_name} {last_name}",
                        pickup_stop=pickup.name,
                        discharge_stop=discharge.name,
                        price=summary.price if summary.price is not None else info.price,
                        ticket_number=summary.ticket_number,
                        error=None,
                        now=now,
                    )
                    await self._db.tracks.update_status(track.id, TrackStatus.BOOKED, now)
            except Exception:
                try:
                    await self._client.cancel_order(id_token, order_id)
                except Exception:
                    logger.warning("autobook.cleanup_failed", user_id=user.user_id, order_id=order_id)
                raise
            if passenger_created:
                logger.info(
                    "autobook.passenger_created",
                    user_id=user.user_id,
                    track_id=track.id,
                    first_name=first_name,
                    last_name=last_name,
                )
            logger.info(
                "autobook.booked",
                user_id=user.user_id,
                track_id=track.id,
                order_id=order_id,
                ticket_number=summary.ticket_number,
                passenger_created=passenger_created,
            )
            return order
        except AtlasSessionExpiredError:
            await ExpireAtlasAccountUseCase(self._db, self._clock)(user.user_id)
            raise


class CancelAutoBookResult(StrEnum):
    CANCELLED = "cancelled"
    NOT_FOUND = "not_found"
    NOT_BOOKED = "not_booked"


@dataclass(frozen=True, slots=True)
class CancelAutoBookOutcome:
    result: CancelAutoBookResult
    order: AutoBookOrder | None = None


class CancelAutoBookOrderUseCase:
    def __init__(
        self,
        db: Database,
        clock: Clock,
        client: AtlasClient,
        get_id_token: GetAtlasIdTokenUseCase,
    ) -> None:
        self._db = db
        self._clock = clock
        self._client = client
        self._get_id_token = get_id_token

    async def __call__(self, order_id: int, user_id: int) -> CancelAutoBookOutcome:
        order = await self._db.auto_book_orders.get(order_id)
        if order is None or order.user_id != user_id:
            return CancelAutoBookOutcome(CancelAutoBookResult.NOT_FOUND)
        user = await self._db.users.get(user_id)
        if user is None or not user.auto_book_enabled:
            raise AutoBookNotAllowedError("Автобронирование отключено администратором")
        if order.status is not AutoBookOrderStatus.BOOKED:
            return CancelAutoBookOutcome(CancelAutoBookResult.NOT_BOOKED, order)
        try:
            id_token = await self._get_id_token(user_id)
            remote = await self._client.get_order(id_token, order.atlas_order_id)
            if not is_order_cancellable(remote):
                raise AutoBookError("Отмена этого заказа доступна на сайте")
            await self._client.cancel_order(id_token, order.atlas_order_id)
        except AtlasSessionExpiredError:
            await ExpireAtlasAccountUseCase(self._db, self._clock)(user_id)
            raise
        updated = await self._db.auto_book_orders.update_status(
            order.id,
            AutoBookOrderStatus.CANCELLED,
            now=self._clock.now(),
        )
        logger.info("autobook.cancelled", user_id=user_id, order_id=order.atlas_order_id)
        return CancelAutoBookOutcome(CancelAutoBookResult.CANCELLED, updated or order)


def describe_auto_book_error(error: Exception) -> str:
    if isinstance(error, AtlasNotLinkedError):
        return "Аккаунт Atlasbus не привязан — привяжи его в разделе 🤖 Автобронирование."
    if isinstance(error, AtlasSessionExpiredError):
        return "Сессия Atlasbus истекла — привяжи аккаунт заново."
    if isinstance(error, AtlasRateLimitError):
        return f"Atlasbus временно ограничил запросы, попробуй позже ({error.seconds} сек)."
    if isinstance(error, AutoBookNotAllowedError):
        return "Автобронирование отключено администратором."
    if isinstance(error, AtlasSeatTakenError):
        return "Место уже заняли — билет не забронирован."
    if isinstance(error, DomainError) and str(error):
        return str(error)
    return "Не удалось автоматически забронировать билет."
