from __future__ import annotations

import contextlib
import random
from typing import TYPE_CHECKING

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from bus_bot import __version__
from bus_bot.domain.models import User, UserRole
from bus_bot.drivers.telegram.filters import AdminFilter, AllowedUserFilter, profile_from_message
from bus_bot.drivers.telegram.helpers import (
    send_main_menu,
    send_main_menu_to_chat,
)
from bus_bot.drivers.telegram.keyboards import (
    ACCESS_CODE_BUTTON,
    ACCESS_FEEDBACK_BUTTON,
    ACCESS_REQUEST_BUTTON,
    CANCEL_BUTTON,
    access_reply_keyboard,
    back_keyboard,
    cancel_confirm_keyboard,
    cancel_reply_keyboard,
    confirm_keyboard,
    main_reply_keyboard,
)
from bus_bot.drivers.telegram.screen import (
    Screen,
    remember_screen,
    screen_from_state,
    show_screen,
    show_state_screen,
)
from bus_bot.drivers.telegram.states import FeedbackStates, RegisterStates
from bus_bot.use_cases.access import AccessRequestResult
from bus_bot.use_cases.invites import RegisterOutcome, RegisterResult
from bus_bot.use_cases.users import StartResult

if TYPE_CHECKING:
    from bus_bot.bootstrap import Container

router = Router(name="start")


async def _send_sticker(message: Message, container: Container, key: str) -> None:
    await container.bot.send_sticker(message.chat.id, container.catalog.get(key))


async def send_registration_success(
    message: Message,
    container: Container,
    outcome: RegisterOutcome,
) -> None:
    profile = profile_from_message(message)
    if profile is None or outcome.user is None:
        return
    is_admin = message.chat.id == container.settings.admin_chat_id or outcome.user.role is UserRole.ADMIN
    if outcome.created:
        await _send_sticker(message, container, "start_new_user_sticker")
        await message.answer(
            container.catalog.get("start_new_user") % (profile.first_name or "друг"),
            parse_mode="Markdown",
            disable_notification=True,
        )
    else:
        await _send_sticker(message, container, "start_old_user_sticker")
    await message.answer(
        container.catalog.get("start_features"),
        parse_mode="Markdown",
        reply_markup=main_reply_keyboard(is_admin, outcome.user.auto_book_enabled),
        disable_notification=True,
    )
    await send_main_menu(message, container)


def _feedback_cancel_key(user: User | None) -> str:
    if user is not None and (user.is_active or user.role is UserRole.ADMIN):
        return "cancel"
    return "code_entry_cancelled"


async def complete_feedback(
    screen: Screen,
    user_id: int,
    text: str,
    container: Container,
) -> None:
    user = await container.get_user(user_id)
    if user is None:
        await screen.show(
            container.catalog.get("not_allowed"),
            parse_mode=None,
        )
        return
    outcome = await container.submit_feedback(user, text)
    key = "feedback_sent" if outcome.result.value == "sent" else "feedback_failed"
    active_or_admin = user.is_active or user.role is UserRole.ADMIN
    await screen.show(
        container.catalog.get(key),
        reply_markup=back_keyboard("menu") if active_or_admin else None,
        parse_mode=None,
    )


async def begin_code_entry(message: Message, state: FSMContext, container: Container) -> None:
    await state.clear()
    await message.answer(
        container.catalog.get("code_entry_request"),
        parse_mode="Markdown",
        reply_markup=cancel_reply_keyboard(),
    )
    await state.set_state(RegisterStates.waiting_for_code)


async def begin_feedback_entry(message: Message, state: FSMContext, container: Container) -> None:
    await state.clear()
    screen = await show_screen(
        message,
        container,
        container.catalog.get("feedback_request"),
        reply_markup=cancel_confirm_keyboard("feedback"),
        parse_mode=None,
    )
    await state.set_state(FeedbackStates.waiting_for_text)
    await remember_screen(state, screen)


async def _ensure_user(message: Message, container: Container) -> bool:
    profile = profile_from_message(message)
    if profile is None:
        return False
    await container.start_user(profile)
    return True


async def _show_access_screen(
    message: Message,
    container: Container,
    *,
    text_key: str = "access_prompt",
) -> None:
    await message.answer(
        container.catalog.get(text_key),
        reply_markup=access_reply_keyboard(),
        disable_notification=True,
    )


