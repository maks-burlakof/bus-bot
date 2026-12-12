from __future__ import annotations

from typing import TYPE_CHECKING

from aiogram import Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from bus_bot.drivers.telegram.filters import AllowedUserFilter

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

router = Router(name="game")


@router.message(Command("game"), AllowedUserFilter())
async def game(message: Message, state: FSMContext, container: Container) -> None:
    await state.clear()
    if await container.widgets.send(message.chat.id):
        return
    await message.answer(container.catalog.get("game_failed"), disable_notification=True)
