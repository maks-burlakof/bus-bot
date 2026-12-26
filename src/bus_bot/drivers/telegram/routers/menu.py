from __future__ import annotations

import random
from typing import TYPE_CHECKING

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bus_bot import __version__
from bus_bot.drivers.telegram.callbacks import MenuCB
from bus_bot.drivers.telegram.filters import AdminFilter, AllowedUserFilter
from bus_bot.drivers.telegram.helpers import (
    ensure_admin_callback,
    send_main_menu,
)
from bus_bot.drivers.telegram.keyboards import (
    AUTOBOOK_BUTTON,
    MAIN_MENU_BUTTON,
    TICKETS_BUTTON,
    back_keyboard,
    more_keyboard,
)
from bus_bot.drivers.telegram.routers.admin import show_admin_panel
from bus_bot.drivers.telegram.routers.autobook import show_autobook
from bus_bot.drivers.telegram.routers.notify import show_notify
from bus_bot.drivers.telegram.routers.search import show_favorites, show_search
from bus_bot.drivers.telegram.routers.tickets import show_tickets
from bus_bot.drivers.telegram.routers.track import show_track
from bus_bot.drivers.telegram.screen import remember_screen, show_screen
from bus_bot.drivers.telegram.states import FeedbackStates

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

router = Router(name="menu")


async def _show_more(target: Message | CallbackQuery, container: Container) -> None:
    await show_screen(
        target,
        container,
        container.catalog.get("menu_more"),
        reply_markup=more_keyboard(),
    )


@router.message(F.text == MAIN_MENU_BUTTON, AllowedUserFilter())
async def menu_button(message: Message, state: FSMContext, container: Container) -> None:
    await state.clear()
    await send_main_menu(message, container)


@router.message(F.text == "🔎 Найти рейс", AllowedUserFilter())
async def search_button(message: Message, container: Container, state: FSMContext) -> None:
    await state.clear()
    await show_search(message, container, state)


@router.message(F.text == "🔔 Напоминания", AllowedUserFilter())
async def notify_button(message: Message, container: Container, state: FSMContext) -> None:
    await state.clear()
    await show_notify(message, container)


@router.message(F.text == "🚌 Мои маршрутки", AllowedUserFilter())
async def track_button(message: Message, container: Container, state: FSMContext) -> None:
    await state.clear()
    await show_track(message, container)


@router.message(F.text == "⭐ Избранное", AllowedUserFilter())
async def favorites_button(message: Message, container: Container, state: FSMContext) -> None:
    await state.clear()
    await show_favorites(message, container)


@router.message(F.text == AUTOBOOK_BUTTON, AllowedUserFilter())
async def autobook_button(message: Message, container: Container, state: FSMContext) -> None:
    await state.clear()
    await show_autobook(message, container)


@router.message(F.text == TICKETS_BUTTON, AllowedUserFilter())
async def tickets_button(message: Message, container: Container, state: FSMContext) -> None:
    await state.clear()
    await show_tickets(message, container, state, kind="upcoming", offset=0)


@router.message(F.text == "⚙️ Ещё", AllowedUserFilter())
async def more_button(message: Message, container: Container, state: FSMContext) -> None:
    await state.clear()
    await _show_more(message, container)


@router.message(F.text == "🛠 Админ", AdminFilter())
async def admin_button(message: Message, container: Container, state: FSMContext) -> None:
    await state.clear()
    await show_admin_panel(message, container)


@router.callback_query(MenuCB.filter())
async def menu_callback(
    callback: CallbackQuery,
    callback_data: MenuCB,
    container: Container,
    state: FSMContext,
) -> None:
    action = callback_data.action
    if action == "cancel":
        await state.clear()
        await callback.answer(container.catalog.get("cancel"))
        await send_main_menu(callback, container)
        return
    if action == "description":
        await state.clear()
        await callback.answer()
        text = container.catalog.dynamic("description")(__version__)
        if await container.is_user_active(callback.from_user.id):
            stats = await container.statistics()
            text += "\n\n" + container.catalog.dynamic("statistics")(
                stats.users,
                stats.notify_dates,
                stats.tracked_rides,
                random.randint(1, 10),
            )
        await show_screen(
            callback,
            container,
            text,
            reply_markup=back_keyboard("more"),
            parse_mode="Markdown",
        )
        return
    if action == "feedback":
        await state.clear()
        await callback.answer()
        screen = await show_screen(
            callback,
            container,
            container.catalog.get("feedback_request"),
            reply_markup=back_keyboard("more", text="❌ Отмена"),
        )
        await state.set_state(FeedbackStates.waiting_for_text)
        await remember_screen(state, screen)
        return
    if action == "menu":
        await state.clear()
        await callback.answer()
        await send_main_menu(callback, container)
        return
    if action == "admin":
        if not await ensure_admin_callback(callback, container):
            return
        await state.clear()
        await callback.answer()
        await show_admin_panel(callback, container)
        return
    navigation = {
        "search": lambda: show_search(callback, container, state),
        "notify": lambda: show_notify(callback, container),
        "track": lambda: show_track(callback, container),
        "favorites": lambda: show_favorites(callback, container),
        "more": lambda: _show_more(callback, container),
        "autobook": lambda: show_autobook(callback, container),
        "tickets": lambda: show_tickets(callback, container, state, kind="upcoming", offset=0),
    }
    handler = navigation.get(action)
    if handler is not None:
        await state.clear()
        await callback.answer()
        await handler()
        return
    await callback.answer(container.catalog.get("no_records"))
