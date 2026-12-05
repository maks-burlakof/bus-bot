from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

import structlog
from aiogram import Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bus_bot.domain.cities import CITY_BY_ID
from bus_bot.domain.constants import TIME_DELTA_DAYS
from bus_bot.domain.errors import ProviderError
from bus_bot.drivers.telegram.callbacks import CityCB, FavoriteCB
from bus_bot.drivers.telegram.filters import AllowedUserFilter
from bus_bot.drivers.telegram.formatters import (
    format_date_long,
    format_date_recent,
    format_search_results,
)
from bus_bot.drivers.telegram.helpers import ensure_active_callback, safe_edit_callback
from bus_bot.drivers.telegram.keyboards import (
    calendar_keyboard,
    cities_keyboard,
    favorites_keyboard,
    search_results_keyboard,
)
from bus_bot.drivers.telegram.states import SearchStates
from bus_bot.use_cases.search import AddFavoriteResult

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

logger = structlog.get_logger(__name__)
router = Router(name="search")


async def _search_calendar(container: Container, user_id: int) -> InlineKeyboardMarkup:
    recent = await container.recent_searches(user_id)
    today = container.clock.today()
    keyboard = calendar_keyboard("search", today.year, today.month, today)
    rows = []
    for entry in recent:
        city_from = next((c for c in CITY_BY_ID.values() if c.name == entry.city_from), None)
        city_to = next((c for c in CITY_BY_ID.values() if c.name == entry.city_to), None)
        if city_from is None or city_to is None:
            continue
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{format_date_recent(entry.travel_date)} {entry.city_from} → {entry.city_to}",
                    callback_data=CityCB(
                        flow="search",
                        action="submit",
                        date=entry.travel_date.isoformat(),
                        from_id=city_from.external_id,
                        to_id=city_to.external_id,
                    ).pack(),
                )
            ]
        )
    if rows:
        keyboard.inline_keyboard = keyboard.inline_keyboard[:-1] + rows + keyboard.inline_keyboard[-1:]
    return keyboard


async def show_search(
    target: Message | CallbackQuery,
    container: Container,
    state: FSMContext,
) -> None:
    user_id = target.from_user.id if target.from_user else 0
    await container.clean_search_history(user_id)
    keyboard = await _search_calendar(container, user_id)
    text = container.catalog.get("request_date")
    await state.clear()
    if isinstance(target, CallbackQuery):
        await safe_edit_callback(target, text, keyboard, parse_mode=None)
    else:
        await target.answer(text, reply_markup=keyboard)


async def search_on_date(
    callback: CallbackQuery,
    container: Container,
    state: FSMContext,
    travel_date: date,
) -> None:
    if (travel_date - container.clock.today()).days > TIME_DELTA_DAYS:
        await container.bot.send_message(callback.from_user.id, container.catalog.get("no_buses"))
        return
    data = await state.get_data()
    favorite_from = data.get("favorite_from")
    favorite_to = data.get("favorite_to")
    if isinstance(favorite_from, str) and isinstance(favorite_to, str):
        await state.clear()
        await search_route_selected(callback, container, travel_date, favorite_from, favorite_to)
        return
    text = f"<b>{container.catalog.get('request_cities')}</b>" + container.catalog.get(
        "selected_date"
    ) % format_date_long(travel_date)
    await container.bot.send_message(
        callback.from_user.id,
        text,
        parse_mode="HTML",
        reply_markup=cities_keyboard("search", travel_date, None, None),
    )


