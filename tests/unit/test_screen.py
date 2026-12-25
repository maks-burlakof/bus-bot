from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import InlineKeyboardMarkup

from bus_bot.drivers.telegram.screen import (
    Screen,
    reset_user_turn,
    split_text,
    start_user_turn,
)


class FakeBot:
    def __init__(self) -> None:
        self.edit_error: BaseException | None = None
        self.edits: list[dict[str, Any]] = []
        self.deletes: list[tuple[int, int]] = []
        self.sends: list[tuple[int, dict[str, Any]]] = []
        self.next_id = 100

    async def edit_message_text(self, **kwargs: Any) -> Any:
        if self.edit_error is not None:
            raise self.edit_error
        self.edits.append(kwargs)
        return SimpleNamespace(message_id=kwargs["message_id"])

    async def delete_message(self, chat_id: int, message_id: int) -> None:
        self.deletes.append((chat_id, message_id))

    async def send_message(self, **kwargs: Any) -> Any:
        self.next_id += 1
        self.sends.append((self.next_id, kwargs))
        return SimpleNamespace(message_id=self.next_id)


def _markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[])


async def test_screen_edits_message_in_place() -> None:
    bot = FakeBot()
    screen = Screen(bot, 10, 5)  # type: ignore[arg-type]
    await screen.show("hello", reply_markup=_markup(), parse_mode="HTML")
    assert len(bot.edits) == 1
    assert bot.edits[0]["chat_id"] == 10
    assert bot.edits[0]["message_id"] == 5
    assert bot.edits[0]["text"] == "hello"
    assert bot.edits[0]["parse_mode"] == "HTML"
    assert bot.deletes == []
    assert bot.sends == []
    assert screen.message_id == 5


async def test_screen_edits_after_successful_user_message_cleanup() -> None:
    bot = FakeBot()
    screen = Screen(bot, 10, 5)  # type: ignore[arg-type]
    token = start_user_turn(deleted=True)
    try:
        await screen.show("updated")
    finally:
        reset_user_turn(token)
    assert len(bot.edits) == 1
    assert bot.edits[0]["text"] == "updated"
    assert bot.deletes == []
    assert bot.sends == []


async def test_screen_replaces_after_failed_user_message_cleanup() -> None:
    bot = FakeBot()
    screen = Screen(bot, 10, 5)  # type: ignore[arg-type]
    token = start_user_turn(deleted=False)
    try:
        await screen.show("first")
        await screen.show("second")
    finally:
        reset_user_turn(token)
    assert bot.deletes == [(10, 5)]
    assert len(bot.sends) == 1
    assert bot.sends[0][1]["text"] == "first"
    assert len(bot.edits) == 1
    assert bot.edits[0]["message_id"] == bot.sends[0][0]
    assert bot.edits[0]["text"] == "second"


async def test_screen_not_modified_is_noop() -> None:
    bot = FakeBot()
    bot.edit_error = TelegramBadRequest(
        method=SimpleNamespace(),  # type: ignore[arg-type]
        message="Bad Request: message is not modified",
    )
    screen = Screen(bot, 10, 5)  # type: ignore[arg-type]
    await screen.show("hello")
    assert bot.deletes == []
    assert bot.sends == []
    assert screen.message_id == 5


async def test_screen_replaces_message_when_edit_fails() -> None:
    bot = FakeBot()
    bot.edit_error = TelegramAPIError(
        method=SimpleNamespace(),  # type: ignore[arg-type]
        message="Bad Request: message to edit not found",
    )
    screen = Screen(bot, 10, 5)  # type: ignore[arg-type]
    await screen.show("new content", reply_markup=_markup())
    assert bot.deletes == [(10, 5)]
    assert len(bot.sends) == 1
    assert bot.sends[0][1]["text"] == "new content"
    assert screen.message_id == bot.sends[0][0]


async def test_screen_sends_new_message_without_existing_message() -> None:
    bot = FakeBot()
    screen = Screen(bot, 10)  # type: ignore[arg-type]
    await screen.show("fresh", reply_markup=_markup())
    assert bot.edits == []
    assert len(bot.sends) == 1
    assert screen.message_id == bot.sends[0][0]


async def test_screen_splits_long_text_and_keeps_keyboard_on_last_chunk() -> None:
    bot = FakeBot()
    screen = Screen(bot, 10, 5)  # type: ignore[arg-type]
    markup = _markup()
    await screen.show("line\n" * 1500, reply_markup=markup)
    assert bot.deletes == [(10, 5)]
    assert len(bot.sends) > 1
    assert all(len(item[1]["text"]) <= 4000 for item in bot.sends)
    assert all(item[1]["reply_markup"] is None for item in bot.sends[:-1])
    assert bot.sends[-1][1]["reply_markup"] == markup
    assert screen.message_id == bot.sends[-1][0]


def test_split_text_short_and_long() -> None:
    assert split_text("short") == ["short"]
    chunks = split_text("line\n" * 1500)
    assert len(chunks) > 1
    assert "".join(chunks) == "line\n" * 1500
