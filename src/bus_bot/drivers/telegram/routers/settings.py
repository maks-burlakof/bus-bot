from __future__ import annotations

from typing import TYPE_CHECKING

from aiogram import Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bus_bot.drivers.telegram.callbacks import SettingsCB
from bus_bot.drivers.telegram.formatters import format_reminder_hours
from bus_bot.drivers.telegram.helpers import ensure_active_callback
from bus_bot.drivers.telegram.keyboards import reminder_hours_keyboard, settings_keyboard
from bus_bot.drivers.telegram.screen import show_screen

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

router = Router(name="settings")


async def show_settings(target: Message | CallbackQuery, container: Container) -> None:
    await show_screen(
        target,
        container,
        container.catalog.get("settings_header"),
        reply_markup=settings_keyboard(),
        parse_mode="Markdown",
    )


async def show_reminder_setting(target: Message | CallbackQuery, container: Container) -> None:
    user_id = target.from_user.id if target.from_user else 0
    user = await container.get_user(user_id)
    if user is None:
        await show_screen(
            target,
            container,
            container.catalog.get("no_records"),
            reply_markup=settings_keyboard(),
            parse_mode=None,
        )
        return
    text = container.catalog.get("settings_reminder_text") % format_reminder_hours(user.reminder_hours)
    await show_screen(
        target,
        container,
        text,
        reply_markup=reminder_hours_keyboard(user.reminder_hours),
        parse_mode="Markdown",
    )


@router.callback_query(SettingsCB.filter())
async def settings_callback(
    callback: CallbackQuery,
    callback_data: SettingsCB,
    container: Container,
    state: FSMContext,
) -> None:
    if not await ensure_active_callback(callback, container):
        return
    action = callback_data.action
    if action == "open":
        await state.clear()
        await callback.answer()
        await show_settings(callback, container)
        return
    if action == "reminder":
        await callback.answer()
        await show_reminder_setting(callback, container)
        return
    if action == "reminder_set":
        try:
            updated = await container.set_reminder_hours(callback.from_user.id, callback_data.value)
        except ValueError:
            await callback.answer(container.catalog.get("no_records"), show_alert=True)
            return
        if updated is None:
            await callback.answer(container.catalog.get("no_records"), show_alert=True)
            return
        await callback.answer(container.catalog.get("updated"))
        await show_reminder_setting(callback, container)
        return
    await callback.answer(container.catalog.get("no_records"))
