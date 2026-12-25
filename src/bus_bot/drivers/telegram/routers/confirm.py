from __future__ import annotations

from typing import TYPE_CHECKING

from aiogram import Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from bus_bot.domain.models import UserRole
from bus_bot.drivers.telegram.callbacks import ConfirmCB
from bus_bot.drivers.telegram.helpers import ensure_admin_callback
from bus_bot.drivers.telegram.keyboards import access_keyboard, back_keyboard
from bus_bot.drivers.telegram.routers.admin import (
    complete_announcement,
    complete_exit,
    complete_restart,
    execute_user_status_action,
    render_user_settings_screen,
)
from bus_bot.drivers.telegram.routers.start import complete_feedback
from bus_bot.drivers.telegram.screen import screen_for

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

router = Router(name="confirm")


def _cancel_keyboard(flow: str, is_active_or_admin: bool) -> InlineKeyboardMarkup:
    if flow in {"announcement", "exit", "restart"}:
        return back_keyboard("admin")
    if is_active_or_admin:
        return back_keyboard("menu")
    return access_keyboard()


@router.callback_query(ConfirmCB.filter())
async def confirm_callback(
    callback: CallbackQuery,
    callback_data: ConfirmCB,
    container: Container,
    state: FSMContext,
) -> None:
    flow = callback_data.flow
    screen = screen_for(callback, container)
    if flow.startswith("user_"):
        if not await ensure_admin_callback(callback, container):
            return
        await state.clear()
        if callback_data.action == "no":
            await callback.answer(container.catalog.get("cancel"))
            await render_user_settings_screen(
                screen,
                container,
                callback_data.user_id,
                page=callback_data.page,
            )
            return
        error = await execute_user_status_action(
            container,
            flow=flow,
            user_id=callback_data.user_id,
            admin_id=callback.from_user.id,
        )
        if error is not None:
            await callback.answer(error, show_alert=True)
        else:
            await callback.answer(container.catalog.get("updated"))
        await render_user_settings_screen(
            screen,
            container,
            callback_data.user_id,
            page=callback_data.page,
        )
        return
    if callback_data.action == "no":
        await state.clear()
        await callback.answer(container.catalog.get("cancel"))
        user = await container.get_user(callback.from_user.id)
        active_or_admin = user is not None and (user.is_active or user.role is UserRole.ADMIN)
        text_key = "cancel" if active_or_admin or flow != "feedback" else "code_entry_cancelled"
        await screen.show(
            container.catalog.get(text_key),
            reply_markup=_cancel_keyboard(flow, active_or_admin),
            parse_mode=None,
        )
        return
    data = await state.get_data()
    await state.clear()
    if flow == "feedback":
        text = str(data.get("feedback_text", ""))
        if not text:
            await callback.answer(container.catalog.get("no_records"), show_alert=True)
            return
        await callback.answer()
        await complete_feedback(screen, callback.from_user.id, text, container)
        return
    if flow == "announcement":
        text = str(data.get("announcement_text", ""))
        if not text:
            await callback.answer(container.catalog.get("no_records"), show_alert=True)
            return
        await callback.answer()
        await complete_announcement(screen, text, container)
        return
    if flow == "exit":
        await callback.answer()
        await complete_exit(screen, container)
        return
    if flow == "restart":
        await callback.answer()
        await complete_restart(screen, container)
        return
    await callback.answer(container.catalog.get("no_records"))
