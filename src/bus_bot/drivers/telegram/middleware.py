from __future__ import annotations

from time import perf_counter
from typing import Any

import structlog
from aiogram import BaseMiddleware
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message, TelegramObject

from bus_bot.drivers.telegram.screen import reset_user_turn, start_user_turn

logger = structlog.get_logger(__name__)


class BannedUserMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Any,
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        container = data.get("container")
        if user is None or container is None:
            return await handler(event, data)
        if user.id == container.settings.admin_chat_id:
            return await handler(event, data)
        if await container.db.banned_users.get(user.id) is not None:
            logger.info("update.ignored_banned", user_id=user.id)
            return None
        return await handler(event, data)


class UserMessageCleanupMiddleware(BaseMiddleware):
    """Delete incoming user text in private chats and mark the reply turn.

    Telegram allows bots to delete incoming messages in private chats for 48
    hours. If deletion fails, the screen renderer is told to send a fresh
    message instead of editing the old one, keeping the bot message last.
    """

    async def __call__(
        self,
        handler: Any,
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if (
            not isinstance(event, Message)
            or event.chat.type != ChatType.PRIVATE
            or event.text is None
            or event.from_user is None
            or event.from_user.is_bot
        ):
            return await handler(event, data)
        container = data.get("container")
        if container is None:
            return await handler(event, data)
        deleted = False
        try:
            await container.bot.delete_message(event.chat.id, event.message_id)
        except TelegramAPIError as error:
            logger.debug(
                "user_message.delete_failed",
                user_id=event.from_user.id,
                error=type(error).__name__,
            )
        else:
            deleted = True
        token = start_user_turn(deleted=deleted)
        try:
            return await handler(event, data)
        finally:
            reset_user_turn(token)


class ContextMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Any,
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        update = data.get("event_update")
        user = data.get("event_from_user")
        chat = data.get("event_chat")
        update_id = getattr(update, "update_id", None)
        user_id = getattr(user, "id", None)
        chat_id = getattr(chat, "id", None)
        with structlog.contextvars.bound_contextvars(
            service="bot",
            update_id=update_id,
            user_id=user_id,
            chat_id=chat_id,
        ):
            started = perf_counter()
            try:
                return await handler(event, data)
            finally:
                logger.debug(
                    "update.handled",
                    event_type=type(event).__name__,
                    duration_ms=int((perf_counter() - started) * 1000),
                )
