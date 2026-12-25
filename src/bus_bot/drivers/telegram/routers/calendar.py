from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING

from aiogram import Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from bus_bot.drivers.telegram.callbacks import CalendarCB
from bus_bot.drivers.telegram.helpers import send_main_menu
from bus_bot.drivers.telegram.keyboards import calendar_keyboard, months_keyboard
from bus_bot.drivers.telegram.routers.notify import notify_on_date, show_notify
from bus_bot.drivers.telegram.routers.search import search_on_date
from bus_bot.drivers.telegram.routers.track import show_track, track_on_date
from bus_bot.drivers.telegram.screen import show_screen

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

router = Router(name="calendar")


async def _cancel_calendar(
    callback: CallbackQuery,
    container: Container,
    state: FSMContext,
    flow: str,
) -> None:
    await state.clear()
    await callback.answer(container.catalog.get("cancel"))
    user_id = callback.from_user.id
    if flow == "notify" and await container.list_notify(user_id):
        await show_notify(callback, container)
        return
    if flow == "track" and await container.list_tracks(user_id):
        await show_track(callback, container)
        return
    await send_main_menu(callback, container)


@router.callback_query(CalendarCB.filter())
async def calendar_callback(
    callback: CallbackQuery,
    callback_data: CalendarCB,
    container: Container,
    state: FSMContext,
) -> None:
    action = callback_data.action
    if action == "ignore":
        await callback.answer()
        return
    if action == "cancel":
        await _cancel_calendar(callback, container, state, callback_data.flow)
        return
    if action == "months":
        await callback.answer()
        await show_screen(
            callback,
            container,
            container.catalog.get("request_date"),
            reply_markup=months_keyboard(callback_data.flow, callback_data.year, callback_data.month),
            parse_mode=None,
        )
        return
    if action == "month":
        await callback.answer()
        await show_screen(
            callback,
            container,
            container.catalog.get("request_date"),
            reply_markup=calendar_keyboard(
                callback_data.flow,
                callback_data.year,
                callback_data.month,
                container.clock.today(),
            ),
            parse_mode=None,
        )
        return
    if action in {"prev", "next"}:
        current = date(callback_data.year, callback_data.month, 1)
        target = current - timedelta(days=1) if action == "prev" else current + timedelta(days=31)
        await callback.answer()
        await show_screen(
            callback,
            container,
            container.catalog.get("request_date"),
            reply_markup=calendar_keyboard(
                callback_data.flow,
                target.year,
                target.month,
                container.clock.today(),
            ),
            parse_mode=None,
        )
        return
    if action == "day":
        travel_date = date(callback_data.year, callback_data.month, callback_data.day)
        if callback_data.flow == "notify":
            await notify_on_date(callback, container, travel_date)
            return
        if callback_data.flow == "track":
            await track_on_date(callback, container, travel_date)
            return
        if callback_data.flow == "search":
            await search_on_date(callback, container, state, travel_date)
            return
        await callback.answer(container.catalog.get("no_records"))
        return
    await callback.answer(container.catalog.get("no_records"))
