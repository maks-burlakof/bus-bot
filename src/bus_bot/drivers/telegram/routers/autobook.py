from __future__ import annotations

from html import escape
from typing import TYPE_CHECKING

import structlog
from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from bus_bot.domain.errors import AtlasAuthError, AtlasError, AutoBookError, InvalidInputError
from bus_bot.domain.links import atlas_order_url
from bus_bot.domain.models import (
    AtlasAccount,
    AtlasAccountStatus,
    AutoBookOrder,
    AutoBookOrderStatus,
    PassengerProfile,
    User,
)
from bus_bot.domain.phone import normalize_belarus_phone
from bus_bot.drivers.telegram.callbacks import AtlasCB, AutoBookOrderCB
from bus_bot.drivers.telegram.formatters import (
    format_auto_book_cancel_confirmation,
    format_auto_book_cancelled,
    format_auto_book_success,
)
from bus_bot.drivers.telegram.helpers import (
    ensure_active_callback,
    format_track_list,
)
from bus_bot.drivers.telegram.keyboards import (
    auto_book_cancel_confirm_keyboard,
    auto_book_cancelled_keyboard,
    auto_book_success_keyboard,
    autobook_cancel_keyboard,
    autobook_code_keyboard,
    autobook_done_keyboard,
    autobook_menu_keyboard,
    autobook_passengers_keyboard,
    autobook_setup_keyboard,
    back_keyboard,
    track_keyboard,
)
from bus_bot.drivers.telegram.screen import (
    Screen,
    remember_screen,
    screen_for,
    screen_from_state,
    show_screen,
    show_state_screen,
)
from bus_bot.drivers.telegram.states import AtlasAuthStates, PassengerProfileStates
from bus_bot.ports.atlas import SavedPassenger
from bus_bot.use_cases.auto_book import (
    AutoBookToggleOutcome,
    AutoBookToggleResult,
    CancelAutoBookResult,
    describe_auto_book_error,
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
    return_to: str | None = None,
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
    await state.update_data(pending_track_id=pending_track_id, return_to=return_to)
    await remember_screen(state, screen)


async def _show_passenger_input(
    screen: Screen,
    container: Container,
    state: FSMContext,
    *,
    user_id: int,
    pending_track_id: int | None = None,
    header: str | None = None,
    return_to: str | None = None,
) -> None:
    load_failed = False
    saved_passengers: list[SavedPassenger] = []
    try:
        saved_passengers = [
            passenger
            for passenger in await container.list_saved_passengers(user_id)
            if passenger.first_name.strip() and passenger.last_name.strip()
        ]
    except AtlasError:
        logger.warning("atlas.saved_passengers_failed", user_id=user_id)
        load_failed = True
    if saved_passengers:
        text = container.catalog.dynamic("autobook_passenger_choose")(pending_track_id is not None)
        keyboard = autobook_passengers_keyboard(saved_passengers)
    else:
        text_key = "autobook_passengers_load_failed" if load_failed else "autobook_passenger_request"
        text = container.catalog.dynamic(text_key)(pending_track_id is not None)
        keyboard = autobook_cancel_keyboard()
    if header:
        text = header + "\n\n" + text
    await screen.show(text, reply_markup=keyboard, parse_mode="HTML")
    await state.clear()
    await state.set_state(PassengerProfileStates.waiting_name)
    await state.update_data(pending_track_id=pending_track_id, return_to=return_to)
    await remember_screen(state, screen)


async def _finish_passenger_profile(
    screen: Screen,
    container: Container,
    state: FSMContext,
    user_id: int,
    profile: PassengerProfile,
    pending_track_id: int | None,
) -> None:
    data = await state.get_data()
    return_to = data.get("return_to")
    await state.clear()
    if pending_track_id is not None:
        await _enable_pending_track(
            screen,
            container,
            state,
            user_id,
            pending_track_id,
            return_to=return_to if isinstance(return_to, str) else None,
        )
        return
    saved = container.catalog.dynamic("autobook_passenger_saved")(
        escape(profile.first_name),
        escape(profile.last_name),
    )
    await _show_done(screen, container, user_id, header=saved)


def _atlas_login_url(container: Container) -> str:
    return f"{container.settings.atlas_base_url.rstrip('/')}/login"


async def _show_code_prompt(
    screen: Screen,
    container: Container,
    state: FSMContext,
    *,
    phone: str,
    pending_track_id: int | None,
    header: str | None = None,
    return_to: str | None = None,
) -> None:
    text = container.catalog.dynamic("autobook_code_sent")(phone)
    if header:
        text = header + "\n\n" + text
    await screen.show(
        text,
        reply_markup=autobook_code_keyboard(_atlas_login_url(container)),
        parse_mode="HTML",
    )
    await state.set_state(AtlasAuthStates.waiting_code)
    await state.update_data(
        phone=phone,
        code_length=4,
        next_message=0,
        pending_track_id=pending_track_id,
        return_to=return_to,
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
    *,
    return_to: str | None = None,
) -> None:
    outcome = await container.set_track_auto_book(user_id, track_id, True)
    if outcome.result is AutoBookToggleResult.NEEDS_ACCOUNT:
        await _show_phone_input(
            screen,
            container,
            state,
            pending_track_id=track_id,
            return_to=return_to,
        )
        return
    if outcome.result is AutoBookToggleResult.NEEDS_PROFILE:
        await _show_passenger_input(
            screen,
            container,
            state,
            user_id=user_id,
            pending_track_id=track_id,
            return_to=return_to,
        )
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
    return_to: str | None = None,
) -> None:
    if return_to == "tickets":
        from bus_bot.drivers.telegram.routers.tickets import show_tickets_screen

        await state.clear()
        await show_tickets_screen(screen, container, state, user_id=user_id, kind="upcoming", offset=0)
        return
    if pending_track_id is not None:
        await _enable_pending_track(
            screen,
            container,
            state,
            user_id,
            pending_track_id,
            return_to=return_to,
        )
        return
    overview = await container.autobook_overview(user_id)
    if overview is not None and overview.profile is None:
        await _show_passenger_input(screen, container, state, user_id=user_id, header=header)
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
    *,
    enable: bool | None = None,
) -> None:
    user_id = callback.from_user.id
    user = await container.get_user(user_id)
    if user is None or not user.auto_book_enabled:
        await callback.answer(container.catalog.get("autobook_unavailable"), show_alert=True)
        return
    views = await container.list_tracks(user_id)
    track = next((view.ride for view in views if view.ride.id == track_id), None)
    if track is None:
        await callback.answer(container.catalog.get("autobook_track_not_found"), show_alert=True)
        return
    screen = screen_for(callback, container)
    desired = not track.auto_book if enable is None else enable
    outcome = await container.set_track_auto_book(user_id, track_id, desired)
    if outcome.result in {AutoBookToggleResult.DISABLED, AutoBookToggleResult.ALREADY_DISABLED}:
        await callback.answer(container.catalog.get("autobook_track_disabled"))
        from bus_bot.drivers.telegram.routers.track import show_track

        await show_track(callback, container)
        return
    if outcome.result is AutoBookToggleResult.NEEDS_ACCOUNT:
        await callback.answer()
        await _show_phone_input(
            screen,
            container,
            state,
            pending_track_id=track_id,
            header=container.catalog.get("autobook_intro"),
            return_to="track",
        )
        return
    if outcome.result is AutoBookToggleResult.NEEDS_PROFILE:
        await callback.answer()
        await _show_passenger_input(
            screen,
            container,
            state,
            user_id=user_id,
            pending_track_id=track_id,
            header=container.catalog.get("autobook_intro"),
            return_to="track",
        )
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
    pending = data.get("pending_track_id")
    return_to = data.get("return_to")
    await callback.answer(container.catalog.get("autobook_code_resent"))
    screen = screen_for(callback, container)
    await _show_code_prompt(
        screen,
        container,
        state,
        phone=phone,
        pending_track_id=int(pending) if pending is not None else None,
        header=container.catalog.get("autobook_code_again"),
        return_to=return_to if isinstance(return_to, str) else None,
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
    user = await container.get_user(callback.from_user.id)
    if user is None or not user.auto_book_enabled:
        await callback.answer(container.catalog.get("autobook_unavailable"), show_alert=True)
        return
    action = callback_data.action
    if action == "link":
        await callback.answer()
        screen = screen_for(callback, container)
        await _show_phone_input(screen, container, state)
        return
    if action == "link_tickets":
        await callback.answer()
        screen = screen_for(callback, container)
        await _show_phone_input(screen, container, state, return_to="tickets")
        return
    if action == "relink_tickets":
        await callback.answer()
        overview = await container.autobook_overview(callback.from_user.id)
        screen = screen_for(callback, container)
        phone = overview.account.phone if overview is not None and overview.account is not None else None
        if phone:
            await _show_code_prompt(
                screen,
                container,
                state,
                phone=phone,
                pending_track_id=None,
                return_to="tickets",
            )
        else:
            await _show_phone_input(screen, container, state, return_to="tickets")
        return
    if action == "passenger":
        await callback.answer()
        screen = screen_for(callback, container)
        await _show_passenger_input(screen, container, state, user_id=callback.from_user.id)
        return
    if action == "pick_passenger":
        if await state.get_state() != PassengerProfileStates.waiting_name.state:
            await callback.answer(container.catalog.get("no_records"))
            return
        data = await state.get_data()
        pending = data.get("pending_track_id")
        try:
            saved = await container.list_saved_passengers(callback.from_user.id)
        except AtlasError:
            logger.warning("atlas.saved_passengers_failed", user_id=callback.from_user.id)
            await callback.answer(
                container.catalog.get("autobook_passenger_pick_failed"),
                show_alert=True,
            )
            return
        passenger = next((item for item in saved if item.id == callback_data.passenger_id), None)
        if passenger is None or not passenger.first_name.strip() or not passenger.last_name.strip():
            await callback.answer(
                container.catalog.get("autobook_passenger_pick_failed"),
                show_alert=True,
            )
            return
        try:
            profile = await container.set_passenger_profile(
                callback.from_user.id,
                passenger.first_name,
                passenger.last_name,
            )
        except InvalidInputError:
            await callback.answer(
                container.catalog.get("autobook_passenger_pick_failed"),
                show_alert=True,
            )
            return
        await callback.answer()
        screen = screen_for(callback, container)
        await _finish_passenger_profile(
            screen,
            container,
            state,
            callback.from_user.id,
            profile,
            int(pending) if pending is not None else None,
        )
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
            await _show_passenger_input(screen, container, state, user_id=callback.from_user.id)
            return
        await callback.answer()
        await show_autobook(callback, container)
        return
    if action == "cancel":
        data = await state.get_data()
        return_to = data.get("return_to")
        await state.clear()
        await callback.answer(container.catalog.get("autobook_setup_cancelled"))
        if return_to == "track":
            from bus_bot.drivers.telegram.routers.track import show_track

            await show_track(callback, container)
        elif return_to == "tickets":
            from bus_bot.drivers.telegram.routers.tickets import show_tickets

            await show_tickets(callback, container, state, kind="upcoming", offset=0)
        else:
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
    user = await container.get_user(message.from_user.id)
    if user is None or not user.auto_book_enabled:
        await state.clear()
        await show_screen(
            message,
            container,
            container.catalog.get("autobook_unavailable"),
            reply_markup=back_keyboard("menu"),
            parse_mode=None,
        )
        return
    screen = await screen_from_state(message, container, state)
    data = await state.get_data()
    pending = data.get("pending_track_id")
    return_to = data.get("return_to")
    if (message.text or "").strip() == "/cancel":
        await state.clear()
        if return_to == "track":
            from bus_bot.drivers.telegram.routers.track import show_track

            await show_track(message, container)
            return
        await screen.show(
            container.catalog.get("autobook_cancelled"),
            reply_markup=back_keyboard("menu"),
            parse_mode=None,
        )
        return
    phone = normalize_belarus_phone(message.text or "")
    if phone is None:
        await show_state_screen(
            message,
            container,
            state,
            container.catalog.get("autobook_phone_invalid"),
            reply_markup=autobook_cancel_keyboard(),
            parse_mode=None,
        )
        return
    await _show_code_prompt(
        screen,
        container,
        state,
        phone=phone,
        pending_track_id=int(pending) if pending is not None else None,
        return_to=return_to if isinstance(return_to, str) else None,
    )


@router.message(StateFilter(AtlasAuthStates.waiting_code), F.text)
async def code_handler(message: Message, state: FSMContext, container: Container) -> None:
    if message.from_user is None or not await container.is_user_active(message.from_user.id):
        return
    user = await container.get_user(message.from_user.id)
    if user is None or not user.auto_book_enabled:
        await state.clear()
        await show_screen(
            message,
            container,
            container.catalog.get("autobook_unavailable"),
            reply_markup=back_keyboard("menu"),
            parse_mode=None,
        )
        return
    text = (message.text or "").strip()
    screen = await screen_from_state(message, container, state)
    data = await state.get_data()
    phone = str(data.get("phone") or "")
    pending = data.get("pending_track_id")
    return_to = data.get("return_to")
    if text == "/cancel":
        await state.clear()
        if return_to == "track":
            from bus_bot.drivers.telegram.routers.track import show_track

            await show_track(message, container)
            return
        await screen.show(
            container.catalog.get("autobook_cancelled"),
            reply_markup=back_keyboard("menu"),
            parse_mode=None,
        )
        return
    if text.lower() == "/resend":
        await _show_code_prompt(
            screen,
            container,
            state,
            phone=phone,
            pending_track_id=int(pending) if pending is not None else None,
            header=container.catalog.get("autobook_code_again"),
            return_to=return_to if isinstance(return_to, str) else None,
        )
        return
    code_length = int(data.get("code_length") or 4)
    code = text.replace(" ", "")
    code_keyboard = autobook_code_keyboard(_atlas_login_url(container))
    if not code.isdigit() or len(code) != code_length:
        await show_state_screen(
            message,
            container,
            state,
            container.catalog.get("autobook_code_invalid"),
            reply_markup=code_keyboard,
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
            reply_markup=code_keyboard,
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
            reply_markup=code_keyboard,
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
            reply_markup=code_keyboard,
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
        return_to=return_to if isinstance(return_to, str) else None,
    )


@router.message(StateFilter(PassengerProfileStates.waiting_name), F.text)
async def passenger_name_handler(message: Message, state: FSMContext, container: Container) -> None:
    if message.from_user is None or not await container.is_user_active(message.from_user.id):
        return
    user = await container.get_user(message.from_user.id)
    if user is None or not user.auto_book_enabled:
        await state.clear()
        await show_screen(
            message,
            container,
            container.catalog.get("autobook_unavailable"),
            reply_markup=back_keyboard("menu"),
            parse_mode=None,
        )
        return
    text = (message.text or "").strip()
    screen = await screen_from_state(message, container, state)
    data = await state.get_data()
    pending = data.get("pending_track_id")
    return_to = data.get("return_to")
    if text == "/cancel":
        await state.clear()
        if return_to == "track":
            from bus_bot.drivers.telegram.routers.track import show_track

            await show_track(message, container)
            return
        await screen.show(
            container.catalog.get("autobook_cancelled"),
            reply_markup=back_keyboard("menu"),
            parse_mode=None,
        )
        return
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
    await _finish_passenger_profile(
        screen,
        container,
        state,
        message.from_user.id,
        profile,
        int(pending) if pending is not None else None,
    )


def _auto_book_order_url(container: Container, order: AutoBookOrder) -> str:
    return atlas_order_url(container.settings.atlas_base_url, order.atlas_order_id)


async def _show_auto_book_success(
    callback: CallbackQuery,
    container: Container,
    order: AutoBookOrder,
) -> None:
    screen = screen_for(callback, container)
    await screen.show(
        format_auto_book_success(order),
        reply_markup=auto_book_success_keyboard(
            order.id,
            _auto_book_order_url(container, order),
            track_id=order.track_id,
        ),
        parse_mode="HTML",
    )


@router.callback_query(AutoBookOrderCB.filter())
async def order_callback(
    callback: CallbackQuery,
    callback_data: AutoBookOrderCB,
    container: Container,
) -> None:
    if not await ensure_active_callback(callback, container):
        return
    action = callback_data.action
    if action == "cancel":
        order = await container.get_auto_book_order_by_id(callback_data.order_id, callback.from_user.id)
        if order is None:
            await callback.answer(container.catalog.get("autobook_cancel_not_found"), show_alert=True)
            return
        if order.status is not AutoBookOrderStatus.BOOKED:
            await callback.answer(container.catalog.get("autobook_cancel_not_booked"), show_alert=True)
            return
        await callback.answer()
        screen = screen_for(callback, container)
        await screen.show(
            format_auto_book_cancel_confirmation(order),
            reply_markup=auto_book_cancel_confirm_keyboard(order.id),
            parse_mode="HTML",
        )
        return
    if action == "cancel_no":
        order = await container.get_auto_book_order_by_id(callback_data.order_id, callback.from_user.id)
        if order is None:
            await callback.answer(container.catalog.get("autobook_cancel_not_found"), show_alert=True)
            return
        await callback.answer(container.catalog.get("cancel"))
        if order.status is AutoBookOrderStatus.BOOKED:
            await _show_auto_book_success(callback, container, order)
        return
    if action != "cancel_yes":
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
    except AutoBookError as error:
        logger.warning(
            "autobook.cancel_failed",
            user_id=callback.from_user.id,
            order_id=callback_data.order_id,
            error=type(error).__name__,
        )
        await callback.answer(describe_auto_book_error(error), show_alert=True)
        return
    if outcome.result is CancelAutoBookResult.CANCELLED:
        await callback.answer(container.catalog.get("autobook_cancel_success"))
        if outcome.order is not None:
            screen = screen_for(callback, container)
            await screen.show(
                format_auto_book_cancelled(outcome.order),
                reply_markup=auto_book_cancelled_keyboard(outcome.order.track_id),
                parse_mode="HTML",
            )
        return
    if outcome.result is CancelAutoBookResult.NOT_FOUND:
        await callback.answer(container.catalog.get("autobook_cancel_not_found"), show_alert=True)
        return
    await callback.answer(container.catalog.get("autobook_cancel_not_booked"), show_alert=True)
