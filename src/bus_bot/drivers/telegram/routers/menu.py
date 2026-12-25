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
    callback_message,
    ensure_admin_callback,
    safe_edit_callback,
    send_main_menu,
)
from bus_bot.drivers.telegram.keyboards import AUTOBOOK_BUTTON, MAIN_MENU_BUTTON, more_keyboard
from bus_bot.drivers.telegram.routers.admin import show_admin_panel
from bus_bot.drivers.telegram.routers.autobook import show_autobook
from bus_bot.drivers.telegram.routers.notify import show_notify
from bus_bot.drivers.telegram.routers.search import show_favorites, show_search
from bus_bot.drivers.telegram.routers.track import show_track
from bus_bot.drivers.telegram.states import FeedbackStates

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

router = Router(name="menu")


async def _send_more(target: Message | CallbackQuery, container: Container) -> None:
    text = container.catalog.get("menu_more")
    keyboard = more_keyboard()
    if isinstance(target, CallbackQuery):
        await safe_edit_callback(target, text, keyboard)
        return
    await target.answer(text, reply_markup=keyboard, parse_mode="Markdown")


@router.message(F.text == MAIN_MENU_BUTTON, AllowedUserFilter())
async def menu_button(message: Message, state: FSMContext, container: Container) -> None:
    await state.clear()
    await send_main_menu(message, container, edit=False)


@router.message(F.text == "🔎 Найти рейс", AllowedUserFilter())
async def search_button(message: Message, container: Container, state: FSMContext) -> None:
    await show_search(message, container, state)


@router.message(F.text == "🔔 Напоминания", AllowedUserFilter())
async def notify_button(message: Message, container: Container) -> None:
    await show_notify(message, container)


@router.message(F.text == "🚌 Мои маршрутки", AllowedUserFilter())
async def track_button(message: Message, container: Container) -> None:
    await show_track(message, container)


@router.message(F.text == "⭐ Избранное", AllowedUserFilter())
async def favorites_button(message: Message, container: Container) -> None:
    await show_favorites(message, container)


@router.message(F.text == AUTOBOOK_BUTTON, AllowedUserFilter())
async def autobook_button(message: Message, container: Container) -> None:
    await show_autobook(message, container)


@router.message(F.text == "⚙️ Ещё", AllowedUserFilter())
async def more_button(message: Message, container: Container) -> None:
    await _send_more(message, container)


@router.message(F.text == "🛠 Админ", AdminFilter())
async def admin_button(message: Message, container: Container) -> None:
    await show_admin_panel(message, container)


@router.callback_query(MenuCB.filter())
async def menu_callback(
    callback: CallbackQuery,
    callback_data: MenuCB,
    container: Container,
    state: FSMContext,
) -> None:
    action = callback_data.action
    message = callback_message(callback)
    if action == "menu":
        await callback.answer()
        await send_main_menu(callback, container, edit=True)
        return
    if action == "cancel":
        await callback.answer(container.catalog.get("cancel"))
        if message is not None:
            await message.delete()
        return
    if action == "search":
        await callback.answer()
        await show_search(callback, container, state)
        return
    if action == "notify":
        await callback.answer()
        await show_notify(callback, container)
        return
    if action == "track":
        await callback.answer()
        await show_track(callback, container)
        return
    if action == "favorites":
        await callback.answer()
        await show_favorites(callback, container)
        return
    if action == "more":
        await callback.answer()
        await _send_more(callback, container)
        return
    if action == "admin":
        if not await ensure_admin_callback(callback, container):
            return
        await callback.answer()
        await show_admin_panel(callback, container)
        return
    if action == "autobook":
        await callback.answer()
        await show_autobook(callback, container)
        return
    if action == "description":
        await callback.answer()
        if message is not None:
            await message.answer(
                container.catalog.dynamic("description")(__version__),
                parse_mode="Markdown",
            )
            if await container.is_user_active(callback.from_user.id):
                stats = await container.statistics()
                await message.answer(
                    container.catalog.dynamic("statistics")(
                        stats.users,
                        stats.notify_dates,
                        stats.tracked_rides,
                        random.randint(1, 10),
                    ),
                    parse_mode="Markdown",
                    disable_notification=True,
                )
        return
    if action == "faq":
        await callback.answer()
        if message is not None:
            await message.answer(container.catalog.get("faq"), parse_mode="Markdown")
        return
    if action == "feedback":
        await callback.answer()
        if message is not None:
            await message.answer(container.catalog.get("feedback_request"))
        await state.set_state(FeedbackStates.waiting_for_text)
        return
    await callback.answer(container.catalog.get("no_records"))
