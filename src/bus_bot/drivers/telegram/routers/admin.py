from __future__ import annotations

import contextlib
from html import escape
from typing import TYPE_CHECKING

import structlog
from aiogram import F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from bus_bot.domain.constants import MAX_AUTO_BOOK_TRACK_LIMIT
from bus_bot.domain.models import User
from bus_bot.drivers.telegram.callbacks import AdminCB, AutoBookCB
from bus_bot.drivers.telegram.filters import AdminFilter
from bus_bot.drivers.telegram.helpers import (
    ensure_admin_callback,
    format_access_request,
    format_database_view,
    format_system_status,
    format_users_list,
    send_main_menu,
)
from bus_bot.drivers.telegram.keyboards import (
    access_requests_keyboard,
    admin_keyboard,
    autobook_keyboard,
    back_keyboard,
    confirm_keyboard,
    db_keyboard,
    invites_keyboard,
    system_keyboard,
)
from bus_bot.drivers.telegram.routers.track import run_test_track
from bus_bot.drivers.telegram.screen import (
    Screen,
    remember_screen,
    screen_from_state,
    show_screen,
    state_screen_prompt,
)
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
) -> Screen:
    text, keyboard = _autobook_card(user, container)
    return await show_screen(target, container, text, reply_markup=keyboard, parse_mode="HTML")


async def _render_autobook_user(screen: Screen, container: Container, user: User) -> None:
    text, keyboard = _autobook_card(user, container)
    await screen.show(text, reply_markup=keyboard, parse_mode="HTML")


async def _autobook_start(
    target: Message | CallbackQuery,
    container: Container,
    state: FSMContext,
) -> None:
    await state_screen_prompt(
        target,
        container,
        state,
        container.catalog.get("autobook_request"),
        reply_markup=back_keyboard("admin", text="❌ Отмена"),
        parse_mode="HTML",
    )
    await state.set_state(AutoBookStates.waiting_for_user_id)


async def show_admin_panel(target: Message | CallbackQuery, container: Container) -> None:
    text = container.catalog.get("admin_panel") + "\n\n" + container.catalog.get("extra_admin")
    await show_screen(target, container, text, reply_markup=admin_keyboard(), parse_mode="HTML")


async def _show_users(target: Message | CallbackQuery, container: Container) -> None:
    users = await container.list_users()
    await show_screen(
        target,
        container,
        format_users_list(users),
        reply_markup=back_keyboard("admin"),
        parse_mode="HTML",
    )


async def _show_db(
    target: Message | CallbackQuery,
    container: Container,
    include_inactive: bool,
) -> None:
    views = await container.database_view(include_inactive)
    await show_screen(
        target,
        container,
        format_database_view(views, include_inactive),
        reply_markup=db_keyboard(full=include_inactive),
        parse_mode="HTML",
    )


async def _show_invites(target: Message | CallbackQuery, container: Container) -> None:
    codes = await container.list_invite_codes()
    if not codes:
        text = container.catalog.get("invite_codes_empty")
    else:
        text = container.catalog.get("invite_codes_list")
        text += "\n".join(f"<code>{item.code}</code>" for item in codes)
    await show_screen(target, container, text, reply_markup=invites_keyboard(), parse_mode="HTML")


async def show_access_requests(target: Message | CallbackQuery, container: Container) -> None:
    requests = await container.db.access_requests.list_pending()
    if not requests:
        await show_screen(
            target,
            container,
            container.catalog.get("access_requests_none"),
            reply_markup=back_keyboard("admin"),
            parse_mode=None,
        )
        return
    parts = [container.catalog.get("access_requests_header")]
    entries: list[tuple[int, str]] = []
    for request in requests:
        user = await container.get_user(request.user_id)
        parts.append(format_access_request(request, user, container.catalog))
        label = user.display_name if user is not None else str(request.user_id)
        entries.append((request.id, label[:24]))
    await show_screen(
        target,
        container,
        "\n\n".join(parts),
        reply_markup=access_requests_keyboard(entries),
        parse_mode=None,
    )


