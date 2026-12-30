from __future__ import annotations

from typing import TYPE_CHECKING

import structlog
from aiogram import Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bus_bot.domain.errors import (
    AtlasError,
    AtlasNotLinkedError,
    AtlasSessionExpiredError,
    AutoBookError,
    AutoBookNotAllowedError,
)
from bus_bot.domain.links import atlas_order_url
from bus_bot.domain.models import AutoBookOrderStatus
from bus_bot.drivers.telegram.callbacks import (
    TicketsListCB,
    TicketsOrderCB,
    TicketsTicketCB,
)
from bus_bot.drivers.telegram.formatters import (
    format_atlas_order_card,
    format_atlas_ride_details,
    format_refund_confirmation,
    format_tickets_error,
    format_tickets_expired,
    format_tickets_list,
    format_tickets_no_account,
    format_tickets_unavailable,
)
from bus_bot.drivers.telegram.helpers import ensure_active_callback
from bus_bot.drivers.telegram.keyboards import (
    back_keyboard,
    tickets_confirm_keyboard,
    tickets_error_keyboard,
    tickets_expired_keyboard,
    tickets_list_keyboard,
    tickets_no_account_keyboard,
    tickets_order_keyboard,
    tickets_ride_keyboard,
)
from bus_bot.drivers.telegram.screen import Screen, screen_for, show_screen
from bus_bot.ports.atlas import AtlasOrder
from bus_bot.use_cases.orders import active_tickets, is_order_cancellable

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

logger = structlog.get_logger(__name__)
router = Router(name="tickets")


def _kind_code(kind: str) -> str:
    return "u" if kind == "upcoming" else "h"


def _kind_from_code(code: str) -> str:
    return "upcoming" if code == "u" else "history"


def _order_url(container: Container, order_id: str) -> str:
    return atlas_order_url(container.settings.atlas_base_url, order_id)


async def _render_unavailable(screen: Screen, container: Container) -> None:
    await screen.show(
        format_tickets_unavailable(),
        reply_markup=back_keyboard("menu"),
        parse_mode=None,
    )


async def _render_no_account(screen: Screen, container: Container) -> None:
    await screen.show(
        format_tickets_no_account(),
        reply_markup=tickets_no_account_keyboard(),
        parse_mode="HTML",
    )


async def _render_expired(screen: Screen, container: Container, user_id: int) -> None:
    overview = await container.autobook_overview(user_id)
    phone = overview.account.phone if overview is not None and overview.account is not None else None
    await screen.show(
        format_tickets_expired(phone),
        reply_markup=tickets_expired_keyboard(),
        parse_mode="HTML",
    )


async def _render_tickets_error(
    screen: Screen,
    container: Container,
    *,
    kind_code: str = "u",
    offset: int = 0,
) -> None:
    await screen.show(
        format_tickets_error(),
        reply_markup=tickets_error_keyboard(kind_code=kind_code, offset=offset),
        parse_mode=None,
    )


async def _render_error_for(
    screen: Screen,
    container: Container,
    error: Exception,
    *,
    user_id: int,
    kind_code: str = "u",
    offset: int = 0,
) -> None:
    if isinstance(error, AutoBookNotAllowedError):
        await _render_unavailable(screen, container)
        return
    if isinstance(error, AtlasNotLinkedError):
        await _render_no_account(screen, container)
        return
    if isinstance(error, AtlasSessionExpiredError):
        await _render_expired(screen, container, user_id)
        return
    await _render_tickets_error(screen, container, kind_code=kind_code, offset=offset)


async def _show_error_for(
    target: Message | CallbackQuery,
    container: Container,
    error: Exception,
    *,
    kind_code: str = "u",
    offset: int = 0,
) -> None:
    user_id = target.from_user.id if target.from_user else 0
    await _render_error_for(
        screen_for(target, container),
        container,
        error,
        user_id=user_id,
        kind_code=kind_code,
        offset=offset,
    )


