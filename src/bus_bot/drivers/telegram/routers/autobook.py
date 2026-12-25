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
from bus_bot.domain.models import AtlasAccount, AtlasAccountStatus, PassengerProfile, User
from bus_bot.drivers.telegram.callbacks import AtlasCB, AutoBookOrderCB
from bus_bot.drivers.telegram.helpers import (
    callback_chat_id,
    callback_message,
    ensure_active_callback,
    safe_edit_callback,
)
from bus_bot.drivers.telegram.keyboards import (
    autobook_cancel_keyboard,
    autobook_code_keyboard,
    autobook_done_keyboard,
    autobook_menu_keyboard,
    autobook_setup_keyboard,
    more_back_keyboard,
)
from bus_bot.drivers.telegram.states import AtlasAuthStates, PassengerProfileStates
from bus_bot.use_cases.auto_book import (
    AutoBookToggleOutcome,
    AutoBookToggleResult,
    CancelAutoBookResult,
)

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

logger = structlog.get_logger(__name__)
router = Router(name="autobook")


def _toggle_message(outcome: AutoBookToggleOutcome, container: Container) -> str:
    if outcome.result in {AutoBookToggleResult.ENABLED, AutoBookToggleResult.ALREADY_ENABLED}:
        return container.catalog.get("autobook_track_enabled")
    if outcome.result is AutoBookToggleResult.LIMIT_EXCEEDED:
        return container.catalog.dynamic("autobook_track_limit")(outcome.limit or 0)
    if outcome.result is AutoBookToggleResult.NOT_ALLOWED:
        return container.catalog.get("autobook_track_not_allowed")
    if outcome.result is AutoBookToggleResult.NEEDS_ACCOUNT:
        return container.catalog.get("autobook_need_account")
    if outcome.result is AutoBookToggleResult.NEEDS_PROFILE:
        return container.catalog.get("autobook_need_passenger")
    return container.catalog.get("autobook_track_not_found")


def _account_ready(account: AtlasAccount | None) -> bool:
    return account is not None and account.status is AtlasAccountStatus.ACTIVE


def _autobook_screen(
    user: User,
    account: AtlasAccount | None,
    profile: PassengerProfile | None,
    count: int,
    container: Container,
) -> tuple[str, InlineKeyboardMarkup]:
    ready = _account_ready(account)
    if account is not None and ready and profile is not None:
        text = container.catalog.dynamic("autobook_status")(
            escape(account.phone),
            escape(f"{profile.first_name} {profile.last_name}"),
            count,
            user.auto_book_track_limit,
        )
        return text, autobook_menu_keyboard(linked=True, passenger_set=True)

    if account is not None and ready:
        account_line = f"✅ Аккаунт Atlasbus — {escape(account.phone)}"
    elif account is not None:
        account_line = "⚠️ Аккаунт Atlasbus — сессия истекла, привяжи заново"
    else:
        account_line = "▫️ Аккаунт Atlasbus — ещё не привязан"
    passenger_line = (
        f"✅ Пассажир — {escape(profile.first_name)} {escape(profile.last_name)}"
        if profile is not None
        else "▫️ Пассажир — ещё не указан"
    )
    text = container.catalog.dynamic("autobook_setup")(account_line, passenger_line)
    keyboard = autobook_setup_keyboard(
        linked=ready,
        passenger_set=profile is not None,
        expired=account is not None and not ready,
    )
    return text, keyboard


async def show_autobook(target: Message | CallbackQuery, container: Container) -> None:
    user_id = target.from_user.id if target.from_user else 0
    overview = await container.autobook_overview(user_id)
    if overview is None:
        return
    user = overview.user
    if not user.auto_book_enabled:
        text = container.catalog.get("autobook_unavailable")
        keyboard = more_back_keyboard()
        if isinstance(target, CallbackQuery):
            await safe_edit_callback(target, text, keyboard, parse_mode=None)
        else:
            await target.answer(text, reply_markup=keyboard)
        return
    text, keyboard = _autobook_screen(
        user,
        overview.account,
        overview.profile,
        overview.active_tracks,
        container,
    )
    if isinstance(target, CallbackQuery):
        await safe_edit_callback(target, text, keyboard, parse_mode="HTML")
    else:
        await target.answer(text, reply_markup=keyboard, parse_mode="HTML")


