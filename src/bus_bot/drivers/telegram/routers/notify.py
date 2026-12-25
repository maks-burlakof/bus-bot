from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

import structlog
from aiogram import Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from bus_bot.domain.constants import DEFAULT_NOTIFY_LIMIT
from bus_bot.domain.errors import ProviderError
from bus_bot.drivers.telegram.callbacks import NotifyCB
from bus_bot.drivers.telegram.filters import AllowedUserFilter
from bus_bot.drivers.telegram.formatters import format_date_long
from bus_bot.drivers.telegram.helpers import (
    ensure_active_callback,
    format_notify_list,
)
from bus_bot.drivers.telegram.keyboards import (
    back_keyboard,
    calendar_keyboard,
    notify_keyboard,
)
from bus_bot.drivers.telegram.screen import show_screen
from bus_bot.use_cases.notifications import AddNotifyResult, CheckNotifyResult

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

logger = structlog.get_logger(__name__)
router = Router(name="notify")


async def start_add_notify(target: Message | CallbackQuery, container: Container) -> None:
    user_id = target.from_user.id if target.from_user else 0
    user = await container.get_user(user_id)
    limit = user.notify_limit if user is not None else DEFAULT_NOTIFY_LIMIT
    active = await container.list_notify(user_id)
    if len(active) >= limit:
        await show_screen(
            target,
            container,
            container.catalog.dynamic("notify_exceeded")(limit),
            reply_markup=back_keyboard("notify" if active else "menu"),
            parse_mode=None,
        )
        return
    today = container.clock.today()
    keyboard = calendar_keyboard("notify", today.year, today.month, today)
    await show_screen(
        target,
        container,
        container.catalog.get("request_date"),
        reply_markup=keyboard,
        parse_mode=None,
    )


async def show_notify(target: Message | CallbackQuery, container: Container) -> None:
    user_id = target.from_user.id if target.from_user else 0
    subscriptions = await container.list_notify(user_id)
    if not subscriptions:
        await start_add_notify(target, container)
        return
    text = format_notify_list(subscriptions, container.catalog)
    keyboard = notify_keyboard(subscriptions)
    await show_screen(target, container, text, reply_markup=keyboard, parse_mode="Markdown")


@router.message(Command("notify"), AllowedUserFilter())
async def notify_command(message: Message, container: Container) -> None:
    await show_notify(message, container)


@router.callback_query(NotifyCB.filter())
async def notify_callback(
    callback: CallbackQuery,
    callback_data: NotifyCB,
    container: Container,
) -> None:
    if not await ensure_active_callback(callback, container):
        return
    user_id = callback.from_user.id
    action = callback_data.action
    if action == "add":
        await callback.answer()
        await start_add_notify(callback, container)
        return
    if action == "delete":
        removed = await container.remove_notify(callback_data.subscription_id, user_id)
        if removed is None:
            await callback.answer(container.catalog.get("no_records"))
            return
        await callback.answer(container.catalog.get("notify_delete_success"))
        remaining = await container.list_notify(user_id)
        if remaining:
            await show_notify(callback, container)
        else:
            await start_add_notify(callback, container)
        return
    if action == "check":
        subscription = await container.get_notify(callback_data.subscription_id, user_id)
        if subscription is None:
            await callback.answer(container.catalog.get("no_records"))
            return
        try:
            result = await container.check_notify(subscription.travel_date)
        except ProviderError:
            await callback.answer(container.catalog.get("provider_error"), show_alert=True)
            return
        if result is CheckNotifyResult.AVAILABLE:
            text = "✅\n\n" + container.catalog.get("notify_notification") % format_date_long(subscription.travel_date)
        else:
            text = "❌\n\n" + container.catalog.get("notify_not_exist_date")
        await callback.answer(text, show_alert=True)
        return
    await callback.answer(container.catalog.get("no_records"))


async def notify_on_date(
    callback: CallbackQuery,
    container: Container,
    travel_date: date,
) -> None:
    user_id = callback.from_user.id
    outcome = await container.add_notify(user_id, travel_date)
    if outcome.result is AddNotifyResult.LIMIT_EXCEEDED:
        await callback.answer()
        await show_screen(
            callback,
            container,
            container.catalog.dynamic("notify_exceeded")(outcome.limit),
            reply_markup=back_keyboard("notify"),
            parse_mode=None,
        )
        return
    if outcome.result is AddNotifyResult.BUSES_AVAILABLE:
        await callback.answer()
        await show_screen(
            callback,
            container,
            container.catalog.get("notify_exist_date"),
            reply_markup=back_keyboard("notify"),
            parse_mode=None,
        )
        return
    if outcome.result is AddNotifyResult.ALREADY_EXISTS:
        await callback.answer()
        await show_screen(
            callback,
            container,
            container.catalog.get("notify_exist"),
            reply_markup=back_keyboard("notify"),
            parse_mode=None,
        )
        return
    await callback.answer(container.catalog.get("action_set"))
    logger.info("notify.added", notify_date=travel_date.isoformat())
    await show_notify(callback, container)
