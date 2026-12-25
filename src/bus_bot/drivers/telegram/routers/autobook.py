from __future__ import annotations

import contextlib
from html import escape
from typing import TYPE_CHECKING

import structlog
from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from bus_bot.domain.errors import AtlasAuthError, AtlasError, AtlasRateLimitError, InvalidInputError
from bus_bot.domain.models import AtlasAccountStatus, User
from bus_bot.drivers.telegram.callbacks import AtlasCB, AutoBookOrderCB
from bus_bot.drivers.telegram.helpers import (
    callback_chat_id,
    callback_message,
    ensure_active_callback,
    safe_edit_callback,
)
from bus_bot.drivers.telegram.keyboards import (
    autobook_menu_keyboard,
    more_back_keyboard,
)
from bus_bot.drivers.telegram.states import AtlasAuthStates, PassengerProfileStates
from bus_bot.use_cases.auto_book import AutoBookToggleResult, CancelAutoBookResult

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

logger = structlog.get_logger(__name__)
router = Router(name="autobook")


def _autobook_screen(
    user: User, account: object, profile: object, count: int, container: Container
) -> tuple[str, InlineKeyboardMarkup]:
    from bus_bot.domain.models import AtlasAccount, PassengerProfile

    account_text = "не привязан"
    if isinstance(account, AtlasAccount):
        if account.status is AtlasAccountStatus.ACTIVE:
            account_text = f"{escape(account.phone)} (активен)"
        else:
            account_text = f"{escape(account.phone)} (истёк — привяжи заново)"
    passenger_text = "не указан"
    if isinstance(profile, PassengerProfile):
        passenger_text = escape(f"{profile.first_name} {profile.last_name}")
    text = container.catalog.dynamic("autobook_status")(
        user.auto_book_enabled,
        account_text,
        passenger_text,
        count,
        user.auto_book_track_limit,
    )
    keyboard = autobook_menu_keyboard(linked=account is not None, passenger_set=profile is not None)
    return text, keyboard


async def show_autobook(target: Message | CallbackQuery, container: Container) -> None:
    user_id = target.from_user.id if target.from_user else 0
    user = await container.get_user(user_id)
    if user is None:
        return
    if not user.auto_book_enabled:
        text = container.catalog.get("autobook_unavailable")
        keyboard = more_back_keyboard()
        if isinstance(target, CallbackQuery):
            await safe_edit_callback(target, text, keyboard, parse_mode=None)
        else:
            await target.answer(text, reply_markup=keyboard)
        return
    account = await container.db.atlas_accounts.get(user_id)
    profile = await container.db.passenger_profiles.get(user_id)
    count = await container.db.tracks.count_active_auto_book(user_id)
    text, keyboard = _autobook_screen(user, account, profile, count, container)
    if isinstance(target, CallbackQuery):
        await safe_edit_callback(target, text, keyboard, parse_mode="HTML")
    else:
        await target.answer(text, reply_markup=keyboard, parse_mode="HTML")


async def _send_status(chat_id: int, user_id: int, container: Container) -> None:
    user = await container.get_user(user_id)
    if user is None:
        return
    account = await container.db.atlas_accounts.get(user_id)
    profile = await container.db.passenger_profiles.get(user_id)
    count = await container.db.tracks.count_active_auto_book(user_id)
    text, keyboard = _autobook_screen(user, account, profile, count, container)
    await container.bot.send_message(chat_id, text, reply_markup=keyboard, parse_mode="HTML")


async def _start_phone_input(
    chat_id: int,
    container: Container,
    state: FSMContext,
    *,
    pending_track_id: int | None = None,
) -> None:
    await state.set_state(AtlasAuthStates.waiting_phone)
    await state.update_data(pending_track_id=pending_track_id)
    await container.bot.send_message(chat_id, container.catalog.get("autobook_account_request"))


