from __future__ import annotations

from collections.abc import Sequence
from datetime import date, time
from typing import TYPE_CHECKING

import structlog
from aiogram import Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bus_bot.domain.cities import CITY_BY_ID
from bus_bot.domain.constants import MAX_TRACKED_RIDES, TIME_DELTA_DAYS
from bus_bot.domain.errors import ProviderError
from bus_bot.domain.models import TrackedRide
from bus_bot.drivers.telegram.callbacks import CityCB, TimeCB, TrackCB
from bus_bot.drivers.telegram.filters import AdminFilter, AllowedUserFilter
from bus_bot.drivers.telegram.formatters import (
    format_date_long,
    format_date_recent,
    format_free_seats,
)
from bus_bot.drivers.telegram.helpers import (
    callback_chat_id,
    callback_message,
    ensure_active_callback,
    format_track_list,
    safe_edit_callback,
    track_delete_message,
)
from bus_bot.drivers.telegram.keyboards import (
    buy_ticket_keyboard,
    calendar_keyboard,
    cities_keyboard,
    departure_time_keyboard,
    track_keyboard,
)
from bus_bot.drivers.telegram.routers.autobook import handle_track_autobook
from bus_bot.use_cases.tracking import AddTrackResult, CheckTrackResult, PrepareTrackResult, RemoveTrackOutcome

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

logger = structlog.get_logger(__name__)
router = Router(name="track")


async def send_track_list(chat_id: int, user_id: int, container: Container) -> None:
    views = await container.list_tracks(user_id)
    if not views:
        await start_add_track(chat_id, user_id, container)
        return
    await container.bot.send_message(
        chat_id,
        format_track_list(views, container.catalog),
        reply_markup=track_keyboard(views),
        parse_mode="Markdown",
    )


async def show_track(target: Message | CallbackQuery, container: Container) -> None:
    user_id = target.from_user.id if target.from_user else 0
    views = await container.list_tracks(user_id)
    if not views:
        await start_add_track_target(target, container)
        return
    text = format_track_list(views, container.catalog)
    keyboard = track_keyboard(views)
    if isinstance(target, CallbackQuery):
        await safe_edit_callback(target, text, keyboard)
    else:
        await target.answer(text, reply_markup=keyboard, parse_mode="Markdown")


async def _calendar_with_recent(
    container: Container,
    recent: Sequence[TrackedRide],
) -> InlineKeyboardMarkup:
    today = container.clock.today()
    keyboard = calendar_keyboard("track", today.year, today.month, today)
    rows = []
    for ride in recent:
        city_from = next((c for c in CITY_BY_ID.values() if c.name == ride.city_from), None)
        city_to = next((c for c in CITY_BY_ID.values() if c.name == ride.city_to), None)
        if city_from is None or city_to is None:
            continue
        rows.append(
            [
                InlineKeyboardButton(
                    text=(f"{format_date_recent(ride.travel_date)} {city_from.name} → {city_to.name}"),
                    callback_data=CityCB(
                        flow="track",
                        action="submit",
                        date=ride.travel_date.isoformat(),
                        from_id=city_from.external_id,
                        to_id=city_to.external_id,
                    ).pack(),
                )
            ]
        )
    if rows:
        keyboard.inline_keyboard = keyboard.inline_keyboard[:-1] + rows + keyboard.inline_keyboard[-1:]
    return keyboard


async def start_add_track(chat_id: int, user_id: int, container: Container) -> None:
    outcome = await container.prepare_track(user_id)
    if outcome.result is PrepareTrackResult.LIMIT_EXCEEDED:
        await container.bot.send_message(
            chat_id,
            container.catalog.dynamic("track_exceeded")(MAX_TRACKED_RIDES),
        )
        return
    keyboard = await _calendar_with_recent(container, outcome.recent)
    await container.bot.send_message(
        chat_id,
        container.catalog.get("request_date"),
        reply_markup=keyboard,
    )


