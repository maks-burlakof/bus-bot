from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from datetime import date, datetime
from html import escape
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message, ReplyKeyboardRemove

from bus_bot.domain.constants import MENU_TICKETS_TIMEOUT_SECONDS
from bus_bot.domain.errors import AtlasError, AutoBookError
from bus_bot.domain.models import (
    AccessRequest,
    AccessRequestStatus,
    AtlasAccountStatus,
    NotifySubscription,
    SystemState,
    TrackedRideView,
    User,
    UserRole,
)
from bus_bot.drivers.telegram.formatters import (
    format_date_long,
    format_date_track,
    format_system_entry,
    format_track_body,
)
from bus_bot.drivers.telegram.keyboards import main_menu_keyboard
from bus_bot.drivers.telegram.screen import callback_chat_id, show_screen
from bus_bot.drivers.telegram.texts import MessageCatalog
from bus_bot.tools.logs import ordered_field_keys
from bus_bot.use_cases.database_view import UserDatabaseView
from bus_bot.use_cases.logs import LogEntry
from bus_bot.use_cases.users import AdminUserSummary

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container
    from bus_bot.drivers.telegram.screen import ScreenTarget


def _is_admin(container: Container, chat_id: int, user: User | None) -> bool:
    return chat_id == container.settings.admin_chat_id or (user is not None and user.role is UserRole.ADMIN)


async def _menu_tickets_count(container: Container, user_id: int, user: User | None) -> int | None:
    if user is None or not user.auto_book_enabled:
        return None
    overview = await container.autobook_overview(user_id)
    account = overview.account if overview is not None else None
    if account is None or account.status is not AtlasAccountStatus.ACTIVE:
        return None
    try:
        async with asyncio.timeout(MENU_TICKETS_TIMEOUT_SECONDS):
            return await container.count_atlas_tickets(user_id)
    except TimeoutError, AtlasError, AutoBookError:
        return None


async def _menu_view(
    container: Container,
    chat_id: int,
    user_id: int,
    *,
    is_admin: bool | None = None,
) -> tuple[str, InlineKeyboardMarkup]:
    overview = await container.user_overview(user_id)
    user = await container.get_user(user_id)
    stats = container.catalog.get("menu_stats") % (overview.tracked_rides, overview.notify_dates)
    tickets_count = await _menu_tickets_count(container, user_id, user)
    if tickets_count is not None:
        stats += "\n" + container.catalog.get("menu_tickets") % tickets_count
    text = container.catalog.get("menu_header") + "\n\n" + stats
    admin_flag = _is_admin(container, chat_id, user) if is_admin is None else is_admin
    keyboard = main_menu_keyboard(
        admin_flag,
        bool(user and user.auto_book_enabled),
    )
    return text, keyboard


async def send_main_menu_to_chat(
    chat_id: int,
    user_id: int,
    container: Container,
    *,
    is_admin: bool | None = None,
) -> None:
    text, keyboard = await _menu_view(container, chat_id, user_id, is_admin=is_admin)
    await container.bot.send_message(
        chat_id,
        text,
        reply_markup=keyboard,
        parse_mode="Markdown",
    )


async def send_main_menu(target: ScreenTarget, container: Container) -> None:
    user_id = target.from_user.id if target.from_user else 0
    chat_id = target.chat.id if isinstance(target, Message) else callback_chat_id(target)
    text, keyboard = await _menu_view(container, chat_id, user_id)
    await show_screen(target, container, text, reply_markup=keyboard)


async def send_approved_welcome(
    chat_id: int,
    user_id: int,
    container: Container,
    *,
    first_name: str | None = None,
) -> None:
    text = container.catalog.get("start_features")
    if first_name:
        text = f"Привет, {first_name} 👋!\n\n{text}"
    await container.bot.send_message(
        chat_id,
        text,
        parse_mode="Markdown",
        reply_markup=ReplyKeyboardRemove(),
        disable_notification=True,
    )
    await send_main_menu_to_chat(chat_id, user_id, container)


def cities_prompt(container: Container, travel_date: date) -> str:
    return f"<b>{container.catalog.get('request_cities')}</b>" + container.catalog.get(
        "selected_date"
    ) % format_date_long(travel_date)


def _access_user_display(user: User | None, user_id: int) -> tuple[str, str]:
    if user is None:
        return str(user_id), "—"
    username = f"@{user.username}" if user.username else "—"
    return user.display_name, username


