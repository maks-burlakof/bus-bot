from __future__ import annotations

import random
from typing import TYPE_CHECKING

from aiogram import F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import BotCommand, BotCommandScopeChat, Message

from bus_bot import __version__
from bus_bot.drivers.telegram.filters import AdminFilter, AllowedUserFilter, profile_from_message
from bus_bot.drivers.telegram.helpers import send_main_menu
from bus_bot.drivers.telegram.keyboards import confirm_keyboard, main_reply_keyboard
from bus_bot.drivers.telegram.states import FeedbackStates, RegisterStates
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
    is_admin = message.chat.id == container.settings.admin_chat_id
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
        reply_markup=main_reply_keyboard(is_admin),
        disable_notification=True,
    )
    await send_main_menu(message, container, edit=False)


async def complete_feedback(
    chat_id: int,
    user_id: int,
    text: str,
    container: Container,
) -> None:
    user = await container.get_user(user_id)
    if user is None:
        await container.bot.send_message(chat_id, container.catalog.get("not_allowed"))
        return
    outcome = await container.submit_feedback(user, text)
    key = "feedback_sent" if outcome.result.value == "sent" else "feedback_failed"
    await container.bot.send_message(chat_id, container.catalog.get(key), disable_notification=True)


@router.message(CommandStart(), AllowedUserFilter(for_start=True))
async def start(message: Message, container: Container) -> None:
    profile = profile_from_message(message)
    if profile is None:
        return
    outcome = await container.start_user(profile)
    is_admin = message.chat.id == container.settings.admin_chat_id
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
        reply_markup=main_reply_keyboard(is_admin),
        disable_notification=True,
    )
    await send_main_menu(message, container, edit=False)


@router.message(Command("register"))
async def register(message: Message, state: FSMContext, container: Container) -> None:
    profile = profile_from_message(message)
    if profile is None:
        return
    user = await container.get_user(profile.user_id)
    if user is not None and user.is_active:
        await message.answer(container.catalog.get("register_exists"), disable_notification=True)
        return
    await message.answer(container.catalog.get("register_request"))
    await state.set_state(RegisterStates.waiting_for_code)


@router.message(StateFilter(RegisterStates.waiting_for_code), F.text)
async def register_code(message: Message, state: FSMContext, container: Container) -> None:
    profile = profile_from_message(message)
    if profile is None:
        return
    outcome = await container.register_user(profile, message.text or "")
    if outcome.result is RegisterResult.INVALID_CODE:
        await message.answer(container.catalog.get("register_incorrect"))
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


@router.message(Command("settings"), AdminFilter())
async def settings(message: Message, container: Container) -> None:
    commands = [
        BotCommand(command="start", description="Главное меню"),
        BotCommand(command="register", description="Регистрация"),
        BotCommand(command="settings", description="Обновить настройки"),
        BotCommand(command="extra", description="Дополнительно"),
        BotCommand(command="extra_admin", description="Администрирование"),
        BotCommand(command="description", description="Описание проекта"),
        BotCommand(command="faq", description="Частые вопросы"),
        BotCommand(command="feedback", description="Обратная связь"),
        BotCommand(command="announcement", description="Объявление"),
        BotCommand(command="users", description="Пользователи"),
        BotCommand(command="ban", description="Забанить"),
        BotCommand(command="db", description="База данных"),
        BotCommand(command="invite_codes", description="Пригласительные коды"),
        BotCommand(command="invite_codes_create", description="Создать коды"),
        BotCommand(command="logs", description="Логи"),
        BotCommand(command="system", description="Система"),
        BotCommand(command="exit", description="Выключение"),
    ]
    await container.bot.set_my_commands(
        commands,
        scope=BotCommandScopeChat(chat_id=container.settings.admin_chat_id),
    )
    await message.answer(container.catalog.get("updated"), disable_notification=True)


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
    await message.reply(container.catalog.get("feedback_request"))
    await state.set_state(FeedbackStates.waiting_for_text)


@router.message(StateFilter(FeedbackStates.waiting_for_text), F.text)
async def feedback_text(message: Message, state: FSMContext, container: Container) -> None:
    if message.text == "/cancel":
        await state.clear()
        await message.answer(container.catalog.get("cancel"), disable_notification=True)
        return
    text = message.text or ""
    await message.reply(container.catalog.get("feedback_confirm"), disable_notification=True)
    full_name = message.from_user.full_name if message.from_user else ""
    await message.answer(
        container.catalog.get("feedback_admin") % (full_name, text),
        reply_markup=confirm_keyboard(
            "feedback",
            "📩 Да, отправить!",
            "🫣 Ой, я передумал",
        ),
        disable_notification=True,
    )
    await state.update_data(feedback_text=text)
    await state.set_state(FeedbackStates.waiting_for_confirmation)


@router.message(StateFilter(FeedbackStates.waiting_for_confirmation), F.text)
async def feedback_confirm(message: Message, state: FSMContext, container: Container) -> None:
    data = await state.get_data()
    text = str(data.get("feedback_text", ""))
    await state.clear()
    if "отправить" in (message.text or "").lower():
        if message.from_user is not None:
            await complete_feedback(message.chat.id, message.from_user.id, text, container)
        return
    await message.answer(container.catalog.get("cancel"), disable_notification=True)
