from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import TYPE_CHECKING

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from bus_bot.domain.models import (
    NotifySubscription,
    SystemState,
    TrackedRide,
    TrackedRideView,
    User,
)
from bus_bot.drivers.telegram.formatters import (
    format_date_long,
    format_date_track,
    format_system_entry,
    format_track_body,
)
from bus_bot.drivers.telegram.keyboards import main_menu_keyboard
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


async def send_main_menu(
    target: Message | CallbackQuery,
    container: Container,
    *,
    edit: bool,
) -> None:
    user_id = target.from_user.id if target.from_user else 0
    chat_id = target.chat.id if isinstance(target, Message) else callback_chat_id(target)
    overview = await container.user_overview(user_id)
    text = (
        container.catalog.get("menu_header")
        + "\n\n"
        + container.catalog.get("menu_stats") % (overview.notify_dates, overview.tracked_rides, overview.favorites)
    )
    keyboard = main_menu_keyboard(chat_id == container.settings.admin_chat_id)
    if isinstance(target, CallbackQuery):
        if edit:
            await safe_edit_callback(target, text, keyboard)
        else:
            bot = target.bot
            if bot is not None:
                await bot.send_message(
                    chat_id,
                    text,
                    reply_markup=keyboard,
                    parse_mode="Markdown",
                )
        return
    await target.answer(text, reply_markup=keyboard, parse_mode="Markdown")


async def ensure_active_callback(callback: CallbackQuery, container: Container) -> bool:
    if await container.is_user_active(callback.from_user.id):
        return True
    await callback.answer(container.catalog.get("not_allowed"), show_alert=True)
    return False


async def ensure_admin_callback(callback: CallbackQuery, container: Container) -> bool:
    if callback_chat_id(callback) == container.settings.admin_chat_id:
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
        f"· Логи очищены: _{format_system_entry(state.logs_clear_time, now)}_\n"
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