async def _send_status(chat_id: int, user_id: int, container: Container) -> None:
    overview = await container.autobook_overview(user_id)
    if overview is None:
        return
    text, keyboard = _autobook_screen(
        overview.user,
        overview.account,
        overview.profile,
        overview.active_tracks,
        container,
    )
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
    await container.bot.send_message(
        chat_id,
        container.catalog.dynamic("autobook_phone_request")(pending_track_id is not None),
        reply_markup=autobook_cancel_keyboard(),
        parse_mode="HTML",
    )


async def _start_passenger_input(
    chat_id: int,
    container: Container,
    state: FSMContext,
    *,
    pending_track_id: int | None = None,
) -> None:
    await state.set_state(PassengerProfileStates.waiting_name)
    await state.update_data(pending_track_id=pending_track_id)
    await container.bot.send_message(
        chat_id,
        container.catalog.dynamic("autobook_passenger_request")(pending_track_id is not None),
        reply_markup=autobook_cancel_keyboard(),
        parse_mode="HTML",
    )


async def _send_done(chat_id: int, user_id: int, container: Container) -> None:
    overview = await container.autobook_overview(user_id)
    if overview is None or overview.account is None or overview.profile is None:
        await _send_status(chat_id, user_id, container)
        return
    text = container.catalog.dynamic("autobook_done")(
        escape(overview.account.phone),
        escape(f"{overview.profile.first_name} {overview.profile.last_name}"),
    )
    await container.bot.send_message(
        chat_id,
        text,
        reply_markup=autobook_done_keyboard(),
        parse_mode="HTML",
    )


async def _refresh_track_list(chat_id: int, user_id: int, container: Container) -> None:
    from bus_bot.drivers.telegram.routers.track import send_track_list

    await send_track_list(chat_id, user_id, container)


async def _enable_pending_track(
    chat_id: int,
    user_id: int,
    track_id: int,
    container: Container,
    state: FSMContext,
) -> None:
    outcome = await container.set_track_auto_book(user_id, track_id, True)
    if outcome.result is AutoBookToggleResult.NEEDS_ACCOUNT:
        await _start_phone_input(chat_id, container, state, pending_track_id=track_id)
        return
    if outcome.result is AutoBookToggleResult.NEEDS_PROFILE:
        await _start_passenger_input(chat_id, container, state, pending_track_id=track_id)
        return
    await container.bot.send_message(chat_id, _toggle_message(outcome, container))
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
        await _enable_pending_track(chat_id, user_id, pending_track_id, container, state)
        return
    overview = await container.autobook_overview(user_id)
    if overview is not None and overview.profile is None:
        await _start_passenger_input(chat_id, container, state)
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
    views = await container.list_tracks(user_id)
    track = next((view.ride for view in views if view.ride.id == track_id), None)
    if track is None:
        await callback.answer(container.catalog.get("autobook_track_not_found"), show_alert=True)
        return
    outcome = await container.set_track_auto_book(user_id, track_id, not track.auto_book)
    if outcome.result in {AutoBookToggleResult.DISABLED, AutoBookToggleResult.ALREADY_DISABLED}:
        await callback.answer(container.catalog.get("autobook_track_disabled"))
        from bus_bot.drivers.telegram.routers.track import show_track

        await show_track(callback, container)
        return
    if outcome.result is AutoBookToggleResult.NEEDS_ACCOUNT:
        await callback.answer()
        await _start_phone_input(chat_id, container, state, pending_track_id=track_id)
        return
    if outcome.result is AutoBookToggleResult.NEEDS_PROFILE:
        await callback.answer()
        await _start_passenger_input(chat_id, container, state, pending_track_id=track_id)
        return
    if outcome.result in {AutoBookToggleResult.ENABLED, AutoBookToggleResult.ALREADY_ENABLED}:
        await callback.answer(_toggle_message(outcome, container))
        if outcome.result is AutoBookToggleResult.ENABLED:
            from bus_bot.drivers.telegram.routers.track import show_track

            await show_track(callback, container)
        return
    await callback.answer(_toggle_message(outcome, container), show_alert=True)


