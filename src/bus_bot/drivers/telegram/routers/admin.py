from __future__ import annotations

import contextlib
from html import escape
from typing import TYPE_CHECKING

import structlog
from aiogram import F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardMarkup, Message

from bus_bot.domain.constants import MAX_AUTO_BOOK_TRACK_LIMIT
from bus_bot.domain.models import SystemStateKey, User
from bus_bot.drivers.telegram.callbacks import AdminCB, AutoBookCB
from bus_bot.drivers.telegram.filters import AdminFilter
from bus_bot.drivers.telegram.formatters import format_log_filename
from bus_bot.drivers.telegram.helpers import (
    callback_chat_id,
    callback_message,
    ensure_admin_callback,
    format_access_request,
    format_database_view,
    format_system_status,
    format_users_list,
    safe_edit_callback,
    send_long_message,
    send_main_menu,
)
from bus_bot.drivers.telegram.keyboards import (
    access_request_keyboard,
    admin_keyboard,
    autobook_keyboard,
    confirm_keyboard,
    system_keyboard,
)
from bus_bot.drivers.telegram.routers.track import run_test_track
from bus_bot.drivers.telegram.states import AnnouncementStates, AutoBookStates, BanStates, ExitStates

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

logger = structlog.get_logger(__name__)
router = Router(name="admin")


def _autobook_card(user: User, container: Container) -> tuple[str, InlineKeyboardMarkup]:
    text = container.catalog.dynamic("autobook_card")(
        escape(user.display_name),
        user.user_id,
        user.auto_book_enabled,
        user.auto_book_track_limit,
        MAX_AUTO_BOOK_TRACK_LIMIT,
    )
    return text, autobook_keyboard(user)


async def _show_autobook_user(
    target: Message | CallbackQuery,
    container: Container,
    user: User,
) -> None:
    text, keyboard = _autobook_card(user, container)
    if isinstance(target, CallbackQuery):
        await safe_edit_callback(target, text, keyboard, parse_mode="HTML")
    else:
        await target.answer(text, reply_markup=keyboard, parse_mode="HTML")


async def _autobook_start(
    target: Message | CallbackQuery,
    container: Container,
    state: FSMContext,
) -> None:
    chat_id = (
        target.chat.id
        if isinstance(target, Message)
        else (target.message.chat.id if target.message else target.from_user.id)
    )
    await container.bot.send_message(
        chat_id,
        container.catalog.get("autobook_request"),
        parse_mode="Markdown",
    )
    await state.set_state(AutoBookStates.waiting_for_user_id)


async def show_admin_panel(target: Message | CallbackQuery, container: Container) -> None:
    text = container.catalog.get("admin_panel") + "\n\n" + container.catalog.get("extra_admin")
    if isinstance(target, CallbackQuery):
        await safe_edit_callback(target, text, admin_keyboard(), parse_mode="HTML")
    else:
        await target.answer(text, reply_markup=admin_keyboard(), parse_mode="HTML")


async def _show_users(chat_id: int, container: Container) -> None:
    users = await container.list_users()
    await send_long_message(container.bot, chat_id, format_users_list(users))


async def _show_db(chat_id: int, container: Container, include_inactive: bool) -> None:
    views = await container.database_view(include_inactive)
    await send_long_message(
        container.bot,
        chat_id,
        format_database_view(views, include_inactive),
    )


async def _show_invites(target: Message | CallbackQuery, container: Container) -> None:
    codes = await container.list_invite_codes()
    if not codes:
        text = container.catalog.get("invite_codes_empty")
    else:
        text = container.catalog.get("invite_codes_list")
        text += "\n".join(f"<code>{item.code}</code>" for item in codes)
    if isinstance(target, CallbackQuery):
        await safe_edit_callback(target, text, parse_mode="HTML")
    else:
        await target.answer(text, parse_mode="HTML")


async def _show_access_requests(target: Message | CallbackQuery, container: Container) -> None:
    chat_id = target.chat.id if isinstance(target, Message) else callback_chat_id(target)
    requests = await container.db.access_requests.list_pending()
    if not requests:
        await container.bot.send_message(chat_id, container.catalog.get("access_requests_none"))
        return
    await container.bot.send_message(
        chat_id,
        container.catalog.get("access_requests_header"),
        parse_mode="HTML",
    )
    for request in requests:
        user = await container.get_user(request.user_id)
        await container.bot.send_message(
            chat_id,
            format_access_request(request, user, container.catalog),
            reply_markup=access_request_keyboard(request.id),
        )


