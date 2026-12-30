from __future__ import annotations

import random
from dataclasses import replace
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from bus_bot.domain.models import (
    AccessRequest,
    AccessRequestStatus,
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
    format_access_history_entry,
    format_access_history_page,
    format_admin_user_settings,
    format_database_view,
    format_notify_list,
    format_system_status,
    format_track_list,
    format_user_card,
    format_users_page,
    paginate_user_cards,
)
from bus_bot.drivers.telegram.texts import MessageCatalog
from bus_bot.use_cases.database_view import UserDatabaseView
from bus_bot.use_cases.users import AdminUserSummary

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


def test_user_display_name_fallbacks() -> None:
    assert _user().display_name == "Test User"
    assert replace(_user(), first_name=None, last_name=None).display_name == "@tester"
    assert replace(_user(), first_name=None, last_name=None, username=None).display_name == "1001"


def _summary(
    *,
    active: bool = True,
    username: str | None = "tester",
    banned: bool = False,
    role: UserRole = UserRole.USER,
    notify_count: int = 2,
    track_count: int = 1,
    favorite_count: int = 3,
    auto_book_enabled: bool = False,
    notify_limit: int = 10,
    track_limit: int = 10,
) -> AdminUserSummary:
    user = replace(
        _user(active=active, username=username),
        role=role,
        auto_book_enabled=auto_book_enabled,
        notify_limit=notify_limit,
        track_limit=track_limit,
    )
    return AdminUserSummary(
        user=user,
        notify_count=notify_count,
        track_count=track_count,
        favorite_count=favorite_count,
        is_banned=banned,
    )


def test_format_users_page_and_card() -> None:
    first = _summary()
    banned = _summary(
        active=False,
        username=None,
        banned=True,
        notify_count=0,
        track_count=0,
        favorite_count=0,
    )
    pages = paginate_user_cards([first, banned], per_page=1)
    assert len(pages) == 2
    text = format_users_page(pages[0], page=0, total_pages=2, total_users=2, active_users=1)
    assert "Пользователи" in text
    assert "стр. 1/2" in text
    assert "Всего: 2 · активных: 1" in text
    assert "🟢 Активные" in text
    assert "Test User" in text
    assert "@tester" in text
    assert "1001" in text
    assert "🟢 активен" in text
    assert "Сейчас: 🔔 2 · 🚌 1 · ⭐ 3" in text
    assert "Лимиты: 🚌 10 · 🔔 10" in text
    assert "с 05.12.2026" in text

    banned_text = format_users_page(pages[1], page=1, total_pages=2, total_users=2, active_users=1)
    assert "🚫 Забаненные" in banned_text
    assert "🚫 забанен" in banned_text
    assert "без username" in banned_text


def test_format_user_card_limits_and_admin_settings() -> None:
    card = format_user_card(
        1,
        _summary(auto_book_enabled=True, notify_limit=7, track_limit=4),
    )
    assert "🤖 10" in card
    assert "🚌 4" in card
    assert "🔔 7" in card
    settings = format_admin_user_settings(
        _summary(auto_book_enabled=True, notify_limit=7, track_limit=4),
    )
    assert "Настройки пользователя" in settings
    assert "🔔 Напоминания: <b>7</b>" in settings
    assert "🚌 Маршрутки: <b>4</b>" in settings
    assert "🤖 Автобронирование: <b>10</b> · ✅ включено" in settings


def test_format_user_card_admin_badge() -> None:
    text = format_user_card(1, _summary(role=UserRole.ADMIN))
    assert "👑 админ" in text
    assert "🤖" not in text


def test_paginate_user_cards_limits() -> None:
    summaries = [_summary(username=f"user{index}") for index in range(12)]
    pages = paginate_user_cards(summaries)
    assert len(pages) == 3
    assert all(page.count("\n\n") <= 4 for page in pages)

    first_card = format_user_card(1, summaries[0])
    limited = paginate_user_cards(
        summaries[:3],
        per_page=5,
        limit=len(first_card) * 2 + 2,
    )
    assert len(limited) == 2
    assert all(len(page) <= len(first_card) * 2 + 2 for page in limited)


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
    )
    text = format_system_status(state, NOW)
    assert "Система" in text
    assert "1.5 сек." in text


def test_lists() -> None:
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
    assert "Витебск → Минск" in format_track_list([TrackedRideView(_track(), 1)], catalog)


def test_format_access_history() -> None:
    catalog = MessageCatalog(random.Random(0))
    tz = ZoneInfo("Europe/Minsk")
    request = AccessRequest(
        id=1,
        user_id=1001,
        status=AccessRequestStatus.REJECTED,
        created_at=NOW,
        decided_at=NOW,
        decided_by=999,
    )
    entry = format_access_history_entry(request, _user(active=False), catalog, timezone=tz)
    assert "Отклонена" in entry
    assert "Test User" in entry
    assert "1001" in entry
    assert "админ <code>999</code>" in entry
    page = format_access_history_page(entry, total=1, page=0, total_pages=1)
    assert "История заявок" in page
    assert "Записей: 1" in page
    assert format_access_history_entry(request, None, catalog, timezone=tz, is_banned=True).count("🚫") == 1
    active = format_access_history_entry(request, _user(active=True), catalog, timezone=tz)
    assert "уже получил доступ" in active
    empty = format_access_history_page("", total=0, page=0, total_pages=1)
    assert "История заявок" in empty
    assert "Записей: 0" in empty
