from __future__ import annotations

import asyncio
import json
import random
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import time, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
import structlog
from aiogram import Dispatcher
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.test import Blueprint, default_blueprint, detach_router
from aiogram.types import ReplyKeyboardMarkup

from bus_bot.adapters.db.migrations import run_migrations
from bus_bot.adapters.db.sqlite import SqliteDatabase
from bus_bot.adapters.security import FernetTokenCipher
from bus_bot.adapters.telegram.notifier import AiogramNotifier
from bus_bot.bootstrap import Container
from bus_bot.config.settings import Settings
from bus_bot.domain.constants import DEFAULT_NOTIFY_LIMIT, MAX_FEEDBACK_LENGTH
from bus_bot.domain.errors import AtlasAuthError, AtlasError, AtlasSeatTakenError, AtlasSessionExpiredError
from bus_bot.domain.models import (
    AtlasAccountStatus,
    AutoBookOrder,
    AutoBookOrderStatus,
    Ride,
    TelegramProfile,
    TrackedRide,
    TrackStatus,
    User,
    UserRole,
)
from bus_bot.drivers.telegram.callbacks import (
    AccessCB,
    AccessHistoryCB,
    AccessMenuCB,
    AccessReplyCB,
    AdminCB,
    AdminUserCB,
    AtlasCB,
    AutoBookOrderCB,
    CalendarCB,
    CityCB,
    ConfirmCB,
    FavoriteCB,
    LogsCB,
    MenuCB,
    NotifyCB,
    SettingsCB,
    TicketsListCB,
    TicketsOrderCB,
    TicketsTicketCB,
    TimeCB,
    TrackCB,
)
from bus_bot.drivers.telegram.keyboards import (
    ACCESS_CODE_BUTTON,
    ACCESS_FEEDBACK_BUTTON,
    ACCESS_REQUEST_BUTTON,
    AUTOBOOK_BUTTON,
    CANCEL_BUTTON,
    MAIN_MENU_BUTTON,
    TICKETS_BUTTON,
)
from bus_bot.drivers.telegram.middleware import (
    BannedUserMiddleware,
    ContextMiddleware,
    UserMessageCleanupMiddleware,
)
from bus_bot.drivers.telegram.router import build_root_router
from bus_bot.drivers.telegram.routers import (
    access,
    admin,
    autobook,
    calendar,
    cities,
    confirm,
    fallback,
    menu,
    notify,
    search,
    settings,
    start,
    tickets,
    track,
)
from bus_bot.drivers.telegram.texts import MessageCatalog
from bus_bot.ports.atlas import AtlasUser, SavedPassenger
from bus_bot.workflows import AutoBookWorkflow, TrackJobWorkflow
from tests.fakes import (
    FakeAtlasClient,
    FakeRideProvider,
    FixedClock,
    RecordingNotifier,
    make_atlas_order,
    make_profile,
    make_ride,
)


@pytest.fixture
def bot_blueprint() -> Blueprint:
    blueprint = default_blueprint()
    admin = blueprint.add_user(first_name="Admin", username="admin", id=999999)
    blueprint.add_private_chat(admin)
    victim = blueprint.add_user(first_name="Victim", username="victim", id=777778)
    blueprint.add_private_chat(victim)
    return blueprint


@pytest.fixture
def bot_dispatcher() -> Dispatcher:
    for module in (
        access,
        admin,
        autobook,
        calendar,
        cities,
        confirm,
        fallback,
        menu,
        notify,
        search,
        settings,
        start,
        tickets,
        track,
    ):
        detach_router(module.router)
    dispatcher = Dispatcher(storage=MemoryStorage())
    dispatcher.update.outer_middleware(ContextMiddleware())
    dispatcher.message.outer_middleware(BannedUserMiddleware())
    dispatcher.message.outer_middleware(UserMessageCleanupMiddleware())
    dispatcher.callback_query.outer_middleware(BannedUserMiddleware())
    dispatcher.include_router(build_root_router())
    return dispatcher


@pytest.fixture
def atlas_client() -> FakeAtlasClient:
    return FakeAtlasClient()


@pytest_asyncio.fixture
async def app_container(
    tmp_path,
    bot_env,
    bot_dispatcher,
    bot_user,
    atlas_client: FakeAtlasClient,
) -> AsyncIterator[Container]:
    settings = Settings(
        bot_token="42:TEST",
        admin_chat_id=bot_user.user.id,
        database_path=tmp_path / "flow.db",
        environment="test",
        auto_migrate=False,
        scheduler_enabled=False,
    )
    await run_migrations(settings.database_path)
    database = SqliteDatabase(settings.database_path)
    await database.connect()
    clock = FixedClock()
    catalog = MessageCatalog(random.Random(0))
    provider = FakeRideProvider()
    notifier = AiogramNotifier(
        bot_env.bot,
        catalog,
        admin_chat_id=settings.admin_chat_id,
        logger=structlog.get_logger("test"),
    )
    container = Container(
        settings,
        clock=clock,
        db=database,
        provider=provider,
        notifier=notifier,
        catalog=catalog,
        bot=bot_env.bot,
        dispatcher=bot_dispatcher,
        atlas_client=atlas_client,
        token_cipher=FernetTokenCipher("test-key"),
    )
    bot_dispatcher["container"] = container
    yield container
    await database.close()


@pytest_asyncio.fixture
async def anonymous_container(
    tmp_path,
    bot_env,
    bot_dispatcher,
) -> AsyncIterator[Container]:
    settings = Settings(
        bot_token="42:TEST",
        admin_chat_id=999999,
        database_path=tmp_path / "anonymous.db",
        environment="test",
        auto_migrate=False,
        scheduler_enabled=False,
    )
    await run_migrations(settings.database_path)
    database = SqliteDatabase(settings.database_path)
    await database.connect()
    catalog = MessageCatalog(random.Random(0))
    notifier = AiogramNotifier(
        bot_env.bot,
        catalog,
        admin_chat_id=settings.admin_chat_id,
        logger=structlog.get_logger("test"),
    )
    container = Container(
        settings,
        clock=FixedClock(),
        db=database,
        provider=FakeRideProvider(),
        notifier=notifier,
        catalog=catalog,
        bot=bot_env.bot,
        dispatcher=bot_dispatcher,
    )
    bot_dispatcher["container"] = container
    yield container
    await database.close()


async def _seed_user(container: Container, bot_user, bot_chat) -> TelegramProfile:
    profile = TelegramProfile(
        user_id=bot_user.user.id,
        chat_id=bot_chat.id,
        username="flow_user",
        first_name="Flow",
        last_name="User",
    )
    await container.db.users.create(
        profile,
        role=UserRole.ADMIN,
        timezone="Europe/Minsk",
        now=container.clock.now(),
    )
    return profile


async def _prepare_autobook(
    container: Container,
    user_id: int,
    *,
    enabled: bool = True,
    limit: int = 3,
    link: bool = True,
    profile: bool = True,
) -> None:
    now = container.clock.now()
    await container.db.users.set_auto_book(user_id, enabled=enabled, limit=limit, now=now)
    if link:
        await container.db.atlas_accounts.upsert(
            user_id,
            phone="+375291234567",
            atlas_user_id=1,
            refresh_token=FernetTokenCipher("test-key").encrypt("refresh-token"),
            now=now,
        )
    if profile:
        await container.db.passenger_profiles.save(user_id, "Максим", "Бурлаков", now)


def _texts(bot_chat) -> list[str]:
    return [message.text for message in bot_chat.messages if message.text]


async def test_anonymous_start(bot_user, bot_chat, anonymous_container: Container) -> None:
    await bot_user.send("/start")
    texts = _texts(bot_chat)
    assert any("пускаю" in text for text in texts)
    user = await anonymous_container.db.users.get(bot_user.user.id)
    assert user is not None and not user.is_active


async def test_access_request_approved_flow(
    bot_user,
    bot_chat,
    bot_env,
    anonymous_container: Container,
) -> None:
    await bot_user.send("/start")
    await bot_user.send(ACCESS_REQUEST_BUTTON)
    user_id = bot_user.user.id
    request = await anonymous_container.db.access_requests.get_pending(user_id)
    assert request is not None
    admin_chat = bot_env.chat(999999)
    assert any("просит доступ" in text for text in _texts(admin_chat))

    admin = bot_env.user(999999).in_(999999)
    admin_chat = bot_env.chat(999999)
    await admin.click(AccessCB(action="ask_approve", request_id=request.id).pack())
    assert admin_chat.messages[-1].text is not None
    assert "Подтверди доступ" in admin_chat.messages[-1].text
    confirm_message = admin_chat.messages[-1]
    assert confirm_message.reply_markup is not None
    confirm_buttons = [button.text for row in confirm_message.reply_markup.inline_keyboard for button in row]
    assert "✅ Да, разрешить" in confirm_buttons
    assert "❌ Отмена" in confirm_buttons
    await admin.click(AccessCB(action="approve", request_id=request.id).pack())
    user = await anonymous_container.db.users.get(user_id)
    assert user is not None and user.is_active
    stored = await anonymous_container.db.access_requests.get(request.id)
    assert stored is not None and stored.status.value == "approved"
    assert any("А вот и список" in text for text in _texts(bot_chat))
    assert not any("Аппрув" in text for text in _texts(bot_chat))


async def test_access_request_rejected_flow(
    bot_user,
    bot_chat,
    bot_env,
    anonymous_container: Container,
) -> None:
    await bot_user.send(ACCESS_REQUEST_BUTTON)
    user_id = bot_user.user.id
    request = await anonymous_container.db.access_requests.get_pending(user_id)
    assert request is not None
    admin = bot_env.user(999999).in_(999999)
    await admin.click(AccessCB(action="reject", request_id=request.id).pack())
    user = await anonymous_container.db.users.get(user_id)
    assert user is not None and not user.is_active
    stored = await anonymous_container.db.access_requests.get(request.id)
    assert stored is not None and stored.status.value == "rejected"
    assert any("не пустил" in text or "без доступа" in text for text in _texts(bot_chat))


async def test_access_history_approves_rejected_request(
    bot_user,
    bot_chat,
    bot_env,
    anonymous_container: Container,
) -> None:
    await bot_user.send(ACCESS_REQUEST_BUTTON)
    user_id = bot_user.user.id
    request = await anonymous_container.db.access_requests.get_pending(user_id)
    assert request is not None
    admin = bot_env.user(999999).in_(999999)
    admin_chat = bot_env.chat(999999)
    await admin.click(AccessCB(action="reject", request_id=request.id).pack())
    access_message = admin_chat.messages[-1]
    assert access_message.reply_markup is not None
    access_buttons = [button.text for row in access_message.reply_markup.inline_keyboard for button in row]
    assert "🕘 Просмотр истории" in access_buttons

    await admin.click(AdminCB(action="access_history").pack())
    history_text = admin_chat.messages[-1].text
    assert history_text is not None
    assert "История заявок" in history_text
    assert "Отклонена" in history_text
    assert "Записей: 1" in history_text
    history_message = admin_chat.messages[-1]
    assert history_message.reply_markup is not None
    history_buttons = [button.text for row in history_message.reply_markup.inline_keyboard for button in row]
    assert any(text.startswith("✅ Одобрить") for text in history_buttons)

    await admin.click(AccessHistoryCB(action="ask_approve", request_id=request.id, page=0).pack())
    confirm_text = admin_chat.messages[-1].text
    assert confirm_text is not None
    assert "Подтверди доступ" in confirm_text
    confirm_message = admin_chat.messages[-1]
    assert confirm_message.reply_markup is not None
    confirm_buttons = [button.text for row in confirm_message.reply_markup.inline_keyboard for button in row]
    assert "✅ Да, одобрить" in confirm_buttons

    await admin.click(AccessHistoryCB(action="approve", request_id=request.id, page=0).pack())
    user = await anonymous_container.db.users.get(user_id)
    assert user is not None and user.is_active
    stored = await anonymous_container.db.access_requests.get(request.id)
    assert stored is not None and stored.status.value == "approved"
    assert any("А вот и список" in text for text in _texts(bot_chat))
    updated_text = admin_chat.messages[-1].text
    assert updated_text is not None
    assert "Одобрена" in updated_text


