from __future__ import annotations

import random
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from bus_bot.domain.models import (
    NotifyStatus,
    NotifySubscription,
    SystemState,
    TrackedRide,
    TrackedRideView,
    TrackStatus,
    User,
    UserRole,
)
from bus_bot.drivers.telegram.helpers import (
    format_database_view,
    format_notify_list,
    format_system_status,
    format_track_list,
    format_users_list,
    send_long_message,
    track_delete_message,
)
from bus_bot.drivers.telegram.texts import MessageCatalog
from bus_bot.use_cases.database_view import UserDatabaseView

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=ZoneInfo("Europe/Minsk"))


def _user(active: bool = True, username: str | None = "tester") -> User:
    return User(
        user_id=1001,
        chat_id=1001,
        username=username,
        first_name="Test",
        last_name="User",
        language_code="ru",
        is_active=active,
        role=UserRole.USER,
        timezone="Europe/Minsk",
        created_at=NOW,
        updated_at=NOW,
        last_seen_at=NOW,
    )


def _track(status: TrackStatus = TrackStatus.ACTIVE) -> TrackedRide:
    return TrackedRide(
        id=1,
        user_id=1001,
        travel_date=date(2026, 12, 10),
        city_from="Витебск",
        city_to="Минск",
        departure_time=time(4, 30),
        status=status,
        checks_count=0,
        last_checked_at=None,
        last_free_seats=None,
        last_price=None,
        created_at=NOW,
        updated_at=NOW,
        found_at=None,
    )


def test_format_users_list() -> None:
    text = format_users_list([_user(), _user(active=False, username=None)])
    assert "Зарегистрированные пользователи" in text
    assert "❌" in text
    assert "@tester" in text
    assert "Test User" in text


def test_format_database_view() -> None:
    view = UserDatabaseView(
        user=_user(),
        notify_dates=[date(2026, 12, 10)],
        tracks=[_track(), _track(TrackStatus.CANCELLED)],
    )
    compact = format_database_view([view], include_inactive=False)
    assert "База данных:" in compact
    assert "🟢" in compact
    assert "❌" not in compact
    full = format_database_view([view], include_inactive=True)
    assert "База данных (полностью)" in full
    assert "❌" in full


def test_format_system_status() -> None:
    state = SystemState(
        start_time=NOW,
        exception_time=NOW,
        reminder_track_time=NOW,
        reminder_track_execution_time=1.5,
        reminder_notify_time=NOW,
        logs_clear_time=NOW,
    )
    text = format_system_status(state, NOW)
    assert "Система" in text
    assert "1.5 сек." in text


def test_lists_and_delete_message() -> None:
    catalog = MessageCatalog(random.Random(0))
    subscription = NotifySubscription(
        id=1,
        user_id=1001,
        travel_date=date(2026, 12, 10),
        status=NotifyStatus.ACTIVE,
        created_at=NOW,
        notified_at=None,
    )
    assert "Отслеживаемые даты" in format_notify_list([subscription], catalog)
    assert "Твои маршрутки" in format_track_list([TrackedRideView(_track(), 1)], catalog)
    assert "Витебск → Минск" in track_delete_message(_track(), catalog)


class FakeBot:
    def __init__(self) -> None:
        self.calls: list[tuple[int, str, dict[str, object]]] = []

    async def send_message(self, chat_id: int, text: str, **kwargs: object) -> None:
        self.calls.append((chat_id, text, kwargs))


async def test_send_long_message() -> None:
    bot = FakeBot()
    await send_long_message(bot, 1, "short")
    assert len(bot.calls) == 1
    long_text = "line\n" * 2000
    await send_long_message(bot, 1, long_text)
    assert len(bot.calls) > 1
    assert all(len(call[1]) <= 4000 for call in bot.calls)
