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
    ensure_active_callback,
    format_track_list,
)
from bus_bot.drivers.telegram.keyboards import (
    autobook_cancel_keyboard,
    autobook_code_keyboard,
    autobook_done_keyboard,
    autobook_menu_keyboard,
    autobook_setup_keyboard,
    back_keyboard,
    track_keyboard,
)
from bus_bot.drivers.telegram.screen import (
    Screen,
    callback_message,
    remember_screen,
    screen_for,
    screen_from_state,
    show_screen,
    show_state_screen,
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
        await show_screen(
            target,
            container,
            container.catalog.get("autobook_unavailable"),
            reply_markup=back_keyboard("menu"),
            parse_mode=None,
        )
        return
    text, keyboard = _autobook_screen(
        user,
        overview.account,
        overview.profile,
        overview.active_tracks,
        container,
    )
    await show_screen(target, container, text, reply_markup=keyboard, parse_mode="HTML")


async def _show_phone_input(
    screen: Screen,
    container: Container,
    state: FSMContext,
    *,
    pending_track_id: int | None = None,
    header: str | None = None,
) -> None:
    text = container.catalog.dynamic("autobook_phone_request")(pending_track_id is not None)
    if header:
        text = header + "\n\n" + text
    await screen.show(
        text,
        reply_markup=autobook_cancel_keyboard(),
        parse_mode="HTML",
    )
    await state.clear()
    await state.set_state(AtlasAuthStates.waiting_phone)
    await state.update_data(pending_track_id=pending_track_id)
    await remember_screen(state, screen)


async def _show_passenger_input(
    screen: Screen,
    container: Container,
    state: FSMContext,
    *,
    pending_track_id: int | None = None,
    header: str | None = None,
) -> None:
    text = container.catalog.dynamic("autobook_passenger_request")(pending_track_id is not None)
    if header:
        text = header + "\n\n" + text
    await screen.show(
        text,
        reply_markup=autobook_cancel_keyboard(),
        parse_mode="HTML",
    )
    await state.clear()
    await state.set_state(PassengerProfileStates.waiting_name)
    await state.update_data(pending_track_id=pending_track_id)
    await remember_screen(state, screen)


async def _show_code_sent(
    screen: Screen,
    container: Container,
    state: FSMContext,
    *,
    phone: str,
    code_length: int,
    next_message: int,
    pending_track_id: int | None,
) -> None:
    text = container.catalog.dynamic("autobook_code_sent")(
        phone,
        code_length,
        next_message,
    )
    await screen.show(text, reply_markup=autobook_code_keyboard(), parse_mode="HTML")
    await state.set_state(AtlasAuthStates.waiting_code)
    await state.update_data(
        phone=phone,
        code_length=code_length,
        next_message=next_message,
        pending_track_id=pending_track_id,
    )
    await remember_screen(state, screen)


async def _show_done(
    screen: Screen,
    container: Container,
    user_id: int,
    *,
    header: str | None = None,
) -> None:
    overview = await container.autobook_overview(user_id)
    if overview is None or overview.account is None or overview.profile is None:
        await _show_autobook_status(screen, container, user_id)
        return
    text = container.catalog.dynamic("autobook_done")(
        escape(overview.account.phone),
        escape(f"{overview.profile.first_name} {overview.profile.last_name}"),
    )
    if header:
        text = header + "\n\n" + text
    await screen.show(text, reply_markup=autobook_done_keyboard(), parse_mode="HTML")


async def _show_autobook_status(screen: Screen, container: Container, user_id: int) -> None:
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
    await screen.show(text, reply_markup=keyboard, parse_mode="HTML")


async def _enable_pending_track(
    screen: Screen,
    container: Container,
    state: FSMContext,
    user_id: int,
    track_id: int,
) -> None:
    outcome = await container.set_track_auto_book(user_id, track_id, True)
    if outcome.result is AutoBookToggleResult.NEEDS_ACCOUNT:
        await _show_phone_input(screen, container, state, pending_track_id=track_id)
        return
    if outcome.result is AutoBookToggleResult.NEEDS_PROFILE:
        await _show_passenger_input(screen, container, state, pending_track_id=track_id)
        return
    notice = _toggle_message(outcome, container)
    if outcome.result in {AutoBookToggleResult.ENABLED, AutoBookToggleResult.ALREADY_ENABLED}:
        views = await container.list_tracks(user_id)
        if views:
            await screen.show(
                notice + "\n\n" + format_track_list(views, container.catalog),
                reply_markup=track_keyboard(views),
                parse_mode="Markdown",
            )
            return
    await screen.show(notice, reply_markup=back_keyboard("track"), parse_mode=None)


async def _after_auth_success(
    screen: Screen,
    container: Container,
    state: FSMContext,
    user_id: int,
    pending_track_id: int | None,
    *,
    header: str | None,
) -> None:
    if pending_track_id is not None:
        await _enable_pending_track(screen, container, state, user_id, pending_track_id)
        return
    overview = await container.autobook_overview(user_id)
    if overview is not None and overview.profile is None:
        await _show_passenger_input(screen, container, state, header=header)
        return
    if overview is not None:
        text, keyboard = _autobook_screen(
            overview.user,
            overview.account,
            overview.profile,
            overview.active_tracks,
            container,
        )
        if header:
            text = header + "\n\n" + text
        await screen.show(text, reply_markup=keyboard, parse_mode="HTML")
        return
    await screen.show(
        container.catalog.get("no_records"),
        reply_markup=back_keyboard("menu"),
        parse_mode=None,
    )


async def handle_track_autobook(
    callback: CallbackQuery,
    track_id: int,
    container: Container,
    state: FSMContext,
) -> None:
    user_id = callback.from_user.id
    views = await container.list_tracks(user_id)
    track = next((view.ride for view in views if view.ride.id == track_id), None)
    if track is None:
        await callback.answer(container.catalog.get("autobook_track_not_found"), show_alert=True)
        return
    screen = screen_for(callback, container)
    outcome = await container.set_track_auto_book(user_id, track_id, not track.auto_book)
    if outcome.result in {AutoBookToggleResult.DISABLED, AutoBookToggleResult.ALREADY_DISABLED}:
        await callback.answer(container.catalog.get("autobook_track_disabled"))
        from bus_bot.drivers.telegram.routers.track import show_track

        await show_track(callback, container)
        return
    if outcome.result is AutoBookToggleResult.NEEDS_ACCOUNT:
        await callback.answer()
        await _show_phone_input(screen, container, state, pending_track_id=track_id)
        return
    if outcome.result is AutoBookToggleResult.NEEDS_PROFILE:
        await callback.answer()
        await _show_passenger_input(screen, container, state, pending_track_id=track_id)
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
    await callback.answer(container.catalog.get("autobook_code_resent"))
    pending = data.get("pending_track_id")
    screen = screen_for(callback, container)
    await _show_code_sent(
        screen,
        container,
        state,
        phone=requested.phone,
        code_length=requested.code_length,
        next_message=requested.next_message,
        pending_track_id=int(pending) if pending is not None else None,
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
    action = callback_data.action
    if action == "link":
        await callback.answer()
        screen = screen_for(callback, container)
        await _show_phone_input(screen, container, state)
        return
    if action == "passenger":
        await callback.answer()
        screen = screen_for(callback, container)
        await _show_passenger_input(screen, container, state)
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
            screen = screen_for(callback, container)
            await _show_phone_input(screen, container, state)
            return
        if overview.profile is None:
            await callback.answer()
            screen = screen_for(callback, container)
            await _show_passenger_input(screen, container, state)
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
    screen = await screen_from_state(message, container, state)
    if (message.text or "").strip() == "/cancel":
        await state.clear()
        await screen.show(
            container.catalog.get("autobook_cancelled"),
            reply_markup=back_keyboard("menu"),
            parse_mode=None,
        )
        return
    data = await state.get_data()
    pending = data.get("pending_track_id")
    try:
        outcome = await container.request_atlas_code(message.text or "")
    except InvalidInputError:
        await show_state_screen(
            message,
            container,
            state,
            container.catalog.get("autobook_phone_invalid"),
            reply_markup=autobook_cancel_keyboard(),
            parse_mode=None,
        )
        return
    except AtlasRateLimitError as error:
        await show_state_screen(
            message,
            container,
            state,
            container.catalog.dynamic("autobook_rate_limited")(error.seconds),
            reply_markup=autobook_cancel_keyboard(),
            parse_mode=None,
        )
        return
    except AtlasError:
        logger.warning("atlas.auth_code_failed", user_id=message.from_user.id)
        await show_state_screen(
            message,
            container,
            state,
            container.catalog.get("autobook_link_failed"),
            reply_markup=autobook_cancel_keyboard(),
            parse_mode=None,
        )
        return
    except Exception:
        logger.exception("atlas.auth_code_failed", user_id=message.from_user.id)
        await show_state_screen(
            message,
            container,
            state,
            container.catalog.get("autobook_link_failed"),
            reply_markup=autobook_cancel_keyboard(),
            parse_mode=None,
        )
        return
    await _show_code_sent(
        screen,
        container,
        state,
        phone=outcome.phone,
        code_length=outcome.code_length,
        next_message=outcome.next_message,
        pending_track_id=int(pending) if pending is not None else None,
    )


@router.message(StateFilter(AtlasAuthStates.waiting_code), F.text)
async def code_handler(message: Message, state: FSMContext, container: Container) -> None:
    if message.from_user is None or not await container.is_user_active(message.from_user.id):
        return
    text = (message.text or "").strip()
    screen = await screen_from_state(message, container, state)
    if text == "/cancel":
        await state.clear()
        await screen.show(
            container.catalog.get("autobook_cancelled"),
            reply_markup=back_keyboard("menu"),
            parse_mode=None,
        )
        return
    data = await state.get_data()
    phone = str(data.get("phone") or "")
    pending = data.get("pending_track_id")
    if text.lower() == "/resend":
        try:
            requested = await container.request_atlas_code(phone)
        except AtlasRateLimitError as error:
            await show_state_screen(
                message,
                container,
                state,
                container.catalog.dynamic("autobook_rate_limited")(error.seconds),
                reply_markup=autobook_code_keyboard(),
                parse_mode=None,
            )
            return
        except AtlasError, InvalidInputError:
            await show_state_screen(
                message,
                container,
                state,
                container.catalog.get("autobook_link_failed"),
                reply_markup=autobook_code_keyboard(),
                parse_mode=None,
            )
            return
        await _show_code_sent(
            screen,
            container,
            state,
            phone=requested.phone,
            code_length=requested.code_length,
            next_message=requested.next_message,
            pending_track_id=int(pending) if pending is not None else None,
        )
        return
    code_length = int(data.get("code_length") or 4)
    code = text.replace(" ", "")
    if not code.isdigit() or len(code) != code_length:
        await show_state_screen(
            message,
            container,
            state,
            container.catalog.get("autobook_code_invalid"),
            reply_markup=autobook_code_keyboard(),
            parse_mode=None,
        )
        return
    try:
        account = await container.verify_atlas_code(message.from_user.id, phone, code)
    except AtlasAuthError:
        await show_state_screen(
            message,
            container,
            state,
            container.catalog.get("autobook_code_invalid"),
            reply_markup=autobook_code_keyboard(),
            parse_mode=None,
        )
        return
    except AtlasError:
        logger.warning("atlas.auth_verify_failed", user_id=message.from_user.id)
        await show_state_screen(
            message,
            container,
            state,
            container.catalog.get("autobook_link_failed"),
            reply_markup=autobook_code_keyboard(),
            parse_mode=None,
        )
        return
    except Exception:
        logger.exception("atlas.auth_verify_failed", user_id=message.from_user.id)
        await show_state_screen(
            message,
            container,
            state,
            container.catalog.get("autobook_link_failed"),
            reply_markup=autobook_code_keyboard(),
            parse_mode=None,
        )
        return
    await state.clear()
    linked = container.catalog.dynamic("autobook_linked")(escape(account.phone))
    await _after_auth_success(
        screen,
        container,
        state,
        message.from_user.id,
        int(pending) if pending is not None else None,
        header=linked,
    )


@router.message(StateFilter(PassengerProfileStates.waiting_name), F.text)
async def passenger_name_handler(message: Message, state: FSMContext, container: Container) -> None:
    if message.from_user is None or not await container.is_user_active(message.from_user.id):
        return
    text = (message.text or "").strip()
    screen = await screen_from_state(message, container, state)
    if text == "/cancel":
        await state.clear()
        await screen.show(
            container.catalog.get("autobook_cancelled"),
            reply_markup=back_keyboard("menu"),
            parse_mode=None,
        )
        return
    data = await state.get_data()
    pending = data.get("pending_track_id")
    parts = text.split()
    if len(parts) < 2:
        await show_state_screen(
            message,
            container,
            state,
            container.catalog.get("autobook_passenger_invalid"),
            reply_markup=autobook_cancel_keyboard(),
            parse_mode=None,
        )
        return
    first_name = parts[0]
    last_name = " ".join(parts[1:])
    if len(first_name) > 64 or len(last_name) > 64:
        await show_state_screen(
            message,
            container,
            state,
            container.catalog.get("autobook_passenger_invalid"),
            reply_markup=autobook_cancel_keyboard(),
            parse_mode=None,
        )
        return
    try:
        profile = await container.set_passenger_profile(message.from_user.id, first_name, last_name)
    except InvalidInputError:
        await show_state_screen(
            message,
            container,
            state,
            container.catalog.get("autobook_passenger_invalid"),
            reply_markup=autobook_cancel_keyboard(),
            parse_mode=None,
        )
        return
    await state.clear()
    saved = container.catalog.dynamic("autobook_passenger_saved")(
        escape(profile.first_name),
        escape(profile.last_name),
    )
    if pending is not None:
        await _enable_pending_track(
            screen,
            container,
            state,
            message.from_user.id,
            int(pending),
        )
        return
    await _show_done(screen, container, message.from_user.id, header=saved)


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
            text = (message.text or "") + container.catalog.get("autobook_cancelled_suffix")
            screen = screen_for(callback, container)
            with contextlib.suppress(Exception):
                await screen.show(
                    text,
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[]),
                    parse_mode=None,
                )
        return
    if outcome.result is CancelAutoBookResult.NOT_FOUND:
        await callback.answer(container.catalog.get("autobook_cancel_not_found"), show_alert=True)
        return
    await callback.answer(container.catalog.get("autobook_cancel_not_booked"), show_alert=True)
