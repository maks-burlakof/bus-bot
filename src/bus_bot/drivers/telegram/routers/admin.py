from __future__ import annotations

import contextlib
import math
from html import escape
from typing import TYPE_CHECKING

import structlog
from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message, ReplyKeyboardRemove

from bus_bot.domain.constants import MAX_AUTO_BOOK_TRACK_LIMIT, MAX_NOTIFY_LIMIT, MAX_TRACK_LIMIT
from bus_bot.domain.models import AccessRequestStatus, AtlasAccountStatus, User, UserRole
from bus_bot.drivers.telegram.callbacks import AccessHistoryCB, AdminCB, AdminUserCB, LogsCB
from bus_bot.drivers.telegram.helpers import (
    ensure_admin_callback,
    format_access_history_entry,
    format_access_history_page,
    format_access_request,
    format_admin_user_settings,
    format_database_view,
    format_logs_page,
    format_system_status,
    format_users_page,
    paginate_log_entries,
    paginate_user_pages,
    send_approved_welcome,
    send_main_menu,
    send_main_menu_to_chat,
)
from bus_bot.drivers.telegram.keyboards import (
    access_history_confirm_keyboard,
    access_history_keyboard,
    access_keyboard,
    access_requests_keyboard,
    admin_keyboard,
    admin_test_settings_keyboard,
    admin_user_keyboard,
    back_keyboard,
    confirm_keyboard,
    db_keyboard,
    invites_keyboard,
    logs_keyboard,
    restart_confirm_keyboard,
    system_keyboard,
    users_keyboard,
)
from bus_bot.drivers.telegram.routers.track import run_test_track
from bus_bot.drivers.telegram.screen import (
    Screen,
    remember_screen,
    screen_from_state,
    show_screen,
    state_screen_prompt,
)
from bus_bot.drivers.telegram.states import AnnouncementStates, ExitStates
from bus_bot.use_cases.access import AccessDecision, AccessHistoryEntry
from bus_bot.use_cases.logs import LOG_LEVELS
from bus_bot.use_cases.users import AdminUserSummary

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

logger = structlog.get_logger(__name__)
router = Router(name="admin")

_USER_CONFIRM_LABELS = {
    "ban": "✅ Да, забанить",
    "unban": "✅ Да, разбанить",
    "approve": "✅ Да, одобрить",
    "deny": "✅ Да, запретить доступ",
}
ACCESS_HISTORY_PER_PAGE = 6


async def _safe_notify(
    container: Container,
    user: User,
    text: str,
    *,
    reply_markup: InlineKeyboardMarkup | ReplyKeyboardRemove | None = None,
) -> None:
    with contextlib.suppress(TelegramAPIError):
        await container.bot.send_message(user.chat_id, text, reply_markup=reply_markup)


async def render_user_settings_screen(
    screen: Screen,
    container: Container,
    user_id: int,
    *,
    page: int = 0,
) -> None:
    summary = await container.get_admin_user(user_id)
    if summary is None:
        await screen.show(
            container.catalog.get("no_records"),
            reply_markup=back_keyboard("admin"),
            parse_mode=None,
        )
        return
    await screen.show(
        format_admin_user_settings(summary),
        reply_markup=admin_user_keyboard(summary, page=page),
        parse_mode="HTML",
    )


async def show_user_settings(
    target: Message | CallbackQuery,
    container: Container,
    user_id: int,
    *,
    page: int = 0,
) -> None:
    summary = await container.get_admin_user(user_id)
    if summary is None:
        await show_screen(
            target,
            container,
            container.catalog.get("no_records"),
            reply_markup=back_keyboard("admin"),
            parse_mode=None,
        )
        return
    await show_screen(
        target,
        container,
        format_admin_user_settings(summary),
        reply_markup=admin_user_keyboard(summary, page=page),
        parse_mode="HTML",
    )


async def _show_user_confirm(
    target: Message | CallbackQuery,
    container: Container,
    summary: AdminUserSummary,
    kind: str,
    page: int,
) -> None:
    user = summary.user
    text = container.catalog.get(f"admin_confirm_{kind}") % escape(user.display_name)
    keyboard = confirm_keyboard(
        f"user_{kind}",
        _USER_CONFIRM_LABELS[kind],
        "❌ Отмена",
        user_id=user.user_id,
        page=page,
    )
    await show_screen(target, container, text, reply_markup=keyboard, parse_mode="HTML")


