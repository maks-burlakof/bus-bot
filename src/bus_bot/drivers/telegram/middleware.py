from __future__ import annotations

from time import perf_counter
from typing import Any

import structlog
from aiogram import BaseMiddleware
from aiogram.types import TelegramObject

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