async def _handle_code_resend(callback: CallbackQuery, container: Container, state: FSMContext) -> None:
    data = await state.get_data()
    phone = str(data.get("phone") or "")
    if not phone:
        await callback.answer(container.catalog.get("no_records"), show_alert=True)
        return
    try:
        requested = await container.request_atlas_code(phone)
    except AtlasRateLimitError as error:
        await callback.answer(
            container.catalog.dynamic("autobook_rate_limited")(error.seconds),
            show_alert=True,
        )
        return
    except AtlasError, InvalidInputError:
        await callback.answer(container.catalog.get("autobook_link_failed"), show_alert=True)
        return
    await state.update_data(
        code_length=requested.code_length,
        next_message=requested.next_message,
    )
    await callback.answer(container.catalog.get("autobook_code_resent"))
    await safe_edit_callback(
        callback,
        container.catalog.dynamic("autobook_code_sent")(
            requested.phone,
            requested.code_length,
            requested.next_message,
        ),
        autobook_code_keyboard(),
        parse_mode="HTML",
    )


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
    action = callback_data.action
    if action == "link":
        await callback.answer()
        await _start_phone_input(chat_id, container, state)
        return
    if action == "passenger":
        await callback.answer()
        await _start_passenger_input(chat_id, container, state)
        return
    if action == "setup":
        overview = await container.autobook_overview(callback.from_user.id)
        if overview is None:
            await callback.answer(container.catalog.get("no_records"))
            return
        if not overview.user.auto_book_enabled:
            await callback.answer()
            await show_autobook(callback, container)
            return
        if not _account_ready(overview.account):
            await callback.answer()
            await _start_phone_input(chat_id, container, state)
            return
        if overview.profile is None:
            await callback.answer()
            await _start_passenger_input(chat_id, container, state)
            return
        await callback.answer()
        await show_autobook(callback, container)
        return
    if action == "cancel":
        await state.clear()
        await callback.answer(container.catalog.get("autobook_setup_cancelled"))
        await show_autobook(callback, container)
        return
    if action == "resend":
        await _handle_code_resend(callback, container, state)
        return
    await callback.answer(container.catalog.get("no_records"))


@router.message(StateFilter(AtlasAuthStates.waiting_phone), F.text)
async def phone_handler(message: Message, state: FSMContext, container: Container) -> None:
    if message.from_user is None or not await container.is_user_active(message.from_user.id):
        return
    if (message.text or "").strip() == "/cancel":
        await state.clear()
        await message.answer(container.catalog.get("autobook_cancelled"))
        return
    data = await state.get_data()
    pending = data.get("pending_track_id")
    try:
        outcome = await container.request_atlas_code(message.text or "")
    except InvalidInputError:
        await message.answer(
            container.catalog.get("autobook_phone_invalid"),
            reply_markup=autobook_cancel_keyboard(),
        )
        return
    except AtlasRateLimitError as error:
        await message.answer(
            container.catalog.dynamic("autobook_rate_limited")(error.seconds),
            reply_markup=autobook_cancel_keyboard(),
        )
        return
    except AtlasError:
        logger.warning("atlas.auth_code_failed", user_id=message.from_user.id)
        await message.answer(
            container.catalog.get("autobook_link_failed"),
            reply_markup=autobook_cancel_keyboard(),
        )
        return
    except Exception:
        logger.exception("atlas.auth_code_failed", user_id=message.from_user.id)
        await message.answer(
            container.catalog.get("autobook_link_failed"),
            reply_markup=autobook_cancel_keyboard(),
        )
        return
    await state.set_state(AtlasAuthStates.waiting_code)
    await state.update_data(
        phone=outcome.phone,
        code_length=outcome.code_length,
        next_message=outcome.next_message,
        pending_track_id=pending,
    )
    await message.answer(
        container.catalog.dynamic("autobook_code_sent")(
            outcome.phone,
            outcome.code_length,
            outcome.next_message,
        ),
        reply_markup=autobook_code_keyboard(),
        parse_mode="HTML",
    )


