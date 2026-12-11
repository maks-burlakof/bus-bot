from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

from aiogram import Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery

from bus_bot.drivers.telegram.callbacks import AccessCB
from bus_bot.drivers.telegram.helpers import (
    ensure_admin_callback,
    format_access_request,
    safe_edit_callback,
    send_approved_welcome,
)
from bus_bot.drivers.telegram.keyboards import access_reply_keyboard
from bus_bot.use_cases.access import AccessDecision

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

router = Router(name="access")

_STATUS_KEYS = {
    AccessDecision.APPROVED: "access_admin_approved",
    AccessDecision.REJECTED: "access_admin_rejected",
    AccessDecision.BANNED: "access_admin_banned",
}


@router.callback_query(AccessCB.filter())
async def access_callback(
    callback: CallbackQuery,
    callback_data: AccessCB,
    container: Container,
) -> None:
    if not await ensure_admin_callback(callback, container):
        return
    admin_id = callback.from_user.id
    if callback_data.action == "approve":
        outcome = await container.resolve_access.approve(callback_data.request_id, admin_id)
    elif callback_data.action == "reject":
        outcome = await container.resolve_access.reject(callback_data.request_id, admin_id)
    elif callback_data.action == "ban":
        outcome = await container.resolve_access.ban(callback_data.request_id, admin_id)
    else:
        await callback.answer(container.catalog.get("no_records"))
        return

    if outcome.decision in {AccessDecision.NOT_FOUND, AccessDecision.ALREADY_DECIDED}:
        await callback.answer(container.catalog.get("no_records"), show_alert=True)
        return
    if outcome.decision is AccessDecision.FORBIDDEN:
        await callback.answer(container.catalog.get("ban_admin_protected"), show_alert=True)
        return

    request = outcome.request
    if request is None:
        await callback.answer(container.catalog.get("no_records"), show_alert=True)
        return
    user = outcome.user or await container.get_user(request.user_id)
    status_key = _STATUS_KEYS.get(outcome.decision)
    text = format_access_request(request, user, container.catalog, status_key=status_key)
    await safe_edit_callback(callback, text, parse_mode=None)

    if outcome.decision is AccessDecision.APPROVED and user is not None:
        with contextlib.suppress(TelegramAPIError):
            await send_approved_welcome(
                user.chat_id,
                user.user_id,
                container,
                first_name=user.first_name,
            )
    elif outcome.decision is AccessDecision.REJECTED and user is not None:
        with contextlib.suppress(TelegramAPIError):
            await container.bot.send_message(
                user.chat_id,
                container.catalog.get("access_rejected"),
                reply_markup=access_reply_keyboard(),
                disable_notification=True,
            )
    await callback.answer("Готово" if outcome.decision is not AccessDecision.BANNED else "Заблокирован")
