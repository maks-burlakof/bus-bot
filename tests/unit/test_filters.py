from __future__ import annotations

import random
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from aiogram.types import Chat, Message, User

from bus_bot.drivers.telegram.filters import AdminFilter, AllowedUserFilter
from bus_bot.drivers.telegram.texts import MessageCatalog

NOW = datetime(2026, 12, 5, tzinfo=ZoneInfo("UTC"))


class FakeBot:
    def __init__(self) -> None:
        self.messages: list[tuple[int, str]] = []
        self.stickers: list[tuple[int, str]] = []

    async def send_message(self, chat_id: int, text: str, **kwargs: object) -> None:
        self.messages.append((chat_id, text))

    async def send_sticker(self, chat_id: int, sticker: str) -> None:
        self.stickers.append((chat_id, sticker))


class FakeContainer:
    def __init__(self, active: bool = True, admin_id: int = 1) -> None:
        self.settings = SimpleNamespace(admin_chat_id=admin_id)
        self.bot = FakeBot()
        self.catalog = MessageCatalog(random.Random(0))
        self._active = active

    async def is_user_active(self, user_id: int) -> bool:
        return self._active

    async def get_user(self, user_id: int) -> None:
        return None


def _message(chat_id: int = 1, user_id: int = 1) -> Message:
    return Message(
        message_id=1,
        date=NOW,
        chat=Chat(id=chat_id, type="private"),
        from_user=User(id=user_id, is_bot=False, first_name="Test"),
        text="/start",
    )


async def test_admin_filter_message() -> None:
    container = FakeContainer(admin_id=1)
    assert await AdminFilter()(_message(chat_id=1), container) is True
    assert await AdminFilter()(_message(chat_id=2), container) is False
    assert container.bot.messages


async def test_admin_filter_callback() -> None:
    container = FakeContainer(admin_id=1)
    answers: list[str] = []

    async def answer(text: str, **kwargs: object) -> None:
        answers.append(text)

    callback = SimpleNamespace(
        message=SimpleNamespace(chat=SimpleNamespace(id=2)),
        from_user=SimpleNamespace(id=2),
        answer=answer,
    )
    assert await AdminFilter()(callback, container) is False
    assert answers


async def test_allowed_user_filter() -> None:
    container = FakeContainer(active=True)
    assert await AllowedUserFilter()(_message(), container) is True

    container = FakeContainer(active=False, admin_id=999)
    assert await AllowedUserFilter()(_message(), container) is False
    assert container.bot.messages
    assert not container.bot.stickers

    container = FakeContainer(active=False, admin_id=999)
    assert await AllowedUserFilter(for_start=True)(_message(), container) is False
    assert container.bot.stickers
    assert container.bot.messages
