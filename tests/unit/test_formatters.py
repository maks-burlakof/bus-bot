from __future__ import annotations

import random
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from bus_bot.drivers.telegram.formatters import (
    format_auto_book_disabled_before_departure,
    format_auto_book_failure,
    format_date_long,
    format_date_parse,
    format_date_short,
    format_date_track,
    format_free_seats,
    format_relative,
    format_search_results,
    format_system_datetime,
    format_track_body,
    format_track_notification,
)
from bus_bot.drivers.telegram.texts import MessageCatalog
from tests.fakes import make_ride


def test_date_formats() -> None:
    value = date(2026, 12, 5)
    assert format_date_long(value) == "5 декабря 2026г. (сб)"
    assert format_date_short(value) == "5 дек"
    assert format_date_track(value) == "5 декабря (сб)"
    assert format_date_parse(value) == "(сб) 5 декабря 2026г."


def test_system_formats() -> None:
    value = datetime(2026, 12, 5, 15, 30, tzinfo=ZoneInfo("Europe/Minsk"))
    now = datetime(2026, 12, 5, 15, 31, tzinfo=ZoneInfo("Europe/Minsk"))
    assert format_system_datetime(value) == "5 дек, сб  15:30"
    assert format_relative(value, now) == "1 мин."


def test_free_seats_text() -> None:
    assert format_free_seats(0) == "Нет мест"
    assert format_free_seats(1) == "Последнее место"
    assert format_free_seats(2) == "Свободно 2 места"
    assert format_free_seats(5) == "Свободно 5 мест"


def test_search_results() -> None:
    catalog = MessageCatalog(random.Random(1))
    rides = [make_ride("04:30", "08:40", 35, 2), make_ride("06:00", "10:10", 40, 0)]
    text = format_search_results(catalog, "Витебск", "Минск", date(2026, 12, 6), rides)
    assert "Витебск → Минск" in text
    assert "✅ *04:30* - 08:40" in text
    assert "Свободно 2 места, 35 р." in text
    assert "⛔️ *06:00* - 10:10" in text
    assert "Нет мест" in text


def test_track_body() -> None:
    from bus_bot.domain.models import TrackedRide, TrackStatus

    track = TrackedRide(
        id=1,
        user_id=1001,
        travel_date=date(2026, 12, 5),
        city_from="Витебск",
        city_to="Минск",
        departure_time=time(4, 30),
        status=TrackStatus.ACTIVE,
        checks_count=0,
        last_checked_at=None,
        last_free_seats=None,
        last_price=None,
        created_at=datetime(2026, 12, 1, tzinfo=ZoneInfo("UTC")),
        updated_at=datetime(2026, 12, 1, tzinfo=ZoneInfo("UTC")),
        found_at=None,
    )
    assert "Витебск → Минск" in format_track_body(track)
    assert "04:30" in format_track_body(track)

    retry = format_track_notification(track, auto_book=True, retry=True)
    assert "снова появилось" in retry
    assert "пробую забронировать" in retry
    normal = format_track_notification(track, auto_book=True)
    assert "Появились свободные места" in normal
    assert "Автобронирование включено" in normal

    failure = format_auto_book_failure(track, "boom")
    assert "Продолжаю следить" in failure
    cutoff = format_auto_book_disabled_before_departure(track)
    assert "Отслеживание всё ещё включено" in cutoff
    assert "Автобронирование выключено ботом" in cutoff
    assert "включить автобронирование обратно" in cutoff
