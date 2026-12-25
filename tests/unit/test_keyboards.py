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
    AccessCB,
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
    ACCESS_CODE_BUTTON,
    ACCESS_FEEDBACK_BUTTON,
    ACCESS_REQUEST_BUTTON,
    AUTOBOOK_BUTTON,
    CANCEL_BUTTON,
    MAIN_MENU_BUTTON,
    access_reply_keyboard,
    access_request_keyboard,
    access_requests_keyboard,
    admin_keyboard,
    back_keyboard,
    buy_ticket_keyboard,
    buy_ticket_reminder_keyboard,
    calendar_keyboard,
    cancel_confirm_keyboard,
    cancel_reply_keyboard,
    cities_keyboard,
    confirm_keyboard,
    db_keyboard,
    departure_time_keyboard,
    favorites_keyboard,
    invites_keyboard,
    main_menu_keyboard,
    main_reply_keyboard,
    months_keyboard,
    more_keyboard,
    notify_keyboard,
    search_results_keyboard,
    system_keyboard,
    track_keyboard,
    track_test_keyboard,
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
    regular = main_reply_keyboard(False)
    admin = main_reply_keyboard(True)
    regular_buttons = [button.text for row in regular.keyboard for button in row]
    admin_buttons = [button.text for row in admin.keyboard for button in row]
    expected_regular = [
        MAIN_MENU_BUTTON,
        "🚌 Мои маршрутки",
        "🔔 Напоминания",
        "🔎 Найти рейс",
        "⭐ Избранное",
        "⚙️ Ещё",
    ]
    assert regular_buttons == expected_regular
    assert admin_buttons == [*expected_regular, "🛠 Админ"]
    assert len(regular.keyboard[0]) == 1
    assert len(admin.keyboard[0]) == 1
    assert [button.text for button in regular.keyboard[-1]] == ["⚙️ Ещё"]
    assert [button.text for button in admin.keyboard[-2]] == ["⚙️ Ещё"]
    assert [button.text for button in admin.keyboard[-1]] == ["🛠 Админ"]

    expected_autobook = [
        MAIN_MENU_BUTTON,
        "🚌 Мои маршрутки",
        "🔔 Напоминания",
        "🔎 Найти рейс",
        "⭐ Избранное",
        AUTOBOOK_BUTTON,
        "⚙️ Ещё",
    ]
    autobook_regular = main_reply_keyboard(False, auto_book_enabled=True)
    autobook_admin = main_reply_keyboard(True, auto_book_enabled=True)
    assert [button.text for row in autobook_regular.keyboard for button in row] == expected_autobook
    assert [button.text for row in autobook_admin.keyboard for button in row] == [
        *expected_autobook,
        "🛠 Админ",
    ]
    assert [[button.text for button in row] for row in autobook_regular.keyboard][-1] == [
        AUTOBOOK_BUTTON,
        "⚙️ Ещё",
    ]
    assert [[button.text for button in row] for row in autobook_admin.keyboard][-2:] == [
        [AUTOBOOK_BUTTON, "⚙️ Ещё"],
        ["🛠 Админ"],
    ]

    inline_regular = [button.text for row in main_menu_keyboard(False).inline_keyboard for button in row]
    inline_admin = [button.text for row in main_menu_keyboard(True).inline_keyboard for button in row]
    assert inline_regular == expected_regular[1:]
    assert inline_admin == [*expected_regular[1:], "🛠 Админ"]
    inline_autobook = [
        button.text for row in main_menu_keyboard(False, auto_book_enabled=True).inline_keyboard for button in row
    ]
    inline_autobook_admin = [
        button.text for row in main_menu_keyboard(True, auto_book_enabled=True).inline_keyboard for button in row
    ]
    assert inline_autobook == expected_autobook[1:]
    assert inline_autobook_admin == [*expected_autobook[1:], "🛠 Админ"]

    inline_regular_rows = [[button.text for button in row] for row in main_menu_keyboard(False).inline_keyboard]
    inline_admin_rows = [[button.text for button in row] for row in main_menu_keyboard(True).inline_keyboard]
    inline_autobook_rows = [
        [button.text for button in row] for row in main_menu_keyboard(False, auto_book_enabled=True).inline_keyboard
    ]
    inline_autobook_admin_rows = [
        [button.text for button in row] for row in main_menu_keyboard(True, auto_book_enabled=True).inline_keyboard
    ]
    assert inline_regular_rows[-1] == ["⚙️ Ещё"]
    assert inline_admin_rows[-2:] == [["⚙️ Ещё"], ["🛠 Админ"]]
    assert inline_autobook_rows[-1] == [AUTOBOOK_BUTTON, "⚙️ Ещё"]
    assert inline_autobook_admin_rows[-2:] == [
        [AUTOBOOK_BUTTON, "⚙️ Ещё"],
        ["🛠 Админ"],
    ]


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
    tracks = track_keyboard([TrackedRideView(_track(), 2)])
    assert tracks.inline_keyboard
    assert "04:30" in tracks.inline_keyboard[0][0].text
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


def test_access_keyboards() -> None:
    reply = access_reply_keyboard()
    buttons = [button.text for row in reply.keyboard for button in row]
    assert buttons == [ACCESS_REQUEST_BUTTON, ACCESS_CODE_BUTTON, ACCESS_FEEDBACK_BUTTON]
    cancel = cancel_reply_keyboard()
    assert [button.text for row in cancel.keyboard for button in row] == [CANCEL_BUTTON]
    request = access_request_keyboard(7)
    assert [button.text for row in request.inline_keyboard for button in row] == [
        "✅ Разрешить",
        "❌ Запретить",
        "⛔️ Запретить и заблокировать",
    ]
    callback = AccessCB.unpack(request.inline_keyboard[0][0].callback_data)
    assert callback.action == "approve"
    assert callback.request_id == 7


def test_admin_keyboards() -> None:
    more = more_keyboard()
    more_buttons = [button.text for row in more.inline_keyboard for button in row]
    assert more_buttons == ["📂 О проекте", "❓ FAQ", "📡 Обратная связь", "← Назад"]
    assert admin_keyboard().inline_keyboard
    assert system_keyboard().inline_keyboard
    assert confirm_keyboard("feedback", "Yes", "No").inline_keyboard
    assert cancel_confirm_keyboard("feedback").inline_keyboard
    assert back_keyboard("admin").inline_keyboard
    assert db_keyboard(full=False).inline_keyboard
    assert db_keyboard(full=True).inline_keyboard
    assert invites_keyboard().inline_keyboard
    assert access_requests_keyboard([(1, "Test")]).inline_keyboard
    assert track_test_keyboard().inline_keyboard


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
