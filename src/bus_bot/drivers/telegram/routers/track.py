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
from bus_bot.domain.constants import TIME_DELTA_DAYS
from bus_bot.domain.errors import ProviderError
from bus_bot.domain.models import TrackedRide
from bus_bot.drivers.telegram.callbacks import CityCB, TimeCB, TrackCB
from bus_bot.drivers.telegram.filters import AllowedUserFilter
from bus_bot.drivers.telegram.formatters import (
    format_date_long,
    format_date_recent,
    format_free_seats,
)
from bus_bot.drivers.telegram.helpers import (
    cities_prompt,
    ensure_active_callback,
    format_track_list,
)
from bus_bot.drivers.telegram.keyboards import (
    back_keyboard,
    buy_ticket_keyboard,
    calendar_keyboard,
    cities_keyboard,
    departure_time_keyboard,
    track_keyboard,
    track_test_keyboard,
)
from bus_bot.drivers.telegram.routers.autobook import handle_track_autobook
from bus_bot.drivers.telegram.screen import show_screen
from bus_bot.use_cases.tracking import (
    AddTrackResult,
    CheckTrackResult,
    PrepareTrackResult,
    ReactivateTrackResult,
    RemoveTrackOutcome,
)

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

logger = structlog.get_logger(__name__)
router = Router(name="track")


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


async def start_add_track(target: Message | CallbackQuery, container: Container) -> None:
    user_id = target.from_user.id if target.from_user else 0
    outcome = await container.prepare_track(user_id)
    if outcome.result is PrepareTrackResult.LIMIT_EXCEEDED:
        await show_screen(
            target,
            container,
            container.catalog.dynamic("track_exceeded")(outcome.limit),
            reply_markup=back_keyboard("track"),
            parse_mode=None,
        )
        return
    keyboard = await _calendar_with_recent(container, outcome.recent)
    await show_screen(
        target,
        container,
        container.catalog.get("request_date"),
        reply_markup=keyboard,
        parse_mode=None,
    )


async def show_track(target: Message | CallbackQuery, container: Container) -> None:
    user_id = target.from_user.id if target.from_user else 0
    views = await container.list_tracks(user_id)
    if not views:
        await start_add_track(target, container)
        return
    user = await container.get_user(user_id)
    text = format_track_list(views, container.catalog)
    keyboard = track_keyboard(
        views,
        auto_book_enabled=bool(user and user.auto_book_enabled),
    )
    await show_screen(target, container, text, reply_markup=keyboard, parse_mode="Markdown")


