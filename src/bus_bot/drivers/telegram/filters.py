from __future__ import annotations

from typing import TYPE_CHECKING

from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, Message

from bus_bot.domain.models import TelegramProfile, UserRole
from bus_bot.drivers.telegram.keyboards import access_reply_keyboard
from bus_bot.drivers.telegram.texts import MessageCatalog

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container


class AdminFilter(BaseFilter):
    async def __call__(self, event: Message | CallbackQuery, container: Container) -> bool:
        if isinstance(event, Message):
            chat_id = event.chat.id
        else:
            chat_id = event.message.chat.id if event.message else event.from_user.id
        if chat_id == container.settings.admin_chat_id:
            return True
        if event.from_user is not None:
            user = await container.get_user(event.from_user.id)
            if user is not None and user.role is UserRole.ADMIN:
                return True
        if isinstance(event, Message):
            await container.bot.send_message(event.chat.id, container.catalog.get("no_rights"))
        else:
            await event.answer(container.catalog.get("no_rights"), show_alert=True)
        return False


class AllowedUserFilter(BaseFilter):
    def __init__(self, *, for_start: bool = False) -> None:
        self._for_start = for_start

    async def __call__(self, event: Message, container: Container) -> bool:
        user = event.from_user
        if user is None:
            return False
        if event.chat.id == container.settings.admin_chat_id or await container.is_user_active(user.id):
            return True
        stored = await container.get_user(user.id)
        if stored is not None and stored.role is UserRole.ADMIN:
            return True
        catalog: MessageCatalog = container.catalog
        if self._for_start:
            await container.bot.send_sticker(
                event.chat.id,
                catalog.get("start_anonymous_user_sticker"),
            )
            await container.bot.send_message(
                event.chat.id,
                catalog.get("start_anonymous_user") + catalog.get("access_prompt"),
                reply_markup=access_reply_keyboard(),
                disable_notification=True,
            )
        else:
            await container.bot.send_message(
                event.chat.id,
                catalog.get("not_allowed") + catalog.get("not_allowed_base"),
                reply_markup=access_reply_keyboard(),
                disable_notification=True,
            )
        return False


def profile_from_message(message: Message) -> TelegramProfile | None:
    user = message.from_user
    if user is None:
        return None
    return TelegramProfile(
        user_id=user.id,
        chat_id=message.chat.id,
        username=user.username,
        first_name=user.first_name,
        last_name=user.last_name,
        language_code=user.language_code,
    )


def profile_from_callback(callback: CallbackQuery) -> TelegramProfile:
    user = callback.from_user
    chat_id = callback.message.chat.id if callback.message else user.id
    return TelegramProfile(
        user_id=user.id,
        chat_id=chat_id,
        username=user.username,
        first_name=user.first_name,
        last_name=user.last_name,
        language_code=user.language_code,
    )
