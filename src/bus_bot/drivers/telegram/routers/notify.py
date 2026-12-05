from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

import structlog
from aiogram import Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from bus_bot.domain.constants import MAX_NOTIFY_DATES
from bus_bot.domain.errors import ProviderError
from bus_bot.drivers.telegram.callbacks import NotifyCB
from bus_bot.drivers.telegram.filters import AllowedUserFilter
from bus_bot.drivers.telegram.formatters import format_date_long
from bus_bot.drivers.telegram.helpers import (
    callback_chat_id,
    callback_message,
    ensure_active_callback,
    format_notify_list,
    safe_edit_callback,
)
from bus_bot.drivers.telegram.keyboards import calendar_keyboard, notify_keyboard
from bus_bot.use_cases.notifications import AddNotifyResult, CheckNotifyResult

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

logger = structlog.get_logger(__name__)
router = Router(name="notify")


async def _send_text(target: Message | CallbackQuery, container: Container, text: str) -> None:
    if isinstance(target, CallbackQuery):
        await container.bot.send_message(callback_chat_id(target), text)
    else:
        await target.answer(text)


async def start_add_notify(
    target: Message | CallbackQuery,
    container: Container,
    *,
    edit: bool = False,
) -> None:
    user_id = target.from_user.id if target.from_user else 0
    active = await container.list_notify(user_id)
    if len(active) >= MAX_NOTIFY_DATES:
        await _send_text(target, container, container.catalog.dynamic("notify_exceeded")(MAX_NOTIFY_DATES))
        return
    today = container.clock.today()
    keyboard = calendar_keyboard("notify", today.year, today.month, today)
    text = container.catalog.get("request_date")
    if isinstance(target, CallbackQuery):
        if edit:
            await safe_edit_callback(target, text, keyboard, parse_mode=None)
        else:
            message = callback_message(target)
            if message is not None:
                await message.answer(text, reply_markup=keyboard)
    else:
        await target.answer(text, reply_markup=keyboard)


async def show_notify(target: Message | CallbackQuery, container: Container) -> None:
    user_id = target.from_user.id if target.from_user else 0
    subscriptions = await container.list_notify(user_id)
    if not subscriptions:
        await start_add_notify(target, container)
        return
    text = format_notify_list(subscriptions, container.catalog)
    keyboard = notify_keyboard(subscriptions)
    if isinstance(target, CallbackQuery):
        await safe_edit_callback(target, text, keyboard)
    else:
        await target.answer(text, reply_markup=keyboard, parse_mode="Markdown")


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
        await start_add_notify(callback, container, edit=True)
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
            await start_add_notify(callback, container, edit=True)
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
    chat_id = callback_chat_id(callback)
    outcome = await container.add_notify(user_id, travel_date)
    if outcome.result is AddNotifyResult.LIMIT_EXCEEDED:
        await container.bot.send_message(
            chat_id,
            container.catalog.dynamic("notify_exceeded")(MAX_NOTIFY_DATES),
        )
        return
    if outcome.result is AddNotifyResult.BUSES_AVAILABLE:
        await container.bot.send_message(chat_id, container.catalog.get("notify_exist_date"))
        return
    if outcome.result is AddNotifyResult.ALREADY_EXISTS:
        await container.bot.send_message(chat_id, container.catalog.get("notify_exist"))
        return
    await callback.answer(container.catalog.get("action_set"))
    logger.info("notify.added", notify_date=travel_date.isoformat())
    subscriptions = await container.list_notify(user_id)
    await container.bot.send_message(
        chat_id,
        format_notify_list(subscriptions, container.catalog),
        reply_markup=notify_keyboard(subscriptions),
        parse_mode="Markdown",
    )
