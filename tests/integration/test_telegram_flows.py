from __future__ import annotations

import random
from collections.abc import AsyncIterator
from datetime import time, timedelta

import pytest
import pytest_asyncio
import structlog
from aiogram import Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.test import detach_router

from bus_bot.adapters.db.migrations import run_migrations
from bus_bot.adapters.db.sqlite import SqliteDatabase
from bus_bot.adapters.telegram.notifier import AiogramNotifier
from bus_bot.bootstrap import Container
from bus_bot.config.settings import Settings
from bus_bot.domain.models import TelegramProfile, UserRole
from bus_bot.drivers.telegram.callbacks import (
    AdminCB,
    CalendarCB,
    CityCB,
    ConfirmCB,
    FavoriteCB,
    MenuCB,
    NotifyCB,
    TimeCB,
    TrackCB,
)
from bus_bot.drivers.telegram.middleware import ContextMiddleware
from bus_bot.drivers.telegram.router import build_root_router
from bus_bot.drivers.telegram.routers import (
    admin,
    calendar,
    cities,
    confirm,
    fallback,
    menu,
    notify,
    search,
    start,
    track,
)
from bus_bot.drivers.telegram.texts import MessageCatalog
from tests.fakes import FakeRideProvider, FixedClock, make_ride


@pytest.fixture
def bot_dispatcher() -> Dispatcher:
    for module in (admin, calendar, cities, confirm, fallback, menu, notify, search, start, track):
        detach_router(module.router)
    dispatcher = Dispatcher(storage=MemoryStorage())
    dispatcher.update.outer_middleware(ContextMiddleware())
    dispatcher.include_router(build_root_router())
    return dispatcher


