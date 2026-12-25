from __future__ import annotations

from aiogram.types import BotCommand

GAME_COMMAND = "game"
GAME_DESCRIPTION = "Маршрутка удачи"


def default_commands() -> list[BotCommand]:
    return [
        BotCommand(command="start", description="Запустить бота"),
        BotCommand(command=GAME_COMMAND, description=GAME_DESCRIPTION),
        BotCommand(command="menu", description="Главное меню"),
        BotCommand(command="help", description="Что я умею"),
        BotCommand(command="feedback", description="Написать админу"),
    ]
