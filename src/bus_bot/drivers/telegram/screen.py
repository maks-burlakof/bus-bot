from __future__ import annotations

import contextlib
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import TYPE_CHECKING

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

if TYPE_CHECKING:
    from aiogram.fsm.context import FSMContext

    from bus_bot.bootstrap import Container

ScreenTarget = Message | CallbackQuery

TEXT_LIMIT = 4000
SCREEN_CHAT_KEY = "_screen_chat_id"
SCREEN_MESSAGE_KEY = "_screen_message_id"


@dataclass(slots=True)
class _ReplyTurn:
    force_new: bool


_REPLY_TURN: ContextVar[_ReplyTurn | None] = ContextVar("telegram_reply_turn", default=None)


def start_user_turn(*, deleted: bool) -> Token[_ReplyTurn | None]:
    """Remember whether the user's incoming message was removed.

    When it could not be deleted, the next screen render has to send a new
    message instead of editing the old one, so the bot's message stays last.
    """

    return _REPLY_TURN.set(_ReplyTurn(force_new=not deleted))


def reset_user_turn(token: Token[_ReplyTurn | None]) -> None:
    _REPLY_TURN.reset(token)


def callback_message(callback: CallbackQuery) -> Message | None:
    message = callback.message
    if isinstance(message, Message):
        return message
    return None


def callback_chat_id(callback: CallbackQuery) -> int:
    message = callback_message(callback)
    return message.chat.id if message is not None else callback.from_user.id


def split_text(text: str, limit: int = TEXT_LIMIT) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current = ""
    for line in text.splitlines(keepends=True):
        if len(current) + len(line) > limit:
            if current:
                chunks.append(current)
            current = line
        else:
            current += line
    if current:
        chunks.append(current)
    return chunks or [text]


class Screen:
    """A single interactive bot message that is edited in place.

    When Telegram refuses an edit (the message is too old, deleted or the
    text is too long), the previous message is removed and a fresh one is
    sent instead — matching the bot's edit-first navigation flow.
    """

    def __init__(self, bot: Bot, chat_id: int, message_id: int | None = None) -> None:
        self.bot = bot
        self.chat_id = chat_id
        self.message_id = message_id

    async def show(
        self,
        text: str,
        *,
        reply_markup: InlineKeyboardMarkup | None = None,
        parse_mode: str | None = "Markdown",
        disable_web_page_preview: bool = False,
    ) -> None:
        force_new = False
        turn = _REPLY_TURN.get()
        if turn is not None and turn.force_new:
            turn.force_new = False
            force_new = True
        if self.message_id is not None and not force_new and len(text) <= TEXT_LIMIT:
            try:
                await self.bot.edit_message_text(
                    chat_id=self.chat_id,
                    message_id=self.message_id,
                    text=text,
                    reply_markup=reply_markup,
                    parse_mode=parse_mode,
                    disable_web_page_preview=disable_web_page_preview,
                )
            except TelegramBadRequest as error:
                if "message is not modified" in str(error).lower():
                    return
                await self._replace(text, reply_markup, parse_mode, disable_web_page_preview)
            except TelegramAPIError:
                await self._replace(text, reply_markup, parse_mode, disable_web_page_preview)
            return
        await self._replace(text, reply_markup, parse_mode, disable_web_page_preview)

    async def _replace(
        self,
        text: str,
        reply_markup: InlineKeyboardMarkup | None,
        parse_mode: str | None,
        disable_web_page_preview: bool,
    ) -> None:
        await self.delete()
        chunks = split_text(text)
        sent: Message | None = None
        for index, chunk in enumerate(chunks):
            markup = reply_markup if index == len(chunks) - 1 else None
            sent = await self.bot.send_message(
                chat_id=self.chat_id,
                text=chunk,
                reply_markup=markup,
                parse_mode=parse_mode,
                disable_web_page_preview=disable_web_page_preview,
            )
        if sent is not None:
            self.message_id = sent.message_id

    async def delete(self) -> None:
        if self.message_id is None:
            return
        with contextlib.suppress(TelegramAPIError):
            await self.bot.delete_message(chat_id=self.chat_id, message_id=self.message_id)
        self.message_id = None


def screen_for(target: ScreenTarget, container: Container) -> Screen:
    if isinstance(target, CallbackQuery):
        message = callback_message(target)
        if message is not None:
            return Screen(container.bot, message.chat.id, message.message_id)
        return Screen(container.bot, target.from_user.id)
    return Screen(container.bot, target.chat.id)


async def show_screen(
    target: ScreenTarget,
    container: Container,
    text: str,
    *,
    reply_markup: InlineKeyboardMarkup | None = None,
    parse_mode: str | None = "Markdown",
    disable_web_page_preview: bool = False,
) -> Screen:
    screen = screen_for(target, container)
    await screen.show(
        text,
        reply_markup=reply_markup,
        parse_mode=parse_mode,
        disable_web_page_preview=disable_web_page_preview,
    )
    return screen


async def state_screen_prompt(
    target: ScreenTarget,
    container: Container,
    state: FSMContext,
    text: str,
    *,
    reply_markup: InlineKeyboardMarkup | None = None,
    parse_mode: str | None = "Markdown",
) -> Screen:
    if isinstance(target, Message):
        screen = await screen_from_state(target, container, state)
    else:
        screen = screen_for(target, container)
    await screen.show(text, reply_markup=reply_markup, parse_mode=parse_mode)
    await state.clear()
    await remember_screen(state, screen)
    return screen


async def remember_screen(state: FSMContext, screen: Screen) -> None:
    if screen.message_id is None:
        return
    await state.update_data(
        {
            SCREEN_CHAT_KEY: screen.chat_id,
            SCREEN_MESSAGE_KEY: screen.message_id,
        }
    )


async def screen_from_state(
    message: Message,
    container: Container,
    state: FSMContext,
) -> Screen:
    data = await state.get_data()
    chat_id = data.get(SCREEN_CHAT_KEY)
    message_id = data.get(SCREEN_MESSAGE_KEY)
    if not isinstance(chat_id, int):
        chat_id = message.chat.id
    if not isinstance(message_id, int):
        message_id = None
    return Screen(container.bot, chat_id, message_id)


async def show_state_screen(
    message: Message,
    container: Container,
    state: FSMContext,
    text: str,
    *,
    reply_markup: InlineKeyboardMarkup | None = None,
    parse_mode: str | None = "Markdown",
    disable_web_page_preview: bool = False,
) -> Screen:
    screen = await screen_from_state(message, container, state)
    await screen.show(
        text,
        reply_markup=reply_markup,
        parse_mode=parse_mode,
        disable_web_page_preview=disable_web_page_preview,
    )
    await remember_screen(state, screen)
    return screen
