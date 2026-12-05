from __future__ import annotations

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from bus_bot.domain.models import (
    FavoriteRoute,
    NotifyStatus,
    NotifySubscription,
    TrackedRide,
    TrackedRideView,
    TrackStatus,
)
from bus_bot.drivers.telegram.callbacks import (
    AdminCB,
    CalendarCB,
    CityCB,
    ConfirmCB,
    MenuCB,
    NotifyCB,
    TimeCB,
    TrackCB,
)
from bus_bot.drivers.telegram.keyboards import (
    admin_keyboard,
    buy_ticket_keyboard,
    buy_ticket_reminder_keyboard,
    calendar_keyboard,
    cities_keyboard,
    confirm_keyboard,
    departure_time_keyboard,
    favorites_keyboard,
    main_menu_keyboard,
    main_reply_keyboard,
    months_keyboard,
    more_keyboard,
    notify_keyboard,
    search_results_keyboard,
    system_keyboard,
    track_keyboard,
)
from tests.fakes import make_ride

NOW = datetime(2026, 12, 1, tzinfo=ZoneInfo("UTC"))


def _subscription() -> NotifySubscription:
    return NotifySubscription(
        id=1,
        user_id=1001,
        travel_date=date(2026, 12, 10),
        status=NotifyStatus.ACTIVE,
        created_at=NOW,
        notified_at=None,
    )


def _track() -> TrackedRide:
    return TrackedRide(
        id=1,
        user_id=1001,
        travel_date=date(2026, 12, 10),
        city_from="Витебск",
        city_to="Минск",
        departure_time=time(4, 30),
        status=TrackStatus.ACTIVE,
        checks_count=0,
        last_checked_at=None,
        last_free_seats=None,
        last_price=None,
        created_at=NOW,
        updated_at=NOW,
        found_at=None,
    )


def test_main_keyboards() -> None:
    assert main_reply_keyboard(False).keyboard
    assert main_reply_keyboard(True).keyboard
    assert main_menu_keyboard(False).inline_keyboard
    assert main_menu_keyboard(True).inline_keyboard


def test_calendar_keyboards() -> None:
    today = date(2026, 12, 5)
    assert calendar_keyboard("search", 2026, 12, today).inline_keyboard
    assert months_keyboard("search", 2026).inline_keyboard


def test_city_keyboard() -> None:
    travel_date = date(2026, 12, 10)
    empty = cities_keyboard("search", travel_date, None, None)
    assert empty.inline_keyboard
    selected = cities_keyboard("track", travel_date, "c620127", "c625144")
    assert selected.inline_keyboard


def test_ride_keyboards() -> None:
    rides = [make_ride("04:30", "08:40", 35, 0), make_ride("06:00", "10:10", 40, 2)]
    assert departure_time_keyboard("track", date(2026, 12, 10), "c620127", "c625144", rides).inline_keyboard
    assert buy_ticket_keyboard("https://example.com").inline_keyboard
    assert buy_ticket_reminder_keyboard("https://example.com").inline_keyboard
    assert search_results_keyboard("https://example.com", "c620127", "c625144").inline_keyboard


def test_list_keyboards() -> None:
    assert notify_keyboard([_subscription()]).inline_keyboard
    assert track_keyboard([TrackedRideView(_track(), 2)]).inline_keyboard
    favorite = FavoriteRoute(
        id=1,
        user_id=1001,
        city_from="Витебск",
        city_to="Минск",
        label=None,
        created_at=NOW,
    )
    assert favorites_keyboard([favorite]).inline_keyboard
    assert favorites_keyboard([]).inline_keyboard


def test_admin_keyboards() -> None:
    assert more_keyboard(False).inline_keyboard
    assert more_keyboard(True).inline_keyboard
    assert admin_keyboard().inline_keyboard
    assert system_keyboard().inline_keyboard
    assert confirm_keyboard("feedback", "Yes", "No").inline_keyboard


def test_callback_data_roundtrip() -> None:
    calendar = CalendarCB(flow="search", action="day", year=2026, month=12, day=10)
    assert CalendarCB.unpack(calendar.pack()) == calendar
    city = CityCB(
        flow="track",
        action="set",
        date="2026-12-10",
        from_id="-",
        to_id="-",
        city_id="c620127",
        side="from",
    )
    assert CityCB.unpack(city.pack()) == city
    departure = TimeCB(
        flow="track",
        date="2026-12-10",
        from_id="c620127",
        to_id="c625144",
        time="0430",
        free_seats=0,
    )
    assert TimeCB.unpack(departure.pack()) == departure
    assert MenuCB.unpack(MenuCB(action="menu").pack()).action == "menu"
    assert NotifyCB.unpack(NotifyCB(action="add").pack()).action == "add"
    assert TrackCB.unpack(TrackCB(action="add").pack()).action == "add"
    assert AdminCB.unpack(AdminCB(action="users").pack()).action == "users"
    assert ConfirmCB.unpack(ConfirmCB(flow="exit", action="yes").pack()).action == "yes"