async def show_tickets_screen(
    screen: Screen,
    container: Container,
    state: FSMContext,
    *,
    user_id: int,
    kind: str = "upcoming",
    offset: int = 0,
) -> None:
    kind = "upcoming" if kind == "upcoming" else "history"
    offset = max(offset, 0)
    kind_code = _kind_code(kind)
    try:
        page = await container.list_atlas_orders(user_id, kind=kind, offset=offset)
    except (AutoBookNotAllowedError, AtlasNotLinkedError, AtlasSessionExpiredError) as error:
        await _render_error_for(
            screen,
            container,
            error,
            user_id=user_id,
            kind_code=kind_code,
            offset=offset,
        )
        return
    except AutoBookError:
        await _render_unavailable(screen, container)
        return
    except AtlasError:
        logger.warning("tickets.list_failed", user_id=user_id, error="atlas_error")
        await _render_tickets_error(screen, container, kind_code=kind_code, offset=offset)
        return
    await state.update_data(tickets_kind=kind_code, tickets_offset=offset)
    await screen.show(
        format_tickets_list(page.orders, kind=kind),
        reply_markup=tickets_list_keyboard(
            page.orders,
            kind=kind,
            offset=offset,
            next_offset=page.next_offset,
        ),
        parse_mode="HTML",
    )


async def show_tickets(
    target: Message | CallbackQuery,
    container: Container,
    state: FSMContext,
    *,
    kind: str = "upcoming",
    offset: int = 0,
) -> None:
    user_id = target.from_user.id if target.from_user else 0
    await show_tickets_screen(
        screen_for(target, container),
        container,
        state,
        user_id=user_id,
        kind=kind,
        offset=offset,
    )


async def _cancellable_state(
    container: Container,
    user_id: int,
    order: AtlasOrder,
) -> tuple[bool, tuple[str, ...]]:
    if not is_order_cancellable(order):
        return False, ()
    tickets = active_tickets(order)
    if not tickets:
        return False, ()
    if len(tickets) == 1:
        try:
            quote = await container.get_atlas_refund_quote(user_id, tickets[0].id)
        except AtlasSessionExpiredError:
            raise
        except AtlasError:
            return False, ()
        return bool(quote.available and quote.amounts), ()
    cancellable: list[str] = []
    for ticket in tickets:
        try:
            quote = await container.get_atlas_refund_quote(user_id, ticket.id)
        except AtlasSessionExpiredError:
            raise
        except AtlasError:
            continue
        if quote.available and quote.amounts:
            cancellable.append(ticket.id)
    return False, tuple(cancellable)


async def _show_order_card(
    target: Message | CallbackQuery,
    container: Container,
    state: FSMContext,
    order_id: str,
    *,
    prefetched: AtlasOrder | None = None,
    notice: str | None = None,
) -> None:
    user_id = target.from_user.id if target.from_user else 0
    try:
        order = prefetched if prefetched is not None else await container.get_atlas_order(user_id, order_id)
        can_cancel_order, cancellable_ticket_ids = await _cancellable_state(container, user_id, order)
    except (AutoBookNotAllowedError, AtlasNotLinkedError, AtlasSessionExpiredError) as error:
        await _show_error_for(target, container, error)
        return
    except AutoBookError:
        await _render_unavailable(screen_for(target, container), container)
        return
    except AtlasError:
        logger.warning("tickets.order_failed", user_id=user_id, order_id=order_id)
        await _render_tickets_error(screen_for(target, container), container)
        return
    text = format_atlas_order_card(order)
    if notice:
        text = notice + "\n\n" + text
    local_order = await container.get_auto_book_order(user_id, order.order_id)
    reactivate_track_id = None
    if (
        local_order is not None
        and local_order.track_id is not None
        and (local_order.status is AutoBookOrderStatus.CANCELLED or order.status == "cancelled")
    ):
        reactivate_track_id = local_order.track_id
    await show_screen(
        target,
        container,
        text,
        reply_markup=tickets_order_keyboard(
            order,
            order_url=_order_url(container, order.order_id),
            can_cancel_order=can_cancel_order,
            cancellable_ticket_ids=cancellable_ticket_ids,
            reactivate_track_id=reactivate_track_id,
        ),
        parse_mode="HTML",
    )


