from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from aiogram import Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from bus_bot.drivers.telegram.callbacks import CityCB
from bus_bot.drivers.telegram.helpers import (
    cities_prompt,
    ensure_active_callback,
    send_main_menu,
)
from bus_bot.drivers.telegram.keyboards import cities_keyboard
from bus_bot.drivers.telegram.routers.search import search_route_selected, show_search
from bus_bot.drivers.telegram.routers.track import show_track, track_route_selected
from bus_bot.drivers.telegram.screen import show_screen

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

router = Router(name="cities")


@router.callback_query(CityCB.filter())
async def city_callback(
    callback: CallbackQuery,
    callback_data: CityCB,
    container: Container,
    state: FSMContext,
) -> None:
    if not await ensure_active_callback(callback, container):
        return
    if callback_data.action == "ignore":
        await callback.answer()
        return
    if callback_data.action == "cancel":
        await callback.answer(container.catalog.get("cancel"))
        await state.clear()
        if callback_data.flow == "track":
            await show_track(callback, container)
            return
        if callback_data.flow == "search":
            await show_search(callback, container, state)
            return
        await send_main_menu(callback, container)
        return
    travel_date = date.fromisoformat(callback_data.date)
    if callback_data.action == "set":
        city_from = callback_data.from_id if callback_data.from_id != "-" else None
        city_to = callback_data.to_id if callback_data.to_id != "-" else None
        if callback_data.side == "from":
            city_from = callback_data.city_id
        else:
            city_to = callback_data.city_id
        if city_from == city_to:
            await callback.answer()
            return
        await callback.answer()
        await show_screen(
            callback,
            container,
            cities_prompt(container, travel_date),
            reply_markup=cities_keyboard(
                callback_data.flow,
                travel_date,
                city_from,
                city_to,
            ),
            parse_mode="HTML",
        )
        return
    if callback_data.action == "submit":
        if callback_data.flow == "track":
            await callback.answer()
            await track_route_selected(
                callback,
                container,
                travel_date,
                callback_data.from_id,
                callback_data.to_id,
            )
            return
        if callback_data.flow == "search":
            await callback.answer()
            await search_route_selected(
                callback,
                container,
                travel_date,
                callback_data.from_id,
                callback_data.to_id,
            )
            return
        await callback.answer(container.catalog.get("no_records"))
        return
    await callback.answer(container.catalog.get("no_records"))