async def _create_invites(
    chat_id: int,
    container: Container,
    *,
    count: int = 10,
    prune: bool = False,
) -> None:
    codes = await container.generate_invite_codes(
        container.settings.admin_chat_id,
        count=count,
        prune=prune,
    )
    key = "invite_codes_pruned" if prune else "invite_codes_created"
    await container.bot.send_message(chat_id, container.catalog.get(key) % len(codes))
    text = container.catalog.get("invite_codes_list")
    text += "\n".join(f"<code>{code}</code>" for code in codes)
    await container.bot.send_message(chat_id, text, parse_mode="HTML")


def _count_from_command(message: Message, default: int = 10) -> int:
    parts = (message.text or "").split()
    if len(parts) < 2:
        return default
    try:
        value = int(parts[1])
    except ValueError:
        return default
    return value if 1 <= value <= 100 else default


async def _show_system(target: Message | CallbackQuery, container: Container) -> None:
    state = await container.system_status()
    text = format_system_status(state, container.clock.now())
    if isinstance(target, CallbackQuery):
        await safe_edit_callback(target, text, system_keyboard())
    else:
        await target.answer(text, parse_mode="Markdown", reply_markup=system_keyboard())


async def _send_logs(chat_id: int, container: Container, clear: bool) -> None:
    path = container.settings.log_file
    if not path.exists() or path.stat().st_size == 0:
        await container.bot.send_message(chat_id, container.catalog.get("logs_empty"))
        return
    document = FSInputFile(path, filename=f"{format_log_filename(container.clock.now())} logs.log")
    await container.bot.send_document(
        chat_id,
        document=document,
        caption=f"#logs {'(Очистка выполнена)' if clear else ''}",
        disable_notification=True,
    )
    if clear:
        path.write_text("", encoding="utf-8")
        await container.update_system_state(SystemStateKey.LOGS_CLEAR_TIME, container.clock.now())


async def _ban_start(target: Message | CallbackQuery, container: Container, state: FSMContext) -> None:
    chat_id = (
        target.chat.id
        if isinstance(target, Message)
        else (target.message.chat.id if target.message else target.from_user.id)
    )
    await container.bot.send_message(
        chat_id,
        container.catalog.get("ban_user_request"),
        parse_mode="Markdown",
    )
    await _show_users(chat_id, container)
    await state.set_state(BanStates.waiting_for_user_id)


async def _announcement_start(
    target: Message | CallbackQuery,
    container: Container,
    state: FSMContext,
) -> None:
    chat_id = (
        target.chat.id
        if isinstance(target, Message)
        else (target.message.chat.id if target.message else target.from_user.id)
    )
    await container.bot.send_message(chat_id, container.catalog.get("announcement_request"))
    await state.set_state(AnnouncementStates.waiting_for_text)


async def _exit_start(target: Message | CallbackQuery, container: Container, state: FSMContext) -> None:
    chat_id = (
        target.chat.id
        if isinstance(target, Message)
        else (target.message.chat.id if target.message else target.from_user.id)
    )
    await container.bot.send_message(
        chat_id,
        container.catalog.get("exit_confirm"),
        parse_mode="Markdown",
        reply_markup=confirm_keyboard("exit", "✅ Выключение", "❌ Отмена"),
    )
    await state.set_state(ExitStates.waiting_for_confirmation)


async def complete_announcement(chat_id: int, text: str, container: Container) -> None:
    outcome = await container.send_announcement(text, container.settings.admin_chat_id)
    await container.bot.send_message(chat_id, container.catalog.get("announcement_sent"))
    await container.bot.send_message(
        chat_id,
        container.catalog.get("announcement_result") % (outcome.sent, outcome.failed),
    )
    logger.info("announcement.sent", sent=outcome.sent, failed=outcome.failed)


async def complete_exit(chat_id: int, container: Container) -> None:
    await container.bot.send_message(chat_id, container.catalog.get("exit_exit"))
    logger.critical("bot.exit_requested")
    container.shutdown_event.set()
    await container.dispatcher.stop_polling()


@router.message(Command("admin"), AdminFilter())
async def admin_command(message: Message, container: Container) -> None:
    await show_admin_panel(message, container)


@router.message(Command("users"), AdminFilter())
async def users_command(message: Message, container: Container) -> None:
    await _show_users(message.chat.id, container)


@router.message(Command("access_requests"), AdminFilter())
async def access_requests_command(message: Message, container: Container) -> None:
    await _show_access_requests(message, container)


@router.message(Command("db"), AdminFilter())
async def db_command(message: Message, container: Container) -> None:
    text = message.text or ""
    include_inactive = "-full" in text or "-f" in text
    await _show_db(message.chat.id, container, include_inactive)