async def _start_passenger_input(
    chat_id: int,
    container: Container,
    state: FSMContext,
    *,
    pending_track_id: int | None = None,
) -> None:
    await state.set_state(PassengerProfileStates.waiting_first_name)
    await state.update_data(pending_track_id=pending_track_id)
    await container.bot.send_message(chat_id, container.catalog.get("autobook_passenger_first_name"))


async def _refresh_track_list(chat_id: int, user_id: int, container: Container) -> None:
    from bus_bot.drivers.telegram.routers.track import send_track_list

    await send_track_list(chat_id, user_id, container)


async def _enable_pending_track(chat_id: int, user_id: int, track_id: int, container: Container) -> None:
    outcome = await container.set_track_auto_book(user_id, track_id, True)
    if outcome.result in {AutoBookToggleResult.ENABLED, AutoBookToggleResult.ALREADY_ENABLED}:
        text = container.catalog.get("autobook_track_enabled")
    elif outcome.result is AutoBookToggleResult.LIMIT_EXCEEDED:
        text = container.catalog.dynamic("autobook_track_limit")(outcome.limit or 0)
    elif outcome.result is AutoBookToggleResult.NOT_ALLOWED:
        text = container.catalog.get("autobook_track_not_allowed")
    else:
        text = container.catalog.get("autobook_track_not_found")
    await container.bot.send_message(chat_id, text)
    if outcome.result in {AutoBookToggleResult.ENABLED, AutoBookToggleResult.ALREADY_ENABLED}:
        await _refresh_track_list(chat_id, user_id, container)


async def _after_auth_success(
    chat_id: int,
    user_id: int,
    pending_track_id: int | None,
    container: Container,
    state: FSMContext,
) -> None:
    if pending_track_id is not None:
        profile = await container.db.passenger_profiles.get(user_id)
        if profile is None:
            await container.bot.send_message(chat_id, container.catalog.get("autobook_need_passenger"))
            await _start_passenger_input(chat_id, container, state, pending_track_id=pending_track_id)
            return
        await _enable_pending_track(chat_id, user_id, pending_track_id, container)
        return
    await _send_status(chat_id, user_id, container)


async def handle_track_autobook(
    callback: CallbackQuery,
    track_id: int,
    container: Container,
    state: FSMContext,
) -> None:
    user_id = callback.from_user.id
    chat_id = callback_chat_id(callback)
    user = await container.get_user(user_id)
    if user is None:
        await callback.answer(container.catalog.get("no_records"))
        return
    if not user.auto_book_enabled:
        await callback.answer(container.catalog.get("autobook_unavailable"), show_alert=True)
        return
    track = await container.db.tracks.get_active(track_id, user_id)
    if track is None:
        await callback.answer(container.catalog.get("autobook_track_not_found"), show_alert=True)
        return
    if track.auto_book:
        outcome = await container.set_track_auto_book(user_id, track_id, False)
        await callback.answer(container.catalog.get("autobook_track_disabled"))
        if outcome.result in {AutoBookToggleResult.DISABLED, AutoBookToggleResult.ALREADY_DISABLED}:
            from bus_bot.drivers.telegram.routers.track import show_track

            await show_track(callback, container)
        return
    active = await container.db.tracks.count_active_auto_book(user_id)
    if active >= user.auto_book_track_limit:
        await callback.answer(
            container.catalog.dynamic("autobook_track_limit")(user.auto_book_track_limit),
            show_alert=True,
        )
        return
    account = await container.db.atlas_accounts.get(user_id)
    if account is None or account.status is not AtlasAccountStatus.ACTIVE:
        await callback.answer()
        await container.bot.send_message(chat_id, container.catalog.get("autobook_need_account"))
        await _start_phone_input(chat_id, container, state, pending_track_id=track_id)
        return
    profile = await container.db.passenger_profiles.get(user_id)
    if profile is None:
        await callback.answer()
        await container.bot.send_message(chat_id, container.catalog.get("autobook_need_passenger"))
        await _start_passenger_input(chat_id, container, state, pending_track_id=track_id)
        return
    outcome = await container.set_track_auto_book(user_id, track_id, True)
    if outcome.result is AutoBookToggleResult.ENABLED:
        await callback.answer(container.catalog.get("autobook_track_enabled"))
        from bus_bot.drivers.telegram.routers.track import show_track

        await show_track(callback, container)
    elif outcome.result is AutoBookToggleResult.LIMIT_EXCEEDED:
        await callback.answer(
            container.catalog.dynamic("autobook_track_limit")(outcome.limit or 0),
            show_alert=True,
        )
    elif outcome.result is AutoBookToggleResult.NOT_ALLOWED:
        await callback.answer(container.catalog.get("autobook_track_not_allowed"), show_alert=True)
    else:
        await callback.answer(container.catalog.get("no_records"))


