from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

from aiogram import Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from bus_bot.drivers.telegram.callbacks import ConfirmCB
from bus_bot.drivers.telegram.helpers import callback_chat_id, callback_message, user_reply_markup
from bus_bot.drivers.telegram.routers.admin import complete_announcement, complete_exit
from bus_bot.drivers.telegram.routers.start import complete_feedback

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

router = Router(name="confirm")


@router.callback_query(ConfirmCB.filter())
async def confirm_callback(
    callback: CallbackQuery,
    callback_data: ConfirmCB,
    container: Container,
    state: FSMContext,
) -> None:
    flow = callback_data.flow
    chat_id = callback_chat_id(callback)
    message = callback_message(callback)
    if callback_data.action == "no":
        await state.clear()
        await callback.answer(container.catalog.get("cancel"))
        if message is not None:
            with contextlib.suppress(Exception):
                await message.delete()
        user = await container.get_user(callback.from_user.id)
        await container.bot.send_message(
            chat_id,
            container.catalog.get("cancel"),
            reply_markup=user_reply_markup(user, chat_id, container),
            disable_notification=True,
        )
        return
    data = await state.get_data()
    await state.clear()
    if message is not None:
        with contextlib.suppress(Exception):
            await message.delete()
    if flow == "feedback":
        text = str(data.get("feedback_text", ""))
        if not text:
            await callback.answer(container.catalog.get("no_records"), show_alert=True)
            return
        await callback.answer()
        await complete_feedback(chat_id, callback.from_user.id, text, container)
        return
    if flow == "announcement":
        text = str(data.get("announcement_text", ""))
        if not text:
            await callback.answer(container.catalog.get("no_records"), show_alert=True)
            return
        await callback.answer()
        await complete_announcement(chat_id, text, container)
        return
    if flow == "exit":
        await callback.answer()
        await complete_exit(chat_id, container)
        return
    await callback.answer(container.catalog.get("no_records"))
