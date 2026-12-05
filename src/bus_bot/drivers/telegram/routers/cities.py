from __future__ import annotations

import contextlib
from datetime import date
from typing import TYPE_CHECKING

from aiogram import Router
from aiogram.types import CallbackQuery

from bus_bot.drivers.telegram.callbacks import CityCB
from bus_bot.drivers.telegram.helpers import callback_message, ensure_active_callback
from bus_bot.drivers.telegram.keyboards import cities_keyboard
from bus_bot.drivers.telegram.routers.search import search_route_selected
from bus_bot.drivers.telegram.routers.track import track_route_selected

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

router = Router(name="cities")


@router.callback_query(CityCB.filter())
async def city_callback(
    callback: CallbackQuery,
    callback_data: CityCB,
    container: Container,
) -> None:
    if not await ensure_active_callback(callback, container):
        return
    message = callback_message(callback)
    if callback_data.action == "ignore":
        await callback.answer()
        return
    if callback_data.action == "cancel":
        await callback.answer(container.catalog.get("cancel"))
        if message is not None:
            await message.delete()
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
        if message is not None:
            await message.edit_reply_markup(
                reply_markup=cities_keyboard(
                    callback_data.flow,
                    travel_date,
                    city_from,
                    city_to,
                )
            )
        await callback.answer()
        return
    if callback_data.action == "submit":
        if message is not None:
            with contextlib.suppress(Exception):
                await message.delete()
        await callback.answer()
        if callback_data.flow == "track":
            await track_route_selected(
                callback,
                container,
                travel_date,
                callback_data.from_id,
                callback_data.to_id,
            )
            return
        if callback_data.flow == "search":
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
