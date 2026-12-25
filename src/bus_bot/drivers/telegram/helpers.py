from __future__ import annotations

import contextlib
from collections.abc import Sequence
from datetime import datetime
from typing import TYPE_CHECKING

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message, ReplyKeyboardMarkup

from bus_bot.domain.models import (
    AccessRequest,
    NotifySubscription,
    SystemState,
    TrackedRide,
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
from bus_bot.drivers.telegram.keyboards import (
    access_reply_keyboard,
    main_menu_keyboard,
    main_reply_keyboard,
)
from bus_bot.drivers.telegram.texts import MessageCatalog
from bus_bot.use_cases.database_view import UserDatabaseView

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container


def callback_message(callback: CallbackQuery) -> Message | None:
    message = callback.message
    if isinstance(message, Message):
        return message
    return None


def callback_chat_id(callback: CallbackQuery) -> int:
    message = callback_message(callback)
    return message.chat.id if message is not None else callback.from_user.id


def callback_bot(callback: CallbackQuery) -> Bot | None:
    return callback.bot


async def safe_edit_callback(
    callback: CallbackQuery,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    parse_mode: str | None = "Markdown",
) -> None:
    message = callback_message(callback)
    bot = callback_bot(callback)
    if message is None:
        if bot is not None:
            await bot.send_message(
                callback.from_user.id,
                text,
                reply_markup=reply_markup,
                parse_mode=parse_mode,
            )
        return
    try:
        await message.edit_text(
            text,
            reply_markup=reply_markup,
            parse_mode=parse_mode,
        )
    except TelegramBadRequest as error:
        if "message is not modified" in str(error):
            return
        await message.answer(
            text,
            reply_markup=reply_markup,
            parse_mode=parse_mode,
        )
    except TelegramAPIError:
        await message.answer(
            text,
            reply_markup=reply_markup,
            parse_mode=parse_mode,
        )


def _is_admin(container: Container, chat_id: int, user: User | None) -> bool:
    return chat_id == container.settings.admin_chat_id or (user is not None and user.role is UserRole.ADMIN)


async def send_main_menu_to_chat(
    chat_id: int,
    user_id: int,
    container: Container,
    *,
    is_admin: bool | None = None,
) -> None:
    overview = await container.user_overview(user_id)
    user = await container.get_user(user_id)
    text = (
        container.catalog.get("menu_header")
        + "\n\n"
        + container.catalog.get("menu_stats") % (overview.notify_dates, overview.tracked_rides, overview.favorites)
    )
    admin_flag = _is_admin(container, chat_id, user) if is_admin is None else is_admin
    await container.bot.send_message(
        chat_id,
        text,
        reply_markup=main_menu_keyboard(admin_flag, bool(user and user.auto_book_enabled)),
        parse_mode="Markdown",
    )


async def send_main_menu(
    target: Message | CallbackQuery,
    container: Container,
    *,
    edit: bool,
) -> None:
    user_id = target.from_user.id if target.from_user else 0
    chat_id = target.chat.id if isinstance(target, Message) else callback_chat_id(target)
    if isinstance(target, CallbackQuery):
        if edit:
            overview = await container.user_overview(user_id)
            user = await container.get_user(user_id)
            text = (
                container.catalog.get("menu_header")
                + "\n\n"
                + container.catalog.get("menu_stats")
                % (overview.notify_dates, overview.tracked_rides, overview.favorites)
            )
            keyboard = main_menu_keyboard(
                _is_admin(container, chat_id, user),
                bool(user and user.auto_book_enabled),
            )
            await safe_edit_callback(target, text, keyboard)
        else:
            await send_main_menu_to_chat(chat_id, user_id, container)
        return
    await send_main_menu_to_chat(chat_id, user_id, container)


def user_reply_markup(
    user: User | None,
    chat_id: int,
    container: Container,
) -> ReplyKeyboardMarkup:
    is_admin = _is_admin(container, chat_id, user)
    if is_admin or (user is not None and user.is_active):
        return main_reply_keyboard(is_admin, bool(user and user.auto_book_enabled))
    return access_reply_keyboard()


async def send_access_screen(
    chat_id: int,
    container: Container,
    *,
    text_key: str = "access_prompt",
) -> None:
    await container.bot.send_message(
        chat_id,
        container.catalog.get(text_key),
        reply_markup=access_reply_keyboard(),
        disable_notification=True,
    )


async def send_approved_welcome(
    chat_id: int,
    user_id: int,
    container: Container,
    *,
    first_name: str | None = None,
) -> None:
    user = await container.get_user(user_id)
    is_admin = _is_admin(container, chat_id, user)
    with contextlib.suppress(TelegramAPIError):
        await container.bot.send_sticker(chat_id, container.catalog.get("start_new_user_sticker"))
    text = container.catalog.get("start_features")
    if first_name:
        text = f"Привет, {first_name} 👋!\n\n{text}"
    await container.bot.send_message(
        chat_id,
        text,
        parse_mode="Markdown",
        reply_markup=main_reply_keyboard(is_admin, bool(user and user.auto_book_enabled)),
        disable_notification=True,
    )
    await send_main_menu_to_chat(chat_id, user_id, container)


def format_access_request(
    request: AccessRequest,
    user: User | None,
    catalog: MessageCatalog,
    *,
    status_key: str | None = None,
) -> str:
    if user is None:
        displayed = str(request.user_id)
        username = "—"
    else:
        displayed = user.display_name
        username = f"@{user.username}" if user.username else "—"
    text = catalog.get("access_admin_request") % (displayed, request.user_id, username)
    if status_key is not None:
        text += catalog.get(status_key)
    return text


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


async def send_long_message(
    bot: Bot,
    chat_id: int,
    text: str,
    *,
    parse_mode: str | None = "HTML",
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    limit = 4000
    if len(text) <= limit:
        await bot.send_message(chat_id, text, parse_mode=parse_mode, reply_markup=reply_markup)
        return
    chunks: list[str] = []
    current = ""
    for line in text.splitlines(keepends=True):
        if len(current) + len(line) > limit:
            if current:
                chunks.append(current)
            current = line
        else:
            current += line
    if current:
        chunks.append(current)
    for index, chunk in enumerate(chunks):
        await bot.send_message(
            chat_id,
            chunk,
            parse_mode=parse_mode,
            reply_markup=reply_markup if index == len(chunks) - 1 else None,
        )


def format_users_list(users: list[User]) -> str:
    lines: list[str] = ["<b>Зарегистрированные пользователи:</b>\n"]
    for user in users:
        prefix = "" if user.is_active else "❌ "
        username = f"@{user.username}" if user.username else user.display_name
        lines.append(f"{prefix}{user.user_id} - {username}\n")
    return "".join(lines)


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


def track_delete_message(track: TrackedRide, catalog: MessageCatalog) -> str:
    return (
        catalog.get("track_delete_success")
        + "\n<s>"
        + catalog.get("track_template")
        % (
            format_date_track(track.travel_date),
            track.city_from,
            track.city_to,
            track.departure_time.strftime("%H:%M"),
        )
        + "</s>"
    )