@router.message(StateFilter(AtlasAuthStates.waiting_code), F.text)
async def code_handler(message: Message, state: FSMContext, container: Container) -> None:
    if message.from_user is None or not await container.is_user_active(message.from_user.id):
        return
    text = (message.text or "").strip()
    if text == "/cancel":
        await state.clear()
        await message.answer(container.catalog.get("autobook_cancelled"))
        return
    data = await state.get_data()
    phone = str(data.get("phone") or "")
    pending = data.get("pending_track_id")
    if text.lower() == "/resend":
        try:
            requested = await container.request_atlas_code(phone)
        except AtlasRateLimitError as error:
            await message.answer(
                container.catalog.dynamic("autobook_rate_limited")(error.seconds),
                reply_markup=autobook_code_keyboard(),
            )
            return
        except AtlasError, InvalidInputError:
            await message.answer(
                container.catalog.get("autobook_link_failed"),
                reply_markup=autobook_code_keyboard(),
            )
            return
        await state.update_data(
            code_length=requested.code_length,
            next_message=requested.next_message,
        )
        await message.answer(
            container.catalog.dynamic("autobook_code_sent")(
                requested.phone,
                requested.code_length,
                requested.next_message,
            ),
            reply_markup=autobook_code_keyboard(),
            parse_mode="HTML",
        )
        return
    code_length = int(data.get("code_length") or 4)
    code = text.replace(" ", "")
    if not code.isdigit() or len(code) != code_length:
        await message.answer(
            container.catalog.get("autobook_code_invalid"),
            reply_markup=autobook_code_keyboard(),
        )
        return
    try:
        account = await container.verify_atlas_code(message.from_user.id, phone, code)
    except AtlasAuthError:
        await message.answer(
            container.catalog.get("autobook_code_invalid"),
            reply_markup=autobook_code_keyboard(),
        )
        return
    except AtlasError:
        logger.warning("atlas.auth_verify_failed", user_id=message.from_user.id)
        await message.answer(
            container.catalog.get("autobook_link_failed"),
            reply_markup=autobook_code_keyboard(),
        )
        return
    except Exception:
        logger.exception("atlas.auth_verify_failed", user_id=message.from_user.id)
        await message.answer(
            container.catalog.get("autobook_link_failed"),
            reply_markup=autobook_code_keyboard(),
        )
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


@router.message(StateFilter(PassengerProfileStates.waiting_name), F.text)
async def passenger_name_handler(message: Message, state: FSMContext, container: Container) -> None:
    if message.from_user is None or not await container.is_user_active(message.from_user.id):
        return
    text = (message.text or "").strip()
    if text == "/cancel":
        await state.clear()
        await message.answer(container.catalog.get("autobook_cancelled"))
        return
    data = await state.get_data()
    pending = data.get("pending_track_id")
    parts = text.split()
    if len(parts) < 2:
        await message.answer(
            container.catalog.get("autobook_passenger_invalid"),
            reply_markup=autobook_cancel_keyboard(),
        )
        return
    first_name = parts[0]
    last_name = " ".join(parts[1:])
    if len(first_name) > 64 or len(last_name) > 64:
        await message.answer(
            container.catalog.get("autobook_passenger_invalid"),
            reply_markup=autobook_cancel_keyboard(),
        )
        return
    try:
        profile = await container.set_passenger_profile(message.from_user.id, first_name, last_name)
    except InvalidInputError:
        await message.answer(
            container.catalog.get("autobook_passenger_invalid"),
            reply_markup=autobook_cancel_keyboard(),
        )
        return
    await state.clear()
    await message.answer(container.catalog.dynamic("autobook_passenger_saved")(profile.first_name, profile.last_name))
    if pending is not None:
        await _enable_pending_track(
            message.chat.id,
            message.from_user.id,
            int(pending),
            container,
            state,
        )
        return
    await _send_done(message.chat.id, message.from_user.id, container)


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
