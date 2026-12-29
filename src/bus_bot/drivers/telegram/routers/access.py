from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from bus_bot.domain.constants import MAX_ACCESS_MESSAGE_LENGTH
from bus_bot.domain.models import AccessRequestStatus, UserRole
from bus_bot.drivers.telegram.callbacks import AccessCB, AccessReplyCB
from bus_bot.drivers.telegram.helpers import (
    ensure_admin_callback,
    send_approved_welcome,
)
from bus_bot.drivers.telegram.keyboards import (
    CANCEL_BUTTON,
    access_confirm_keyboard,
    access_keyboard,
    access_reply_keyboard,
    access_request_keyboard,
    access_requests_keyboard,
    back_keyboard,
    code_cancel_keyboard,
)
from bus_bot.drivers.telegram.routers.admin import show_access_requests
from bus_bot.drivers.telegram.screen import (
    remember_screen,
    screen_from_state,
    show_screen,
    show_state_screen,
)
from bus_bot.drivers.telegram.states import AccessChatStates
from bus_bot.use_cases.access import AccessDecision

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

router = Router(name="access")


async def _message_user(
    container: Container,
    *,
    chat_id: int,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> bool:
    try:
        await container.bot.send_message(
            chat_id,
            text,
            reply_markup=reply_markup,
            parse_mode=None,
            disable_notification=True,
        )
    except TelegramAPIError:
        return False
    return True


async def _start_admin_message(
    callback: CallbackQuery,
    container: Container,
    state: FSMContext,
    request_id: int,
) -> None:
    request = await container.db.access_requests.get(request_id)
    if request is None:
        await callback.answer(container.catalog.get("no_records"), show_alert=True)
        return
    user = await container.get_user(request.user_id)
    if user is None:
        await callback.answer(container.catalog.get("no_records"), show_alert=True)
        return
    if request.status is not AccessRequestStatus.PENDING:
        await callback.answer(container.catalog.get("access_chat_closed"), show_alert=True)
        return
    await callback.answer()
    await state.clear()
    screen = await show_screen(
        callback,
        container,
        container.catalog.get("access_message_prompt") % (user.display_name, user.user_id),
        reply_markup=back_keyboard("admin", text="❌ Отмена"),
        parse_mode=None,
    )
    await state.update_data(access_request_id=request_id)
    await state.set_state(AccessChatStates.waiting_for_admin_message)
    await remember_screen(state, screen)


@router.callback_query(AccessCB.filter())
async def access_callback(
    callback: CallbackQuery,
    callback_data: AccessCB,
    container: Container,
    state: FSMContext,
) -> None:
    if not await ensure_admin_callback(callback, container):
        return
    await state.clear()
    admin_id = callback.from_user.id
    if callback_data.action == "ask_approve":
        request = await container.db.access_requests.get(callback_data.request_id)
        user = await container.get_user(request.user_id) if request is not None else None
        if request is None or user is None:
            await callback.answer(container.catalog.get("no_records"), show_alert=True)
            return
        if request.status is not AccessRequestStatus.PENDING:
            await callback.answer(container.catalog.get("access_request_closed"), show_alert=True)
            return
        await callback.answer()
        await show_screen(
            callback,
            container,
            container.catalog.get("access_confirm_approve") % (user.display_name, user.user_id),
            reply_markup=access_confirm_keyboard(callback_data.request_id),
            parse_mode=None,
        )
        return
    if callback_data.action == "message":
        await _start_admin_message(callback, container, state, callback_data.request_id)
        return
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
    await callback.answer("Готово" if outcome.decision is not AccessDecision.BANNED else "Заблокирован")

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
                reply_markup=access_keyboard(),
                disable_notification=True,
            )
    await show_access_requests(callback, container)


