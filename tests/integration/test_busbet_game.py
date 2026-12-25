from __future__ import annotations

import random
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
import pytest_asyncio
import structlog
from aiogram import Dispatcher
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.methods import SendWidget
from aiogram.test import Blueprint, default_blueprint, detach_router

from bus_bot.adapters.db.migrations import run_migrations
from bus_bot.adapters.db.sqlite import SqliteDatabase
from bus_bot.adapters.telegram.notifier import AiogramNotifier
from bus_bot.bootstrap import Container
from bus_bot.config.settings import Settings
from bus_bot.drivers.telegram.middleware import BannedUserMiddleware, ContextMiddleware
from bus_bot.drivers.telegram.router import build_root_router
from bus_bot.drivers.telegram.routers import (
    access,
    admin,
    calendar,
    cities,
    confirm,
    fallback,
    game,
    menu,
    notify,
    search,
    start,
    track,
)
from bus_bot.drivers.telegram.texts import MessageCatalog
from tests.fakes import FakeRideProvider, FixedClock


@pytest.fixture
def bot_blueprint() -> Blueprint:
    return default_blueprint()


@pytest.fixture
def bot_dispatcher() -> Dispatcher:
    for module in (access, admin, calendar, cities, confirm, fallback, game, menu, notify, search, start, track):
        detach_router(module.router)
    dispatcher = Dispatcher(storage=MemoryStorage())
    dispatcher.update.outer_middleware(ContextMiddleware())
    dispatcher.message.outer_middleware(BannedUserMiddleware())
    dispatcher.callback_query.outer_middleware(BannedUserMiddleware())
    dispatcher.include_router(build_root_router())
    return dispatcher


@asynccontextmanager
async def _build_container(tmp_path, bot_env, bot_dispatcher, admin_chat_id: int) -> AsyncIterator[Container]:
    settings = Settings(
        bot_token="42:TEST",
        admin_chat_id=admin_chat_id,
        database_path=tmp_path / "game.db",
        log_dir=tmp_path / "logs",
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
    try:
        yield container
    finally:
        await database.close()


@pytest_asyncio.fixture
async def app_container(tmp_path, bot_env, bot_user, bot_dispatcher) -> AsyncIterator[Container]:
    async with _build_container(tmp_path, bot_env, bot_dispatcher, admin_chat_id=bot_user.user.id) as container:
        yield container


@pytest_asyncio.fixture
async def anonymous_container(tmp_path, bot_env, bot_dispatcher) -> AsyncIterator[Container]:
    async with _build_container(tmp_path, bot_env, bot_dispatcher, admin_chat_id=999999) as container:
        yield container


def _texts(bot_chat) -> list[str]:
    return [message.text for message in bot_chat.messages if message.text]


async def test_game_command_sends_widget(bot_user, bot_chat, bot_env, app_container: Container) -> None:
    await bot_user.send("/game")

    widgets = bot_env.calls.all(SendWidget)
    assert len(widgets) == 1
    sent = widgets[0]
    assert sent.chat_id == bot_chat.id
    assert sent.disable_notification is True
    assert "МЕСТА ЕСТЬ!" in sent.html
    assert "Тебе достанется место у окна." in sent.html
    assert not any("билет" in text.lower() for text in _texts(bot_chat))


async def test_game_command_requires_access(bot_user, bot_chat, bot_env, anonymous_container: Container) -> None:
    await bot_user.send("/game")

    assert bot_env.calls.all(SendWidget) == []
    texts = _texts(bot_chat)
    assert any("клуб" in text or "базе данных" in text or "не знаю" in text for text in texts)


async def test_start_sends_widget_and_keeps_welcome(
    bot_user,
    bot_chat,
    bot_env,
    app_container: Container,
) -> None:
    await bot_user.send("/start")

    assert len(bot_env.calls.all(SendWidget)) == 1
    texts = _texts(bot_chat)
    assert any("список" in text for text in texts)
    assert any("Главное меню" in text for text in texts)


async def test_start_survives_widget_failure(
    bot_user,
    bot_chat,
    bot_env,
    app_container: Container,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(*args, **kwargs):
        raise RuntimeError("telegram rejected the widget")

    monkeypatch.setattr(type(app_container.bot), "send_widget", broken)

    await bot_user.send("/start")

    texts = _texts(bot_chat)
    assert any("список" in text for text in texts)
    assert any("Главное меню" in text for text in texts)


async def test_game_command_reports_widget_failure(
    bot_user,
    bot_chat,
    bot_env,
    app_container: Container,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(*args, **kwargs):
        raise RuntimeError("telegram rejected the widget")

    monkeypatch.setattr(type(app_container.bot), "send_widget", broken)

    await bot_user.send("/game")

    assert any("билет" in text.lower() for text in _texts(bot_chat))


async def test_game_command_explains_telegram_widget_restriction(
    bot_user,
    bot_chat,
    bot_env,
    app_container: Container,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def restricted(*args, **kwargs):
        raise TelegramBadRequest(
            method=SendWidget(chat_id=0, html="<b>probe</b>"),
            message="Bad Request: INPUT_MEDIA_WIDGET_NOT_ALLOWED",
        )

    monkeypatch.setattr(type(app_container.bot), "send_widget", restricted)

    await bot_user.send("/game")

    assert any("HTML-виджеты" in text for text in _texts(bot_chat))


async def test_anonymous_start_keeps_access_policy(
    bot_user,
    bot_chat,
    bot_env,
    anonymous_container: Container,
) -> None:
    await bot_user.send("/start")

    assert bot_env.calls.all(SendWidget) == []
    assert any("пускаю" in text for text in _texts(bot_chat))