async def test_access_request_message_chat_flow(
    bot_user,
    bot_chat,
    bot_env,
    anonymous_container: Container,
) -> None:
    await bot_user.send(ACCESS_REQUEST_BUTTON)
    user_id = bot_user.user.id
    request = await anonymous_container.db.access_requests.get_pending(user_id)
    assert request is not None
    admin = bot_env.user(999999).in_(999999)
    admin_chat = bot_env.chat(999999)

    request_message = admin_chat.messages[-1]
    assert request_message.reply_markup is not None
    request_buttons = [button.text for row in request_message.reply_markup.inline_keyboard for button in row]
    assert "✉️ Написать" in request_buttons

    await admin.click(AccessCB(action="message", request_id=request.id).pack())
    assert any("Напиши сообщение пользователю" in text for text in _texts(admin_chat))
    await admin.send("Уточни, пожалуйста, кто ты?")
    assert any("Сообщение отправлено" in text for text in _texts(admin_chat))

    user_message = bot_chat.messages[-1]
    assert user_message.text is not None
    assert "Админ спрашивает насчёт вашей заявки" in user_message.text
    assert "Уточни, пожалуйста, кто ты?" in user_message.text
    assert user_message.reply_markup is not None
    reply_buttons = [button.text for row in user_message.reply_markup.inline_keyboard for button in row]
    assert "💬 Ответить на сообщение" in reply_buttons

    await bot_user.click(AccessReplyCB(request_id=request.id).pack())
    assert any("Напиши ответ админу" in text for text in _texts(bot_chat))
    await bot_user.send("Я Ваня, друг админа")
    assert any("Ответ отправлен админу" in text for text in _texts(bot_chat))
    assert any("Я Ваня, друг админа" in text for text in _texts(admin_chat))

    await admin.click(AccessCB(action="message", request_id=request.id).pack())
    await admin.send("Ок, сейчас пущу")
    assert any("Ок, сейчас пущу" in text for text in _texts(bot_chat))


async def test_access_chat_closed_after_approval(
    bot_user,
    bot_chat,
    bot_env,
    anonymous_container: Container,
) -> None:
    await bot_user.send(ACCESS_REQUEST_BUTTON)
    request = await anonymous_container.db.access_requests.get_pending(bot_user.user.id)
    assert request is not None
    admin = bot_env.user(999999).in_(999999)
    admin_chat = bot_env.chat(999999)
    await admin.click(AccessCB(action="message", request_id=request.id).pack())
    await admin.send("Вопрос до решения")
    assert any("Админ спрашивает" in text for text in _texts(bot_chat))
    await admin.click(AccessCB(action="ask_approve", request_id=request.id).pack())
    await admin.click(AccessCB(action="approve", request_id=request.id).pack())
    assert any("А вот и список" in text for text in _texts(bot_chat))

    before_bot = len(bot_chat.messages)
    await bot_user.click(AccessReplyCB(request_id=request.id).pack())
    assert len(bot_chat.messages) == before_bot
    assert not any("Напиши ответ админу" in text for text in _texts(bot_chat))
    assert admin_chat.messages[-1].text is not None