async def search_route_selected(
    callback: CallbackQuery,
    container: Container,
    travel_date: date,
    city_from_id: str,
    city_to_id: str,
) -> None:
    city_from = CITY_BY_ID[city_from_id]
    city_to = CITY_BY_ID[city_to_id]
    chat_id = callback.message.chat.id if callback.message else callback.from_user.id
    message = await container.bot.send_message(
        chat_id,
        container.catalog.get("loading"),
        disable_notification=True,
    )
    try:
        outcome = await container.search_rides(
            callback.from_user.id,
            city_from.name,
            city_to.name,
            travel_date,
        )
    except ProviderError:
        await message.edit_text(container.catalog.get("provider_error"))
        return
    if outcome.too_far or not outcome.rides:
        await message.edit_text(container.catalog.get("no_buses"))
        return
    text = format_search_results(
        container.catalog,
        city_from.name,
        city_to.name,
        travel_date,
        outcome.rides,
    )
    await message.edit_text(
        text,
        parse_mode="Markdown",
        reply_markup=search_results_keyboard(
            container.provider.build_ticket_url(city_from.name, city_to.name, travel_date),
            city_from.external_id,
            city_to.external_id,
        ),
    )
    logger.info(
        "search.completed",
        travel_date=travel_date.isoformat(),
        rides=len(outcome.rides),
        city_from=city_from.name,
        city_to=city_to.name,
    )


async def show_favorites(target: Message | CallbackQuery, container: Container) -> None:
    user_id = target.from_user.id if target.from_user else 0
    favorites = await container.list_favorites(user_id)
    if favorites:
        lines = [container.catalog.get("favorites_header") + "\n\n"]
        for favorite in favorites:
            lines.append(f"• {favorite.city_from} → {favorite.city_to}\n")
        text = "".join(lines)
    else:
        text = container.catalog.get("no_favorites")
    keyboard = favorites_keyboard(favorites)
    if isinstance(target, CallbackQuery):
        await safe_edit_callback(target, text, keyboard, parse_mode=None)
    else:
        await target.answer(text, reply_markup=keyboard)


@router.message(Command("find"), AllowedUserFilter())
async def find_command(message: Message, container: Container, state: FSMContext) -> None:
    await show_search(message, container, state)


@router.callback_query(FavoriteCB.filter())
async def favorite_callback(
    callback: CallbackQuery,
    callback_data: FavoriteCB,
    container: Container,
    state: FSMContext,
) -> None:
    if not await ensure_active_callback(callback, container):
        return
    user_id = callback.from_user.id
    action = callback_data.action
    if action == "add":
        if callback_data.from_id not in CITY_BY_ID or callback_data.to_id not in CITY_BY_ID:
            await callback.answer(container.catalog.get("no_records"))
            return
        city_from = CITY_BY_ID[callback_data.from_id]
        city_to = CITY_BY_ID[callback_data.to_id]
        outcome = await container.add_favorite(user_id, city_from.name, city_to.name)
        key = "favorite_added" if outcome.result is AddFavoriteResult.ADDED else "favorite_exists"
        await callback.answer(container.catalog.get(key), show_alert=True)
        return
    if action == "delete":
        removed = await container.remove_favorite(callback_data.favorite_id, user_id)
        if not removed:
            await callback.answer(container.catalog.get("no_records"))
            return
        await callback.answer(container.catalog.get("favorite_removed"))
        await show_favorites(callback, container)
        return
    if action == "search":
        favorite = await container.get_favorite(callback_data.favorite_id, user_id)
        if favorite is None:
            await callback.answer(container.catalog.get("no_records"))
            return
        selected_from = next((c for c in CITY_BY_ID.values() if c.name == favorite.city_from), None)
        selected_to = next((c for c in CITY_BY_ID.values() if c.name == favorite.city_to), None)
        if selected_from is None or selected_to is None:
            await callback.answer(container.catalog.get("no_records"))
            return
        await state.set_state(SearchStates.waiting_for_date_for_route)
        await state.update_data(
            favorite_from=selected_from.external_id,
            favorite_to=selected_to.external_id,
        )
        today = container.clock.today()
        await callback.answer()
        await safe_edit_callback(
            callback,
            container.catalog.get("request_date"),
            calendar_keyboard("search", today.year, today.month, today),
            parse_mode=None,
        )
        return
    await callback.answer(container.catalog.get("no_records"))