async def _show_order_ride(
    callback: CallbackQuery,
    container: Container,
    order_id: str,
) -> None:
    user_id = callback.from_user.id
    try:
        order = await container.get_atlas_order(user_id, order_id)
        ride = await container.get_atlas_order_ride(user_id, order_id)
    except (AutoBookNotAllowedError, AtlasNotLinkedError, AtlasSessionExpiredError) as error:
        await _show_error_for(callback, container, error)
        return
    except AutoBookError:
        await _render_unavailable(screen_for(callback, container), container)
        return
    except AtlasError:
        logger.warning("tickets.ride_failed", user_id=user_id, order_id=order_id)
        await callback.answer(format_tickets_error(), show_alert=True)
        return
    await show_screen(
        callback,
        container,
        format_atlas_ride_details(order, ride),
        reply_markup=tickets_ride_keyboard(order_id),
        parse_mode="HTML",
    )


async def _show_cancel_order(callback: CallbackQuery, container: Container, order_id: str) -> None:
    user_id = callback.from_user.id
    try:
        order = await container.get_atlas_order(user_id, order_id)
        tickets = active_tickets(order)
        if not is_order_cancellable(order) or len(tickets) != 1:
            await callback.answer("Отмена этого заказа недоступна", show_alert=True)
            return
        quote = await container.get_atlas_refund_quote(user_id, tickets[0].id)
    except (AutoBookNotAllowedError, AtlasNotLinkedError, AtlasSessionExpiredError, AutoBookError, AtlasError) as error:
        if isinstance(error, AutoBookError) and not isinstance(
            error, (AutoBookNotAllowedError, AtlasNotLinkedError, AtlasSessionExpiredError)
        ):
            await callback.answer(str(error) or "Отмена недоступна", show_alert=True)
            return
        await _show_error_for(callback, container, error)
        return
    if not quote.available or not quote.amounts:
        await callback.answer("Возврат недоступен", show_alert=True)
        return
    await show_screen(
        callback,
        container,
        format_refund_confirmation(order, quote),
        reply_markup=tickets_confirm_keyboard(order_id),
        parse_mode="HTML",
    )


async def _show_cancel_ticket(
    callback: CallbackQuery,
    container: Container,
    order_id: str,
    ticket_id: str,
) -> None:
    user_id = callback.from_user.id
    try:
        order = await container.get_atlas_order(user_id, order_id)
        ticket = next((item for item in order.tickets if item.id == ticket_id), None)
        if ticket is None or ticket.status in {"cancelled", "expired"} or not is_order_cancellable(order):
            await callback.answer("Отмена этого билета недоступна", show_alert=True)
            return
        quote = await container.get_atlas_refund_quote(user_id, ticket_id)
    except (AutoBookNotAllowedError, AtlasNotLinkedError, AtlasSessionExpiredError, AutoBookError, AtlasError) as error:
        if isinstance(error, AutoBookError) and not isinstance(
            error, (AutoBookNotAllowedError, AtlasNotLinkedError, AtlasSessionExpiredError)
        ):
            await callback.answer(str(error) or "Отмена недоступна", show_alert=True)
            return
        await _show_error_for(callback, container, error)
        return
    if not quote.available or not quote.amounts:
        await callback.answer("Возврат недоступен", show_alert=True)
        return
    await show_screen(
        callback,
        container,
        format_refund_confirmation(order, quote, ticket=ticket),
        reply_markup=tickets_confirm_keyboard(order_id, ticket_id=ticket_id),
        parse_mode="HTML",
    )