async def start_add_track_target(
    target: Message | CallbackQuery,
    container: Container,
    *,
    edit: bool = False,
) -> None:
    user_id = target.from_user.id if target.from_user else 0
    outcome = await container.prepare_track(user_id)
    if outcome.result is PrepareTrackResult.LIMIT_EXCEEDED:
        text = container.catalog.dynamic("track_exceeded")(MAX_TRACKED_RIDES)
        if isinstance(target, CallbackQuery):
            await container.bot.send_message(callback_chat_id(target), text)
        else:
            await target.answer(text)
        return
    keyboard = await _calendar_with_recent(container, outcome.recent)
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


async def track_on_date(callback: CallbackQuery, container: Container, travel_date: date) -> None:
    if (travel_date - container.clock.today()).days > TIME_DELTA_DAYS:
        await container.bot.send_message(
            callback_chat_id(callback),
            container.catalog.get("no_buses"),
        )
        return
    text = f"<b>{container.catalog.get('request_cities')}</b>" + container.catalog.get(
        "selected_date"
    ) % format_date_long(travel_date)
    await container.bot.send_message(
        callback_chat_id(callback),
        text,
        parse_mode="HTML",
        reply_markup=cities_keyboard("track", travel_date, None, None),
    )


async def track_route_selected(
    callback: CallbackQuery,
    container: Container,
    travel_date: date,
    city_from_id: str,
    city_to_id: str,
) -> None:
    city_from = CITY_BY_ID[city_from_id]
    city_to = CITY_BY_ID[city_to_id]
    chat_id = callback_chat_id(callback)
    message = await container.bot.send_message(
        chat_id,
        container.catalog.get("loading"),
        disable_notification=True,
    )
    try:
        rides = await container.provider.search(city_from.name, city_to.name, travel_date)
    except ProviderError:
        await message.edit_text(container.catalog.get("provider_error"))
        return
    if not rides:
        await message.edit_text(container.catalog.get("no_buses"))
        return
    text = (
        f"<b>{container.catalog.get('request_time')}</b>"
        + container.catalog.get("selected_date") % format_date_long(travel_date)
        + container.catalog.get("selected_cities") % (city_from.name, city_to.name)
    )
    await message.edit_text(
        text,
        parse_mode="HTML",
        reply_markup=departure_time_keyboard(
            "track",
            travel_date,
            city_from.external_id,
            city_to.external_id,
            rides,
        ),
    )


@router.message(Command("track"), AllowedUserFilter())
async def track_command(message: Message, container: Container) -> None:
    await show_track(message, container)


@router.callback_query(TrackCB.filter())
async def track_callback(
    callback: CallbackQuery,
    callback_data: TrackCB,
    container: Container,
    state: FSMContext,
) -> None:
    if not await ensure_active_callback(callback, container):
        return
    user_id = callback.from_user.id
    chat_id = callback_chat_id(callback)
    action = callback_data.action
    if action == "add":
        await callback.answer()
        await start_add_track_target(callback, container, edit=True)
        return
    if action == "delete":
        outcome: RemoveTrackOutcome = await container.remove_track(callback_data.track_id, user_id)
        if outcome.result == "not_found" or outcome.track is None:
            await callback.answer(container.catalog.get("no_records"))
            return
        await container.bot.send_message(
            chat_id,
            track_delete_message(outcome.track, container.catalog),
            parse_mode="HTML",
            disable_notification=True,
        )
        await callback.answer()
        views = await container.list_tracks(user_id)
        if views:
            await show_track(callback, container)
        else:
            await start_add_track_target(callback, container, edit=True)
        return
    if action == "autobook":
        await handle_track_autobook(callback, callback_data.track_id, container, state)
        return
    if action == "check":
        try:
            check = await container.check_track(callback_data.track_id, user_id)
        except ProviderError:
            await callback.answer(container.catalog.get("provider_error"), show_alert=True)
            return
        if check.result is CheckTrackResult.NOT_FOUND or check.track is None:
            await callback.answer(container.catalog.get("no_records"))
            return
        if check.result is CheckTrackResult.SEATS_FOUND:
            text = "✅\n\n" + container.catalog.get("track_notification") % (
                format_date_long(check.track.travel_date),
                check.track.city_from,
                check.track.city_to,
                check.track.departure_time.strftime("%H:%M"),
            )
        else:
            text = "❌\n\n" + container.catalog.get("track_no_seats")
        await callback.answer(text, show_alert=True)
        return
    await callback.answer(container.catalog.get("no_records"))


