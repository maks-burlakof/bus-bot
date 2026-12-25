from __future__ import annotations

from typing import TYPE_CHECKING

from aiogram import Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from bus_bot.drivers.telegram.filters import AllowedUserFilter
from bus_bot.ports.widgets import WidgetDelivery

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

router = Router(name="game")


@router.message(Command("game"), AllowedUserFilter())
async def game(message: Message, state: FSMContext, container: Container) -> None:
    await state.clear()
    delivery = await container.widgets.send(message.chat.id)
    if delivery is WidgetDelivery.SENT:
        return
    key = "game_unavailable" if delivery is WidgetDelivery.UNAVAILABLE else "game_failed"
    await message.answer(container.catalog.get(key), disable_notification=True)