@router.message(CommandStart())
async def start(message: Message, state: FSMContext, container: Container) -> None:
    profile = profile_from_message(message)
    if profile is None:
        return
    await state.clear()
    outcome = await container.start_user(profile)
    is_admin = message.chat.id == container.settings.admin_chat_id or outcome.user.role is UserRole.ADMIN
    if not is_admin and not outcome.user.is_active:
        await _send_sticker(message, container, "start_anonymous_user_sticker")
        await message.answer(
            container.catalog.get("access_prompt"),
            reply_markup=access_reply_keyboard(),
            disable_notification=True,
        )
        return
    if outcome.result is StartResult.NEW:
        await _send_sticker(message, container, "start_new_user_sticker")
        await message.answer(
            container.catalog.get("start_new_user") % (profile.first_name or "друг"),
            parse_mode="Markdown",
            disable_notification=True,
        )
    else:
        await _send_sticker(message, container, "start_old_user_sticker")
    await message.answer(
        container.catalog.get("start_features"),
        parse_mode="Markdown",
        reply_markup=main_reply_keyboard(is_admin, outcome.user.auto_book_enabled),
        disable_notification=True,
    )
    await send_main_menu(message, container)


@router.message(Command("menu"), AllowedUserFilter())
async def menu_command(message: Message, state: FSMContext, container: Container) -> None:
    await state.clear()
    user = await container.get_user(message.from_user.id) if message.from_user else None
    is_admin = message.chat.id == container.settings.admin_chat_id or (user is not None and user.role is UserRole.ADMIN)
    await message.answer(
        container.catalog.get("menu_restored"),
        reply_markup=main_reply_keyboard(is_admin, bool(user and user.auto_book_enabled)),
        disable_notification=True,
    )
    await send_main_menu(message, container)


@router.message(F.text == ACCESS_REQUEST_BUTTON)
async def request_access(message: Message, state: FSMContext, container: Container) -> None:
    profile = profile_from_message(message)
    if profile is None:
        return
    await state.clear()
    await container.start_user(profile)
    if await container.is_user_active(profile.user_id):
        await message.answer(container.catalog.get("register_exists"), disable_notification=True)
        await send_main_menu_to_chat(message.chat.id, profile.user_id, container)
        return
    outcome = await container.request_access(profile.user_id)
    if outcome.result is AccessRequestResult.CREATED:
        text = container.catalog.get("access_request_sent")
    elif outcome.result is AccessRequestResult.PENDING:
        text = container.catalog.get("access_request_pending")
    elif outcome.result is AccessRequestResult.COOLDOWN:
        text = container.catalog.get("access_request_cooldown") % outcome.cooldown_minutes
    elif outcome.result is AccessRequestResult.ALREADY_ACTIVE:
        await send_main_menu_to_chat(message.chat.id, profile.user_id, container)
        return
    else:
        text = container.catalog.get("access_prompt")
    await message.answer(text, reply_markup=access_reply_keyboard(), disable_notification=True)


@router.message(F.text == ACCESS_CODE_BUTTON)
async def access_code_button(message: Message, state: FSMContext, container: Container) -> None:
    profile = profile_from_message(message)
    if profile is None:
        return
    await state.clear()
    await container.start_user(profile)
    if await container.is_user_active(profile.user_id):
        await message.answer(container.catalog.get("register_exists"), disable_notification=True)
        await send_main_menu_to_chat(message.chat.id, profile.user_id, container)
        return
    await begin_code_entry(message, state, container)


@router.message(F.text == ACCESS_FEEDBACK_BUTTON)
async def access_feedback_button(message: Message, state: FSMContext, container: Container) -> None:
    if not await _ensure_user(message, container):
        return
    await begin_feedback_entry(message, state, container)


@router.message(Command("register"))
async def register(message: Message, state: FSMContext, container: Container) -> None:
    profile = profile_from_message(message)
    if profile is None:
        return
    await state.clear()
    await container.start_user(profile)
    if await container.is_user_active(profile.user_id):
        await message.answer(container.catalog.get("register_exists"), disable_notification=True)
        await send_main_menu_to_chat(message.chat.id, profile.user_id, container)
        return
    await begin_code_entry(message, state, container)


@router.message(StateFilter(RegisterStates.waiting_for_code), F.text)
async def register_code(message: Message, state: FSMContext, container: Container) -> None:
    profile = profile_from_message(message)
    if profile is None:
        return
    if message.text in {CANCEL_BUTTON, "/cancel"}:
        await state.clear()
        await _show_access_screen(message, container, text_key="code_entry_cancelled")
        return
    outcome = await container.register_user(profile, message.text or "")
    if outcome.result is RegisterResult.BANNED:
        await state.clear()
        return
    if outcome.result is RegisterResult.INVALID_CODE:
        await message.answer(
            container.catalog.get("register_incorrect"),
            reply_markup=cancel_reply_keyboard(),
        )
        return
    if outcome.result is RegisterResult.ALREADY_REGISTERED:
        await state.clear()
        await message.answer(container.catalog.get("register_exists"))
        return
    await state.clear()
    if outcome.user is not None:
        full_name = " ".join(part for part in (profile.first_name, profile.last_name) if part) or (
            profile.username or str(profile.user_id)
        )
        username = f"@{profile.username}" if profile.username else ""
        with contextlib.suppress(TelegramAPIError):
            await container.bot.send_message(
                container.settings.admin_chat_id,
                f"#info {full_name} {username} использовал пригласительный код",
            )
    await message.answer(container.catalog.get("register_correct"))
    await send_registration_success(message, container, outcome)