@router.message(Command("invite_codes"), AdminFilter())
async def invite_codes_command(message: Message, container: Container) -> None:
    await _show_invites(message, container)


@router.message(Command("invite_codes_create"), AdminFilter())
async def invite_codes_create_command(message: Message, container: Container) -> None:
    await _create_invites(message.chat.id, container, count=_count_from_command(message))


@router.message(Command("invite_codes_prune"), AdminFilter())
async def invite_codes_prune_command(message: Message, container: Container) -> None:
    await _create_invites(message.chat.id, container, count=_count_from_command(message), prune=True)


@router.message(Command("logs"), AdminFilter())
async def logs_command(message: Message, container: Container) -> None:
    await _send_logs(message.chat.id, container, "-clear" in (message.text or ""))


@router.message(Command("system"), AdminFilter())
async def system_command(message: Message, container: Container) -> None:
    await _show_system(message, container)


@router.message(Command("announcement"), AdminFilter())
async def announcement_command(message: Message, state: FSMContext, container: Container) -> None:
    await _announcement_start(message, container, state)


@router.message(Command("announcement_auto"), AdminFilter())
async def announcement_auto_command(message: Message, container: Container) -> None:
    await message.answer(container.catalog.get("not_implemented"), disable_notification=True)


@router.message(Command("ban"), AdminFilter())
async def ban_command(message: Message, state: FSMContext, container: Container) -> None:
    await _ban_start(message, container, state)


@router.message(Command("autobook"), AdminFilter())
async def autobook_command(message: Message, state: FSMContext, container: Container) -> None:
    parts = (message.text or "").split()
    if len(parts) > 1:
        try:
            user_id = int(parts[1])
        except ValueError:
            await message.answer(container.catalog.get("incorrect_int"))
            return
        user = await container.get_user(user_id)
        if user is None:
            await message.answer(container.catalog.get("autobook_user_not_found"))
            return
        await _show_autobook_user(message, container, user)
        return
    await _autobook_start(message, container, state)


@router.message(Command("exit"), AdminFilter())
async def exit_command(message: Message, state: FSMContext, container: Container) -> None:
    await _exit_start(message, container, state)


@router.message(StateFilter(BanStates.waiting_for_user_id), F.text)
async def ban_user_id(message: Message, state: FSMContext, container: Container) -> None:
    if message.text == "/cancel":
        await state.clear()
        await message.answer(container.catalog.get("cancel"), disable_notification=True)
        return
    try:
        user_id = int((message.text or "").strip())
    except ValueError:
        await message.answer(container.catalog.get("incorrect_int"))
        return
    users = await container.list_users()
    for user in users:
        if user.user_id == user_id:
            banned = await container.ban_user(
                user_id,
                banned_by=message.from_user.id if message.from_user else None,
            )
            if banned is None:
                await message.answer(container.catalog.get("ban_admin_protected"))
                await state.clear()
                return
            username = f"@{user.username}" if user.username else " "
            await message.answer(container.catalog.get("ban_user_banned") % username)
            await state.clear()
            return
    await message.answer(container.catalog.get("no_records"))


@router.message(StateFilter(AutoBookStates.waiting_for_user_id), F.text)
async def autobook_user_id(message: Message, state: FSMContext, container: Container) -> None:
    if message.text == "/cancel":
        await state.clear()
        await message.answer(container.catalog.get("cancel"), disable_notification=True)
        return
    try:
        user_id = int((message.text or "").strip())
    except ValueError:
        await message.answer(container.catalog.get("incorrect_int"))
        return
    user = await container.get_user(user_id)
    if user is None:
        await message.answer(container.catalog.get("autobook_user_not_found"))
        return
    await state.clear()
    await _show_autobook_user(message, container, user)


@router.message(StateFilter(AnnouncementStates.waiting_for_text), F.text)
async def announcement_text(message: Message, state: FSMContext, container: Container) -> None:
    if message.text == "/cancel":
        await state.clear()
        await message.answer(container.catalog.get("cancel"), disable_notification=True)
        return
    text = message.text or ""
    await message.answer(container.catalog.get("announcement_confirm"), parse_mode="MarkdownV2")
    await message.answer(
        container.catalog.get("announcement_users") % text,
        parse_mode="Markdown",
        reply_markup=confirm_keyboard("announcement", "✅ Отправить", "❌ Отмена"),
    )
    await state.update_data(announcement_text=text)
    await state.set_state(AnnouncementStates.waiting_for_confirmation)