@router.callback_query(AtlasCB.filter())
async def atlas_callback(
    callback: CallbackQuery,
    callback_data: AtlasCB,
    container: Container,
    state: FSMContext,
) -> None:
    if not await ensure_active_callback(callback, container):
        return
    chat_id = callback_chat_id(callback)
    if callback_data.action == "link":
        await callback.answer()
        await _start_phone_input(chat_id, container, state)
        return
    if callback_data.action == "passenger":
        await callback.answer()
        await _start_passenger_input(chat_id, container, state)
        return
    await callback.answer(container.catalog.get("no_records"))


@router.message(StateFilter(AtlasAuthStates.waiting_phone), F.text)
async def phone_handler(message: Message, state: FSMContext, container: Container) -> None:
    if message.from_user is None or not await container.is_user_active(message.from_user.id):
        return
    if (message.text or "").strip() == "/cancel":
        await state.clear()
        await message.answer(container.catalog.get("cancel"))
        return
    data = await state.get_data()
    pending = data.get("pending_track_id")
    try:
        outcome = await container.request_atlas_code(message.text or "")
    except InvalidInputError:
        await message.answer(container.catalog.get("autobook_phone_invalid"))
        return
    except AtlasRateLimitError as error:
        await message.answer(container.catalog.dynamic("autobook_rate_limited")(error.seconds))
        return
    except AtlasError:
        logger.warning("atlas.auth_code_failed", user_id=message.from_user.id)
        await message.answer(container.catalog.get("autobook_link_failed"))
        return
    except Exception:
        logger.exception("atlas.auth_code_failed", user_id=message.from_user.id)
        await message.answer(container.catalog.get("autobook_link_failed"))
        return
    await state.set_state(AtlasAuthStates.waiting_code)
    await state.update_data(
        phone=outcome.phone,
        code_length=outcome.code_length,
        pending_track_id=pending,
    )
    await message.answer(container.catalog.dynamic("autobook_code_sent")(outcome.phone, outcome.code_length))


@router.message(StateFilter(AtlasAuthStates.waiting_code), F.text)
async def code_handler(message: Message, state: FSMContext, container: Container) -> None:
    if message.from_user is None or not await container.is_user_active(message.from_user.id):
        return
    if (message.text or "").strip() == "/cancel":
        await state.clear()
        await message.answer(container.catalog.get("cancel"))
        return
    data = await state.get_data()
    phone = str(data.get("phone") or "")
    pending = data.get("pending_track_id")
    code_length = int(data.get("code_length") or 4)
    code = (message.text or "").strip().replace(" ", "")
    if not code.isdigit() or len(code) != code_length:
        await message.answer(container.catalog.get("autobook_code_invalid"))
        return
    try:
        account = await container.verify_atlas_code(message.from_user.id, phone, code)
    except AtlasAuthError:
        await message.answer(container.catalog.get("autobook_code_invalid"))
        return
    except AtlasError:
        logger.warning("atlas.auth_verify_failed", user_id=message.from_user.id)
        await message.answer(container.catalog.get("autobook_link_failed"))
        return
    except Exception:
        logger.exception("atlas.auth_verify_failed", user_id=message.from_user.id)
        await message.answer(container.catalog.get("autobook_link_failed"))
        return
    await state.clear()
    await message.answer(container.catalog.dynamic("autobook_linked")(account.phone))
    await _after_auth_success(
        message.chat.id,
        message.from_user.id,
        int(pending) if pending is not None else None,
        container,
        state,
    )