@router.message(StateFilter(AccessChatStates.waiting_for_admin_message), F.text, ~F.text.startswith("/"))
async def admin_message_text(message: Message, state: FSMContext, container: Container) -> None:
    if message.from_user is None:
        return
    admin_user = await container.get_user(message.from_user.id)
    if message.chat.id != container.settings.admin_chat_id and (
        admin_user is None or admin_user.role is not UserRole.ADMIN
    ):
        await state.clear()
        return
    data = await state.get_data()
    request_id = data.get("access_request_id")
    screen = await screen_from_state(message, container, state)
    if not isinstance(request_id, int):
        await state.clear()
        await screen.show(container.catalog.get("no_records"), parse_mode=None)
        return
    request = await container.db.access_requests.get(request_id)
    user = await container.get_user(request.user_id) if request is not None else None
    if request is None or user is None:
        await state.clear()
        await screen.show(container.catalog.get("no_records"), parse_mode=None)
        return
    if request.status is not AccessRequestStatus.PENDING:
        await state.clear()
        await screen.show(
            container.catalog.get("access_chat_closed"),
            reply_markup=back_keyboard("admin"),
            parse_mode=None,
        )
        return
    text = (message.text or "").strip()
    if text == CANCEL_BUTTON:
        await state.clear()
        await screen.show(
            container.catalog.get("cancel"),
            reply_markup=access_requests_keyboard([(request.id, user.display_name[:24])]),
            parse_mode=None,
        )
        return
    if not text:
        await show_state_screen(
            message,
            container,
            state,
            container.catalog.get("access_message_empty"),
            reply_markup=back_keyboard("admin", text="❌ Отмена"),
            parse_mode=None,
        )
        return
    if len(text) > MAX_ACCESS_MESSAGE_LENGTH:
        await show_state_screen(
            message,
            container,
            state,
            container.catalog.get("access_message_too_long") % MAX_ACCESS_MESSAGE_LENGTH,
            reply_markup=back_keyboard("admin", text="❌ Отмена"),
            parse_mode=None,
        )
        return
    body = container.catalog.get("access_message_to_user") % text
    delivered = await _message_user(
        container,
        chat_id=user.chat_id,
        text=body,
        reply_markup=access_reply_keyboard(request.id),
    )
    await state.clear()
    if not delivered:
        await screen.show(
            container.catalog.get("access_message_failed"),
            reply_markup=back_keyboard("admin"),
            parse_mode=None,
        )
        return
    await screen.show(
        container.catalog.get("access_message_sent") % user.display_name,
        reply_markup=access_request_keyboard(request.id, show_admin_back=True),
        parse_mode=None,
    )


@router.callback_query(AccessReplyCB.filter())
async def access_reply_callback(
    callback: CallbackQuery,
    callback_data: AccessReplyCB,
    container: Container,
    state: FSMContext,
) -> None:
    request = await container.db.access_requests.get(callback_data.request_id)
    if request is None or request.user_id != callback.from_user.id:
        await callback.answer(container.catalog.get("no_records"), show_alert=True)
        return
    if request.status is not AccessRequestStatus.PENDING:
        await callback.answer(container.catalog.get("access_chat_closed"), show_alert=True)
        return
    await state.clear()
    screen = await show_screen(
        callback,
        container,
        container.catalog.get("access_reply_prompt"),
        reply_markup=code_cancel_keyboard(),
        parse_mode=None,
    )
    await state.update_data(access_request_id=request.id)
    await state.set_state(AccessChatStates.waiting_for_user_reply)
    await remember_screen(state, screen)
    await callback.answer()


@router.message(StateFilter(AccessChatStates.waiting_for_user_reply), F.text, ~F.text.startswith("/"))
async def user_reply_text(message: Message, state: FSMContext, container: Container) -> None:
    data = await state.get_data()
    request_id = data.get("access_request_id")
    screen = await screen_from_state(message, container, state)
    if not isinstance(request_id, int):
        await state.clear()
        await screen.show(container.catalog.get("no_records"), parse_mode=None)
        return
    request = await container.db.access_requests.get(request_id)
    if request is None or request.user_id != (message.from_user.id if message.from_user else 0):
        await state.clear()
        await screen.show(container.catalog.get("no_records"), parse_mode=None)
        return
    if request.status is not AccessRequestStatus.PENDING:
        await state.clear()
        await screen.show(container.catalog.get("access_chat_closed"), parse_mode=None)
        return
    user = await container.get_user(request.user_id)
    text = (message.text or "").strip()
    if text == CANCEL_BUTTON:
        await state.clear()
        await screen.show(
            container.catalog.get("code_entry_cancelled"),
            reply_markup=access_keyboard(),
            parse_mode=None,
        )
        return
    if not text:
        await show_state_screen(
            message,
            container,
            state,
            container.catalog.get("access_message_empty"),
            reply_markup=code_cancel_keyboard(),
            parse_mode=None,
        )
        return
    if len(text) > MAX_ACCESS_MESSAGE_LENGTH:
        await show_state_screen(
            message,
            container,
            state,
            container.catalog.get("access_message_too_long") % MAX_ACCESS_MESSAGE_LENGTH,
            reply_markup=code_cancel_keyboard(),
            parse_mode=None,
        )
        return
    if user is None:
        await state.clear()
        await screen.show(container.catalog.get("not_allowed"), parse_mode=None)
        return
    username = f"@{user.username}" if user.username else "—"
    admin_text = container.catalog.get("access_reply_to_admin") % (
        user.display_name,
        user.user_id,
        username,
        text,
    )
    try:
        await container.bot.send_message(
            container.settings.admin_chat_id,
            admin_text,
            reply_markup=access_request_keyboard(request.id, message_label="✉️ Ответить"),
            parse_mode=None,
        )
    except TelegramAPIError:
        await state.clear()
        await screen.show(
            container.catalog.get("access_reply_failed"),
            reply_markup=access_keyboard(),
            parse_mode=None,
        )
        return
    await state.clear()
    await screen.show(
        container.catalog.get("access_reply_sent"),
        reply_markup=access_reply_keyboard(request.id),
        parse_mode=None,
    )