def format_access_request(
    request: AccessRequest,
    user: User | None,
    catalog: MessageCatalog,
) -> str:
    displayed, username = _access_user_display(user, request.user_id)
    return catalog.get("access_admin_request") % (displayed, request.user_id, username)


def format_access_history_entry(
    request: AccessRequest,
    user: User | None,
    catalog: MessageCatalog,
    *,
    timezone: ZoneInfo,
    is_banned: bool = False,
) -> str:
    displayed, username = _access_user_display(user, request.user_id)
    status_key = {
        AccessRequestStatus.APPROVED: "access_history_approved",
        AccessRequestStatus.REJECTED: "access_history_rejected",
        AccessRequestStatus.BANNED: "access_history_banned",
    }.get(request.status, "access_history_rejected")
    created = _format_history_time(request.created_at, timezone)
    decided = _format_history_time(request.decided_at, timezone) if request.decided_at is not None else "—"
    lines = [
        f"{catalog.get(status_key)} · {escape(displayed)} · <code>{request.user_id}</code> · {escape(username)}",
        f"создана {created} · решение {decided}",
    ]
    if request.decided_by is not None:
        lines[-1] += f" · админ <code>{request.decided_by}</code>"
    if is_banned:
        lines.append(f"🚫 {catalog.get('access_history_revoked')}")
    elif request.status is AccessRequestStatus.REJECTED and user is not None and user.is_active:
        lines.append(f"♻️ {catalog.get('access_history_active_now')}")
    return "\n".join(lines)


def _format_history_time(value: datetime, timezone: ZoneInfo) -> str:
    return value.astimezone(timezone).strftime("%d.%m.%Y %H:%M")


def format_access_history_page(
    body: str,
    *,
    total: int,
    page: int,
    total_pages: int,
) -> str:
    header = "📜 <b>История заявок</b>"
    if total_pages > 1:
        header += f" · <i>стр. {page + 1}/{total_pages}</i>"
    header += f"\nЗаписей: {total}"
    if not body:
        return header
    return header + "\n\n" + body


async def ensure_active_callback(callback: CallbackQuery, container: Container) -> bool:
    if await container.is_user_active(callback.from_user.id):
        return True
    await callback.answer(container.catalog.get("not_allowed"), show_alert=True)
    return False


async def ensure_admin_callback(callback: CallbackQuery, container: Container) -> bool:
    if callback_chat_id(callback) == container.settings.admin_chat_id:
        return True
    user = await container.get_user(callback.from_user.id)
    if user is not None and user.role is UserRole.ADMIN:
        return True
    await callback.answer(container.catalog.get("no_rights"), show_alert=True)
    return False


USERS_PER_PAGE = 5
USERS_PAGE_LIMIT = 3400
LOGS_PER_PAGE = 6
LOGS_PAGE_LIMIT = 3400
_LOG_ICONS = {
    "debug": "🐞",
    "info": "ℹ️",
    "warning": "⚠️",
    "error": "⛔",
    "critical": "🚨",
    "raw": "📄",
}


def admin_user_status(summary: AdminUserSummary) -> tuple[str, str]:
    user = summary.user
    if summary.is_banned:
        return "🚫", "забанен"
    if user.role is UserRole.ADMIN:
        return "👑", "админ"
    if user.is_active:
        return "🟢", "активен"
    if summary.access_status is AccessRequestStatus.PENDING:
        return "⏳", "ожидает одобрения"
    if summary.access_status is AccessRequestStatus.REJECTED:
        return "⚪️", "не одобрен"
    return "⚪️", "неактивен"


def _user_group(summary: AdminUserSummary) -> str:
    if summary.is_banned:
        return "banned"
    if summary.user.is_active:
        return "active"
    return "inactive"


_GROUP_TITLES = {
    "active": "🟢 Активные",
    "banned": "🚫 Забаненные",
    "inactive": "⚪️ Без доступа",
}


def _format_user_date(value: datetime) -> str:
    return value.strftime("%d.%m.%Y")


def _format_user_details(summary: AdminUserSummary) -> str:
    user = summary.user
    icon, status = admin_user_status(summary)
    details = [f"{icon} {status}", f"с {_format_user_date(user.created_at)}"]
    if user.last_seen_at is not None:
        details.append(f"был {_format_user_date(user.last_seen_at)}")
    else:
        details.append("не заходил")
    return " · ".join(details)


def _format_user_username(user: User) -> str:
    return f"@{escape(user.username)}" if user.username else "без username"


