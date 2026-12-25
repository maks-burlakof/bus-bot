from __future__ import annotations

import contextlib
from datetime import date
from typing import TYPE_CHECKING

import structlog
from aiogram import Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bus_bot.domain.cities import CITY_BY_ID
from bus_bot.domain.constants import TIME_DELTA_DAYS
from bus_bot.domain.errors import ProviderError
from bus_bot.drivers.telegram.callbacks import CityCB, FavoriteCB
from bus_bot.drivers.telegram.filters import AllowedUserFilter
from bus_bot.drivers.telegram.formatters import (
    format_date_recent,
    format_search_results,
)
from bus_bot.drivers.telegram.helpers import cities_prompt, ensure_active_callback
from bus_bot.drivers.telegram.keyboards import (
    back_keyboard,
    calendar_keyboard,
    cities_keyboard,
    favorites_keyboard,
    search_results_keyboard,
)
from bus_bot.drivers.telegram.screen import show_screen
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
    await show_screen(target, container, text, reply_markup=keyboard, parse_mode=None)


async def search_on_date(
    callback: CallbackQuery,
    container: Container,
    state: FSMContext,
    travel_date: date,
) -> None:
    await callback.answer()
    if (travel_date - container.clock.today()).days > TIME_DELTA_DAYS:
        await show_screen(
            callback,
            container,
            container.catalog.get("no_buses"),
            reply_markup=back_keyboard("search"),
            parse_mode=None,
        )
        return
    data = await state.get_data()
    favorite_from = data.get("favorite_from")
    favorite_to = data.get("favorite_to")
    if isinstance(favorite_from, str) and isinstance(favorite_to, str):
        await state.clear()
        await search_route_selected(callback, container, travel_date, favorite_from, favorite_to)
        return
    favorites = await container.list_favorites(callback.from_user.id)
    await show_screen(
        callback,
        container,
        cities_prompt(container, travel_date),
        reply_markup=cities_keyboard("search", travel_date, None, None, favorites),
        parse_mode="HTML",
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
    screen = await show_screen(
        callback,
        container,
        container.catalog.get("loading"),
        parse_mode=None,
    )
    try:
        outcome = await container.search_rides(
            callback.from_user.id,
            city_from.name,
            city_to.name,
            travel_date,
        )
    except ProviderError:
        await screen.show(
            container.catalog.get("provider_error"),
            reply_markup=back_keyboard("search"),
            parse_mode=None,
        )
        return
    if outcome.too_far or not outcome.rides:
        await screen.show(
            container.catalog.get("no_buses"),
            reply_markup=back_keyboard("search"),
            parse_mode=None,
        )
        return
    text = format_search_results(
        container.catalog,
        city_from.name,
        city_to.name,
        travel_date,
        outcome.rides,
    )
    is_favorite = await container.is_favorite(
        callback.from_user.id,
        city_from.name,
        city_to.name,
    )
    await screen.show(
        text,
        reply_markup=search_results_keyboard(
            container.provider.build_ticket_url(city_from.name, city_to.name, travel_date),
            city_from.external_id,
            city_to.external_id,
            is_favorite=is_favorite,
        ),
        parse_mode="Markdown",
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
    text = container.catalog.get("favorites_header") if favorites else container.catalog.get("no_favorites")
    keyboard = favorites_keyboard(favorites)
    await show_screen(target, container, text, reply_markup=keyboard, parse_mode="Markdown")


async def _remove_favorite_button(callback: CallbackQuery, callback_data: FavoriteCB) -> None:
    message = callback.message
    if not isinstance(message, Message):
        return
    markup = message.reply_markup
    if not isinstance(markup, InlineKeyboardMarkup):
        return
    target = FavoriteCB(
        action="add",
        from_id=callback_data.from_id,
        to_id=callback_data.to_id,
    ).pack()
    rows = [[button for button in row if button.callback_data != target] for row in markup.inline_keyboard]
    if all(len(row) == len(source) for row, source in zip(rows, markup.inline_keyboard, strict=True)):
        return
    filtered = [row for row in rows if row]
    with contextlib.suppress(TelegramAPIError):
        await message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=filtered))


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
        await _remove_favorite_button(callback, callback_data)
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
        await show_screen(
            callback,
            container,
            container.catalog.get("request_date"),
            reply_markup=calendar_keyboard("search", today.year, today.month, today),
            parse_mode=None,
        )
        return
    await callback.answer(container.catalog.get("no_records"))
