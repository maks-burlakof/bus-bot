from __future__ import annotations

import contextlib
from datetime import date, timedelta
from typing import TYPE_CHECKING

from aiogram import Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from bus_bot.drivers.telegram.callbacks import CalendarCB
from bus_bot.drivers.telegram.helpers import callback_message
from bus_bot.drivers.telegram.keyboards import calendar_keyboard, months_keyboard
from bus_bot.drivers.telegram.routers.notify import notify_on_date
from bus_bot.drivers.telegram.routers.search import search_on_date
from bus_bot.drivers.telegram.routers.track import track_on_date

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

router = Router(name="calendar")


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
    message = callback_message(callback)
    if action == "cancel":
        await callback.answer(container.catalog.get("cancel"))
        if message is not None:
            await message.delete()
        return
    if message is None:
        await callback.answer()
        return
    if action == "months":
        await callback.answer()
        await message.edit_reply_markup(reply_markup=months_keyboard(callback_data.flow, callback_data.year))
        return
    if action == "month":
        await callback.answer()
        await message.edit_reply_markup(
            reply_markup=calendar_keyboard(
                callback_data.flow,
                callback_data.year,
                callback_data.month,
                container.clock.today(),
            )
        )
        return
    if action in {"prev", "next"}:
        current = date(callback_data.year, callback_data.month, 1)
        target = current - timedelta(days=1) if action == "prev" else current + timedelta(days=31)
        await callback.answer()
        await message.edit_reply_markup(
            reply_markup=calendar_keyboard(
                callback_data.flow,
                target.year,
                target.month,
                container.clock.today(),
            )
        )
        return
    if action == "day":
        travel_date = date(callback_data.year, callback_data.month, callback_data.day)
        with contextlib.suppress(Exception):
            await message.delete()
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