def format_user_card(index: int, summary: AdminUserSummary) -> str:
    user = summary.user
    limits: list[str] = []
    if user.auto_book_enabled:
        limits.append(f"🤖 {user.auto_book_track_limit}")
    limits.extend([f"🚌 {user.track_limit}", f"🔔 {user.notify_limit}"])
    usage = f"🔔 {summary.notify_count} · 🚌 {summary.track_count} · ⭐ {summary.favorite_count}"
    return "\n".join(
        [
            f"{index}. <b>{escape(user.display_name)}</b> · <code>{user.user_id}</code> · "
            f"{_format_user_username(user)}",
            _format_user_details(summary),
            f"Сейчас: {usage}",
            f"Лимиты: {' · '.join(limits)}",
        ]
    )


def format_admin_user_settings(summary: AdminUserSummary) -> str:
    user = summary.user
    auto_book = "✅ включено" if user.auto_book_enabled else "⛔ выключено"
    return "\n".join(
        [
            "⚙️ <b>Настройки пользователя</b>",
            "",
            f"<b>{escape(user.display_name)}</b> · <code>{user.user_id}</code> · {_format_user_username(user)}",
            _format_user_details(summary),
            f"Сейчас: 🔔 {summary.notify_count}/{user.notify_limit} · "
            f"🚌 {summary.track_count}/{user.track_limit} · ⭐ {summary.favorite_count}",
            "",
            "<b>Лимиты</b>",
            f"🔔 Напоминания: <b>{user.notify_limit}</b>",
            f"🚌 Маршрутки: <b>{user.track_limit}</b>",
            f"🤖 Автобронирование: <b>{user.auto_book_track_limit}</b> · {auto_book}",
        ]
    )


def paginate_user_pages(
    summaries: Sequence[AdminUserSummary],
    *,
    per_page: int = USERS_PER_PAGE,
    limit: int = USERS_PAGE_LIMIT,
) -> list[tuple[str, tuple[AdminUserSummary, ...]]]:
    if not summaries:
        return [("", ())]
    pages: list[tuple[str, tuple[AdminUserSummary, ...]]] = []
    current: list[str] = []
    current_summaries: list[AdminUserSummary] = []
    current_len = 0
    previous_group: str | None = None
    for index, summary in enumerate(summaries, start=1):
        group = _user_group(summary)
        card = format_user_card(index, summary)
        block = f"<b>{_GROUP_TITLES[group]}</b>\n{card}" if group != previous_group else card
        separator = 2 if current else 0
        if current and (len(current_summaries) >= per_page or current_len + separator + len(block) > limit):
            pages.append(("\n\n".join(current), tuple(current_summaries)))
            current = []
            current_summaries = []
            current_len = 0
            separator = 0
        current.append(block)
        current_summaries.append(summary)
        current_len += separator + len(block)
        previous_group = group
    if current:
        pages.append(("\n\n".join(current), tuple(current_summaries)))
    return pages


def paginate_user_cards(
    summaries: Sequence[AdminUserSummary],
    *,
    per_page: int = USERS_PER_PAGE,
    limit: int = USERS_PAGE_LIMIT,
) -> list[str]:
    return [body for body, _ in paginate_user_pages(summaries, per_page=per_page, limit=limit)]


def format_users_page(
    body: str,
    *,
    page: int,
    total_pages: int,
    total_users: int,
    active_users: int,
) -> str:
    header = (
        "👥 <b>Пользователи</b>"
        f" · <i>стр. {page + 1}/{total_pages}</i>\n"
        f"Всего: {total_users} · активных: {active_users}"
    )
    if not body:
        return header + "\n\nПользователей пока нет."
    return header + "\n\n" + body