@router.message(StateFilter(AnnouncementStates.waiting_for_confirmation), F.text)
async def announcement_confirm(message: Message, state: FSMContext, container: Container) -> None:
    data = await state.get_data()
    text = str(data.get("announcement_text", ""))
    if (message.text or "").strip().casefold() == "отправить":
        await state.clear()
        if not text:
            await message.answer(container.catalog.get("no_records"))
            return
        await complete_announcement(message.chat.id, text, container)
        return
    await state.clear()
    await message.answer(container.catalog.get("cancel"), disable_notification=True)


@router.message(StateFilter(ExitStates.waiting_for_confirmation), F.text)
async def exit_confirm(message: Message, state: FSMContext, container: Container) -> None:
    if (message.text or "").strip().casefold() == "выключение":
        await state.clear()
        await complete_exit(message.chat.id, container)
        return
    await state.clear()
    await message.answer(container.catalog.get("cancel"), disable_notification=True)


@router.callback_query(AdminCB.filter())
async def admin_callback(
    callback: CallbackQuery,
    callback_data: AdminCB,
    container: Container,
    state: FSMContext,
) -> None:
    if not await ensure_admin_callback(callback, container):
        return
    action = callback_data.action
    chat_id = callback_chat_id(callback)
    if action == "users":
        await callback.answer()
        await _show_users(chat_id, container)
        return
    if action == "ban":
        await callback.answer()
        await _ban_start(callback, container, state)
        return
    if action == "autobook":
        await callback.answer()
        await _autobook_start(callback, container, state)
        return
    if action == "access":
        await callback.answer()
        await _show_access_requests(callback, container)
        return
    if action == "invites":
        await callback.answer()
        await _show_invites(callback, container)
        return
    if action == "invites_create":
        await callback.answer()
        await _create_invites(chat_id, container)
        return
    if action == "invites_prune":
        await callback.answer()
        await _create_invites(chat_id, container, prune=True)
        return
    if action in {"db", "db_full"}:
        await callback.answer()
        await _show_db(chat_id, container, action == "db_full")
        return
    if action in {"logs", "logs_clear"}:
        await callback.answer()
        await _send_logs(chat_id, container, action == "logs_clear")
        return
    if action == "system":
        await callback.answer()
        await _show_system(callback, container)
        return
    if action == "system_refresh":
        state_data = await container.system_status()
        text = format_system_status(state_data, container.clock.now())
        message = callback_message(callback)
        if message is not None:
            with contextlib.suppress(Exception):
                await message.edit_text(
                    text,
                    parse_mode="Markdown",
                    reply_markup=system_keyboard(),
                )
        await callback.answer(container.catalog.get("updated"))
        return
    if action == "announcement":
        await callback.answer()
        await _announcement_start(callback, container, state)
        return
    if action == "test":
        await callback.answer()
        await run_test_track(chat_id, callback.from_user.id, container)
        return
    if action == "exit":
        await callback.answer()
        await _exit_start(callback, container, state)
        return
    if action == "menu":
        await callback.answer()
        await send_main_menu(callback, container, edit=True)
        return
    await callback.answer(container.catalog.get("no_records"))


@router.callback_query(AutoBookCB.filter())
async def autobook_callback(
    callback: CallbackQuery,
    callback_data: AutoBookCB,
    container: Container,
) -> None:
    if not await ensure_admin_callback(callback, container):
        return
    user = await container.get_user(callback_data.user_id)
    if user is None:
        await callback.answer(container.catalog.get("autobook_user_not_found"), show_alert=True)
        return
    action = callback_data.action
    if action == "back":
        await callback.answer()
        await show_admin_panel(callback, container)
        return
    if action == "toggle":
        updated = await container.set_autobook_settings(
            user.user_id,
            enabled=not user.auto_book_enabled,
            limit=user.auto_book_track_limit,
        )
        if updated is not None:
            user = updated.user
            if updated.disabled_track_ids:
                with contextlib.suppress(Exception):
                    await container.bot.send_message(
                        user.chat_id,
                        container.catalog.get("autobook_admin_tracks_disabled"),
                    )
    elif action == "limit":
        new_limit = min(
            MAX_AUTO_BOOK_TRACK_LIMIT,
            max(0, user.auto_book_track_limit + callback_data.value),
        )
        if new_limit != user.auto_book_track_limit:
            updated = await container.set_autobook_settings(
                user.user_id,
                enabled=user.auto_book_enabled,
                limit=new_limit,
            )
            if updated is not None:
                user = updated.user
                if updated.disabled_track_ids:
                    with contextlib.suppress(Exception):
                        await container.bot.send_message(
                            user.chat_id,
                            container.catalog.get("autobook_admin_tracks_disabled"),
                        )
    else:
        await callback.answer()
        return
    await callback.answer(container.catalog.get("updated"))
    await _show_autobook_user(callback, container, user)