async def _execute_cancel_order(
    callback: CallbackQuery,
    container: Container,
    state: FSMContext,
    order_id: str,
) -> None:
    user_id = callback.from_user.id
    try:
        outcome = await container.cancel_atlas_order(user_id, order_id)
    except (AutoBookNotAllowedError, AtlasNotLinkedError, AtlasSessionExpiredError) as error:
        await callback.answer()
        await _show_error_for(callback, container, error)
        return
    except AutoBookError as error:
        await callback.answer(str(error) or "Отмена недоступна", show_alert=True)
        return
    except AtlasError:
        logger.warning("tickets.cancel_order_failed", user_id=user_id, order_id=order_id)
        await callback.answer(format_tickets_error(), show_alert=True)
        return
    await callback.answer("Бронь отменена")
    await _show_order_card(
        callback,
        container,
        state,
        order_id,
        prefetched=outcome.order,
        notice="✅ Бронь отменена.",
    )


async def _execute_cancel_ticket(
    callback: CallbackQuery,
    container: Container,
    state: FSMContext,
    order_id: str,
    ticket_id: str,
) -> None:
    user_id = callback.from_user.id
    try:
        outcome = await container.cancel_atlas_ticket(user_id, order_id, ticket_id)
    except (AutoBookNotAllowedError, AtlasNotLinkedError, AtlasSessionExpiredError) as error:
        await callback.answer()
        await _show_error_for(callback, container, error)
        return
    except AutoBookError as error:
        await callback.answer(str(error) or "Отмена недоступна", show_alert=True)
        return
    except AtlasError:
        logger.warning(
            "tickets.cancel_ticket_failed",
            user_id=user_id,
            order_id=order_id,
            ticket_id=ticket_id,
        )
        await callback.answer(format_tickets_error(), show_alert=True)
        return
    await callback.answer("Билет отменён")
    await _show_order_card(
        callback,
        container,
        state,
        order_id,
        prefetched=outcome.order,
        notice="✅ Билет отменён.",
    )


@router.callback_query(TicketsListCB.filter())
async def tickets_list_callback(
    callback: CallbackQuery,
    callback_data: TicketsListCB,
    container: Container,
    state: FSMContext,
) -> None:
    if not await ensure_active_callback(callback, container):
        return
    action = callback_data.action
    if action == "back":
        data = await state.get_data()
        kind = "upcoming" if data.get("tickets_kind", "u") == "u" else "history"
        offset = int(data.get("tickets_offset", 0) or 0)
        await callback.answer()
    else:
        kind = _kind_from_code(callback_data.kind)
        offset = max(callback_data.offset, 0)
        if action == "refresh":
            await callback.answer("Обновляю…")
        else:
            await callback.answer()
    await show_tickets(callback, container, state, kind=kind, offset=offset)


@router.callback_query(TicketsOrderCB.filter())
async def tickets_order_callback(
    callback: CallbackQuery,
    callback_data: TicketsOrderCB,
    container: Container,
    state: FSMContext,
) -> None:
    if not await ensure_active_callback(callback, container):
        return
    action = callback_data.action
    order_id = callback_data.order_id
    if action == "v":
        await callback.answer()
        await _show_order_card(callback, container, state, order_id)
        return
    if action == "rf":
        await callback.answer("Обновляю…")
        await _show_order_card(callback, container, state, order_id)
        return
    if action == "r":
        await callback.answer()
        await _show_order_ride(callback, container, order_id)
        return
    if action == "c":
        await callback.answer()
        await _show_cancel_order(callback, container, order_id)
        return
    if action == "y":
        await _execute_cancel_order(callback, container, state, order_id)
        return
    await callback.answer()


@router.callback_query(TicketsTicketCB.filter())
async def tickets_ticket_callback(
    callback: CallbackQuery,
    callback_data: TicketsTicketCB,
    container: Container,
    state: FSMContext,
) -> None:
    if not await ensure_active_callback(callback, container):
        return
    action = callback_data.action
    order_id = callback_data.order_id
    ticket_id = callback_data.ticket_id
    if action == "c":
        await callback.answer()
        await _show_cancel_ticket(callback, container, order_id, ticket_id)
        return
    if action == "y":
        await _execute_cancel_ticket(callback, container, state, order_id, ticket_id)
        return
    await callback.answer()
