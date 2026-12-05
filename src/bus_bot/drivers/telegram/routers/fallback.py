from __future__ import annotations

from typing import TYPE_CHECKING

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bus_bot.domain.errors import ProviderError
from bus_bot.drivers.telegram.formatters import format_search_results
from bus_bot.drivers.telegram.keyboards import calendar_keyboard, search_results_keyboard
from bus_bot.drivers.telegram.nl import ParsedRouteQuery, parse_route_query
from bus_bot.drivers.telegram.states import SearchStates

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

router = Router(name="fallback")


async def _run_nl_search(
    chat_id: int,
    user_id: int,
    parsed: ParsedRouteQuery,
    container: Container,
) -> None:
    travel_date = parsed.travel_date
    if travel_date is None:
        return
    message = await container.bot.send_message(
        chat_id,
        container.catalog.get("loading"),
        disable_notification=True,
    )
    try:
        outcome = await container.search_rides(
            user_id,
            parsed.city_from.name,
            parsed.city_to.name,
            travel_date,
        )
    except ProviderError:
        await message.edit_text(container.catalog.get("provider_error"))
        return
    if outcome.too_far or not outcome.rides:
        await message.edit_text(container.catalog.get("no_buses"))
        return
    await message.edit_text(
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
            await _run_nl_search(message.chat.id, message.from_user.id, parsed, container)
            return
        await state.set_state(SearchStates.waiting_for_date_for_route)
        await state.update_data(
            favorite_from=parsed.city_from.external_id,
            favorite_to=parsed.city_to.external_id,
        )
        today = container.clock.today()
        await message.answer(
            container.catalog.get("request_date"),
            reply_markup=calendar_keyboard("search", today.year, today.month, today),
        )
        return
    await message.answer(container.catalog.get("no_command"), disable_notification=True)


@router.callback_query()
async def unknown_callback(callback: CallbackQuery, container: Container) -> None:
    await callback.answer(container.catalog.get("no_records"))