@router.message(StateFilter(PassengerProfileStates.waiting_first_name), F.text)
async def first_name_handler(message: Message, state: FSMContext, container: Container) -> None:
    if message.from_user is None or not await container.is_user_active(message.from_user.id):
        return
    if (message.text or "").strip() == "/cancel":
        await state.clear()
        await message.answer(container.catalog.get("cancel"))
        return
    first_name = (message.text or "").strip()
    if not first_name or len(first_name) > 64:
        await message.answer(container.catalog.get("autobook_passenger_invalid"))
        return
    await state.update_data(first_name=first_name)
    await state.set_state(PassengerProfileStates.waiting_last_name)
    await message.answer(container.catalog.get("autobook_passenger_last_name"))


@router.message(StateFilter(PassengerProfileStates.waiting_last_name), F.text)
async def last_name_handler(message: Message, state: FSMContext, container: Container) -> None:
    if message.from_user is None or not await container.is_user_active(message.from_user.id):
        return
    if (message.text or "").strip() == "/cancel":
        await state.clear()
        await message.answer(container.catalog.get("cancel"))
        return
    data = await state.get_data()
    first_name = str(data.get("first_name") or "")
    pending = data.get("pending_track_id")
    last_name = (message.text or "").strip()
    if not last_name or len(last_name) > 64:
        await message.answer(container.catalog.get("autobook_passenger_invalid"))
        return
    try:
        profile = await container.set_passenger_profile(message.from_user.id, first_name, last_name)
    except InvalidInputError:
        await message.answer(container.catalog.get("autobook_passenger_invalid"))
        return
    await state.clear()
    await message.answer(container.catalog.dynamic("autobook_passenger_saved")(profile.first_name, profile.last_name))
    if pending is not None:
        account = await container.db.atlas_accounts.get(message.from_user.id)
        if account is None or account.status is not AtlasAccountStatus.ACTIVE:
            await message.answer(container.catalog.get("autobook_need_account"))
            await _start_phone_input(
                message.chat.id,
                container,
                state,
                pending_track_id=int(pending),
            )
            return
        await _enable_pending_track(
            message.chat.id,
            message.from_user.id,
            int(pending),
            container,
        )
        return
    await _send_status(message.chat.id, message.from_user.id, container)


@router.callback_query(AutoBookOrderCB.filter())
async def order_callback(
    callback: CallbackQuery,
    callback_data: AutoBookOrderCB,
    container: Container,
) -> None:
    if not await ensure_active_callback(callback, container):
        return
    if callback_data.action != "cancel":
        await callback.answer()
        return
    try:
        outcome = await container.cancel_auto_book_order(callback_data.order_id, callback.from_user.id)
    except AtlasError:
        logger.warning(
            "autobook.cancel_failed",
            user_id=callback.from_user.id,
            order_id=callback_data.order_id,
        )
        await callback.answer(container.catalog.get("autobook_cancel_failed"), show_alert=True)
        return
    if outcome.result is CancelAutoBookResult.CANCELLED:
        await callback.answer(container.catalog.get("autobook_cancel_success"))
        message = callback_message(callback)
        if message is not None:
            with contextlib.suppress(Exception):
                await message.edit_text(
                    (message.text or "") + container.catalog.get("autobook_cancelled_suffix"),
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[]),
                )
        return
    if outcome.result is CancelAutoBookResult.NOT_FOUND:
        await callback.answer(container.catalog.get("autobook_cancel_not_found"), show_alert=True)
        return
    await callback.answer(container.catalog.get("autobook_cancel_not_booked"), show_alert=True)