@pytest_asyncio.fixture
async def app_container(
    tmp_path,
    bot_env,
    bot_dispatcher,
    bot_user,
) -> AsyncIterator[Container]:
    settings = Settings(
        bot_token="42:TEST",
        admin_chat_id=bot_user.user.id,
        database_path=tmp_path / "flow.db",
        log_dir=tmp_path / "logs",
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


def _texts(bot_chat) -> list[str]:
    return [message.text for message in bot_chat.messages if message.text]


async def test_anonymous_start(bot_user, bot_chat, app_container: Container) -> None:
    await bot_user.send("/start")
    texts = _texts(bot_chat)
    assert any("зарегистрироваться" in text for text in texts)


async def test_registration_flow(bot_user, bot_chat, app_container: Container) -> None:
    await app_container.db.invites.create_many(
        ["FLOWCODE123"],
        created_by=None,
        now=app_container.clock.now(),
    )
    await bot_user.send("/register")
    assert any("пригласительный код" in text for text in _texts(bot_chat))

    await bot_user.send("FLOWCODE123")
    texts = _texts(bot_chat)
    assert any("успешной регистрацией" in text for text in texts)
    assert any("А вот и список" in text for text in texts)
    user = await app_container.db.users.get(bot_user.user.id)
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
    texts = _texts(bot_chat)
    assert any("А вот и список" in text for text in texts)
    assert any("Главное меню" in text for text in texts)


async def test_registration_invalid_code(bot_user, bot_chat, app_container: Container) -> None:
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
    await bot_user.send("Hello from the flow test")
    await bot_user.click(ConfirmCB(flow="feedback", action="yes").pack())
    assert any("Готово" in text for text in _texts(bot_chat))


async def test_favorites_and_menu(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("/start")
    await bot_user.click(MenuCB(action="favorites").pack())
    assert any("Избранные маршруты" in text or "нет избранных" in text for text in _texts(bot_chat))
    await bot_user.click(MenuCB(action="menu").pack())
    await bot_user.click(MenuCB(action="more").pack())
    assert any("Ещё" in text for text in _texts(bot_chat))
    await bot_user.click(MenuCB(action="description").pack())
    assert any("Текущая версия" in text for text in _texts(bot_chat))
    await bot_user.click(MenuCB(action="faq").pack())
    assert any("Часто задаваемые вопросы" in text for text in _texts(bot_chat))


async def test_fallback_natural_language(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("Витебск Минск завтра")
    assert any("Витебск → Минск" in text for text in _texts(bot_chat))


async def test_admin_flow(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("/admin")
    assert any("Администрирование" in text for text in _texts(bot_chat))
    await bot_user.click(AdminCB(action="users").pack())
    assert any("Зарегистрированные пользователи" in text for text in _texts(bot_chat))
    await bot_user.click(AdminCB(action="invites_create").pack())
    assert any("пригласительных кодов" in text for text in _texts(bot_chat))
    await bot_user.click(AdminCB(action="system").pack())
    assert any("Система" in text for text in _texts(bot_chat))
    await bot_user.send("/admin")
    await bot_user.click(AdminCB(action="db").pack())
    assert any("База данных" in text for text in _texts(bot_chat))
    await bot_user.click(AdminCB(action="logs").pack())
    assert any("Файл логов пуст" in text for text in _texts(bot_chat))
    await bot_user.click(AdminCB(action="announcement").pack())
    await bot_user.send("Test announcement")
    await bot_user.click(ConfirmCB(flow="announcement", action="yes").pack())
    assert any("Объявление отправлено" in text for text in _texts(bot_chat))
    await bot_user.click(AdminCB(action="test").pack())
    assert any("Статус подключения" in text for text in _texts(bot_chat))
    await bot_user.click(AdminCB(action="exit").pack())
    assert any("Внимание" in text for text in _texts(bot_chat))


async def test_start_extra_commands(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("/description")
    assert any("Текущая версия" in text for text in _texts(bot_chat))
    await bot_user.send("/faq")
    assert any("Часто задаваемые вопросы" in text for text in _texts(bot_chat))
    await bot_user.send("/extra")
    assert any("дополнительные возможности" in text for text in _texts(bot_chat))
    await bot_user.send("/extra_admin")
    assert any("Пользователи" in text for text in _texts(bot_chat))
    await bot_user.send("/settings")
    assert any("Данные обновлены" in text for text in _texts(bot_chat))
    await bot_user.send("/secret")
    assert any("по пиву" in text for text in _texts(bot_chat))
    await bot_user.send("/help")
    assert any("дополнительные возможности" in text for text in _texts(bot_chat))
    before = len(_texts(bot_chat))
    await bot_user.send("/cancel")
    assert len(_texts(bot_chat)) > before


async def test_admin_commands(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    checks = [
        ("/users", "Зарегистрированные пользователи"),
        ("/db", "База данных"),
        ("/db -f", "полностью"),
        ("/invite_codes", "пригласительные"),
        ("/invite_codes_create", "сгенерированы"),
        ("/system", "Система"),
    ]
    for command, marker in checks:
        await bot_user.send(command)
        assert any(marker in text for text in _texts(bot_chat)), command
    await bot_user.send("/ban")
    await bot_user.send(str(bot_user.user.id))
    user = await app_container.db.users.get(bot_user.user.id)
    assert user is not None and not user.is_active


async def test_menu_reply_buttons(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    await bot_user.send("/start")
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
    await bot_user.click(CalendarCB(flow="search", action="month", year=2026, month=1).pack())
    await bot_user.click(CalendarCB(flow="search", action="next", year=2026, month=1).pack())
    await bot_user.click(CalendarCB(flow="search", action="prev", year=2026, month=2).pack())
    await bot_user.click(CalendarCB(flow="search", action="ignore", year=2026, month=1).pack())
    await bot_user.click(CalendarCB(flow="search", action="cancel", year=2026, month=1).pack())
    await bot_user.send("/find")


async def test_notify_check_and_limits(bot_user, bot_chat, app_container: Container) -> None:
    await _seed_user(app_container, bot_user, bot_chat)
    for offset in range(10):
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
    await bot_user.send("/announcement")
    await bot_user.send("cancel announcement")
    await bot_user.click(ConfirmCB(flow="announcement", action="no").pack())
    await bot_user.send("/exit")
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
