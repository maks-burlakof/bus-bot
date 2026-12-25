from __future__ import annotations

import re
import zlib
from collections.abc import Callable
from functools import cache
from importlib import resources
from typing import Final

import structlog
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest

from bus_bot.ports.widgets import WidgetDelivery

logger = structlog.get_logger(__name__)

RAW_LIMIT: Final = 32_768
COMPRESSED_LIMIT: Final = 4_096
_PACKAGE: Final = "bus_bot.adapters.telegram"
_RESOURCE: Final = "templates/busbet.html"
_WIDGET_NOT_ALLOWED: Final = "INPUT_MEDIA_WIDGET_NOT_ALLOWED"
_TOKEN_PATTERN: Final = re.compile(r"\d{5,}:[A-Za-z0-9_-]{20,}")
_DETAIL_LIMIT: Final = 500


def load_busbet_html() -> str:
    return resources.files(_PACKAGE).joinpath(_RESOURCE).read_text(encoding="utf-8")


@cache
def busbet_html() -> str:
    return load_busbet_html()


def compressed_size(html: str) -> int:
    return len(zlib.compress(html.encode("utf-8"), 9))


def _safe_error_detail(error: BaseException) -> str:
    detail = " ".join(str(error).split())
    detail = _TOKEN_PATTERN.sub("<redacted>", detail)
    return detail[:_DETAIL_LIMIT]


class BusBetWidget:
    def __init__(
        self,
        bot: Bot,
        *,
        html_loader: Callable[[], str] = busbet_html,
    ) -> None:
        self._bot = bot
        self._html_loader = html_loader

    async def send(self, chat_id: int, *, disable_notification: bool = True) -> WidgetDelivery:
        try:
            html = self._html_loader()
            raw_bytes = len(html.encode("utf-8"))
            packed_bytes = compressed_size(html)
            if raw_bytes > RAW_LIMIT or packed_bytes > COMPRESSED_LIMIT:
                logger.warning(
                    "busbet.payload_too_large",
                    raw_bytes=raw_bytes,
                    compressed_bytes=packed_bytes,
                    raw_limit=RAW_LIMIT,
                    compressed_limit=COMPRESSED_LIMIT,
                )
                return WidgetDelivery.FAILED
            await self._bot.send_widget(
                chat_id=chat_id,
                html=html,
                disable_notification=disable_notification,
            )
        except Exception as error:
            detail = _safe_error_detail(error)
            if isinstance(error, TelegramBadRequest) and _WIDGET_NOT_ALLOWED in detail:
                logger.warning(
                    "busbet.widgets_disabled",
                    chat_id=chat_id,
                    error=type(error).__name__,
                    detail=detail,
                )
                return WidgetDelivery.UNAVAILABLE
            logger.warning(
                "busbet.send_failed",
                chat_id=chat_id,
                error=type(error).__name__,
                detail=detail,
            )
            return WidgetDelivery.FAILED
        return WidgetDelivery.SENT