async def execute_user_status_action(
    container: Container,
    *,
    flow: str,
    user_id: int,
    admin_id: int,
) -> str | None:
    user = await container.get_user(user_id)
    if user is None:
        return container.catalog.get("no_records")
    if flow == "user_ban":
        banned = await container.ban_user(user_id, banned_by=admin_id)
        if banned is None:
            return container.catalog.get("ban_admin_protected")
        await _safe_notify(container, banned, container.catalog.get("user_admin_banned_notify"))
        return None
    if flow == "user_unban":
        unbanned = await container.unban_user(user_id)
        if unbanned is None:
            return container.catalog.get("admin_user_unavailable")
        is_admin = unbanned.role is UserRole.ADMIN or unbanned.chat_id == container.settings.admin_chat_id
        await _safe_notify(
            container,
            unbanned,
            container.catalog.get("user_admin_unbanned_notify"),
            reply_markup=ReplyKeyboardRemove(),
        )
        with contextlib.suppress(TelegramAPIError):
            await send_main_menu_to_chat(
                unbanned.chat_id,
                unbanned.user_id,
                container,
                is_admin=is_admin,
            )
        return None
    if flow == "user_approve":
        approved = await container.approve_user(user_id, admin_id=admin_id)
        if approved is None:
            return container.catalog.get("admin_user_unavailable")
        with contextlib.suppress(TelegramAPIError):
            await send_approved_welcome(
                approved.chat_id,
                approved.user_id,
                container,
                first_name=approved.first_name,
            )
        return None
    if flow == "user_deny":
        was_active = user.is_active
        denied = await container.deny_user(user_id, admin_id=admin_id)
        if denied is None:
            return container.catalog.get("admin_user_unavailable")
        text_key = "access_admin_revoked" if was_active else "access_rejected"
        await _safe_notify(
            container,
            denied,
            container.catalog.get(text_key),
            reply_markup=access_keyboard(),
        )
        return None
    return container.catalog.get("no_records")


async def show_admin_panel(target: Message | CallbackQuery, container: Container) -> None:
    await show_screen(
        target,
        container,
        container.catalog.get("admin_panel"),
        reply_markup=admin_keyboard(),
        parse_mode="HTML",
    )


