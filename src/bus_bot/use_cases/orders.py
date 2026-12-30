from __future__ import annotations

from dataclasses import dataclass, replace

import structlog

from bus_bot.domain.errors import (
    AtlasError,
    AtlasNotLinkedError,
    AtlasSessionExpiredError,
    AutoBookError,
    AutoBookNotAllowedError,
)
from bus_bot.domain.models import AtlasAccountStatus, AutoBookOrder, AutoBookOrderStatus
from bus_bot.ports.atlas import (
    AtlasClient,
    AtlasOrder,
    AtlasRefundQuote,
    AtlasRideDetails,
    AtlasTicket,
)
from bus_bot.ports.clock import Clock
from bus_bot.ports.database import Database
from bus_bot.use_cases.atlas_auth import ExpireAtlasAccountUseCase, GetAtlasIdTokenUseCase

logger = structlog.get_logger(__name__)

DEFAULT_PAGE_SIZE = 5
_API_PAGE_SIZE = 25
UPCOMING_STATUSES = frozenset({"waiting_confirmation", "confirmed", "unknown", "booked", "active"})
_INACTIVE_TICKET_STATUSES = frozenset({"cancelled", "expired"})


def is_upcoming_order(order: AtlasOrder) -> bool:
    return order.status in UPCOMING_STATUSES


def active_tickets(order: AtlasOrder) -> tuple[AtlasTicket, ...]:
    return tuple(ticket for ticket in order.tickets if ticket.status not in _INACTIVE_TICKET_STATUSES)


def is_order_cancellable(order: AtlasOrder) -> bool:
    if order.payment_method != "cash" or not is_upcoming_order(order):
        return False
    tickets = active_tickets(order)
    if not tickets:
        return False
    return all(ticket.paid <= 0 for ticket in tickets)


@dataclass(frozen=True, slots=True)
class AtlasOrdersPage:
    orders: tuple[AtlasOrder, ...]
    next_offset: int | None


@dataclass(frozen=True, slots=True)
class CancelAtlasOrderOutcome:
    order: AtlasOrder
    auto_book_order: AutoBookOrder | None = None


async def _require_auto_book_access(db: Database, user_id: int) -> None:
    user = await db.users.get(user_id)
    if user is None:
        raise AutoBookError("Пользователь не найден")
    if not user.auto_book_enabled:
        raise AutoBookNotAllowedError("Автобронирование отключено администратором")
    account = await db.atlas_accounts.get(user_id)
    if account is None:
        raise AtlasNotLinkedError("Аккаунт Atlasbus не привязан")
    if account.status is not AtlasAccountStatus.ACTIVE:
        raise AtlasSessionExpiredError("Сессия Atlasbus истекла")


async def _expire_account(db: Database, clock: Clock, user_id: int) -> None:
    await ExpireAtlasAccountUseCase(db, clock)(user_id)


async def _sync_cancelled_order(
    db: Database,
    clock: Clock,
    user_id: int,
    order: AtlasOrder,
    *,
    ticket: AtlasTicket | None = None,
    force: bool = False,
) -> AutoBookOrder | None:
    local = await db.auto_book_orders.get_by_atlas_order_id(user_id, order.order_id)
    if local is None:
        return None
    ticket_cancelled = ticket is not None and local.ticket_number in {ticket.id, ticket.number}
    if not (force or ticket_cancelled or order.status == "cancelled" or not active_tickets(order)):
        return local
    if local.status is AutoBookOrderStatus.CANCELLED:
        return local
    return await db.auto_book_orders.update_status(
        local.id,
        AutoBookOrderStatus.CANCELLED,
        now=clock.now(),
    )


class _AtlasOrderUseCase:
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

    async def _id_token(self, user_id: int) -> str:
        await _require_auto_book_access(self._db, user_id)
        return await self._get_id_token(user_id)