def _clip_log_text(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit <= 1:
        return "…"
    return text[: limit - 1].rstrip() + "…"


def _format_log_value(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def format_log_entry(entry: LogEntry, *, timezone: ZoneInfo) -> str:
    if entry.raw is not None:
        return f"📄 <b>RAW</b>\n<code>{escape(_clip_log_text(entry.raw, 1200))}</code>"
    icon = _LOG_ICONS.get(entry.level, "ℹ️")
    time_text = entry.timestamp.astimezone(timezone).strftime("%d.%m %H:%M:%S") if entry.timestamp is not None else "—"
    header = f"{icon} <b>{escape(entry.level.upper())}</b> · <code>{time_text}</code>"
    logger_name = entry.logger.removeprefix("bus_bot.")
    if logger_name:
        header += f" · <i>{escape(_clip_log_text(logger_name, 60))}</i>"
    lines = [header]
    if entry.event:
        lines.append(f"<b>{escape(_clip_log_text(entry.event, 180))}</b>")
    if entry.fields:
        keys = ordered_field_keys(entry.fields)
        parts: list[str] = []
        for key in keys[:8]:
            text = _clip_log_text(_format_log_value(entry.fields[key]), 120)
            parts.append(f"<code>{escape(key)}={escape(text)}</code>")
        field_line = " ".join(parts)
        if len(keys) > 8:
            field_line += f" <i>… +{len(keys) - 8}</i>"
        lines.append(field_line)
    if entry.exception:
        lines.append(f"<pre>{escape(_clip_log_text(entry.exception.strip(), 700))}</pre>")
    return "\n".join(lines)


def paginate_log_entries(
    entries: Sequence[LogEntry],
    *,
    timezone: ZoneInfo,
    per_page: int = LOGS_PER_PAGE,
    limit: int = LOGS_PAGE_LIMIT,
) -> list[str]:
    if not entries:
        return [""]
    pages: list[str] = []
    current: list[str] = []
    current_len = 0
    for entry in entries:
        block = format_log_entry(entry, timezone=timezone)
        separator = 2 if current else 0
        if current and (len(current) >= per_page or current_len + separator + len(block) > limit):
            pages.append("\n\n".join(current))
            current = []
            current_len = 0
            separator = 0
        current.append(block)
        current_len += separator + len(block)
    if current:
        pages.append("\n\n".join(current))
    return pages


def format_logs_page(
    body: str,
    *,
    level: str,
    page: int,
    total_pages: int,
    total_entries: int,
) -> str:
    level_label = "все уровни" if level == "all" else level.upper()
    header = f"📜 <b>Логи</b> · <i>{level_label}</i> · стр. {page + 1}/{total_pages}\nЗаписей: {total_entries}"
    if not body:
        return header + "\n\nЗаписей нет."
    return header + "\n\n" + body


def format_notify_list(
    subscriptions: Sequence[NotifySubscription],
    catalog: MessageCatalog,
) -> str:
    lines: list[str] = [catalog.get("notify_start_header") + "\n\n"]
    for item in subscriptions:
        lines.append(format_date_long(item.travel_date) + "\n")
    lines.append("\n" + catalog.get("notify_hint"))
    return "".join(lines)


def format_track_list(
    views: Sequence[TrackedRideView],
    catalog: MessageCatalog,
) -> str:
    lines: list[str] = [catalog.get("track_start_header") + "\n\n"]
    for view in views:
        body = format_track_body(view.ride)
        if view.same_count > 0:
            body += catalog.dynamic("track_other_people")(view.same_count)
        lines.append(body + "\n\n")
    lines.append(catalog.get("track_hint"))
    return "".join(lines)


def format_database_view(views: list[UserDatabaseView], include_inactive: bool) -> str:
    label = " (полностью)" if include_inactive else ""
    lines: list[str] = [f"<b>База данных{label}:</b>\n"]
    for view in views:
        notify_lines = "".join(f"📆 {format_date_long(item)}\n" for item in view.notify_dates)
        track_lines = ""
        for track in view.tracks:
            if track.status.value != "active" and not include_inactive:
                continue
            icon = "🟢 " if track.status.value == "active" else "❌ "
            track_lines += (
                f"{icon}{format_date_track(track.travel_date)}\n"
                f"{track.city_from} → {track.city_to}, "
                f"{track.departure_time.strftime('%H:%M')}\n"
            )
        if notify_lines or track_lines:
            username = f"@{view.user.username}" if view.user.username else view.user.display_name
            lines.append(f"{username}\n{notify_lines}{track_lines}\n")
    return "".join(lines)


def format_system_status(state: SystemState, now: datetime) -> str:
    return (
        "⚙️ *Система*\n"
        f"· **Бот запущен**: _{format_system_entry(state.start_time, now)}_\n"
        f"· Исключение: _{format_system_entry(state.exception_time, now)}_\n"
        f"\n🔔 *Reminder*\n"
        f"· Вызван track(): _{format_system_entry(state.reminder_track_time, now)}_\n"
        f"· Вызван notify(): _{format_system_entry(state.reminder_notify_time, now)}_\n"
        f"· Длительность track(): _{state.reminder_track_execution_time} сек._\n"
    )