async def _show_users(
    target: Message | CallbackQuery,
    container: Container,
    *,
    page: int = 0,
) -> None:
    summaries = await container.list_admin_users()
    total = len(summaries)
    active = sum(1 for item in summaries if item.user.is_active and not item.is_banned)
    pages = paginate_user_pages(summaries)
    total_pages = len(pages)
    page = max(0, min(page, total_pages - 1))
    body, page_summaries = pages[page]
    text = format_users_page(
        body,
        page=page,
        total_pages=total_pages,
        total_users=total,
        active_users=active,
    )
    entries = [(item.user.user_id, item.user.display_name) for item in page_summaries]
    await show_screen(
        target,
        container,
        text,
        reply_markup=users_keyboard(page, total_pages, entries),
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
            reply_markup=access_requests_keyboard([]),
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


async def show_access_history(
    target: Message | CallbackQuery,
    container: Container,
    *,
    page: int = 0,
) -> None:
    history = await container.list_access_history()
    total_pages = max(1, math.ceil(len(history) / ACCESS_HISTORY_PER_PAGE))
    page = max(0, min(page, total_pages - 1))
    start = page * ACCESS_HISTORY_PER_PAGE
    page_items = history[start : start + ACCESS_HISTORY_PER_PAGE]
    if not page_items:
        await show_screen(
            target,
            container,
            container.catalog.get("access_history_none"),
            reply_markup=access_history_keyboard([], page=0, total_pages=1),
            parse_mode=None,
        )
        return
    timezone = container.settings.tz
    parts = [
        format_access_history_entry(
            item.request,
            item.user,
            container.catalog,
            timezone=timezone,
            is_banned=item.is_banned,
        )
        for item in page_items
    ]
    page_entries = [(item.request.id, _history_button_label(item)) for item in page_items if item.can_approve_rejected]
    await show_screen(
        target,
        container,
        format_access_history_page("\n\n".join(parts), total=len(history), page=page, total_pages=total_pages),
        reply_markup=access_history_keyboard(page_entries, page=page, total_pages=total_pages),
        parse_mode="HTML",
    )


def _history_button_label(item: AccessHistoryEntry) -> str:
    user = item.user
    if user is None:
        return str(item.request.user_id)[:24]
    return user.display_name[:24]


@router.callback_query(AccessHistoryCB.filter())
async def access_history_callback(
    callback: CallbackQuery,
    callback_data: AccessHistoryCB,
    container: Container,
    state: FSMContext,
) -> None:
    if not await ensure_admin_callback(callback, container):
        return
    await state.clear()
    if callback_data.action == "ask_approve":
        request = await container.db.access_requests.get(callback_data.request_id)
        user = await container.get_user(request.user_id) if request is not None else None
        if request is None or user is None:
            await callback.answer(container.catalog.get("no_records"), show_alert=True)
            return
        if request.status is not AccessRequestStatus.REJECTED:
            await callback.answer(container.catalog.get("access_history_already"), show_alert=True)
            await show_access_history(callback, container, page=callback_data.page)
            return
        await callback.answer()
        await show_screen(
            callback,
            container,
            container.catalog.get("access_confirm_approve") % (user.display_name, user.user_id),
            reply_markup=access_history_confirm_keyboard(callback_data.request_id, page=callback_data.page),
            parse_mode=None,
        )
        return
    if callback_data.action != "approve":
        await callback.answer(container.catalog.get("no_records"))
        return
    outcome = await container.resolve_access.approve_rejected(
        callback_data.request_id,
        callback.from_user.id,
    )
    if outcome.decision is AccessDecision.FORBIDDEN:
        key = "access_history_revoked" if outcome.user is not None else "admin_user_unavailable"
        await callback.answer(container.catalog.get(key), show_alert=True)
        await show_access_history(callback, container, page=callback_data.page)
        return
    if outcome.decision is not AccessDecision.APPROVED:
        key = "no_records"
        if outcome.decision is AccessDecision.ALREADY_ACTIVE:
            key = "access_history_active"
        elif outcome.decision is AccessDecision.NOT_REJECTED:
            key = "access_history_already"
        await callback.answer(container.catalog.get(key), show_alert=True)
        await show_access_history(callback, container, page=callback_data.page)
        return
    request = outcome.request
    if request is None:
        await callback.answer(container.catalog.get("no_records"), show_alert=True)
        return
    user = outcome.user or await container.get_user(request.user_id)
    await callback.answer("Готово")
    if user is not None:
        with contextlib.suppress(TelegramAPIError):
            await send_approved_welcome(
                user.chat_id,
                user.user_id,
                container,
                first_name=user.first_name,
            )
    await show_access_history(callback, container, page=callback_data.page)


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


async def _show_system(target: Message | CallbackQuery, container: Container) -> None:
    state = await container.system_status()
    text = format_system_status(state, container.clock.now())
    await show_screen(target, container, text, reply_markup=system_keyboard(), parse_mode="Markdown")


async def _show_logs(
    target: Message | CallbackQuery,
    container: Container,
    *,
    level: str = "all",
    page: int = 0,
) -> None:
    selected = level if level in LOG_LEVELS else "all"
    entries = await container.read_logs(selected)
    pages = paginate_log_entries(entries, timezone=container.settings.tz)
    total_pages = len(pages)
    page = max(0, min(page, total_pages - 1))
    text = format_logs_page(
        pages[page],
        level=selected,
        page=page,
        total_pages=total_pages,
        total_entries=len(entries),
    )
    await show_screen(
        target,
        container,
        text,
        reply_markup=logs_keyboard(selected, page, total_pages),
        parse_mode="HTML",
    )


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


async def _restart_start(target: Message | CallbackQuery, container: Container) -> None:
    await show_screen(
        target,
        container,
        container.catalog.get("restart_confirm"),
        reply_markup=restart_confirm_keyboard(),
        parse_mode="Markdown",
    )


async def complete_restart(screen: Screen, container: Container) -> None:
    await screen.show(container.catalog.get("restart_restart"), parse_mode=None)
    logger.critical("bot.restart_requested")
    container.restart_event.set()
    container.shutdown_event.set()
    await container.dispatcher.stop_polling()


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


@router.message(StateFilter(AnnouncementStates.waiting_for_text), F.text)
async def announcement_text(message: Message, state: FSMContext, container: Container) -> None:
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


async def _autobook_test_ready(container: Container, user_id: int) -> bool:
    overview = await container.autobook_overview(user_id)
    return bool(
        overview is not None
        and overview.user.auto_book_enabled
        and overview.account is not None
        and overview.account.status is AtlasAccountStatus.ACTIVE
        and overview.profile is not None
    )


async def _show_test_settings(callback: CallbackQuery, container: Container, *, autobook: bool) -> None:
    ready = await _autobook_test_ready(container, callback.from_user.id)
    mode = "Track + Autobook" if autobook else "Только Track"
    hint = container.catalog.get("admin_test_autobook_hint_on" if autobook else "admin_test_autobook_hint_off")
    status_line = ""
    if autobook:
        status_line = container.catalog.get("admin_test_ready" if ready else "admin_test_not_ready")
    text = container.catalog.dynamic("admin_test_settings")(mode, hint, status_line)
    await show_screen(
        callback,
        container,
        text,
        reply_markup=admin_test_settings_keyboard(autobook=autobook),
        parse_mode="HTML",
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
    await state.clear()
    action = callback_data.action
    if action == "users":
        await state.clear()
        await callback.answer()
        await _show_users(callback, container, page=callback_data.page)
        return
    if action == "access":
        await state.clear()
        await callback.answer()
        await show_access_requests(callback, container)
        return
    if action == "access_history":
        await state.clear()
        await callback.answer()
        await show_access_history(callback, container, page=callback_data.page)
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
    if action == "logs":
        await state.clear()
        await callback.answer()
        await _show_logs(callback, container)
        return
    if action == "announcement":
        await callback.answer()
        await _announcement_start(callback, container, state)
        return
    if action == "test":
        await state.clear()
        await callback.answer()
        await _show_test_settings(callback, container, autobook=True)
        return
    if action == "test_settings":
        await state.clear()
        await callback.answer()
        await _show_test_settings(callback, container, autobook=callback_data.autobook)
        return
    if action == "test_run":
        await state.clear()
        if callback_data.autobook and not await _autobook_test_ready(container, callback.from_user.id):
            await callback.answer(container.catalog.get("admin_test_not_ready_alert"), show_alert=True)
            return
        await callback.answer()
        await run_test_track(callback, container, autobook=callback_data.autobook)
        return
    if action == "exit":
        await callback.answer()
        await _exit_start(callback, container, state)
        return
    if action == "restart":
        await state.clear()
        await callback.answer()
        await _restart_start(callback, container)
        return
    if action == "menu":
        await state.clear()
        await callback.answer()
        await send_main_menu(callback, container)
        return
    await callback.answer(container.catalog.get("no_records"))


@router.callback_query(AdminUserCB.filter())
async def admin_user_callback(
    callback: CallbackQuery,
    callback_data: AdminUserCB,
    container: Container,
    state: FSMContext,
) -> None:
    if not await ensure_admin_callback(callback, container):
        return
    await state.clear()
    action = callback_data.action
    page = max(0, callback_data.page)
    if action == "back_list":
        await callback.answer()
        await _show_users(callback, container, page=page)
        return
    summary = await container.get_admin_user(callback_data.user_id)
    if summary is None:
        await callback.answer(container.catalog.get("no_records"), show_alert=True)
        return
    user = summary.user
    if action == "open":
        await callback.answer()
        await show_user_settings(callback, container, user.user_id, page=page)
        return
    if action in {"limit_notify", "limit_track", "limit_autobook"}:
        value = callback_data.value
        changed = False
        if action == "limit_notify":
            new_limit = max(0, min(MAX_NOTIFY_LIMIT, user.notify_limit + value))
            if new_limit != user.notify_limit:
                await container.set_user_limits(
                    user.user_id,
                    notify_limit=new_limit,
                    track_limit=user.track_limit,
                )
                changed = True
        elif action == "limit_track":
            new_limit = max(0, min(MAX_TRACK_LIMIT, user.track_limit + value))
            if new_limit != user.track_limit:
                await container.set_user_limits(
                    user.user_id,
                    notify_limit=user.notify_limit,
                    track_limit=new_limit,
                )
                changed = True
        else:
            new_limit = max(
                0,
                min(MAX_AUTO_BOOK_TRACK_LIMIT, user.auto_book_track_limit + value),
            )
            if new_limit != user.auto_book_track_limit:
                updated = await container.set_autobook_settings(
                    user.user_id,
                    enabled=user.auto_book_enabled,
                    limit=new_limit,
                )
                if updated is not None:
                    await _notify_autobook_disabled(container, updated.user, updated.disabled_track_ids)
                changed = True
        if changed:
            await callback.answer(container.catalog.get("updated"))
        else:
            await callback.answer()
        await show_user_settings(callback, container, user.user_id, page=page)
        return
    if action == "autobook_toggle":
        updated = await container.set_autobook_settings(
            user.user_id,
            enabled=not user.auto_book_enabled,
            limit=user.auto_book_track_limit,
        )
        if updated is not None:
            await _notify_autobook_disabled(container, updated.user, updated.disabled_track_ids)
        await callback.answer(container.catalog.get("updated"))
        await show_user_settings(callback, container, user.user_id, page=page)
        return
    if action.startswith("ask_"):
        kind = action.removeprefix("ask_")
        if kind not in _USER_CONFIRM_LABELS:
            await callback.answer(container.catalog.get("no_records"))
            return
        await callback.answer()
        await _show_user_confirm(callback, container, summary, kind, page)
        return
    await callback.answer(container.catalog.get("no_records"))


@router.callback_query(LogsCB.filter())
async def logs_callback(
    callback: CallbackQuery,
    callback_data: LogsCB,
    container: Container,
    state: FSMContext,
) -> None:
    if not await ensure_admin_callback(callback, container):
        return
    await state.clear()
    level = callback_data.level if callback_data.level in LOG_LEVELS else "all"
    page = max(0, callback_data.page)
    if callback_data.action == "refresh":
        await callback.answer(container.catalog.get("updated"))
    else:
        await callback.answer()
    await _show_logs(callback, container, level=level, page=page)