async def test_access_history_empty(
    bot_user,
    bot_chat,
    app_container: Container,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("🛠 Админ")
    await bot_user.click(AdminCB(action="access").pack())
    access_message = bot_chat.messages[-1]
    assert access_message.reply_markup is not None
    access_buttons = [button.text for row in access_message.reply_markup.inline_keyboard for button in row]
    assert "🕘 Просмотр истории" in access_buttons

    await bot_user.click(AdminCB(action="access_history").pack())
    assert any("История заявок пуста" in text for text in _texts(bot_chat))
    history_message = bot_chat.messages[-1]
    assert history_message.reply_markup is not None
    history_buttons = [button.text for row in history_message.reply_markup.inline_keyboard for button in row]
    assert "← К заявкам" in history_buttons


async def test_access_request_banned_flow(
    bot_user,
    bot_chat,
    bot_env,
    anonymous_container: Container,
) -> None:
    await bot_user.send(ACCESS_REQUEST_BUTTON)
    user_id = bot_user.user.id
    request = await anonymous_container.db.access_requests.get_pending(user_id)
    assert request is not None
    admin = bot_env.user(999999).in_(999999)
    await admin.click(AccessCB(action="ban", request_id=request.id).pack())
    assert await anonymous_container.db.banned_users.get(user_id) is not None

    before = len(_texts(bot_chat))
    await bot_user.send("/start")
    assert len(_texts(bot_chat)) == before + 1
    assert not any("пускаю" in text for text in _texts(bot_chat))


async def test_code_entry_cancel_returns_to_access_screen(
    bot_user,
    bot_chat,
    anonymous_container: Container,
) -> None:
    await bot_user.send("/start")
    await bot_user.send(ACCESS_CODE_BUTTON)
    assert any("пригласительный код" in text for text in _texts(bot_chat))
    await bot_user.send(CANCEL_BUTTON)
    assert any("вернулись" in text for text in _texts(bot_chat))
    user = await anonymous_container.db.users.get(bot_user.user.id)
    assert user is not None and not user.is_active


async def test_feedback_from_access_screen(
    bot_user,
    bot_chat,
    anonymous_container: Container,
) -> None:
    await bot_user.send(ACCESS_FEEDBACK_BUTTON)
    assert any("придумай" in text for text in _texts(bot_chat))
    await bot_user.send("Пустите, я свой")
    await bot_user.click(ConfirmCB(flow="feedback", action="yes").pack())
    assert any("Готово" in text for text in _texts(bot_chat))
    feedback = await anonymous_container.db.feedback.list_recent(10)
    assert feedback and feedback[0].text == "Пустите, я свой"


async def test_feedback_cancel_from_access_screen(
    bot_user,
    bot_chat,
    anonymous_container: Container,
) -> None:
    await bot_user.send(ACCESS_FEEDBACK_BUTTON)
    await bot_user.send(CANCEL_BUTTON)
    assert any("вернулись" in text for text in _texts(bot_chat))


async def test_cancel_command_for_anonymous(
    bot_user,
    bot_chat,
    anonymous_container: Container,
) -> None:
    await bot_user.send("/cancel")
    assert any("пускаю" in text for text in _texts(bot_chat))


async def test_access_request_pending_and_cooldown(
    bot_user,
    bot_chat,
    bot_env,
    anonymous_container: Container,
) -> None:
    await bot_user.send(ACCESS_REQUEST_BUTTON)
    await bot_user.send(ACCESS_REQUEST_BUTTON)
    assert any("уже" in text for text in _texts(bot_chat))
    request = await anonymous_container.db.access_requests.get_pending(bot_user.user.id)
    assert request is not None
    admin = bot_env.user(999999).in_(999999)
    await admin.click(AccessCB(action="reject", request_id=request.id).pack())
    await bot_user.send(ACCESS_REQUEST_BUTTON)
    assert any("мин" in text for text in _texts(bot_chat))


async def test_access_buttons_for_active_user(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("/register")
    assert any("уже зарегистрирован" in text for text in _texts(bot_chat))
    await bot_user.send(ACCESS_CODE_BUTTON)
    assert any("уже зарегистрирован" in text for text in _texts(bot_chat))
    await bot_user.send(ACCESS_REQUEST_BUTTON)
    assert any("Главное меню" in text for text in _texts(bot_chat))


async def test_registration_flow(bot_user, bot_chat, anonymous_container: Container) -> None:
    await anonymous_container.db.invites.create_many(
        ["FLOWCODE123"],
        created_by=None,
        now=anonymous_container.clock.now(),
    )
    await bot_user.send("/register")
    assert not any(message.text == "/register" for message in bot_chat.messages)
    assert any("пригласительный код" in text for text in _texts(bot_chat))

    await bot_user.send("FLOWCODE123")
    assert not any(message.text == "FLOWCODE123" for message in bot_chat.messages)
    texts = _texts(bot_chat)
    assert any("успешной регистрацией" in text for text in texts)
    assert any("А вот и список" in text for text in texts)
    user = await anonymous_container.db.users.get(bot_user.user.id)
    assert user is not None and user.is_active


async def test_search_flow(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("/find")
    assert any("Выбери дату" in text for text in _texts(bot_chat))

    await bot_user.click(CalendarCB(flow="search", action="day", year=2026, month=12, day=10).pack())
    assert any("Укажи маршрут" in text for text in _texts(bot_chat))

    await bot_user.click(
        CityCB(
            flow="search",
            action="set",
            date="2026-12-10",
            from_id="-",
            to_id="-",
            city_id="c620127",
            side="from",
        ).pack()
    )
    await bot_user.click(
        CityCB(
            flow="search",
            action="set",
            date="2026-12-10",
            from_id="c620127",
            to_id="-",
            city_id="c625144",
            side="to",
        ).pack()
    )
    await bot_user.click(
        CityCB(
            flow="search",
            action="submit",
            date="2026-12-10",
            from_id="c620127",
            to_id="c625144",
        ).pack()
    )
    texts = _texts(bot_chat)
    assert any("Витебск → Минск" in text for text in texts)
    assert any("Свободно 2 места" in text for text in texts)


async def test_notify_flow(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("/notify")
    await bot_user.click(CalendarCB(flow="notify", action="next", year=2026, month=12).pack())
    await bot_user.click(CalendarCB(flow="notify", action="day", year=2027, month=1, day=4).pack())
    texts = _texts(bot_chat)
    assert any("Отслеживаемые даты" in text for text in texts)
    subscriptions = await app_container.db.notifications.list_active(bot_user.user.id)
    assert len(subscriptions) == 1


async def test_start_existing_user(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("/start")
    assert not any(message.text == "/start" for message in bot_chat.messages)
    texts = _texts(bot_chat)
    assert any("Главное меню" in text for text in texts)
    assert not any("А вот и список" in text for text in texts)
    assert not any("Я бот, который" in text for text in texts)
    assert bot_chat.messages[-1].text is not None
    assert "Главное меню" in bot_chat.messages[-1].text


async def test_registration_invalid_code(bot_user, bot_chat, anonymous_container: Container) -> None:
    await bot_user.send("/register")
    await bot_user.send("WRONGCODE")
    assert any("Код неверный" in text or "Код не подходит" in text for text in _texts(bot_chat))


async def test_track_flow(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("/track")
    await bot_user.click(CalendarCB(flow="track", action="day", year=2026, month=12, day=10).pack())
    await bot_user.click(
        CityCB(
            flow="track",
            action="set",
            date="2026-12-10",
            from_id="-",
            to_id="-",
            city_id="c620127",
            side="from",
        ).pack()
    )
    await bot_user.click(
        CityCB(
            flow="track",
            action="set",
            date="2026-12-10",
            from_id="c620127",
            to_id="-",
            city_id="c625144",
            side="to",
        ).pack()
    )
    await bot_user.click(
        CityCB(
            flow="track",
            action="submit",
            date="2026-12-10",
            from_id="c620127",
            to_id="c625144",
        ).pack()
    )
    await bot_user.click(
        TimeCB(
            flow="track",
            date="2026-12-10",
            from_id="c620127",
            to_id="c625144",
            time="0430",
            free_seats=0,
        ).pack()
    )
    assert any("Твои маршрутки" in text for text in _texts(bot_chat))
    tracks = await app_container.db.tracks.list_active(bot_user.user.id)
    assert len(tracks) == 1
    track = tracks[0]
    await bot_user.click(TrackCB(action="delete", track_id=track.id).pack())
    updated = await app_container.db.tracks.get(track.id)
    assert updated is not None and updated.status.value == "cancelled"


async def test_track_flow_with_autobook_enabled_does_not_require_account(
    bot_user,
    bot_chat,
    app_container: Container,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await app_container.db.users.set_auto_book(
        bot_user.user.id,
        enabled=True,
        limit=3,
        now=app_container.clock.now(),
    )
    await bot_user.send("/track")
    await bot_user.click(CalendarCB(flow="track", action="day", year=2026, month=12, day=10).pack())
    await bot_user.click(
        CityCB(
            flow="track",
            action="set",
            date="2026-12-10",
            from_id="-",
            to_id="-",
            city_id="c620127",
            side="from",
        ).pack()
    )
    await bot_user.click(
        CityCB(
            flow="track",
            action="set",
            date="2026-12-10",
            from_id="c620127",
            to_id="-",
            city_id="c625144",
            side="to",
        ).pack()
    )
    await bot_user.click(
        CityCB(
            flow="track",
            action="submit",
            date="2026-12-10",
            from_id="c620127",
            to_id="c625144",
        ).pack()
    )
    await bot_user.click(
        TimeCB(
            flow="track",
            date="2026-12-10",
            from_id="c620127",
            to_id="c625144",
            time="0430",
            free_seats=0,
        ).pack()
    )
    assert not any("Шаг 1 из 2" in text for text in _texts(bot_chat))
    tracks = await app_container.db.tracks.list_active(bot_user.user.id)
    assert len(tracks) == 1
    assert not tracks[0].auto_book
    assert any("Твои маршрутки" in text for text in _texts(bot_chat))
    track_message = bot_chat.messages[-1]
    assert track_message.reply_markup is not None
    track_buttons = [button.text for row in track_message.reply_markup.inline_keyboard for button in row]
    assert "🤖" in track_buttons


async def test_notify_delete_flow(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("/notify")
    await bot_user.click(CalendarCB(flow="notify", action="next", year=2026, month=12).pack())
    await bot_user.click(CalendarCB(flow="notify", action="day", year=2027, month=1, day=4).pack())
    subscriptions = await app_container.db.notifications.list_active(bot_user.user.id)
    assert len(subscriptions) == 1
    await bot_user.click(NotifyCB(action="delete", subscription_id=subscriptions[0].id).pack())
    assert await app_container.db.notifications.list_active(bot_user.user.id) == []


async def test_feedback_flow(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("/feedback")
    assert not any(message.text == "/feedback" for message in bot_chat.messages)
    await bot_user.send("   ")
    assert any("пустое" in text.lower() for text in _texts(bot_chat))
    assert not any(message.text == "   " for message in bot_chat.messages)
    await bot_user.send("x" * (MAX_FEEDBACK_LENGTH + 1))
    assert any("Слишком длинное" in text and str(MAX_FEEDBACK_LENGTH) in text for text in _texts(bot_chat))
    assert await app_container.db.feedback.list_recent(10) == []

    await bot_user.send("  Hello from the flow test  ")
    assert not any(message.text == "  Hello from the flow test  " for message in bot_chat.messages)
    confirm_message = bot_chat.messages[-1]
    assert confirm_message.text is not None
    assert "Отправляем сообщение?" in confirm_message.text
    assert "Hello from the flow test" in confirm_message.text
    assert "предпросмотр" not in confirm_message.text.lower()
    assert "кстати" not in confirm_message.text.lower()
    markup = confirm_message.reply_markup
    assert markup is not None
    assert [button.text for row in markup.inline_keyboard for button in row] == [
        "Отправить",
        "Отмена",
    ]
    await bot_user.click(ConfirmCB(flow="feedback", action="yes").pack())
    assert any("Готово" in text for text in _texts(bot_chat))
    feedback = await app_container.db.feedback.list_recent(10)
    assert feedback and feedback[0].text == "Hello from the flow test"
    stored_user = await app_container.db.users.get(bot_user.user.id)
    assert stored_user is not None
    texts = [message.text for message in bot_chat.messages]
    admin_message = f"#info:{stored_user.display_name}\nHello from the flow test"
    assert admin_message in texts
    assert "намяукал" not in admin_message


async def test_favorites_and_menu(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("/start")
    messages_before = len(bot_chat.messages)
    await bot_user.click(MenuCB(action="favorites").pack())
    assert any("Избранные маршруты" in text or "нет избранных" in text for text in _texts(bot_chat))
    assert len(bot_chat.messages) == messages_before
    await bot_user.click(MenuCB(action="menu").pack())
    await bot_user.click(MenuCB(action="more").pack())
    assert any("Ещё" in text for text in _texts(bot_chat))
    await bot_user.click(MenuCB(action="description").pack())
    assert any("Текущая версия" in text for text in _texts(bot_chat))
    await bot_user.click(MenuCB(action="more").pack())
    more_message = bot_chat.messages[-1]
    assert more_message.reply_markup is not None
    assert not any(button.text == "❓ FAQ" for row in more_message.reply_markup.inline_keyboard for button in row)
    assert not any("Часто задаваемые вопросы" in text for text in _texts(bot_chat))


async def test_menu_actions_edit_message_in_place(
    bot_user,
    bot_chat,
    app_container: Container,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("/start")
    messages_before = len(bot_chat.messages)
    await bot_user.click(MenuCB(action="notify").pack())
    assert len(bot_chat.messages) == messages_before
    assert any("Выбери дату" in text for text in _texts(bot_chat))
    await bot_user.click(CalendarCB(flow="notify", action="next", year=2026, month=12).pack())
    await bot_user.click(CalendarCB(flow="notify", action="day", year=2027, month=1, day=4).pack())
    assert len(bot_chat.messages) == messages_before
    assert any("Отслеживаемые даты" in text for text in _texts(bot_chat))
    await bot_user.click(MenuCB(action="menu").pack())
    assert len(bot_chat.messages) == messages_before
    assert any("Главное меню" in text for text in _texts(bot_chat))


async def test_fallback_natural_language(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("Витебск Минск завтра")
    assert not any(message.text == "Витебск Минск завтра" for message in bot_chat.messages)
    assert any("Витебск → Минск" in text for text in _texts(bot_chat))
    assert bot_chat.messages[-1].text is not None
    assert "Витебск → Минск" in bot_chat.messages[-1].text


async def test_admin_flow(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("🛠 Админ")
    assert any("Администрирование" in text for text in _texts(bot_chat))
    assert bot_chat.messages[-1].text is not None
    assert "Выбери раздел" in bot_chat.messages[-1].text
    assert "/" not in bot_chat.messages[-1].text
    await bot_user.click(AdminCB(action="users").pack())
    assert any("Пользователи" in text and "стр. 1/1" in text for text in _texts(bot_chat))
    assert any("Всего: 1" in text for text in _texts(bot_chat))
    await bot_user.click(MenuCB(action="admin").pack())
    await bot_user.click(AdminCB(action="access").pack())
    assert any("Новых заявок" in text for text in _texts(bot_chat))
    await bot_user.click(MenuCB(action="admin").pack())
    await bot_user.click(AdminCB(action="invites").pack())
    assert any("пригласительные" in text.lower() for text in _texts(bot_chat))
    await bot_user.click(AdminCB(action="invites_create").pack())
    assert any("пригласительных кодов" in text for text in _texts(bot_chat))
    await bot_user.click(AdminCB(action="invites_prune").pack())
    assert any("архив" in text for text in _texts(bot_chat))
    await bot_user.click(MenuCB(action="admin").pack())
    await bot_user.click(AdminCB(action="system").pack())
    assert any("Система" in text for text in _texts(bot_chat))
    await bot_user.click(MenuCB(action="admin").pack())
    await bot_user.click(AdminCB(action="db").pack())
    assert any("База данных" in text for text in _texts(bot_chat))
    await bot_user.click(MenuCB(action="admin").pack())
    await bot_user.click(AdminCB(action="announcement").pack())
    await bot_user.send("Test announcement")
    await bot_user.click(ConfirmCB(flow="announcement", action="yes").pack())
    assert any("Объявление отправлено" in text for text in _texts(bot_chat))
    await bot_user.click(MenuCB(action="admin").pack())
    await bot_user.click(AdminCB(action="test").pack())
    assert any("Настройки теста" in text for text in _texts(bot_chat))
    await bot_user.click(MenuCB(action="admin").pack())
    await bot_user.click(AdminCB(action="system").pack())
    await bot_user.click(AdminCB(action="exit").pack())
    assert any("Внимание" in text for text in _texts(bot_chat))


async def test_admin_test_settings_defaults_and_track_only(
    bot_user,
    bot_chat,
    app_container: Container,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("🛠 Админ")
    await bot_user.click(AdminCB(action="test").pack())
    texts = _texts(bot_chat)
    assert any("Настройки теста" in text for text in texts)
    assert any("Track + Autobook" in text for text in texts)
    assert any("Для Autobook нужны привязанный аккаунт Atlasbus" in text for text in texts)

    await bot_user.click(AdminCB(action="test_run", autobook=True).pack())
    assert not any("Статус подключения" in text for text in _texts(bot_chat))

    await bot_user.click(AdminCB(action="test_settings", autobook=False).pack())
    assert any("Только Track" in text and "Autobook выключен" in text for text in _texts(bot_chat))
    await bot_user.click(AdminCB(action="test_run", autobook=False).pack())
    texts = _texts(bot_chat)
    assert any("Статус подключения" in text for text in texts)
    assert any("Autobook не запускался" in text for text in texts)
    assert not any("Билет забронирован автоматически" in text for text in texts)


async def test_admin_autobook_test_runs_user_flow(
    bot_user,
    bot_chat,
    app_container: Container,
    atlas_client: FakeAtlasClient,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await _prepare_autobook(app_container, bot_user.user.id)
    app_container.provider.rides[0] = replace(
        app_container.provider.rides[0],
        free_seats=2,
        ride_id="ride-1",
        operator_id="652",
    )
    await bot_user.send("🛠 Админ")
    await bot_user.click(AdminCB(action="test").pack())
    texts = _texts(bot_chat)
    assert any("Настройки теста" in text for text in texts)
    assert any("Track + Autobook" in text for text in texts)
    assert any("Интеграция Atlasbus настроена" in text for text in texts)
    assert any("Autobook проверит всё как у пользователя" in text for text in texts)

    await bot_user.click(AdminCB(action="test_run", autobook=True).pack())
    texts = _texts(bot_chat)
    assert any("Статус подключения" in text for text in texts)
    assert any("Появились свободные места" in text for text in texts)
    assert any("Автобронирование включено" in text for text in texts)
    assert any("Билет забронирован автоматически" in text for text in texts)
    assert any("Autobook: билет забронирован" in text for text in texts)
    assert any("как обычному пользователю" in text for text in texts)
    assert atlas_client.confirmed_orders == ["atlas-order-1"]
    assert atlas_client.order_requests


async def test_start_extra_commands(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("/description")
    assert any("Текущая версия" in text for text in _texts(bot_chat))
    before_faq = len(_texts(bot_chat))
    await bot_user.send("/faq")
    assert not any("Часто задаваемые вопросы" in text for text in _texts(bot_chat)[before_faq:])
    await bot_user.send("/extra")
    extra_texts = _texts(bot_chat)
    assert any("дополнительные возможности" in text for text in extra_texts)
    assert not any("/extra_admin" in text for text in extra_texts)
    await bot_user.send("/menu")
    assert any("Главное меню" in text for text in _texts(bot_chat))
    assert not any("Кнопки на месте" in text for text in _texts(bot_chat))
    await bot_user.send("/secret")
    assert any("по пиву" in text for text in _texts(bot_chat))
    await bot_user.send("/help")
    assert any("дополнительные возможности" in text for text in _texts(bot_chat))
    before = len(_texts(bot_chat))
    await bot_user.send("/cancel")
    assert len(_texts(bot_chat)) > before


async def test_admin_panel_buttons(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("🛠 Админ")
    await bot_user.click(AdminCB(action="users").pack())
    assert any("Пользователи" in text for text in _texts(bot_chat))
    await bot_user.click(MenuCB(action="admin").pack())
    await bot_user.click(AdminCB(action="access").pack())
    assert any("Новых заявок" in text for text in _texts(bot_chat))
    await bot_user.click(MenuCB(action="admin").pack())
    await bot_user.click(AdminCB(action="db").pack())
    assert any("База данных:" in text for text in _texts(bot_chat))
    await bot_user.click(AdminCB(action="db_full").pack())
    assert any("База данных (полностью)" in text for text in _texts(bot_chat))
    await bot_user.click(MenuCB(action="admin").pack())
    await bot_user.click(AdminCB(action="invites").pack())
    assert any("пригласительные" in text.lower() for text in _texts(bot_chat))
    await bot_user.click(AdminCB(action="invites_create").pack())
    assert any("сгенерированы" in text for text in _texts(bot_chat))
    await bot_user.click(AdminCB(action="invites_prune").pack())
    assert any("архив" in text for text in _texts(bot_chat))
    await bot_user.click(MenuCB(action="admin").pack())
    await bot_user.click(AdminCB(action="system").pack())
    assert any("Система" in text for text in _texts(bot_chat))

    victim = make_profile(user_id=777778, username="victim")
    await app_container.db.users.create(
        victim,
        role=UserRole.USER,
        timezone="Europe/Minsk",
        now=app_container.clock.now(),
    )
    await bot_user.click(MenuCB(action="admin").pack())
    await bot_user.click(AdminCB(action="users").pack())
    await bot_user.click(AdminUserCB(action="open", user_id=victim.user_id, page=0).pack())
    assert any("Настройки пользователя" in text for text in _texts(bot_chat))
    await bot_user.click(AdminUserCB(action="ask_ban", user_id=victim.user_id, page=0).pack())
    assert any("Забанить пользователя" in text for text in _texts(bot_chat))
    await bot_user.click(ConfirmCB(flow="user_ban", action="yes", user_id=victim.user_id, page=0).pack())
    user = await app_container.db.users.get(victim.user_id)
    assert user is not None and not user.is_active
    assert await app_container.db.banned_users.get(victim.user_id) is not None


async def test_admin_text_commands_removed(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("🛠 Админ")
    assert any("Администрирование" in text for text in _texts(bot_chat))
    commands = (
        "/admin",
        "/users",
        "/access_requests",
        "/db -f",
        "/invite_codes",
        "/invite_codes_create",
        "/invite_codes_prune 3",
        "/system",
        "/ban",
        "/autobook 777777",
        "/announcement",
        "/exit",
        "/test",
        "/extra_admin",
    )
    for command in commands:
        before = len(_texts(bot_chat))
        await bot_user.send(command)
        new_texts = _texts(bot_chat)[before:]
        assert not any(
            marker in text
            for text in new_texts
            for marker in (
                "Администрирование",
                "Пользователи",
                "База данных:",
                "Доступные пригласительные",
                "⚙️ *Система*",
                "Новых заявок",
                "сгенерированы",
                "архив",
            )
        ), command


async def test_admin_users_pagination_and_details(
    bot_user,
    bot_chat,
    app_container: Container,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    now = app_container.clock.now()
    for index in range(11):
        user_id = 700000 + index
        profile = make_profile(user_id=user_id, username=f"user{index}")
        await app_container.db.users.create(
            profile,
            role=UserRole.USER,
            timezone="Europe/Minsk",
            now=now,
            is_active=index != 10,
        )
    travel_date = app_container.clock.today() + timedelta(days=2)
    await app_container.db.notifications.create(700000, travel_date, now)
    await app_container.db.tracks.create(700000, travel_date, "Витебск", "Минск", time(4, 30), now)
    await app_container.db.favorites.add(700000, "Витебск", "Минск", None, now)

    await bot_user.send("🛠 Админ")
    await bot_user.click(AdminCB(action="users").pack())
    page1 = bot_chat.messages[-1].text
    assert page1 is not None
    assert "Пользователи" in page1
    assert "стр. 1/3" in page1
    assert "Всего: 12 · активных: 11" in page1
    assert "🟢 Активные" in page1
    assert "700000" in page1
    assert "Сейчас: 🔔 1 · 🚌 1 · ⭐ 1" in page1
    assert "Лимиты: 🚌 10 · 🔔 50" in page1
    assert "с 05.12.2026" in page1
    assert len(page1) <= 4096

    await bot_user.click(AdminCB(action="users", page=1).pack())
    page2 = bot_chat.messages[-1].text
    assert page2 is not None
    assert "стр. 2/3" in page2
    assert "700004" in page2
    assert "700000" not in page2
    assert len(page2) <= 4096

    await bot_user.click(AdminCB(action="users", page=2).pack())
    page3 = bot_chat.messages[-1].text
    assert page3 is not None
    assert "стр. 3/3" in page3
    assert "700010" in page3
    assert "⚪️ Без доступа" in page3
    assert "⚪️ неактивен" in page3
    assert len(page3) <= 4096


async def test_admin_user_settings_limits_and_autobook(
    bot_user,
    bot_chat,
    app_container: Container,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    victim = make_profile(user_id=777778, username="victim")
    await app_container.db.users.create(
        victim,
        role=UserRole.USER,
        timezone="Europe/Minsk",
        now=app_container.clock.now(),
    )
    await bot_user.send("🛠 Админ")
    await bot_user.click(AdminCB(action="users").pack())
    await bot_user.click(AdminUserCB(action="open", user_id=victim.user_id, page=0).pack())
    assert any("Настройки пользователя" in text for text in _texts(bot_chat))
    assert any("🔔 Напоминания: 50" in text for text in _texts(bot_chat))
    assert any("🚌 Маршрутки: 10" in text for text in _texts(bot_chat))
    messages_before = len(bot_chat.messages)

    await bot_user.click(AdminUserCB(action="limit_notify", user_id=victim.user_id, value=-1, page=0).pack())
    user = await app_container.db.users.get(victim.user_id)
    assert user is not None and user.notify_limit == 49
    await bot_user.click(AdminUserCB(action="limit_track", user_id=victim.user_id, value=-1, page=0).pack())
    user = await app_container.db.users.get(victim.user_id)
    assert user is not None and user.track_limit == 9
    await bot_user.click(AdminUserCB(action="limit_autobook", user_id=victim.user_id, value=1, page=0).pack())
    user = await app_container.db.users.get(victim.user_id)
    assert user is not None and user.auto_book_track_limit == 11
    await bot_user.click(AdminUserCB(action="autobook_toggle", user_id=victim.user_id, page=0).pack())
    user = await app_container.db.users.get(victim.user_id)
    assert user is not None and user.auto_book_enabled
    assert len(bot_chat.messages) == messages_before

    await bot_user.click(AdminUserCB(action="back_list", page=0).pack())
    assert any(
        "Лимиты:" in text and "🤖 11" in text and "🚌 9" in text and "🔔 49" in text for text in _texts(bot_chat)
    )

    await bot_user.click(AdminUserCB(action="open", user_id=victim.user_id, page=0).pack())
    await bot_user.click(AdminUserCB(action="autobook_toggle", user_id=victim.user_id, page=0).pack())
    user = await app_container.db.users.get(victim.user_id)
    assert user is not None and not user.auto_book_enabled
    await bot_user.click(AdminUserCB(action="limit_autobook", user_id=victim.user_id, value=-1, page=0).pack())
    user = await app_container.db.users.get(victim.user_id)
    assert user is not None and user.auto_book_track_limit == 10


async def test_admin_extra_callbacks(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("🛠 Админ")
    await bot_user.click(AdminCB(action="invites").pack())
    assert any("пригласительные" in text.lower() for text in _texts(bot_chat))
    await bot_user.send("🛠 Админ")
    await bot_user.click(AdminCB(action="announcement").pack())
    await bot_user.send("Текст объявления")
    assert not any(message.text == "Текст объявления" for message in bot_chat.messages)
    await bot_user.send("Отправить")
    assert not any(message.text == "Отправить" for message in bot_chat.messages)
    assert any("Объявление отправлено" in text for text in _texts(bot_chat))
    await bot_user.click(MenuCB(action="admin").pack())
    await bot_user.click(MenuCB(action="menu").pack())
    assert any("Главное меню" in text for text in _texts(bot_chat))
    await bot_user.send("🛠 Админ")
    await bot_user.click(AdminCB(action="system").pack())
    await bot_user.click(AdminCB(action="exit").pack())
    await bot_user.send("нет")
    assert any(marker in text.lower() for text in _texts(bot_chat) for marker in ("отмен", "ладно", "отбой"))


async def test_ban_errors_and_admin_protection(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("🛠 Админ")
    assert await app_container.ban_user(bot_user.user.id, banned_by=bot_user.user.id) is None
    assert await app_container.deny_user(bot_user.user.id, admin_id=bot_user.user.id) is None
    user = await app_container.db.users.get(bot_user.user.id)
    assert user is not None and user.is_active
    assert await app_container.db.banned_users.get(bot_user.user.id) is None


async def test_admin_logs_screen(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    log_path = app_container.settings.resolved_log_file
    log_path.parent.mkdir(parents=True, exist_ok=True)
    levels = ["info", "warning", "info", "error", "info", "warning", "info", "critical"]
    lines = [
        json.dumps(
            {
                "timestamp": f"2026-12-25T10:0{index}:00Z",
                "level": level,
                "logger": "bus_bot.test",
                "event": f"log.event{index}",
                "user_id": index,
            },
            ensure_ascii=False,
        )
        for index, level in enumerate(levels)
    ]
    log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    await bot_user.send("🛠 Админ")
    await bot_user.click(AdminCB(action="logs").pack())
    first_text = bot_chat.messages[-1].text
    assert first_text is not None
    assert "Логи" in first_text
    assert "стр. 1/2" in first_text
    assert "Записей: 8" in first_text
    assert "log.event7" in first_text
    assert "CRITICAL" in first_text
    assert "log.event0" not in first_text

    await bot_user.click(LogsCB(action="page", level="all", page=1).pack())
    second_text = bot_chat.messages[-1].text
    assert second_text is not None
    assert "стр. 2/2" in second_text
    assert "log.event0" in second_text
    assert "log.event1" in second_text

    await bot_user.click(LogsCB(action="filter", level="error", page=0).pack())
    error_text = bot_chat.messages[-1].text
    assert error_text is not None
    assert "ERROR" in error_text
    assert "Записей: 1" in error_text
    assert "log.event3" in error_text
    assert "log.event7" not in error_text

    await bot_user.click(LogsCB(action="filter", level="all", page=0).pack())
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(
            json.dumps(
                {
                    "timestamp": "2026-12-25T10:09:00Z",
                    "level": "info",
                    "logger": "bus_bot.test",
                    "event": "log.fresh",
                },
                ensure_ascii=False,
            )
            + "\n"
        )
    await bot_user.click(LogsCB(action="refresh", level="all", page=0).pack())
    refreshed_text = bot_chat.messages[-1].text
    assert refreshed_text is not None
    assert "log.fresh" in refreshed_text
    assert "Записей: 9" in refreshed_text


async def test_admin_system_restart_confirmation(
    bot_user,
    bot_chat,
    app_container: Container,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("🛠 Админ")
    await bot_user.click(AdminCB(action="system").pack())
    assert any("Система" in text for text in _texts(bot_chat))
    await bot_user.click(AdminCB(action="restart").pack())
    assert any("Перезагрузить бота" in text for text in _texts(bot_chat))
    await bot_user.click(AdminCB(action="system").pack())
    assert any("*Система*" in text or "Система" in text for text in _texts(bot_chat))

    stopped = 0

    async def fake_stop_polling(*args: object, **kwargs: object) -> None:
        nonlocal stopped
        stopped += 1

    monkeypatch.setattr(app_container.dispatcher, "stop_polling", fake_stop_polling)
    await bot_user.click(AdminCB(action="restart").pack())
    await bot_user.click(ConfirmCB(flow="restart", action="yes").pack())
    assert app_container.restart_event.is_set()
    assert app_container.shutdown_event.is_set()
    assert stopped == 1
    assert any("Перезагрузка запущена" in text for text in _texts(bot_chat))


async def test_admin_user_status_confirmations_and_notifications(
    bot_user,
    bot_chat,
    bot_env,
    app_container: Container,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    victim = make_profile(user_id=777778, username="victim")
    await app_container.db.users.create(
        victim,
        role=UserRole.USER,
        timezone="Europe/Minsk",
        now=app_container.clock.now(),
    )
    victim_chat = bot_env.chat(victim.user_id)
    await bot_user.send("🛠 Админ")
    await bot_user.click(AdminCB(action="users").pack())
    await bot_user.click(AdminUserCB(action="open", user_id=victim.user_id, page=0).pack())

    await bot_user.click(AdminUserCB(action="ask_ban", user_id=victim.user_id, page=0).pack())
    assert any("Забанить пользователя" in text for text in _texts(bot_chat))
    await bot_user.click(ConfirmCB(flow="user_ban", action="no", user_id=victim.user_id, page=0).pack())
    assert any("Настройки пользователя" in text for text in _texts(bot_chat))
    assert await app_container.db.banned_users.get(victim.user_id) is None

    await bot_user.click(AdminUserCB(action="ask_ban", user_id=victim.user_id, page=0).pack())
    await bot_user.click(ConfirmCB(flow="user_ban", action="yes", user_id=victim.user_id, page=0).pack())
    user = await app_container.db.users.get(victim.user_id)
    assert user is not None and not user.is_active
    assert await app_container.db.banned_users.get(victim.user_id) is not None
    assert any("заблокировал доступ" in text for text in _texts(victim_chat))
    assert any("забанен" in text for text in _texts(bot_chat))

    await bot_user.click(AdminUserCB(action="ask_unban", user_id=victim.user_id, page=0).pack())
    assert any("Разбанить пользователя" in text for text in _texts(bot_chat))
    await bot_user.click(ConfirmCB(flow="user_unban", action="yes", user_id=victim.user_id, page=0).pack())
    user = await app_container.db.users.get(victim.user_id)
    assert user is not None and user.is_active
    assert await app_container.db.banned_users.get(victim.user_id) is None
    assert any("разблокировал доступ" in text for text in _texts(victim_chat))

    await bot_user.click(AdminUserCB(action="ask_deny", user_id=victim.user_id, page=0).pack())
    assert any("Запретить доступ" in text for text in _texts(bot_chat))
    await bot_user.click(ConfirmCB(flow="user_deny", action="yes", user_id=victim.user_id, page=0).pack())
    user = await app_container.db.users.get(victim.user_id)
    assert user is not None and not user.is_active
    assert any("запретил доступ" in text for text in _texts(victim_chat))

    request = await app_container.db.access_requests.create(victim.user_id, app_container.clock.now())
    await bot_user.click(AdminUserCB(action="back_list", page=0).pack())
    await bot_user.click(AdminUserCB(action="open", user_id=victim.user_id, page=0).pack())
    await bot_user.click(AdminUserCB(action="ask_deny", user_id=victim.user_id, page=0).pack())
    await bot_user.click(ConfirmCB(flow="user_deny", action="yes", user_id=victim.user_id, page=0).pack())
    decided = await app_container.db.access_requests.get(request.id)
    assert decided is not None and decided.status.value == "rejected"
    assert any("не пустил" in text or "без доступа" in text for text in _texts(victim_chat))

    await bot_user.click(AdminUserCB(action="ask_approve", user_id=victim.user_id, page=0).pack())
    assert any("Одобрить доступ" in text for text in _texts(bot_chat))
    await bot_user.click(ConfirmCB(flow="user_approve", action="yes", user_id=victim.user_id, page=0).pack())
    user = await app_container.db.users.get(victim.user_id)
    assert user is not None and user.is_active
    assert any("А вот и список" in text for text in _texts(victim_chat))


async def test_menu_reply_buttons(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("/start")
    before = len(_texts(bot_chat))
    await bot_user.send(MAIN_MENU_BUTTON)
    assert not any(message.text == MAIN_MENU_BUTTON for message in bot_chat.messages)
    assert any("Главное меню" in text for text in _texts(bot_chat)[before:])
    assert bot_chat.messages[-1].text is not None
    assert "Главное меню" in bot_chat.messages[-1].text
    await bot_user.send("⚙️ Ещё")
    assert any("Ещё" in text for text in _texts(bot_chat))
    await bot_user.send("⭐ Избранное")
    assert any("Избранные" in text or "нет избранных" in text for text in _texts(bot_chat))
    await bot_user.send("🔔 Напоминания")
    assert any("Выбери дату" in text for text in _texts(bot_chat))
    await bot_user.send("🚌 Мои маршрутки")
    assert any("Выбери дату" in text for text in _texts(bot_chat))
    await bot_user.send("🔎 Найти рейс")
    assert any("Выбери дату" in text for text in _texts(bot_chat))
    await bot_user.send("🛠 Админ")
    assert any("Администрирование" in text for text in _texts(bot_chat))


async def test_calendar_navigation(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("/find")
    await bot_user.click(CalendarCB(flow="search", action="months", year=2026, month=12).pack())
    months_message = bot_chat.messages[-1]
    assert months_message.reply_markup is not None
    back = next(
        button for row in months_message.reply_markup.inline_keyboard for button in row if button.text == "← Назад"
    )
    back_callback = CalendarCB.unpack(back.callback_data or "")
    assert (back_callback.action, back_callback.year, back_callback.month) == ("month", 2026, 12)
    await bot_user.click(back.callback_data or "")
    calendar_message = bot_chat.messages[-1]
    assert calendar_message.reply_markup is not None
    assert calendar_message.reply_markup.inline_keyboard[0][0].text == "Декабрь 🎄 2026"
    await bot_user.click(CalendarCB(flow="search", action="months", year=2026, month=12).pack())
    await bot_user.click(CalendarCB(flow="search", action="month", year=2026, month=1).pack())
    await bot_user.click(CalendarCB(flow="search", action="next", year=2026, month=1).pack())
    await bot_user.click(CalendarCB(flow="search", action="prev", year=2026, month=2).pack())
    await bot_user.click(CalendarCB(flow="search", action="ignore", year=2026, month=1).pack())
    await bot_user.click(CalendarCB(flow="search", action="cancel", year=2026, month=1).pack())
    await bot_user.send("/find")


async def test_notify_check_and_limits(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    for offset in range(DEFAULT_NOTIFY_LIMIT):
        await app_container.db.notifications.create(
            bot_user.user.id,
            app_container.clock.today() + timedelta(days=30 + offset),
            app_container.clock.now(),
        )
    await bot_user.send("/notify")
    await bot_user.click(NotifyCB(action="add").pack())
    assert any("Достигнут лимит" in text for text in _texts(bot_chat))


async def test_notify_check_and_delete_last(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("/notify")
    await bot_user.click(CalendarCB(flow="notify", action="next", year=2026, month=12).pack())
    await bot_user.click(CalendarCB(flow="notify", action="day", year=2027, month=1, day=4).pack())
    subscription = (await app_container.db.notifications.list_active(bot_user.user.id))[0]
    await bot_user.click(NotifyCB(action="check", subscription_id=subscription.id).pack())
    await bot_user.click(NotifyCB(action="delete", subscription_id=subscription.id).pack())
    assert any("Выбери дату" in text for text in _texts(bot_chat))


async def test_track_seats_available(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("/track")
    await bot_user.click(CalendarCB(flow="track", action="day", year=2026, month=12, day=10).pack())
    await bot_user.click(
        CityCB(
            flow="track",
            action="set",
            date="2026-12-10",
            from_id="-",
            to_id="-",
            city_id="c620127",
            side="from",
        ).pack()
    )
    await bot_user.click(
        CityCB(
            flow="track",
            action="set",
            date="2026-12-10",
            from_id="c620127",
            to_id="-",
            city_id="c625144",
            side="to",
        ).pack()
    )
    await bot_user.click(
        CityCB(
            flow="track",
            action="submit",
            date="2026-12-10",
            from_id="c620127",
            to_id="c625144",
        ).pack()
    )
    await bot_user.click(
        TimeCB(
            flow="track",
            date="2026-12-10",
            from_id="c620127",
            to_id="c625144",
            time="0600",
            free_seats=2,
        ).pack()
    )
    assert any("уже есть свободные места" in text for text in _texts(bot_chat))
    assert await app_container.db.tracks.list_active(bot_user.user.id) == []


async def test_track_check_and_limit(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    for offset in range(10):
        await app_container.db.tracks.create(
            bot_user.user.id,
            app_container.clock.today() + timedelta(days=offset + 1),
            "Витебск",
            "Минск",
            time(4, 30),
            app_container.clock.now(),
        )
    await bot_user.send("/track")
    await bot_user.click(TrackCB(action="add").pack())
    assert any("Достигнут лимит" in text for text in _texts(bot_chat))


async def test_search_error_and_empty(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    app_container.provider.fail = True
    await bot_user.send("/find")
    await bot_user.click(CalendarCB(flow="search", action="day", year=2026, month=12, day=10).pack())
    await bot_user.click(
        CityCB(
            flow="search",
            action="set",
            date="2026-12-10",
            from_id="-",
            to_id="-",
            city_id="c620127",
            side="from",
        ).pack()
    )
    await bot_user.click(
        CityCB(
            flow="search",
            action="set",
            date="2026-12-10",
            from_id="c620127",
            to_id="-",
            city_id="c625144",
            side="to",
        ).pack()
    )
    await bot_user.click(
        CityCB(
            flow="search",
            action="submit",
            date="2026-12-10",
            from_id="c620127",
            to_id="c625144",
        ).pack()
    )
    assert any("Не могу получить данные" in text or "не отвечает" in text for text in _texts(bot_chat))
    app_container.provider.fail = False
    app_container.provider.rides = []
    await bot_user.send("/find")
    await bot_user.click(CalendarCB(flow="search", action="day", year=2026, month=12, day=10).pack())
    await bot_user.click(
        CityCB(
            flow="search",
            action="set",
            date="2026-12-10",
            from_id="-",
            to_id="-",
            city_id="c620127",
            side="from",
        ).pack()
    )
    await bot_user.click(
        CityCB(
            flow="search",
            action="set",
            date="2026-12-10",
            from_id="c620127",
            to_id="-",
            city_id="c625144",
            side="to",
        ).pack()
    )
    await bot_user.click(
        CityCB(
            flow="search",
            action="submit",
            date="2026-12-10",
            from_id="c620127",
            to_id="c625144",
        ).pack()
    )
    assert any("рейс" in text.lower() or "рейсы" in text.lower() for text in _texts(bot_chat))


async def test_favorite_flow(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    app_container.provider.rides = [make_ride("04:30", "08:40", 35, 2)]
    await bot_user.send("/find")
    await bot_user.click(CalendarCB(flow="search", action="day", year=2026, month=12, day=10).pack())
    await bot_user.click(
        CityCB(
            flow="search",
            action="set",
            date="2026-12-10",
            from_id="-",
            to_id="-",
            city_id="c620127",
            side="from",
        ).pack()
    )
    await bot_user.click(
        CityCB(
            flow="search",
            action="set",
            date="2026-12-10",
            from_id="c620127",
            to_id="-",
            city_id="c625144",
            side="to",
        ).pack()
    )
    await bot_user.click(
        CityCB(
            flow="search",
            action="submit",
            date="2026-12-10",
            from_id="c620127",
            to_id="c625144",
        ).pack()
    )
    await bot_user.click(FavoriteCB(action="add", from_id="c620127", to_id="c625144").pack())
    await bot_user.send("⭐ Избранное")
    assert any("Избранные маршруты" in text for text in _texts(bot_chat))
    favorite = (await app_container.db.favorites.list(bot_user.user.id))[0]
    await bot_user.click(FavoriteCB(action="search", favorite_id=favorite.id).pack())
    await bot_user.click(CalendarCB(flow="search", action="day", year=2026, month=12, day=10).pack())
    assert any("Витебск → Минск" in text for text in _texts(bot_chat))
    await bot_user.send("⭐ Избранное")
    await bot_user.click(FavoriteCB(action="delete", favorite_id=favorite.id).pack())
    assert await app_container.db.favorites.list(bot_user.user.id) == []


async def test_confirm_cancel(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("/feedback")
    await bot_user.send("cancel me")
    await bot_user.click(ConfirmCB(flow="feedback", action="no").pack())
    await bot_user.send("🛠 Админ")
    await bot_user.click(AdminCB(action="announcement").pack())
    await bot_user.send("cancel announcement")
    await bot_user.click(ConfirmCB(flow="announcement", action="no").pack())
    await bot_user.send("🛠 Админ")
    await bot_user.click(AdminCB(action="system").pack())
    await bot_user.click(AdminCB(action="exit").pack())
    await bot_user.click(ConfirmCB(flow="exit", action="no").pack())
    assert await app_container.db.feedback.list_recent(10) == []


async def test_fallback_unknown_and_route_without_date(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    before = len(_texts(bot_chat))
    await bot_user.send("hello")
    assert len(_texts(bot_chat)) > before
    await bot_user.send("Витебск Минск")
    assert any("Выбери дату" in text for text in _texts(bot_chat))
    await bot_user.click(CalendarCB(flow="search", action="day", year=2026, month=12, day=10).pack())
    assert any("Витебск → Минск" in text for text in _texts(bot_chat))


async def test_autobook_menu_unavailable(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("/menu")
    await bot_user.send("🤖 Автобронирование")
    assert any("Автобронирование недоступно" in text for text in _texts(bot_chat))


async def test_autobook_menu_reply_button(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await _prepare_autobook(app_container, bot_user.user.id, link=False, profile=False)
    await bot_user.send("/menu")
    await bot_user.send("🤖 Автобронирование")
    assert any("Аккаунт Atlasbus — ещё не привязан" in text for text in _texts(bot_chat))


async def test_autobook_auth_and_passenger_flow(
    bot_user,
    bot_chat,
    app_container: Container,
    atlas_client: FakeAtlasClient,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await app_container.db.users.set_auto_book(
        bot_user.user.id,
        enabled=True,
        limit=3,
        now=app_container.clock.now(),
    )
    atlas_client.user = AtlasUser(atlas_user_id=1, phone="375291234567")
    await bot_user.send("/menu")
    await bot_user.click(MenuCB(action="autobook").pack())
    assert any("Аккаунт Atlasbus — ещё не привязан" in text for text in _texts(bot_chat))
    assert any("Пассажир — ещё не указан" in text for text in _texts(bot_chat))

    await bot_user.click(AtlasCB(action="setup").pack())
    assert any("Шаг 1 из 2" in text and "номер телефона" in text for text in _texts(bot_chat))
    await bot_user.send("123")
    assert not any(message.text == "123" for message in bot_chat.messages)
    assert any("Не похоже" in text for text in _texts(bot_chat))
    assert bot_chat.messages[-1].text is not None
    assert "Не похоже" in bot_chat.messages[-1].text
    await bot_user.send("8 (029) 123-45-67")
    assert not any(message.text == "8 (029) 123-45-67" for message in bot_chat.messages)
    assert any(
        "Запроси код на сайте Atlasbus" in text
        and "Открыть Atlasbus" in text
        and "+375291234567" in text
        and "reCAPTCHA" not in text
        and "Прервать" not in text
        for text in _texts(bot_chat)
    )
    assert atlas_client.phones_requested == []
    await bot_user.send("/resend")
    assert atlas_client.phones_requested == []
    atlas_client.verify_error = AtlasAuthError("bad code")
    await bot_user.send("0000")
    assert any("Неверный код" in text for text in _texts(bot_chat))
    atlas_client.verify_error = None
    await bot_user.send("1234")
    assert any("Аккаунт Atlasbus привязан" in text for text in _texts(bot_chat))
    account = await app_container.db.atlas_accounts.get(bot_user.user.id)
    assert account is not None
    assert account.status is AtlasAccountStatus.ACTIVE
    assert account.phone == "+375291234567"

    assert any("Шаг 2 из 2" in text for text in _texts(bot_chat))
    await bot_user.send(" максим бурлаков ")
    assert not any(message.text == " максим бурлаков " for message in bot_chat.messages)
    assert any("Пассажир сохранён" in text for text in _texts(bot_chat))
    assert any("Автобронирование настроено" in text for text in _texts(bot_chat))
    assert bot_chat.messages[-1].text is not None
    assert "Автобронирование настроено" in bot_chat.messages[-1].text
    profile = await app_container.db.passenger_profiles.get(bot_user.user.id)
    assert profile is not None
    assert profile.first_name == "максим"
    assert profile.last_name == "бурлаков"


async def test_user_input_delete_failure_falls_back_to_new_bot_message(
    bot_user,
    bot_chat,
    app_container: Container,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await app_container.db.users.set_auto_book(
        bot_user.user.id,
        enabled=True,
        limit=3,
        now=app_container.clock.now(),
    )
    await bot_user.send("/menu")
    await bot_user.click(MenuCB(action="autobook").pack())
    await bot_user.click(AtlasCB(action="setup").pack())
    assert bot_chat.messages[-1].text is not None
    assert "номер телефона" in bot_chat.messages[-1].text
    message_count = len(bot_chat.messages)

    async def fail_delete(*args: object, **kwargs: object) -> None:
        raise TelegramAPIError(
            method=SimpleNamespace(),  # type: ignore[arg-type]
            message="Bad Request: message can't be deleted",
        )

    monkeypatch.setattr(app_container.bot, "delete_message", fail_delete)
    await bot_user.send("123")
    assert any(message.text == "123" for message in bot_chat.messages)
    assert len(bot_chat.messages) == message_count + 2
    assert bot_chat.messages[-2].text == "123"
    assert bot_chat.messages[-1].text is not None
    assert "Не похоже" in bot_chat.messages[-1].text
    assert bot_chat.messages[-1].message_id != bot_chat.messages[-2].message_id


async def test_autobook_setup_resumes_and_can_be_cancelled(
    bot_user,
    bot_chat,
    app_container: Container,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await _prepare_autobook(app_container, bot_user.user.id, profile=False)
    await bot_user.send("/menu")
    await bot_user.click(MenuCB(action="autobook").pack())
    assert any("Аккаунт Atlasbus — +375291234567" in text for text in _texts(bot_chat))
    assert any("Пассажир — ещё не указан" in text for text in _texts(bot_chat))

    await bot_user.click(AtlasCB(action="setup").pack())
    assert any("Шаг 2 из 2" in text for text in _texts(bot_chat))
    await bot_user.click(AtlasCB(action="cancel").pack())
    assert any("Осталось настроить пару вещей" in text for text in _texts(bot_chat))

    await bot_user.click(AtlasCB(action="setup").pack())
    await bot_user.send("Максим")
    assert any("имя и фамилию через пробел" in text for text in _texts(bot_chat))
    await bot_user.send("Максим Бурлаков")
    assert any("Автобронирование настроено" in text for text in _texts(bot_chat))


async def test_autobook_select_saved_passenger(
    bot_user,
    bot_chat,
    app_container: Container,
    atlas_client: FakeAtlasClient,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await _prepare_autobook(app_container, bot_user.user.id, profile=False)
    atlas_client.saved_passengers = [
        SavedPassenger(id=1, first_name="Анна", last_name="Иванова"),
        SavedPassenger(id=2, first_name="Пётр", last_name="Сидоров"),
    ]
    await bot_user.send("/menu")
    await bot_user.click(MenuCB(action="autobook").pack())
    await bot_user.click(AtlasCB(action="setup").pack())
    assert any("Выбери пассажира из списка" in text for text in _texts(bot_chat))
    assert "get_saved_passengers" in atlas_client.calls

    await bot_user.click(AtlasCB(action="pick_passenger", passenger_id=2).pack())
    profile = await app_container.db.passenger_profiles.get(bot_user.user.id)
    assert profile is not None
    assert profile.first_name == "Пётр"
    assert profile.last_name == "Сидоров"
    assert any("Автобронирование настроено" in text for text in _texts(bot_chat))


async def test_autobook_custom_passenger_with_saved_list(
    bot_user,
    bot_chat,
    app_container: Container,
    atlas_client: FakeAtlasClient,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await _prepare_autobook(app_container, bot_user.user.id, profile=False)
    atlas_client.saved_passengers = [SavedPassenger(id=1, first_name="Анна", last_name="Иванова")]
    await bot_user.send("/menu")
    await bot_user.click(MenuCB(action="autobook").pack())
    await bot_user.click(AtlasCB(action="setup").pack())
    assert any("Выбери пассажира из списка" in text for text in _texts(bot_chat))

    await bot_user.send("Иван")
    assert any("Попробуй ещё раз" in text for text in _texts(bot_chat))
    assert await app_container.db.passenger_profiles.get(bot_user.user.id) is None
    await bot_user.send("Иван Петров")
    profile = await app_container.db.passenger_profiles.get(bot_user.user.id)
    assert profile is not None
    assert profile.first_name == "Иван"
    assert profile.last_name == "Петров"


async def test_autobook_track_toggle_pending_setup(
    bot_user,
    bot_chat,
    app_container: Container,
    atlas_client: FakeAtlasClient,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await app_container.db.users.set_auto_book(
        bot_user.user.id,
        enabled=True,
        limit=2,
        now=app_container.clock.now(),
    )
    atlas_client.user = AtlasUser(atlas_user_id=1, phone="375291234567")
    track = await app_container.db.tracks.create(
        bot_user.user.id,
        app_container.clock.today() + timedelta(days=2),
        "Витебск",
        "Минск",
        time(4, 30),
        app_container.clock.now(),
    )
    await bot_user.send("/track")
    await bot_user.click(TrackCB(action="autobook", track_id=track.id).pack())
    assert any("Бот сам забронирует билет" in text and "Шаг 1 из 2" in text for text in _texts(bot_chat))
    setup_message = bot_chat.messages[-1]
    assert setup_message.reply_markup is not None
    setup_buttons = [button.text for row in setup_message.reply_markup.inline_keyboard for button in row]
    assert "❌ Отмена" in setup_buttons
    await bot_user.click(AtlasCB(action="cancel").pack())
    assert any("Твои маршрутки" in text for text in _texts(bot_chat))
    cancelled = await app_container.db.tracks.get(track.id)
    assert cancelled is not None and not cancelled.auto_book

    await bot_user.click(TrackCB(action="autobook", track_id=track.id).pack())
    await bot_user.send("+375291234567")
    await bot_user.send("1234")
    assert any("Шаг 2 из 2" in text for text in _texts(bot_chat))
    await bot_user.send("Максим Бурлаков")
    assert any("Автобронирование включено" in text for text in _texts(bot_chat))
    enabled = await app_container.db.tracks.get(track.id)
    assert enabled is not None and enabled.auto_book

    await bot_user.click(TrackCB(action="autobook", track_id=track.id).pack())
    disabled = await app_container.db.tracks.get(track.id)
    assert disabled is not None and not disabled.auto_book


async def test_autobook_track_toggle_limit_and_permission(
    bot_user,
    bot_chat,
    app_container: Container,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await _prepare_autobook(app_container, bot_user.user.id, limit=1)
    now = app_container.clock.now()
    first = await app_container.db.tracks.create(
        bot_user.user.id,
        app_container.clock.today() + timedelta(days=2),
        "Витебск",
        "Минск",
        time(4, 30),
        now,
    )
    second = await app_container.db.tracks.create(
        bot_user.user.id,
        app_container.clock.today() + timedelta(days=2),
        "Витебск",
        "Минск",
        time(6, 0),
        now,
    )
    await bot_user.send("/track")
    await bot_user.click(TrackCB(action="autobook", track_id=first.id).pack())
    stored = await app_container.db.tracks.get(first.id)
    assert stored is not None and stored.auto_book
    await bot_user.click(TrackCB(action="autobook", track_id=second.id).pack())
    blocked = await app_container.db.tracks.get(second.id)
    assert blocked is not None and not blocked.auto_book

    await app_container.db.users.set_auto_book(
        bot_user.user.id,
        enabled=False,
        limit=1,
        now=now,
    )
    await bot_user.send("/track")
    await bot_user.click(TrackCB(action="autobook", track_id=second.id).pack())
    still_blocked = await app_container.db.tracks.get(second.id)
    assert still_blocked is not None and not still_blocked.auto_book


async def test_track_job_autobook_success_and_cancel(
    bot_user,
    bot_chat,
    app_container: Container,
    atlas_client: FakeAtlasClient,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await _prepare_autobook(app_container, bot_user.user.id)
    app_container.provider.rides[0] = replace(
        app_container.provider.rides[0],
        free_seats=2,
        ride_id="ride-1",
        operator_id="652",
    )
    track = await app_container.db.tracks.create(
        bot_user.user.id,
        app_container.clock.today() + timedelta(days=1),
        "Витебск",
        "Минск",
        time(4, 30),
        app_container.clock.now(),
    )
    await app_container.db.tracks.set_auto_book(track.id, bot_user.user.id, True, app_container.clock.now())
    await app_container.run_track_job()

    updated = await app_container.db.tracks.get(track.id)
    assert updated is not None and updated.status is TrackStatus.BOOKED
    order = await app_container.db.auto_book_orders.get_booked_for_track(track.id)
    assert order is not None
    assert order.ticket_number == "ims4:6197792"
    assert atlas_client.confirmed_orders == ["atlas-order-1"]
    texts = _texts(bot_chat)
    assert any("Автобронирование включено" in text for text in texts)
    assert any("Билет забронирован автоматически" in text for text in texts)
    success_message = next(
        message
        for message in reversed(bot_chat.messages)
        if message.text and "Билет забронирован автоматически" in message.text
    )
    assert success_message.text is not None
    assert "6197792" not in success_message.text
    assert "atlas-order-1" not in success_message.text
    assert success_message.reply_markup is not None
    success_buttons = [button.text for row in success_message.reply_markup.inline_keyboard for button in row]
    assert "🔄 Вернуть в отслеживание" in success_buttons

    await bot_user.click(AutoBookOrderCB(action="cancel", order_id=order.id).pack())
    assert atlas_client.canceled_orders == []
    confirm_message = bot_chat.messages[-1]
    assert confirm_message.text and "Отменить бронь?" in confirm_message.text
    assert confirm_message.reply_markup is not None
    confirm_buttons = [button.text for row in confirm_message.reply_markup.inline_keyboard for button in row]
    assert "✅ Да, отменить" in confirm_buttons
    assert "❌ Нет, оставить" in confirm_buttons
    await bot_user.click(AutoBookOrderCB(action="cancel_no", order_id=order.id).pack())
    assert atlas_client.canceled_orders == []
    assert any("Билет забронирован автоматически" in text for text in _texts(bot_chat))
    await bot_user.click(AutoBookOrderCB(action="cancel", order_id=order.id).pack())
    await bot_user.click(AutoBookOrderCB(action="cancel_yes", order_id=order.id).pack())
    assert atlas_client.canceled_orders == ["atlas-order-1"]
    cancelled = await app_container.db.auto_book_orders.get(order.id)
    assert cancelled is not None and cancelled.status is AutoBookOrderStatus.CANCELLED
    assert any("Бронь отменена" in text for text in _texts(bot_chat))
    cancelled_message = next(
        message for message in reversed(bot_chat.messages) if message.text and "Бронь отменена" in message.text
    )
    assert cancelled_message.reply_markup is not None
    cancelled_buttons = [button.text for row in cancelled_message.reply_markup.inline_keyboard for button in row]
    assert "🔄 Вернуть в отслеживание" in cancelled_buttons

    await bot_user.click(TrackCB(action="reactivate", track_id=track.id).pack())
    reactivated = await app_container.db.tracks.get(track.id)
    assert reactivated is not None and reactivated.status is TrackStatus.ACTIVE
    assert reactivated.retry_at is not None


async def test_track_job_autobook_failure(
    bot_user,
    bot_chat,
    app_container: Container,
    atlas_client: FakeAtlasClient,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await _prepare_autobook(app_container, bot_user.user.id)
    app_container.provider.rides[0] = replace(
        app_container.provider.rides[0],
        free_seats=2,
        ride_id="ride-1",
        operator_id="652",
    )
    atlas_client.confirm_error = AtlasAuthError("boom")
    track = await app_container.db.tracks.create(
        bot_user.user.id,
        app_container.clock.today() + timedelta(days=1),
        "Витебск",
        "Минск",
        time(4, 30),
        app_container.clock.now(),
    )
    await app_container.db.tracks.set_auto_book(track.id, bot_user.user.id, True, app_container.clock.now())
    await app_container.run_track_job()

    updated = await app_container.db.tracks.get(track.id)
    assert updated is not None and updated.status is TrackStatus.ACTIVE
    assert updated.retry_at is not None
    assert await app_container.db.auto_book_orders.get_booked_for_track(track.id) is None
    assert atlas_client.canceled_orders == ["atlas-order-1"]
    texts = _texts(bot_chat)
    assert any("Автобронирование включено" in text for text in texts)
    assert any("Не удалось автоматически забронировать" in text for text in texts)
    assert any("boom" in text for text in texts)
    assert any("Продолжаю следить" in text for text in texts)


async def test_track_job_seat_taken_returns_to_tracking_and_retries(
    bot_user,
    bot_chat,
    app_container: Container,
    atlas_client: FakeAtlasClient,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await _prepare_autobook(app_container, bot_user.user.id)
    app_container.provider.rides[0] = replace(
        app_container.provider.rides[0],
        free_seats=2,
        ride_id="ride-1",
        operator_id="652",
    )
    atlas_client.confirm_error = AtlasSeatTakenError("Место уже занято")
    track = await app_container.db.tracks.create(
        bot_user.user.id,
        app_container.clock.today() + timedelta(days=1),
        "Витебск",
        "Минск",
        time(4, 30),
        app_container.clock.now(),
    )
    await app_container.db.tracks.set_auto_book(track.id, bot_user.user.id, True, app_container.clock.now())
    await app_container.run_track_job()

    updated = await app_container.db.tracks.get(track.id)
    assert updated is not None and updated.status is TrackStatus.ACTIVE
    assert updated.retry_at is not None
    assert any("Место уже заняли" in text for text in _texts(bot_chat))

    order_requests = len(atlas_client.order_requests)
    await app_container.run_track_job()
    assert len(atlas_client.order_requests) == order_requests

    atlas_client.confirm_error = None
    app_container.clock.set(app_container.clock.now() + timedelta(minutes=6))
    await app_container.run_track_job()
    texts = _texts(bot_chat)
    assert any("снова появилось" in text and "пробую забронировать" in text for text in texts)
    booked = await app_container.db.tracks.get(track.id)
    assert booked is not None and booked.status is TrackStatus.BOOKED


async def test_track_job_disables_autobook_before_departure(
    bot_user,
    bot_chat,
    app_container: Container,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await _prepare_autobook(app_container, bot_user.user.id)
    app_container.provider.rides = [make_ride("12:30", "13:00", 35, 0)]
    now = app_container.clock.now()
    track = await app_container.db.tracks.create(
        bot_user.user.id,
        now.date(),
        "Витебск",
        "Минск",
        time(12, 30),
        now,
    )
    await app_container.db.tracks.set_auto_book(track.id, bot_user.user.id, True, now)
    await app_container.run_track_job()

    updated = await app_container.db.tracks.get(track.id)
    assert updated is not None and updated.status is TrackStatus.ACTIVE
    assert updated.auto_book is False
    assert updated.auto_book_disabled_at is not None
    cutoff_message = bot_chat.messages[-1]
    assert cutoff_message.text is not None
    assert "Отслеживание всё ещё включено" in cutoff_message.text
    assert "Автобронирование выключено ботом" in cutoff_message.text
    assert cutoff_message.reply_markup is not None
    buttons = [button for row in cutoff_message.reply_markup.inline_keyboard for button in row]
    assert any(button.text == "🤖 Включить автобронирование" for button in buttons)

    await bot_user.click(TrackCB(action="autobook_on", track_id=track.id).pack())
    enabled = await app_container.db.tracks.get(track.id)
    assert enabled is not None and enabled.auto_book is True

    messages_before = len(bot_chat.messages)
    await app_container.run_track_job()
    after = await app_container.db.tracks.get(track.id)
    assert after is not None and after.auto_book is True
    assert not any(
        "Автобронирование выключено ботом" in (message.text or "") for message in bot_chat.messages[messages_before:]
    )


async def test_found_notification_has_reactivate_button(
    bot_user,
    bot_chat,
    app_container: Container,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    app_container.provider.rides[0] = replace(app_container.provider.rides[0], free_seats=2)
    track = await app_container.db.tracks.create(
        bot_user.user.id,
        app_container.clock.today() + timedelta(days=1),
        "Витебск",
        "Минск",
        time(4, 30),
        app_container.clock.now(),
    )
    await app_container.run_track_job()
    found = await app_container.db.tracks.get(track.id)
    assert found is not None and found.status is TrackStatus.FOUND
    notification = next(
        message
        for message in reversed(bot_chat.messages)
        if message.text and "Появились свободные места" in message.text
    )
    assert notification.reply_markup is not None
    buttons = [button for row in notification.reply_markup.inline_keyboard for button in row]
    assert any(button.text == "🔄 Вернуть в отслеживание" for button in buttons)

    await bot_user.click(TrackCB(action="reactivate", track_id=track.id).pack())
    reactivated = await app_container.db.tracks.get(track.id)
    assert reactivated is not None and reactivated.status is TrackStatus.ACTIVE
    assert reactivated.retry_at is not None


async def test_autobook_progress_updates_while_booking(
    bot_user,
    bot_chat,
    app_container: Container,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await _prepare_autobook(app_container, bot_user.user.id)
    app_container.provider.rides[0] = replace(
        app_container.provider.rides[0],
        free_seats=2,
        ride_id="ride-1",
        operator_id="652",
    )
    track = await app_container.db.tracks.create(
        bot_user.user.id,
        app_container.clock.today() + timedelta(days=1),
        "Витебск",
        "Минск",
        time(4, 30),
        app_container.clock.now(),
    )
    await app_container.db.tracks.set_auto_book(track.id, bot_user.user.id, True, app_container.clock.now())
    recording = RecordingNotifier()
    original = app_container.auto_book_ticket

    async def slow_auto_book(track: TrackedRide, user: User, ride: Ride) -> AutoBookOrder:
        await asyncio.sleep(0.15)
        return await original(track, user, ride)

    auto_book_workflow = AutoBookWorkflow(
        slow_auto_book,
        recording,
        atlas_base_url=app_container.settings.atlas_base_url,
        progress_interval_seconds=0.02,
    )
    app_container.track_workflow = TrackJobWorkflow(
        update_system_state=app_container.update_system_state,
        clock=app_container.clock,
        track_job=app_container.track_job,
        notifier=recording,
        auto_book_workflow=auto_book_workflow,
        schedule_track_retry=app_container.schedule_track_retry,
        mark_track_found=app_container.mark_track_found,
        mark_track_booked=app_container.mark_track_booked,
    )
    await app_container.run_track_job()

    assert recording.auto_book_progress
    assert recording.auto_book_progress[0][2] == 0
    assert len(recording.auto_book_progress_updates) >= 1
    assert recording.auto_book_success
    assert recording.auto_book_success_message_ids == [1]
    updated = await app_container.db.tracks.get(track.id)
    assert updated is not None and updated.status is TrackStatus.BOOKED


async def test_favorites_screen_has_bold_header_and_no_route_list(
    bot_user,
    bot_chat,
    app_container: Container,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await app_container.db.favorites.add(
        bot_user.user.id,
        "Витебск",
        "Минск",
        None,
        app_container.clock.now(),
    )
    await bot_user.send("⭐ Избранное")
    message = bot_chat.messages[-1]
    assert message.text == "⭐ Избранные маршруты:"
    assert "*" not in (message.text or "")
    assert "•" not in (message.text or "")
    assert message.reply_markup is not None
    buttons = [button.text for row in message.reply_markup.inline_keyboard for button in row]
    assert "Витебск → Минск" in buttons


async def test_favorites_shortcuts_in_route_choice_and_hidden_add_button(
    bot_user,
    bot_chat,
    app_container: Container,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await app_container.db.favorites.add(
        bot_user.user.id,
        "Витебск",
        "Минск",
        None,
        app_container.clock.now(),
    )
    app_container.provider.rides = [make_ride("04:30", "08:40", 35, 2)]
    await bot_user.send("/find")
    await bot_user.click(CalendarCB(flow="search", action="day", year=2026, month=12, day=10).pack())
    cities_message = bot_chat.messages[-1]
    assert cities_message.reply_markup is not None
    shortcut = next(
        button
        for row in cities_message.reply_markup.inline_keyboard
        for button in row
        if button.text == "⭐ Витебск → Минск"
    )
    await bot_user.click(shortcut.callback_data or "")
    results_message = bot_chat.messages[-1]
    assert results_message.text is not None and "Витебск → Минск" in results_message.text
    assert results_message.reply_markup is not None
    result_buttons = [button.text for row in results_message.reply_markup.inline_keyboard for button in row]
    assert "⭐ В избранное" not in result_buttons
    assert "💳 Заказать на сайте" in result_buttons

    await bot_user.send("/track")
    await bot_user.click(CalendarCB(flow="track", action="day", year=2026, month=12, day=10).pack())
    track_message = bot_chat.messages[-1]
    assert track_message.reply_markup is not None
    track_buttons = [button.text for row in track_message.reply_markup.inline_keyboard for button in row]
    assert "⭐ Витебск → Минск" in track_buttons
    track_shortcut = next(
        button
        for row in track_message.reply_markup.inline_keyboard
        for button in row
        if button.text == "⭐ Витебск → Минск"
    )
    await bot_user.click(track_shortcut.callback_data or "")
    assert any("Выбери время отправления" in text for text in _texts(bot_chat))


async def test_add_favorite_removes_add_button(
    bot_user,
    bot_chat,
    app_container: Container,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    app_container.provider.rides = [make_ride("04:30", "08:40", 35, 2)]
    await bot_user.send("Витебск Минск завтра")
    result_message = bot_chat.messages[-1]
    assert result_message.reply_markup is not None
    buttons = [button.text for row in result_message.reply_markup.inline_keyboard for button in row]
    assert "⭐ В избранное" in buttons
    await bot_user.click(FavoriteCB(action="add", from_id="c620127", to_id="c625144").pack())
    updated = bot_chat.messages[-1]
    assert updated.reply_markup is not None
    updated_buttons = [button.text for row in updated.reply_markup.inline_keyboard for button in row]
    assert "⭐ В избранное" not in updated_buttons


async def test_access_inline_menu_flow(
    bot_user,
    bot_chat,
    anonymous_container: Container,
) -> None:
    await bot_user.send("/start")
    access_message = bot_chat.messages[-1]
    assert access_message.reply_markup is not None
    assert [button.text for row in access_message.reply_markup.inline_keyboard for button in row] == [
        ACCESS_REQUEST_BUTTON,
        ACCESS_CODE_BUTTON,
        ACCESS_FEEDBACK_BUTTON,
    ]
    await bot_user.click(AccessMenuCB(action="code").pack())
    assert any("пригласительный код" in text for text in _texts(bot_chat))
    await bot_user.click(AccessMenuCB(action="cancel").pack())
    assert any("вернулись" in text for text in _texts(bot_chat))
    await bot_user.click(AccessMenuCB(action="request").pack())
    request = await anonymous_container.db.access_requests.get_pending(bot_user.user.id)
    assert request is not None


async def test_messages_have_no_reply_keyboard(
    bot_user,
    bot_chat,
    app_container: Container,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("/start")
    await bot_user.click(MenuCB(action="more").pack())
    assert not any(isinstance(message.reply_markup, ReplyKeyboardMarkup) for message in bot_chat.messages)


async def test_tickets_access_visibility_and_list(
    bot_user,
    bot_chat,
    app_container: Container,
    atlas_client: FakeAtlasClient,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await _prepare_autobook(app_container, bot_user.user.id, enabled=False)
    await bot_user.send(MAIN_MENU_BUTTON)
    menu_message = bot_chat.messages[-1]
    assert menu_message.reply_markup is not None
    labels = [button.text for row in menu_message.reply_markup.inline_keyboard for button in row]
    assert TICKETS_BUTTON not in labels
    assert AUTOBOOK_BUTTON not in labels
    await bot_user.send(TICKETS_BUTTON)
    assert any("недоступны" in text for text in _texts(bot_chat))
    assert "list_orders" not in atlas_client.calls

    await _prepare_autobook(app_container, bot_user.user.id, enabled=True)
    order = make_atlas_order("order-1")
    atlas_client.orders = [order]
    atlas_client.order_details = {"order-1": order}
    await bot_user.send(MAIN_MENU_BUTTON)
    menu_message = bot_chat.messages[-1]
    assert menu_message.reply_markup is not None
    assert menu_message.text and "Билетов Atlasbus: 1" in menu_message.text
    assert menu_message.text.index("Маршруток:") < menu_message.text.index("Напоминаний:")
    assert "Избранных маршрутов" not in menu_message.text
    labels = [button.text for row in menu_message.reply_markup.inline_keyboard for button in row]
    assert TICKETS_BUTTON in labels
    await bot_user.send(TICKETS_BUTTON)
    texts = _texts(bot_chat)
    assert any("Мои билеты" in text and "Витебск → Минск" in text for text in texts)
    assert not any("6197792" in text or "order-1" in text for text in texts)
    list_message = bot_chat.messages[-1]
    assert list_message.reply_markup is not None
    list_buttons = [button.text for row in list_message.reply_markup.inline_keyboard for button in row]
    assert "📜 История" in list_buttons
    await bot_user.click(TicketsListCB(action="open", kind="h", offset=0).pack())
    assert any("История пока пуста" in text for text in _texts(bot_chat))


async def test_tickets_card_ride_and_cancel_flow(
    bot_user,
    bot_chat,
    app_container: Container,
    atlas_client: FakeAtlasClient,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await _prepare_autobook(app_container, bot_user.user.id)
    order = make_atlas_order("order-1")
    atlas_client.orders = [order]
    atlas_client.order_details = {"order-1": order}
    local_order = await app_container.db.auto_book_orders.create(
        bot_user.user.id,
        track_id=1,
        atlas_order_id="order-1",
        ride_id="ride-1",
        status=AutoBookOrderStatus.BOOKED,
        city_from="Витебск",
        city_to="Минск",
        travel_date=app_container.clock.today() + timedelta(days=1),
        departure_time=time(4, 30),
        passenger_name="Максим Бурлаков",
        pickup_stop="ЖД Вокзал",
        discharge_stop="Автовокзал",
        price=13,
        ticket_number="6197792",
        error=None,
        now=app_container.clock.now(),
    )
    await bot_user.send(TICKETS_BUTTON)
    await bot_user.click(TicketsOrderCB(action="v", order_id="order-1").pack())
    card = bot_chat.messages[-1]
    assert card.text and "Заказ Atlasbus" in card.text and "Максим Бурлаков" in card.text
    assert "Водитель: +375291112233" in card.text
    assert "6197792" not in card.text and "order-1" not in card.text
    assert card.reply_markup is not None
    card_buttons = [button.text for row in card.reply_markup.inline_keyboard for button in row]
    assert "❌ Отменить бронь" in card_buttons
    assert "🚌 Открыть заказ" in card_buttons
    assert "🎫 Открыть билет" in card_buttons
    assert "🚏 О рейсе" in card_buttons

    await bot_user.click(TicketsOrderCB(action="r", order_id="order-1").pack())
    ride_message = bot_chat.messages[-1]
    assert ride_message.text and "О рейсе" in ride_message.text
    assert "ЖД Вокзал" in ride_message.text
    assert "Возврат по правилам перевозчика" in ride_message.text

    await bot_user.click(TicketsOrderCB(action="v", order_id="order-1").pack())
    await bot_user.click(TicketsOrderCB(action="c", order_id="order-1").pack())
    confirm = bot_chat.messages[-1]
    assert confirm.text and "Отменить бронь?" in confirm.text
    assert "Возврат" in confirm.text and "13 BYN" in confirm.text
    assert confirm.reply_markup is not None
    confirm_buttons = [button.text for row in confirm.reply_markup.inline_keyboard for button in row]
    assert "✅ Да, отменить" in confirm_buttons

    await bot_user.click(TicketsOrderCB(action="y", order_id="order-1").pack())
    assert atlas_client.canceled_orders == ["order-1"]
    stored = await app_container.db.auto_book_orders.get(local_order.id)
    assert stored is not None and stored.status is AutoBookOrderStatus.CANCELLED
    final_message = bot_chat.messages[-1]
    assert final_message.text and "Бронь отменена" in final_message.text and "Отменён" in final_message.text
    assert final_message.reply_markup is not None
    final_buttons = [button.text for row in final_message.reply_markup.inline_keyboard for button in row]
    assert "❌ Отменить бронь" not in final_buttons
    assert "🔄 Вернуть в отслеживание" in final_buttons


async def test_tickets_hides_cancel_for_paid_order(
    bot_user,
    bot_chat,
    app_container: Container,
    atlas_client: FakeAtlasClient,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await _prepare_autobook(app_container, bot_user.user.id)
    base = make_atlas_order("order-2")
    paid_order = make_atlas_order(
        "order-2",
        payment_method="cash",
        tickets=(replace(base.tickets[0], paid=13),),
    )
    atlas_client.orders = [paid_order]
    atlas_client.order_details = {"order-2": paid_order}
    await bot_user.send(TICKETS_BUTTON)
    await bot_user.click(TicketsOrderCB(action="v", order_id="order-2").pack())
    card = bot_chat.messages[-1]
    assert card.reply_markup is not None
    buttons = [button.text for row in card.reply_markup.inline_keyboard for button in row]
    assert "❌ Отменить бронь" not in buttons
    assert atlas_client.canceled_orders == []


async def test_tickets_multi_ticket_cancel_flow(
    bot_user,
    bot_chat,
    app_container: Container,
    atlas_client: FakeAtlasClient,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await _prepare_autobook(app_container, bot_user.user.id)
    base = make_atlas_order("order-3")
    multi = make_atlas_order(
        "order-3",
        tickets=(base.tickets[0], replace(base.tickets[0], id="ims4:777", number="777")),
    )
    atlas_client.orders = [multi]
    atlas_client.order_details = {"order-3": multi}
    local_order = await app_container.db.auto_book_orders.create(
        bot_user.user.id,
        track_id=1,
        atlas_order_id="order-3",
        ride_id="ride-3",
        status=AutoBookOrderStatus.BOOKED,
        city_from="Витебск",
        city_to="Минск",
        travel_date=app_container.clock.today() + timedelta(days=1),
        departure_time=time(4, 30),
        passenger_name="Максим Бурлаков",
        pickup_stop="ЖД Вокзал",
        discharge_stop="Автовокзал",
        price=13,
        ticket_number="777",
        error=None,
        now=app_container.clock.now(),
    )
    await bot_user.send(TICKETS_BUTTON)
    await bot_user.click(TicketsOrderCB(action="v", order_id="order-3").pack())
    card = bot_chat.messages[-1]
    assert card.reply_markup is not None
    buttons = [button.text for row in card.reply_markup.inline_keyboard for button in row]
    assert "❌ Отменить билет 1" in buttons
    assert "❌ Отменить билет 2" in buttons
    await bot_user.click(TicketsTicketCB(action="c", order_id="order-3", ticket_id="ims4:777").pack())
    confirm = bot_chat.messages[-1]
    assert confirm.text and "Отменить билет?" in confirm.text
    assert "777" not in confirm.text
    await bot_user.click(TicketsTicketCB(action="y", order_id="order-3", ticket_id="ims4:777").pack())
    assert atlas_client.canceled_tickets == ["ims4:777"]
    stored = await app_container.db.auto_book_orders.get(local_order.id)
    assert stored is not None and stored.status is AutoBookOrderStatus.CANCELLED


async def test_settings_reminder_hours_flow(
    bot_user,
    bot_chat,
    app_container: Container,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("/start")
    await bot_user.send("⚙️ Ещё")
    more_message = bot_chat.messages[-1]
    assert more_message.reply_markup is not None
    more_buttons = [button.text for row in more_message.reply_markup.inline_keyboard for button in row]
    assert "⚙️ Настройки" in more_buttons

    await bot_user.click(SettingsCB(action="open").pack())
    settings_message = bot_chat.messages[-1]
    assert settings_message.text and "Настройки" in settings_message.text
    assert settings_message.reply_markup is not None
    settings_buttons = [button.text for row in settings_message.reply_markup.inline_keyboard for button in row]
    assert "⏰ Напоминание перед выездом" in settings_buttons

    await bot_user.click(SettingsCB(action="reminder").pack())
    reminder_message = bot_chat.messages[-1]
    assert reminder_message.text and "Напоминание перед выездом" in reminder_message.text
    assert "Сейчас: 3 часа" in reminder_message.text
    assert reminder_message.reply_markup is not None
    option_labels = [button.text for row in reminder_message.reply_markup.inline_keyboard for button in row]
    assert option_labels == ["1 час", "✅ 3 часа", "6 часов", "12 часов", "24 часа", "← Назад"]

    await bot_user.click(SettingsCB(action="reminder_set", value=6).pack())
    stored = await app_container.db.users.get(bot_user.user.id)
    assert stored is not None and stored.reminder_hours == 6
    updated_message = bot_chat.messages[-1]
    assert updated_message.text and "Сейчас: 6 часов" in updated_message.text
    assert updated_message.reply_markup is not None
    updated_labels = [button.text for row in updated_message.reply_markup.inline_keyboard for button in row]
    assert "3 часа" in updated_labels
    assert "✅ 6 часов" in updated_labels


async def test_menu_tickets_count_timeout_and_api_error(
    bot_user,
    bot_chat,
    app_container: Container,
    atlas_client: FakeAtlasClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await _prepare_autobook(app_container, bot_user.user.id)
    atlas_client.orders = [make_atlas_order("order-1")]
    atlas_client.list_orders_error = AtlasError("boom")
    await bot_user.send("/menu")
    menu_message = bot_chat.messages[-1]
    assert menu_message.text and "Билетов Atlasbus" not in menu_message.text

    atlas_client.list_orders_error = None

    async def slow_count(user_id: int, *, limit: int = 25) -> int:
        await asyncio.sleep(0.2)
        return 1

    monkeypatch.setattr(app_container, "count_atlas_tickets", slow_count)
    monkeypatch.setattr("bus_bot.drivers.telegram.helpers.MENU_TICKETS_TIMEOUT_SECONDS", 0.01)
    await bot_user.send("/menu")
    menu_message = bot_chat.messages[-1]
    assert menu_message.text and "Билетов Atlasbus" not in menu_message.text


async def test_departure_reminder_job_sends_once(
    bot_user,
    bot_chat,
    app_container: Container,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    now = app_container.clock.now()
    order = await app_container.db.auto_book_orders.create(
        bot_user.user.id,
        track_id=None,
        atlas_order_id="atlas-order-reminder",
        ride_id="ride-1",
        status=AutoBookOrderStatus.BOOKED,
        city_from="Витебск",
        city_to="Минск",
        travel_date=now.date(),
        departure_time=time(15, 0),
        passenger_name="Максим Бурлаков",
        pickup_stop="ЖД Вокзал",
        discharge_stop="Автовокзал",
        price=13,
        ticket_number="ims4:6197792",
        error=None,
        now=now,
    )
    await app_container.run_departure_reminder_job()
    texts = _texts(bot_chat)
    assert any(
        "Напоминание о поездке" in text and "Витебск → Минск" in text and "Максим Бурлаков" in text for text in texts
    )
    reminder_message = next(
        message for message in reversed(bot_chat.messages) if message.text and "Напоминание о поездке" in message.text
    )
    assert "6197792" not in reminder_message.text
    assert "atlas-order-reminder" not in reminder_message.text
    assert reminder_message.reply_markup is not None
    reminder_buttons = [button.text for row in reminder_message.reply_markup.inline_keyboard for button in row]
    assert reminder_buttons == ["🚌 Открыть заказ"]
    stored = await app_container.db.auto_book_orders.get(order.id)
    assert stored is not None and stored.reminder_sent_at is not None

    messages_after_first = len(bot_chat.messages)
    await app_container.run_departure_reminder_job()
    assert len(bot_chat.messages) == messages_after_first


async def test_tickets_expired_session_relinks_and_returns_to_tickets(
    bot_user,
    bot_chat,
    app_container: Container,
    atlas_client: FakeAtlasClient,
) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await _prepare_autobook(app_container, bot_user.user.id)
    atlas_client.user = AtlasUser(atlas_user_id=1, phone="375291234567")
    order = make_atlas_order("order-1")
    atlas_client.orders = [order]
    atlas_client.order_details = {"order-1": order}
    atlas_client.refresh_error = AtlasSessionExpiredError("expired")
    await bot_user.send(TICKETS_BUTTON)
    assert any("Сессия Atlasbus истекла" in text for text in _texts(bot_chat))
    account = await app_container.db.atlas_accounts.get(bot_user.user.id)
    assert account is not None and account.status is AtlasAccountStatus.EXPIRED
    expired_message = bot_chat.messages[-1]
    assert expired_message.reply_markup is not None
    buttons = [button.text for row in expired_message.reply_markup.inline_keyboard for button in row]
    assert "🔄 Войти заново" in buttons

    atlas_client.refresh_error = None
    await bot_user.click(AtlasCB(action="relink_tickets").pack())
    assert any("+375291234567" in text for text in _texts(bot_chat))
    await bot_user.send("1234")
    assert any("Мои билеты" in text for text in _texts(bot_chat))
    account = await app_container.db.atlas_accounts.get(bot_user.user.id)
    assert account is not None and account.status is AtlasAccountStatus.ACTIVE
