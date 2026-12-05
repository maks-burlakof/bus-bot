from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio

from bus_bot.adapters.db.migrations import run_migrations
from bus_bot.adapters.db.sqlite import SqliteDatabase
from bus_bot.config.settings import Settings
from bus_bot.domain.models import TelegramProfile, UserRole
from tests.fakes import FakeRideProvider, FixedClock, RecordingNotifier, make_profile


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock()


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        bot_token="42:TEST",
        admin_chat_id=999999,
        database_path=tmp_path / "test.db",
        log_dir=tmp_path / "logs",
        environment="test",
        auto_migrate=True,
        scheduler_enabled=False,
    )


@pytest_asyncio.fixture
async def db(settings: Settings) -> AsyncIterator[SqliteDatabase]:
    await run_migrations(settings.database_path, settings.timezone)
    database = SqliteDatabase(settings.database_path)
    await database.connect()
    try:
        yield database
    finally:
        await database.close()


@pytest.fixture
def provider() -> FakeRideProvider:
    return FakeRideProvider()


@pytest.fixture
def notifier() -> RecordingNotifier:
    return RecordingNotifier()


@pytest_asyncio.fixture
async def user(db: SqliteDatabase, clock: FixedClock) -> TelegramProfile:
    profile = make_profile()
    await db.users.create(
        profile,
        role=UserRole.USER,
        timezone="Europe/Minsk",
        now=clock.now(),
    )
    return profile