async def track_on_date(callback: CallbackQuery, container: Container, travel_date: date) -> None:
    await callback.answer()
    if (travel_date - container.clock.today()).days > TIME_DELTA_DAYS:
        await show_screen(
            callback,
            container,
            container.catalog.get("no_buses"),
            reply_markup=back_keyboard("track"),
            parse_mode=None,
        )
        return
    favorites = await container.list_favorites(callback.from_user.id)
    await show_screen(
        callback,
        container,
        cities_prompt(container, travel_date),
        reply_markup=cities_keyboard("track", travel_date, None, None, favorites),
        parse_mode="HTML",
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
    screen = await show_screen(
        callback,
        container,
        container.catalog.get("loading"),
        parse_mode=None,
        disable_web_page_preview=True,
    )
    try:
        rides = await container.provider.search(city_from.name, city_to.name, travel_date)
    except ProviderError:
        await screen.show(
            container.catalog.get("provider_error"),
            reply_markup=back_keyboard("track"),
            parse_mode=None,
        )
        return
    if not rides:
        await screen.show(
            container.catalog.get("no_buses"),
            reply_markup=back_keyboard("track"),
            parse_mode=None,
        )
        return
    text = (
        f"<b>{container.catalog.get('request_time')}</b>"
        + container.catalog.get("selected_date") % format_date_long(travel_date)
        + container.catalog.get("selected_cities") % (city_from.name, city_to.name)
    )
    await screen.show(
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
    action = callback_data.action
    if action == "add":
        await callback.answer()
        await start_add_track(callback, container)
        return
    if action == "list":
        await callback.answer()
        await show_track(callback, container)
        return
    if action == "delete":
        outcome: RemoveTrackOutcome = await container.remove_track(callback_data.track_id, user_id)
        if outcome.result == "not_found" or outcome.track is None:
            await callback.answer(container.catalog.get("no_records"))
            return
        await callback.answer(container.catalog.get("track_delete_success"))
        views = await container.list_tracks(user_id)
        if views:
            await show_track(callback, container)
        else:
            await start_add_track(callback, container)
        return
    if action == "autobook":
        await handle_track_autobook(callback, callback_data.track_id, container, state)
        return
    if action == "autobook_on":
        await handle_track_autobook(callback, callback_data.track_id, container, state, enable=True)
        return
    if action == "reactivate":
        reactivated = await container.reactivate_track(callback_data.track_id, user_id)
        if reactivated.result is ReactivateTrackResult.REACTIVATED:
            await callback.answer(container.catalog.get("track_reactivated"))
            await show_track(callback, container)
            return
        if reactivated.result is ReactivateTrackResult.ALREADY_ACTIVE:
            await callback.answer(container.catalog.get("track_already_active"))
            return
        if reactivated.result is ReactivateTrackResult.LIMIT_EXCEEDED:
            await callback.answer(
                container.catalog.dynamic("track_exceeded")(reactivated.limit),
                show_alert=True,
            )
            return
        if reactivated.result is ReactivateTrackResult.DEPARTED:
            await callback.answer(container.catalog.get("track_departed"), show_alert=True)
            return
        await callback.answer(container.catalog.get("no_records"))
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
        await callback.answer()
        await show_screen(
            callback,
            container,
            container.catalog.dynamic("track_exceeded")(outcome.limit),
            reply_markup=back_keyboard("track"),
            parse_mode=None,
        )
        return
    if outcome.result is AddTrackResult.SEATS_AVAILABLE:
        await callback.answer()
        await show_screen(
            callback,
            container,
            container.catalog.get("track_exist_seats"),
            reply_markup=buy_ticket_keyboard(
                container.provider.build_ticket_url(city_from.name, city_to.name, travel_date),
                back_callback=TrackCB(action="list").pack(),
            ),
            parse_mode=None,
        )
        return
    if outcome.result is AddTrackResult.ALREADY_TRACKED:
        await callback.answer(container.catalog.get("track_exist"))
        await show_track(callback, container)
        return
    await callback.answer(container.catalog.get("action_set"))
    logger.info(
        "track.added",
        travel_date=travel_date.isoformat(),
        departure_time=departure.strftime("%H:%M"),
        city_from=city_from.name,
        city_to=city_to.name,
    )
    await show_track(callback, container)


async def run_test_track(
    target: Message | CallbackQuery,
    container: Container,
    *,
    autobook: bool = False,
) -> None:
    user_id = target.from_user.id if target.from_user else 0
    screen = await show_screen(
        target,
        container,
        container.catalog.get("loading"),
        parse_mode=None,
    )
    outcome = await container.test_track(user_id, auto_book=autobook)
    if outcome is None:
        await screen.show(
            container.catalog.get("no_buses"),
            reply_markup=track_test_keyboard(),
            parse_mode=None,
        )
        return
    autobook_line = container.catalog.get("admin_test_track_only")
    if autobook:
        overview = await container.autobook_overview(user_id)
        user = overview.user if overview is not None else None
        if user is None:
            autobook_line = container.catalog.get("admin_test_not_ready")
        else:
            result = await container.run_autobook_test(user, outcome.track, outcome.ride)
            if result.ok:
                autobook_line = container.catalog.get("admin_test_autobook_ok")
            else:
                autobook_line = container.catalog.get("admin_test_autobook_error") % (result.error or "",)
    text = (
        "*Статус подключения*\n"
        f"✅ {outcome.provider_domain}\n"
        f"🌀 Reminder Track - {outcome.execution_time} sec.\n\n"
        "*Установлен тестовый рейс:*"
        + container.catalog.get("selected_date") % format_date_long(outcome.travel_date)
        + container.catalog.get("selected_cities") % (outcome.track.city_from, outcome.track.city_to)
        + f", {outcome.track.departure_time.strftime('%H:%M')}\n"
        + format_free_seats(outcome.ride.free_seats)
        + "\n\n"
        + autobook_line
    )
    if autobook:
        text += "\n\n" + container.catalog.get("admin_test_user_flow_note")
    await screen.show(
        text,
        reply_markup=track_test_keyboard(),
        parse_mode="Markdown",
        disable_web_page_preview=True,
    )