class ListAtlasOrdersUseCase(_AtlasOrderUseCase):
    async def __call__(
        self,
        user_id: int,
        *,
        kind: str = "upcoming",
        offset: int = 0,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> AtlasOrdersPage:
        normalized_kind = "upcoming" if kind == "upcoming" else "history"
        cursor = max(offset, 0)
        try:
            id_token = await self._id_token(user_id)
            collected: list[AtlasOrder] = []
            next_offset: int | None = None
            while len(collected) <= page_size:
                batch = await self._client.list_orders(
                    id_token,
                    limit=_API_PAGE_SIZE,
                    offset=cursor,
                    kind=normalized_kind,
                )
                if not batch:
                    break
                for raw_index, order in enumerate(batch):
                    if normalized_kind == "history" and is_upcoming_order(order):
                        continue
                    collected.append(order)
                    if len(collected) == page_size + 1:
                        next_offset = cursor + raw_index
                        break
                if next_offset is not None:
                    break
                cursor += len(batch)
                if len(batch) < _API_PAGE_SIZE:
                    break
            if len(collected) > page_size:
                collected = collected[:page_size]
            else:
                next_offset = None
            return AtlasOrdersPage(orders=tuple(collected), next_offset=next_offset)
        except AtlasSessionExpiredError:
            await _expire_account(self._db, self._clock, user_id)
            raise


class CountAtlasTicketsUseCase(_AtlasOrderUseCase):
    async def __call__(self, user_id: int, *, limit: int = 25) -> int:
        try:
            id_token = await self._id_token(user_id)
            orders = await self._client.list_orders(id_token, limit=limit, offset=0, kind="upcoming")
        except AtlasSessionExpiredError:
            await _expire_account(self._db, self._clock, user_id)
            raise
        return sum(len(active_tickets(order)) for order in orders if is_upcoming_order(order))


class GetAtlasOrderUseCase(_AtlasOrderUseCase):
    async def __call__(self, user_id: int, order_id: str) -> AtlasOrder:
        try:
            id_token = await self._id_token(user_id)
            return await self._client.get_order(id_token, order_id)
        except AtlasSessionExpiredError:
            await _expire_account(self._db, self._clock, user_id)
            raise


class GetAtlasOrderRideUseCase(_AtlasOrderUseCase):
    async def __call__(self, user_id: int, order_id: str) -> AtlasRideDetails:
        try:
            id_token = await self._id_token(user_id)
            return await self._client.get_order_ride(id_token, order_id)
        except AtlasSessionExpiredError:
            await _expire_account(self._db, self._clock, user_id)
            raise


class GetAtlasRefundQuoteUseCase(_AtlasOrderUseCase):
    async def __call__(self, user_id: int, ticket_id: str) -> AtlasRefundQuote:
        try:
            id_token = await self._id_token(user_id)
            return await self._client.get_refund_quote(id_token, ticket_id)
        except AtlasSessionExpiredError:
            await _expire_account(self._db, self._clock, user_id)
            raise


class CancelAtlasOrderUseCase(_AtlasOrderUseCase):
    async def __call__(self, user_id: int, order_id: str) -> CancelAtlasOrderOutcome:
        try:
            id_token = await self._id_token(user_id)
            order = await self._client.get_order(id_token, order_id)
            if not is_order_cancellable(order):
                raise AutoBookError("Отмена этого заказа недоступна")
            if len(active_tickets(order)) != 1:
                raise AutoBookError("В заказе несколько билетов — отмените нужный билет")
            await self._client.cancel_order(id_token, order_id)
            try:
                refreshed = await self._client.get_order(id_token, order_id)
            except AtlasSessionExpiredError:
                raise
            except AtlasError:
                refreshed = replace(order, status="cancelled")
        except AtlasSessionExpiredError:
            await _expire_account(self._db, self._clock, user_id)
            raise
        local = await _sync_cancelled_order(
            self._db,
            self._clock,
            user_id,
            refreshed,
            force=True,
        )
        logger.info("atlas.order_cancelled", user_id=user_id, order_id=order_id)
        return CancelAtlasOrderOutcome(order=refreshed, auto_book_order=local)


class CancelAtlasTicketUseCase(_AtlasOrderUseCase):
    async def __call__(self, user_id: int, order_id: str, ticket_id: str) -> CancelAtlasOrderOutcome:
        try:
            id_token = await self._id_token(user_id)
            order = await self._client.get_order(id_token, order_id)
            ticket = next((item for item in order.tickets if item.id == ticket_id), None)
            if ticket is None:
                raise AutoBookError("Билет не найден")
            if ticket.status in _INACTIVE_TICKET_STATUSES:
                raise AutoBookError("Билет уже отменён")
            if not is_order_cancellable(order):
                raise AutoBookError("Отмена этого билета недоступна")
            await self._client.cancel_ticket(id_token, ticket_id)
            try:
                refreshed = await self._client.get_order(id_token, order_id)
            except AtlasSessionExpiredError:
                raise
            except AtlasError:
                refreshed = order
        except AtlasSessionExpiredError:
            await _expire_account(self._db, self._clock, user_id)
            raise
        local = await _sync_cancelled_order(
            self._db,
            self._clock,
            user_id,
            refreshed,
            ticket=ticket,
        )
        logger.info(
            "atlas.ticket_cancelled",
            user_id=user_id,
            order_id=order_id,
            ticket_id=ticket_id,
        )
        return CancelAtlasOrderOutcome(order=refreshed, auto_book_order=local)
