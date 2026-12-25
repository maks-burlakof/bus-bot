from __future__ import annotations

from typing import TYPE_CHECKING

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bus_bot.domain.errors import ProviderError
from bus_bot.drivers.telegram.formatters import format_search_results
from bus_bot.drivers.telegram.keyboards import (
    back_keyboard,
    calendar_keyboard,
    search_results_keyboard,
)
from bus_bot.drivers.telegram.nl import ParsedRouteQuery, parse_route_query
from bus_bot.drivers.telegram.screen import show_screen
from bus_bot.drivers.telegram.states import SearchStates

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

router = Router(name="fallback")


async def _run_nl_search(
    target: Message,
    user_id: int,
    parsed: ParsedRouteQuery,
    container: Container,
) -> None:
    travel_date = parsed.travel_date
    if travel_date is None:
        return
    screen = await show_screen(
        target,
        container,
        container.catalog.get("loading"),
        parse_mode=None,
        disable_web_page_preview=True,
    )
    try:
        outcome = await container.search_rides(
            user_id,
            parsed.city_from.name,
            parsed.city_to.name,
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
    is_favorite = await container.is_favorite(
        user_id,
        parsed.city_from.name,
        parsed.city_to.name,
    )
    await screen.show(
        format_search_results(
            container.catalog,
            parsed.city_from.name,
            parsed.city_to.name,
            travel_date,
            outcome.rides,
        ),
        parse_mode="Markdown",
        reply_markup=search_results_keyboard(
            container.provider.build_ticket_url(
                parsed.city_from.name,
                parsed.city_to.name,
                travel_date,
            ),
            parsed.city_from.external_id,
            parsed.city_to.external_id,
            is_favorite=is_favorite,
        ),
    )


@router.message(F.text)
async def ordinary_text(message: Message, state: FSMContext, container: Container) -> None:
    if message.from_user is None:
        return
    if not await container.is_user_active(message.from_user.id):
        return
    text = message.text or ""
    parsed = parse_route_query(text, container.clock.today())
    if parsed is not None:
        if parsed.travel_date is not None:
            await _run_nl_search(message, message.from_user.id, parsed, container)
            return
        await state.set_state(SearchStates.waiting_for_date_for_route)
        await state.update_data(
            favorite_from=parsed.city_from.external_id,
            favorite_to=parsed.city_to.external_id,
        )
        today = container.clock.today()
        await show_screen(
            message,
            container,
            container.catalog.get("request_date"),
            reply_markup=calendar_keyboard("search", today.year, today.month, today),
            parse_mode=None,
        )
        return
    await show_screen(
        message,
        container,
        container.catalog.get("no_command"),
        parse_mode=None,
    )


@router.callback_query()
async def unknown_callback(callback: CallbackQuery, container: Container) -> None:
    await callback.answer(container.catalog.get("no_records"))