async def _create_invites(
    target: Message | CallbackQuery,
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
    text = container.catalog.get(key) % len(codes)
    text += "\n\n" + container.catalog.get("invite_codes_list")
    text += "\n".join(f"<code>{code}</code>" for code in codes)
    await show_screen(target, container, text, reply_markup=invites_keyboard(), parse_mode="HTML")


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
    await show_screen(target, container, text, reply_markup=system_keyboard(), parse_mode="Markdown")


async def _notify_autobook_disabled(
    container: Container,
    user: User,
    disabled_track_ids: tuple[int, ...],
) -> None:
    if not disabled_track_ids:
        return
    with contextlib.suppress(Exception):
        await container.bot.send_message(
            user.chat_id,
            container.catalog.get("autobook_admin_tracks_disabled"),
        )


async def _ban_start(
    target: Message | CallbackQuery,
    container: Container,
    state: FSMContext,
) -> None:
    users = await container.list_users()
    text = container.catalog.get("ban_user_request") + "\n\n" + format_users_list(users)
    await state_screen_prompt(
        target,
        container,
        state,
        text,
        reply_markup=back_keyboard("admin", text="❌ Отмена"),
        parse_mode="HTML",
    )
    await state.set_state(BanStates.waiting_for_user_id)


async def _announcement_start(
    target: Message | CallbackQuery,
    container: Container,
    state: FSMContext,
) -> None:
    await state_screen_prompt(
        target,
        container,
        state,
        container.catalog.get("announcement_request"),
        reply_markup=back_keyboard("admin", text="❌ Отмена"),
        parse_mode=None,
    )
    await state.set_state(AnnouncementStates.waiting_for_text)


async def _exit_start(
    target: Message | CallbackQuery,
    container: Container,
    state: FSMContext,
) -> None:
    await state_screen_prompt(
        target,
        container,
        state,
        container.catalog.get("exit_confirm"),
        reply_markup=confirm_keyboard("exit", "✅ Выключение", "❌ Отмена"),
        parse_mode="Markdown",
    )
    await state.set_state(ExitStates.waiting_for_confirmation)


async def complete_announcement(screen: Screen, text: str, container: Container) -> None:
    outcome = await container.send_announcement(text, container.settings.admin_chat_id)
    body = (
        container.catalog.get("announcement_sent")
        + "\n\n"
        + container.catalog.get("announcement_result") % (outcome.sent, outcome.failed)
    )
    await screen.show(body, reply_markup=back_keyboard("admin"), parse_mode=None)
    logger.info("announcement.sent", sent=outcome.sent, failed=outcome.failed)


async def complete_exit(screen: Screen, container: Container) -> None:
    await screen.show(container.catalog.get("exit_exit"), parse_mode=None)
    logger.critical("bot.exit_requested")
    container.shutdown_event.set()
    await container.dispatcher.stop_polling()


@router.message(Command("admin"), AdminFilter())
async def admin_command(message: Message, container: Container) -> None:
    await show_admin_panel(message, container)


@router.message(Command("users"), AdminFilter())
async def users_command(message: Message, container: Container) -> None:
    await _show_users(message, container)


@router.message(Command("access_requests"), AdminFilter())
async def access_requests_command(message: Message, container: Container) -> None:
    await show_access_requests(message, container)


@router.message(Command("db"), AdminFilter())
async def db_command(message: Message, container: Container) -> None:
    text = message.text or ""
    include_inactive = "-full" in text or "-f" in text
    await _show_db(message, container, include_inactive)


@router.message(Command("invite_codes"), AdminFilter())
async def invite_codes_command(message: Message, container: Container) -> None:
    await _show_invites(message, container)


@router.message(Command("invite_codes_create"), AdminFilter())
async def invite_codes_create_command(message: Message, container: Container) -> None:
    await _create_invites(message, container, count=_count_from_command(message))


@router.message(Command("invite_codes_prune"), AdminFilter())
async def invite_codes_prune_command(message: Message, container: Container) -> None:
    await _create_invites(message, container, count=_count_from_command(message), prune=True)


@router.message(Command("system"), AdminFilter())
async def system_command(message: Message, container: Container) -> None:
    await _show_system(message, container)


@router.message(Command("announcement"), AdminFilter())
async def announcement_command(message: Message, state: FSMContext, container: Container) -> None:
    await _announcement_start(message, container, state)


@router.message(Command("announcement_auto"), AdminFilter())
async def announcement_auto_command(message: Message, container: Container) -> None:
    await show_screen(
        message,
        container,
        container.catalog.get("not_implemented"),
        reply_markup=back_keyboard("admin"),
        parse_mode=None,
    )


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
            await show_screen(
                message,
                container,
                container.catalog.get("incorrect_int"),
                reply_markup=back_keyboard("admin"),
                parse_mode=None,
            )
            return
        user = await container.get_user(user_id)
        if user is None:
            await show_screen(
                message,
                container,
                container.catalog.get("autobook_user_not_found"),
                reply_markup=back_keyboard("admin"),
                parse_mode=None,
            )
            return
        await _show_autobook_user(message, container, user)
        return
    await _autobook_start(message, container, state)


@router.message(Command("exit"), AdminFilter())
async def exit_command(message: Message, state: FSMContext, container: Container) -> None:
    await _exit_start(message, container, state)


async def _show_state_error(
    message: Message,
    container: Container,
    state: FSMContext,
    error_text: str,
    prompt: str,
    *,
    parse_mode: str | None,
) -> None:
    screen = await screen_from_state(message, container, state)
    await screen.show(
        error_text + "\n\n" + prompt,
        reply_markup=back_keyboard("admin", text="❌ Отмена"),
        parse_mode=parse_mode,
    )
    await remember_screen(state, screen)


@router.message(StateFilter(BanStates.waiting_for_user_id), F.text)
async def ban_user_id(message: Message, state: FSMContext, container: Container) -> None:
    if message.text == "/cancel":
        screen = await screen_from_state(message, container, state)
        await state.clear()
        await screen.show(
            container.catalog.get("cancel"),
            reply_markup=back_keyboard("admin"),
            parse_mode=None,
        )
        return
    try:
        user_id = int((message.text or "").strip())
    except ValueError:
        users = await container.list_users()
        prompt = container.catalog.get("ban_user_request") + "\n\n" + format_users_list(users)
        await _show_state_error(
            message,
            container,
            state,
            container.catalog.get("incorrect_int"),
            prompt,
            parse_mode="HTML",
        )
        return
    screen = await screen_from_state(message, container, state)
    user = await container.get_user(user_id)
    if user is None:
        users = await container.list_users()
        prompt = container.catalog.get("ban_user_request") + "\n\n" + format_users_list(users)
        await _show_state_error(
            message,
            container,
            state,
            container.catalog.get("no_records"),
            prompt,
            parse_mode="HTML",
        )
        return
    banned = await container.ban_user(
        user_id,
        banned_by=message.from_user.id if message.from_user else None,
    )
    await state.clear()
    if banned is None:
        await screen.show(
            container.catalog.get("ban_admin_protected"),
            reply_markup=back_keyboard("admin"),
            parse_mode=None,
        )
        return
    username = f"@{user.username}" if user.username else " "
    await screen.show(
        container.catalog.get("ban_user_banned") % username,
        reply_markup=back_keyboard("admin"),
        parse_mode=None,
    )


@router.message(StateFilter(AutoBookStates.waiting_for_user_id), F.text)
async def autobook_user_id(message: Message, state: FSMContext, container: Container) -> None:
    if message.text == "/cancel":
        screen = await screen_from_state(message, container, state)
        await state.clear()
        await screen.show(
            container.catalog.get("cancel"),
            reply_markup=back_keyboard("admin"),
            parse_mode=None,
        )
        return
    try:
        user_id = int((message.text or "").strip())
    except ValueError:
        await _show_state_error(
            message,
            container,
            state,
            container.catalog.get("incorrect_int"),
            container.catalog.get("autobook_request"),
            parse_mode="HTML",
        )
        return
    user = await container.get_user(user_id)
    if user is None:
        await _show_state_error(
            message,
            container,
            state,
            container.catalog.get("autobook_user_not_found"),
            container.catalog.get("autobook_request"),
            parse_mode="HTML",
        )
        return
    screen = await screen_from_state(message, container, state)
    await state.clear()
    await _render_autobook_user(screen, container, user)


@router.message(StateFilter(AnnouncementStates.waiting_for_text), F.text)
async def announcement_text(message: Message, state: FSMContext, container: Container) -> None:
    if message.text == "/cancel":
        screen = await screen_from_state(message, container, state)
        await state.clear()
        await screen.show(
            container.catalog.get("cancel"),
            reply_markup=back_keyboard("admin"),
            parse_mode=None,
        )
        return
    text = message.text or ""
    preview = (
        container.catalog.get("announcement_confirm") + "\n\n" + container.catalog.get("announcement_preview") % text
    )
    await state.update_data(announcement_text=text)
    await state.set_state(AnnouncementStates.waiting_for_confirmation)
    screen = await screen_from_state(message, container, state)
    await screen.show(
        preview,
        reply_markup=confirm_keyboard("announcement", "✅ Отправить", "❌ Отмена"),
        parse_mode=None,
    )
    await remember_screen(state, screen)


@router.message(StateFilter(AnnouncementStates.waiting_for_confirmation), F.text)
async def announcement_confirm(message: Message, state: FSMContext, container: Container) -> None:
    data = await state.get_data()
    text = str(data.get("announcement_text", ""))
    screen = await screen_from_state(message, container, state)
    await state.clear()
    if (message.text or "").strip().casefold() == "отправить":
        if not text:
            await screen.show(
                container.catalog.get("no_records"),
                reply_markup=back_keyboard("admin"),
                parse_mode=None,
            )
            return
        await complete_announcement(screen, text, container)
        return
    await screen.show(
        container.catalog.get("cancel"),
        reply_markup=back_keyboard("admin"),
        parse_mode=None,
    )


@router.message(StateFilter(ExitStates.waiting_for_confirmation), F.text)
async def exit_confirm(message: Message, state: FSMContext, container: Container) -> None:
    screen = await screen_from_state(message, container, state)
    await state.clear()
    if (message.text or "").strip().casefold() == "выключение":
        await complete_exit(screen, container)
        return
    await screen.show(
        container.catalog.get("cancel"),
        reply_markup=back_keyboard("admin"),
        parse_mode=None,
    )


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
    if action == "users":
        await state.clear()
        await callback.answer()
        await _show_users(callback, container)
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
        await state.clear()
        await callback.answer()
        await show_access_requests(callback, container)
        return
    if action == "invites":
        await state.clear()
        await callback.answer()
        await _show_invites(callback, container)
        return
    if action == "invites_create":
        await state.clear()
        await callback.answer()
        await _create_invites(callback, container)
        return
    if action == "invites_prune":
        await state.clear()
        await callback.answer()
        await _create_invites(callback, container, prune=True)
        return
    if action in {"db", "db_full"}:
        await state.clear()
        await callback.answer()
        await _show_db(callback, container, action == "db_full")
        return
    if action == "system":
        await state.clear()
        await callback.answer()
        await _show_system(callback, container)
        return
    if action == "system_refresh":
        await state.clear()
        await callback.answer(container.catalog.get("updated"))
        status = await container.system_status()
        text = format_system_status(status, container.clock.now())
        await show_screen(callback, container, text, reply_markup=system_keyboard(), parse_mode="Markdown")
        return
    if action == "announcement":
        await callback.answer()
        await _announcement_start(callback, container, state)
        return
    if action == "test":
        await state.clear()
        await callback.answer()
        await run_test_track(callback, container)
        return
    if action == "exit":
        await callback.answer()
        await _exit_start(callback, container, state)
        return
    if action == "menu":
        await state.clear()
        await callback.answer()
        await send_main_menu(callback, container)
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
            await _notify_autobook_disabled(container, user, updated.disabled_track_ids)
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
                await _notify_autobook_disabled(container, user, updated.disabled_track_ids)
    else:
        await callback.answer()
        return
    await callback.answer(container.catalog.get("updated"))
    await _show_autobook_user(callback, container, user)