@router.callback_query(TimeCB.filter())
async def time_callback(
    callback: CallbackQuery,
    callback_data: TimeCB,
    container: Container,
) -> None:
    if not await ensure_active_callback(callback, container):
        return
    user_id = callback.from_user.id
    chat_id = callback_chat_id(callback)
    travel_date = date.fromisoformat(callback_data.date)
    departure = time(hour=int(callback_data.time[:2]), minute=int(callback_data.time[2:]))
    city_from = CITY_BY_ID[callback_data.from_id]
    city_to = CITY_BY_ID[callback_data.to_id]
    outcome = await container.add_track(
        user_id,
        travel_date,
        city_from.name,
        city_to.name,
        departure,
        callback_data.free_seats,
    )
    if outcome.result is AddTrackResult.LIMIT_EXCEEDED:
        await container.bot.send_message(
            chat_id,
            container.catalog.dynamic("track_exceeded")(MAX_TRACKED_RIDES),
        )
    elif outcome.result is AddTrackResult.SEATS_AVAILABLE:
        await container.bot.send_message(
            chat_id,
            container.catalog.get("track_exist_seats"),
            reply_markup=buy_ticket_keyboard(
                container.provider.build_ticket_url(city_from.name, city_to.name, travel_date)
            ),
            disable_notification=True,
        )
    elif outcome.result is AddTrackResult.ALREADY_TRACKED:
        await container.bot.send_message(chat_id, container.catalog.get("track_exist"))
    else:
        await callback.answer(container.catalog.get("action_set"))
        logger.info(
            "track.added",
            travel_date=travel_date.isoformat(),
            departure_time=departure.strftime("%H:%M"),
            city_from=city_from.name,
            city_to=city_to.name,
        )
    message = callback_message(callback)
    if message is not None:
        await message.delete()
    views = await container.list_tracks(user_id)
    if views:
        await container.bot.send_message(
            chat_id,
            format_track_list(views, container.catalog),
            reply_markup=track_keyboard(views),
            parse_mode="Markdown",
        )
    else:
        await start_add_track(chat_id, user_id, container)


async def run_test_track(chat_id: int, user_id: int, container: Container) -> None:
    loading = await container.bot.send_message(chat_id, container.catalog.get("loading"))
    outcome = await container.test_track(user_id)
    if outcome is None:
        await loading.edit_text(container.catalog.get("no_buses"))
        return
    text = (
        "*Статус подключения*\n"
        f"✅ {outcome.provider_domain}\n"
        f"🌀 Reminder Track - {outcome.execution_time} sec.\n\n"
        "*Установлен тестовый рейс:*"
        + container.catalog.get("selected_date") % format_date_long(outcome.travel_date)
        + container.catalog.get("selected_cities") % (outcome.track.city_from, outcome.track.city_to)
        + f", {outcome.track.departure_time.strftime('%H:%M')}\n"
        + format_free_seats(outcome.ride.free_seats)
    )
    await loading.edit_text(
        text,
        parse_mode="Markdown",
        disable_web_page_preview=True,
    )
    await send_track_list(chat_id, user_id, container)


@router.message(Command("test"), AdminFilter())
async def test_track(message: Message, container: Container) -> None:
    if message.from_user is None:
        return
    await run_test_track(message.chat.id, message.from_user.id, container)