@router.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext, container: Container) -> None:
    await state.clear()
    await message.answer(container.catalog.get("cancel"), disable_notification=True)
    profile = profile_from_message(message)
    if profile is None:
        return
    if not await container.is_user_active(profile.user_id):
        await _show_access_screen(message, container)


@router.message(Command("description"))
async def description(message: Message, container: Container) -> None:
    await message.answer(
        container.catalog.dynamic("description")(__version__),
        parse_mode="Markdown",
    )
    if not await container.is_user_active(message.from_user.id if message.from_user else 0):
        return
    stats = await container.statistics()
    text = container.catalog.dynamic("statistics")(
        stats.users,
        stats.notify_dates,
        stats.tracked_rides,
        random.randint(1, 10),
    )
    await message.answer(text, parse_mode="Markdown", disable_notification=True)


@router.message(Command("faq"), AllowedUserFilter())
async def faq(message: Message, container: Container) -> None:
    await message.answer(container.catalog.get("faq"), parse_mode="Markdown")


@router.message(Command("extra"))
async def extra(message: Message, container: Container) -> None:
    is_admin = message.chat.id == container.settings.admin_chat_id
    text = container.catalog.get("extra")
    if is_admin:
        text += container.catalog.get("extra_add_admin")
    await message.answer(text, parse_mode="HTML", disable_notification=True)


@router.message(Command("extra_admin"), AdminFilter())
async def extra_admin(message: Message, container: Container) -> None:
    await message.answer(container.catalog.get("extra_admin"), parse_mode="HTML", disable_notification=True)


@router.message(Command("secret"))
async def secret(message: Message, container: Container) -> None:
    await message.answer("||по пиву сегодня?||", parse_mode="MarkdownV2")
    if message.from_user is not None:
        username = f"@{message.from_user.username}" if message.from_user.username else ""
        await container.notifier.send_admin_message(f"#info: {message.from_user.full_name} {username} отправил /secret")


@router.message(Command("help"), AllowedUserFilter())
async def help_command(message: Message, container: Container) -> None:
    await message.answer(container.catalog.get("extra"), parse_mode="HTML", disable_notification=True)


@router.message(Command("feedback"))
async def feedback(message: Message, state: FSMContext, container: Container) -> None:
    if not await _ensure_user(message, container):
        return
    await begin_feedback_entry(message, state, container)


@router.message(StateFilter(FeedbackStates.waiting_for_text), F.text)
async def feedback_text(message: Message, state: FSMContext, container: Container) -> None:
    screen = await screen_from_state(message, container, state)
    if (message.text or "").strip() == CANCEL_BUTTON or message.text == "/cancel":
        await state.clear()
        profile = profile_from_message(message)
        user = await container.get_user(profile.user_id) if profile is not None else None
        await screen.show(
            container.catalog.get(_feedback_cancel_key(user)),
            parse_mode=None,
        )
        return
    profile = profile_from_message(message)
    if profile is None:
        return
    await container.start_user(profile)
    text = message.text or ""
    full_name = message.from_user.full_name if message.from_user else ""
    body = (
        container.catalog.get("feedback_confirm") + "\n\n" + container.catalog.get("feedback_admin") % (full_name, text)
    )
    await state.update_data(feedback_text=text)
    await state.set_state(FeedbackStates.waiting_for_confirmation)
    await show_state_screen(
        message,
        container,
        state,
        body,
        reply_markup=confirm_keyboard(
            "feedback",
            "📩 Да, отправить!",
            "🫣 Ой, я передумал",
        ),
        parse_mode=None,
    )


@router.message(StateFilter(FeedbackStates.waiting_for_confirmation), F.text)
async def feedback_confirm(message: Message, state: FSMContext, container: Container) -> None:
    data = await state.get_data()
    text = str(data.get("feedback_text", ""))
    screen = await screen_from_state(message, container, state)
    await state.clear()
    if "отправить" in (message.text or "").lower():
        if not text:
            await screen.show(container.catalog.get("no_records"), parse_mode=None)
            return
        if message.from_user is not None:
            await complete_feedback(screen, message.from_user.id, text, container)
        return
    profile = profile_from_message(message)
    user = await container.get_user(profile.user_id) if profile is not None else None
    await screen.show(
        container.catalog.get(_feedback_cancel_key(user)),
        parse_mode=None,
    )
