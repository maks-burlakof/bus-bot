from datetime import date
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest

from bus_bot.domain.models import AutoBookOrder, TrackedRide, User
from bus_bot.drivers.telegram.formatters import (
    format_auto_book_disabled_before_departure,
    format_auto_book_failure,
    format_auto_book_progress,
    format_auto_book_success,
    format_departure_reminder,
    format_notify_notification,
    format_track_notification,
)
from bus_bot.drivers.telegram.keyboards import (
    access_request_keyboard,
    auto_book_disabled_keyboard,
    auto_book_success_keyboard,
    buy_ticket_reminder_keyboard,
    departure_reminder_keyboard,
)
from bus_bot.drivers.telegram.texts import MessageCatalog
from bus_bot.ports.notifier import DeliveryResult


class AiogramNotifier:
    def __init__(
        self,
        bot: Bot,
        catalog: MessageCatalog,
        *,
        admin_chat_id: int,
        logger: Any,
    ) -> None:
        self._bot = bot
        self._catalog = catalog
        self._admin_chat_id = admin_chat_id
        self._logger = logger

    async def _send(self, chat_id: int, text: str, **kwargs: Any) -> DeliveryResult:
        try:
            message = await self._bot.send_message(chat_id, text, **kwargs)
        except TelegramAPIError as error:
            self._logger.warning(
                "notification.failed",
                chat_id=chat_id,
                error=type(error).__name__,
            )
            return DeliveryResult(ok=False, error=str(error))
        return DeliveryResult(ok=True, message_id=getattr(message, "message_id", None))

    async def _edit(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        **kwargs: Any,
    ) -> DeliveryResult:
        try:
            await self._bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=text,
                **kwargs,
            )
        except TelegramBadRequest as error:
            if "message is not modified" in str(error).lower():
                return DeliveryResult(ok=True, message_id=message_id)
            self._logger.warning(
                "notification.edit_failed",
                chat_id=chat_id,
                message_id=message_id,
                error=type(error).__name__,
            )
            return DeliveryResult(ok=False, error=str(error))
        except TelegramAPIError as error:
            self._logger.warning(
                "notification.edit_failed",
                chat_id=chat_id,
                message_id=message_id,
                error=type(error).__name__,
            )
            return DeliveryResult(ok=False, error=str(error))
        return DeliveryResult(ok=True, message_id=message_id)

    async def _send_or_edit(
        self,
        chat_id: int,
        text: str,
        *,
        message_id: int | None = None,
        **kwargs: Any,
    ) -> DeliveryResult:
        if message_id is not None:
            edited = await self._edit(chat_id, message_id, text, **kwargs)
            if edited.ok:
                return edited
        return await self._send(chat_id, text, **kwargs)

    async def send_notify_available(self, user: User, travel_date: date) -> DeliveryResult:
        return await self._send(
            user.chat_id,
            format_notify_notification(travel_date),
            parse_mode="Markdown",
        )

    async def send_seats_available(
        self,
        user: User,
        track: TrackedRide,
        ticket_url: str,
        *,
        auto_book: bool = False,
        retry: bool = False,
    ) -> DeliveryResult:
        return await self._send(
            user.chat_id,
            format_track_notification(track, auto_book=auto_book, retry=retry),
            parse_mode="Markdown",
            reply_markup=buy_ticket_reminder_keyboard(
                ticket_url,
                track_id=None if auto_book else track.id,
            ),
        )

    async def send_auto_book_disabled_before_departure(
        self,
        user: User,
        track: TrackedRide,
    ) -> DeliveryResult:
        return await self._send(
            user.chat_id,
            format_auto_book_disabled_before_departure(track),
            parse_mode="HTML",
            reply_markup=auto_book_disabled_keyboard(track.id),
        )

    async def send_auto_book_progress(
        self,
        user: User,
        track: TrackedRide,
        elapsed_seconds: int = 0,
    ) -> DeliveryResult:
        return await self._send(
            user.chat_id,
            format_auto_book_progress(track, elapsed_seconds),
            parse_mode="HTML",
        )

    async def update_auto_book_progress(
        self,
        user: User,
        message_id: int,
        track: TrackedRide,
        elapsed_seconds: int,
    ) -> DeliveryResult:
        return await self._edit(
            user.chat_id,
            message_id,
            format_auto_book_progress(track, elapsed_seconds),
            parse_mode="HTML",
        )

    async def send_auto_book_failure(
        self,
        user: User,
        track: TrackedRide,
        error: str,
        *,
        message_id: int | None = None,
    ) -> DeliveryResult:
        return await self._send_or_edit(
            user.chat_id,
            format_auto_book_failure(track, error),
            message_id=message_id,
            parse_mode="HTML",
        )

    async def send_auto_book_success(
        self,
        user: User,
        order: AutoBookOrder,
        order_url: str,
        *,
        message_id: int | None = None,
    ) -> DeliveryResult:
        return await self._send_or_edit(
            user.chat_id,
            format_auto_book_success(order),
            message_id=message_id,
            parse_mode="HTML",
            reply_markup=auto_book_success_keyboard(order.id, order_url, track_id=order.track_id),
        )

    async def send_departure_reminder(
        self,
        user: User,
        order: AutoBookOrder,
        order_url: str,
    ) -> DeliveryResult:
        return await self._send(
            user.chat_id,
            format_departure_reminder(order),
            parse_mode="HTML",
            reply_markup=departure_reminder_keyboard(order_url),
        )

    async def send_announcement(self, user: User, text: str) -> DeliveryResult:
        return await self._send(
            user.chat_id,
            self._catalog.get("announcement_users") % text,
            parse_mode="Markdown",
        )

    async def send_feedback_to_admin(self, user: User, text: str) -> DeliveryResult:
        message = "#info:" + self._catalog.get("feedback_admin") % (user.display_name, text)
        return await self._send(self._admin_chat_id, message)

    async def send_access_request(self, user: User, request_id: int) -> DeliveryResult:
        username = f"@{user.username}" if user.username else "—"
        message = self._catalog.get("access_admin_request") % (
            user.display_name,
            user.user_id,
            username,
        )
        return await self._send(
            self._admin_chat_id,
            message,
            reply_markup=access_request_keyboard(request_id),
        )

    async def send_admin_message(self, text: str) -> DeliveryResult:
        return await self._send(self._admin_chat_id, text)
