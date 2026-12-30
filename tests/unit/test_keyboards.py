from __future__ import annotations

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from bus_bot.domain.models import (
    AccessRequestStatus,
    FavoriteRoute,
    NotifyStatus,
    NotifySubscription,
    TrackedRide,
    TrackedRideView,
    TrackStatus,
    User,
    UserRole,
)
from bus_bot.drivers.telegram.callbacks import (
    AccessCB,
    AccessHistoryCB,
    AccessMenuCB,
    AdminCB,
    AdminUserCB,
    AutoBookOrderCB,
    CalendarCB,
    CityCB,
    ConfirmCB,
    LogsCB,
    MenuCB,
    NotifyCB,
    SettingsCB,
    TimeCB,
    TrackCB,
)
from bus_bot.drivers.telegram.keyboards import (
    ACCESS_CODE_BUTTON,
    ACCESS_FEEDBACK_BUTTON,
    ACCESS_REQUEST_BUTTON,
    AUTOBOOK_BUTTON,
    CANCEL_BUTTON,
    TICKETS_BUTTON,
    access_confirm_keyboard,
    access_history_confirm_keyboard,
    access_history_keyboard,
    access_keyboard,
    access_reply_keyboard,
    access_request_keyboard,
    access_requests_keyboard,
    admin_keyboard,
    admin_user_keyboard,
    auto_book_cancel_confirm_keyboard,
    auto_book_cancelled_keyboard,
    auto_book_disabled_keyboard,
    auto_book_success_keyboard,
    back_keyboard,
    buy_ticket_keyboard,
    buy_ticket_reminder_keyboard,
    calendar_keyboard,
    cancel_confirm_keyboard,
    cities_keyboard,
    code_cancel_keyboard,
    confirm_keyboard,
    db_keyboard,
    departure_reminder_keyboard,
    departure_time_keyboard,
    favorites_keyboard,
    invites_keyboard,
    logs_keyboard,
    main_menu_keyboard,
    months_keyboard,
    more_keyboard,
    notify_keyboard,
    reminder_hours_keyboard,
    restart_confirm_keyboard,
    search_results_keyboard,
    settings_keyboard,
    system_keyboard,
    track_keyboard,
    track_test_keyboard,
    users_keyboard,
)
from bus_bot.use_cases.users import AdminUserSummary
from tests.fakes import make_ride

NOW = datetime(2026, 12, 1, tzinfo=ZoneInfo("UTC"))


def _user_summary(
    *,
    active: bool = True,
    banned: bool = False,
    active_request: bool = False,
    access_status: AccessRequestStatus | None = None,
    auto_book_enabled: bool = False,
) -> AdminUserSummary:
    user = User(
        user_id=1001,
        chat_id=1001,
        username="tester",
        first_name="Test",
        last_name="User",
        language_code="ru",
        is_active=active,
        role=UserRole.USER,
        timezone="Europe/Minsk",
        created_at=NOW,
        updated_at=NOW,
        last_seen_at=NOW,
        auto_book_enabled=auto_book_enabled,
    )
    return AdminUserSummary(
        user=user,
        notify_count=0,
        track_count=0,
        favorite_count=0,
        is_banned=banned,
        access_status=access_status,
    )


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
    expected_regular = [
        "🚌 Мои маршрутки",
        "🔔 Напоминания",
        "🔎 Найти рейс",
        "⭐ Избранное",
        "⚙️ Ещё",
    ]
    expected_autobook = [
        "🚌 Мои маршрутки",
        "🔔 Напоминания",
        "🔎 Найти рейс",
        "⭐ Избранное",
        TICKETS_BUTTON,
        AUTOBOOK_BUTTON,
        "⚙️ Ещё",
    ]

    inline_regular = [button.text for row in main_menu_keyboard(False).inline_keyboard for button in row]
    inline_admin = [button.text for row in main_menu_keyboard(True).inline_keyboard for button in row]
    assert inline_regular == expected_regular
    assert inline_admin == [*expected_regular, "🛠 Админ"]
    inline_autobook = [
        button.text for row in main_menu_keyboard(False, auto_book_enabled=True).inline_keyboard for button in row
    ]
    inline_autobook_admin = [
        button.text for row in main_menu_keyboard(True, auto_book_enabled=True).inline_keyboard for button in row
    ]
    assert inline_autobook == expected_autobook
    assert inline_autobook_admin == [*expected_autobook, "🛠 Админ"]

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
    assert inline_autobook_rows[-2:] == [[TICKETS_BUTTON, AUTOBOOK_BUTTON], ["⚙️ Ещё"]]
    assert inline_autobook_admin_rows[-3:] == [
        [TICKETS_BUTTON, AUTOBOOK_BUTTON],
        ["⚙️ Ещё"],
        ["🛠 Админ"],
    ]


def test_settings_and_reminder_keyboards() -> None:
    more = more_keyboard()
    settings_callback = SettingsCB.unpack(more.inline_keyboard[0][0].callback_data or "")
    assert settings_callback.action == "open"

    settings = settings_keyboard()
    buttons = [button.text for row in settings.inline_keyboard for button in row]
    assert buttons == ["⏰ Напоминание перед выездом", "← Назад"]
    reminder_callback = SettingsCB.unpack(settings.inline_keyboard[0][0].callback_data or "")
    assert reminder_callback.action == "reminder"

    hours_keyboard = reminder_hours_keyboard(3)
    hour_buttons = [button for row in hours_keyboard.inline_keyboard for button in row]
    labels = [button.text for button in hour_buttons]
    assert labels == ["1 час", "✅ 3 часа", "6 часов", "12 часов", "24 часа", "← Назад"]
    option_callbacks = [
        SettingsCB.unpack(button.callback_data or "")
        for button in hour_buttons
        if button.callback_data and button.text != "← Назад"
    ]
    assert [callback.value for callback in option_callbacks] == [1, 3, 6, 12, 24]
    assert all(callback.action == "reminder_set" for callback in option_callbacks)

    confirm = auto_book_cancel_confirm_keyboard(7)
    confirm_buttons = [button for row in confirm.inline_keyboard for button in row]
    assert [button.text for button in confirm_buttons] == ["✅ Да, отменить", "❌ Нет, оставить"]
    confirm_callbacks = [AutoBookOrderCB.unpack(button.callback_data or "") for button in confirm_buttons]
    assert [(item.action, item.order_id) for item in confirm_callbacks] == [
        ("cancel_yes", 7),
        ("cancel_no", 7),
    ]

    reminder = departure_reminder_keyboard("https://example.com/order/1")
    assert reminder.inline_keyboard[0][0].text == "🚌 Открыть заказ"
    assert reminder.inline_keyboard[0][0].url == "https://example.com/order/1"


def test_calendar_keyboards() -> None:
    today = date(2026, 12, 5)
    assert calendar_keyboard("search", 2026, 12, today).inline_keyboard
    months = months_keyboard("search", 2026, 12)
    assert months.inline_keyboard
    back = months.inline_keyboard[-1][0]
    assert back.text == "← Назад"
    callback = CalendarCB.unpack(back.callback_data or "")
    assert (callback.flow, callback.action, callback.year, callback.month) == ("search", "month", 2026, 12)


def test_city_keyboard() -> None:
    travel_date = date(2026, 12, 10)
    empty = cities_keyboard("search", travel_date, None, None)
    assert empty.inline_keyboard
    selected = cities_keyboard("track", travel_date, "c620127", "c625144")
    assert selected.inline_keyboard
    favorite = FavoriteRoute(
        id=1,
        user_id=1001,
        city_from="Витебск",
        city_to="Минск",
        label=None,
        created_at=NOW,
    )
    with_favorite = cities_keyboard("search", travel_date, None, None, [favorite])
    shortcut = with_favorite.inline_keyboard[0][0]
    assert shortcut.text == "⭐ Витебск → Минск"
    callback = CityCB.unpack(shortcut.callback_data or "")
    assert (callback.flow, callback.action, callback.date, callback.from_id, callback.to_id) == (
        "search",
        "submit",
        "2026-12-10",
        "c620127",
        "c625144",
    )
    selected_with_favorite = cities_keyboard("track", travel_date, "c620127", "c625144", [favorite])
    assert not any(button.text.startswith("⭐") for row in selected_with_favorite.inline_keyboard for button in row)
    many = [
        FavoriteRoute(
            id=index,
            user_id=1001,
            city_from="Витебск",
            city_to="Минск",
            label=None,
            created_at=NOW,
        )
        for index in range(1, 5)
    ]
    capped = cities_keyboard("search", travel_date, None, None, many)
    stars = [button for row in capped.inline_keyboard for button in row if button.text.startswith("⭐")]
    assert len(stars) == 3


def test_ride_keyboards() -> None:
    rides = [make_ride("04:30", "08:40", 35, 0), make_ride("06:00", "10:10", 40, 2)]
    assert departure_time_keyboard("track", date(2026, 12, 10), "c620127", "c625144", rides).inline_keyboard
    assert buy_ticket_keyboard("https://example.com").inline_keyboard
    assert buy_ticket_reminder_keyboard("https://example.com").inline_keyboard
    results = search_results_keyboard("https://example.com", "c620127", "c625144")
    assert any(button.text == "⭐ В избранное" for row in results.inline_keyboard for button in row)
    favorite_results = search_results_keyboard(
        "https://example.com",
        "c620127",
        "c625144",
        is_favorite=True,
    )
    assert not any(button.text == "⭐ В избранное" for row in favorite_results.inline_keyboard for button in row)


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


def test_track_reactivation_and_cutoff_keyboards() -> None:
    reminder = buy_ticket_reminder_keyboard("https://example.com", track_id=5)
    reminder_buttons = [button for row in reminder.inline_keyboard for button in row]
    reactivate = next(button for button in reminder_buttons if button.text == "🔄 Вернуть в отслеживание")
    callback = TrackCB.unpack(reactivate.callback_data or "")
    assert (callback.action, callback.track_id) == ("reactivate", 5)

    success = auto_book_success_keyboard(7, "https://example.com", track_id=5)
    assert any(button.text == "🔄 Вернуть в отслеживание" for row in success.inline_keyboard for button in row)
    cancelled = auto_book_cancelled_keyboard(5)
    assert any(button.text == "🔄 Вернуть в отслеживание" for row in cancelled.inline_keyboard for button in row)
    assert not auto_book_cancelled_keyboard(None).inline_keyboard

    cutoff = auto_book_disabled_keyboard(5)
    cutoff_buttons = [button for row in cutoff.inline_keyboard for button in row]
    enable = next(button for button in cutoff_buttons if button.text == "🤖 Включить автобронирование")
    enable_callback = TrackCB.unpack(enable.callback_data or "")
    assert (enable_callback.action, enable_callback.track_id) == ("autobook_on", 5)


def test_access_keyboards() -> None:
    keyboard = access_keyboard()
    buttons = [button.text for row in keyboard.inline_keyboard for button in row]
    assert buttons == [ACCESS_REQUEST_BUTTON, ACCESS_CODE_BUTTON, ACCESS_FEEDBACK_BUTTON]
    callbacks = [AccessMenuCB.unpack(button.callback_data or "") for row in keyboard.inline_keyboard for button in row]
    assert [item.action for item in callbacks] == ["request", "code", "feedback"]
    cancel = code_cancel_keyboard()
    assert [button.text for row in cancel.inline_keyboard for button in row] == [CANCEL_BUTTON]
    cancel_callback = AccessMenuCB.unpack(cancel.inline_keyboard[0][0].callback_data or "")
    assert cancel_callback.action == "cancel"
    request = access_request_keyboard(7)
    assert [button.text for row in request.inline_keyboard for button in row] == [
        "✅ Разрешить",
        "✉️ Написать",
        "❌ Запретить",
        "⛔️ Запретить и заблокировать",
    ]
    callback = AccessCB.unpack(request.inline_keyboard[0][0].callback_data)
    assert callback.action == "ask_approve"
    assert callback.request_id == 7
    message_callback = AccessCB.unpack(request.inline_keyboard[1][0].callback_data)
    assert message_callback.action == "message"
    reply_request = access_request_keyboard(7, message_label="✉️ Ответить", show_admin_back=True)
    assert "✉️ Ответить" in [button.text for row in reply_request.inline_keyboard for button in row]
    assert "← В админку" in [button.text for row in reply_request.inline_keyboard for button in row]
    confirm = access_confirm_keyboard(7)
    assert [button.text for row in confirm.inline_keyboard for button in row] == [
        "✅ Да, разрешить",
        "❌ Отмена",
    ]
    confirm_callback = AccessCB.unpack(confirm.inline_keyboard[0][0].callback_data or "")
    assert (confirm_callback.action, confirm_callback.request_id) == ("approve", 7)
    history_confirm = access_history_confirm_keyboard(7, page=2)
    history_confirm_buttons = [button.text for row in history_confirm.inline_keyboard for button in row]
    assert history_confirm_buttons == ["✅ Да, одобрить", "❌ Отмена"]
    reply = access_reply_keyboard(7)
    assert [button.text for row in reply.inline_keyboard for button in row] == ["💬 Ответить на сообщение"]
    assert reply.inline_keyboard[0][0].callback_data is not None


def test_admin_keyboards() -> None:
    more = more_keyboard()
    more_buttons = [button.text for row in more.inline_keyboard for button in row]
    assert more_buttons == ["⚙️ Настройки", "📂 О проекте", "📡 Обратная связь", "← Назад"]
    admin_buttons = [button.text for row in admin_keyboard().inline_keyboard for button in row]
    assert "👥 Пользователи" in admin_buttons
    assert "🤖 Автобронирование" not in admin_buttons
    assert "🚫 Забанить" not in admin_buttons
    assert "➕ Создать 10 кодов" not in admin_buttons
    assert "♻️ Пересоздать 10 кодов" not in admin_buttons
    assert "⛔️ Выключить" not in admin_buttons
    assert "📜 Логи" in admin_buttons
    invites_buttons = [button.text for row in invites_keyboard().inline_keyboard for button in row]
    assert "➕ Создать 10 кодов" in invites_buttons
    assert "♻️ Пересоздать 10 кодов" in invites_buttons
    system_buttons = [button.text for row in system_keyboard().inline_keyboard for button in row]
    assert "⛔️ Выключить" in system_buttons
    assert "♻️ Перезагрузить" in system_buttons
    restart_keyboard = restart_confirm_keyboard()
    assert [button.text for row in restart_keyboard.inline_keyboard for button in row] == [
        "✅ Да, перезагрузить",
        "❌ Отмена",
    ]
    assert confirm_keyboard("feedback", "Yes", "No").inline_keyboard
    user_confirm = confirm_keyboard("user_ban", "Да", "Нет", user_id=77, page=2)
    first_confirm = ConfirmCB.unpack(user_confirm.inline_keyboard[0][0].callback_data or "")
    assert (first_confirm.flow, first_confirm.user_id, first_confirm.page) == ("user_ban", 77, 2)
    assert cancel_confirm_keyboard("feedback").inline_keyboard
    assert back_keyboard("admin").inline_keyboard
    assert db_keyboard(full=False).inline_keyboard
    assert db_keyboard(full=True).inline_keyboard
    assert invites_keyboard().inline_keyboard
    requests_keyboard = access_requests_keyboard([(1, "Test")])
    requests_buttons = [button.text for row in requests_keyboard.inline_keyboard for button in row]
    assert "🕘 Просмотр истории" in requests_buttons
    history_callback = next(
        AdminCB.unpack(button.callback_data or "")
        for row in requests_keyboard.inline_keyboard
        for button in row
        if button.text == "🕘 Просмотр истории"
    )
    assert history_callback.action == "access_history"

    history_keyboard = access_history_keyboard([(5, "User")], page=1, total_pages=3)
    history_buttons = [button.text for row in history_keyboard.inline_keyboard for button in row]
    assert "✅ Одобрить User" in history_buttons
    approve_callback = AccessHistoryCB.unpack(history_keyboard.inline_keyboard[0][0].callback_data or "")
    assert (approve_callback.action, approve_callback.request_id, approve_callback.page) == ("ask_approve", 5, 1)
    history_callbacks = [
        button.callback_data for row in history_keyboard.inline_keyboard for button in row if button.callback_data
    ]
    unpacked = [AdminCB.unpack(item) for item in history_callbacks if item.startswith("admin:")]
    assert ("access_history", 0) in {(item.action, item.page) for item in unpacked}
    assert ("access_history", 2) in {(item.action, item.page) for item in unpacked}
    assert ("access", 0) in {(item.action, item.page) for item in unpacked}

    empty_history = access_history_keyboard([], page=0, total_pages=1)
    assert [button.text for row in empty_history.inline_keyboard for button in row] == ["← К заявкам"]
    assert track_test_keyboard().inline_keyboard
    assert users_keyboard(0, 1).inline_keyboard
    paged = users_keyboard(1, 3, [(700001, "User One")])
    callbacks = [button.callback_data for row in paged.inline_keyboard for button in row if button.callback_data]
    unpacked_admin = [AdminCB.unpack(item) for item in callbacks if item.startswith("admin:")]
    assert {(item.action, item.page) for item in unpacked_admin} == {("users", 0), ("users", 2)}
    unpacked_user = [AdminUserCB.unpack(item) for item in callbacks if item.startswith("adminuser:")]
    assert len(unpacked_user) == 1
    assert (unpacked_user[0].action, unpacked_user[0].user_id, unpacked_user[0].page) == (
        "open",
        700001,
        1,
    )


def test_admin_user_keyboard_actions() -> None:
    active = admin_user_keyboard(_user_summary(), page=2)
    active_callbacks = [
        AdminUserCB.unpack(button.callback_data)
        for row in active.inline_keyboard
        for button in row
        if button.callback_data and button.callback_data.startswith("adminuser:")
    ]
    active_actions = {(item.action, item.value, item.page) for item in active_callbacks}
    assert ("limit_notify", -1, 2) in active_actions
    assert ("limit_notify", 1, 2) in active_actions
    assert ("limit_track", -1, 2) in active_actions
    assert ("limit_autobook", 1, 2) in active_actions
    assert ("autobook_toggle", 0, 2) in active_actions
    assert ("ask_deny", 0, 2) in active_actions
    assert ("ask_ban", 0, 2) in active_actions
    assert ("back_list", 0, 2) in active_actions

    banned = admin_user_keyboard(_user_summary(active=False, banned=True))
    banned_actions = {
        AdminUserCB.unpack(button.callback_data).action
        for row in banned.inline_keyboard
        for button in row
        if button.callback_data and button.callback_data.startswith("adminuser:")
    }
    assert "ask_unban" in banned_actions
    assert "ask_approve" not in banned_actions

    pending = admin_user_keyboard(_user_summary(active=False, access_status=AccessRequestStatus.PENDING))
    pending_actions = {
        AdminUserCB.unpack(button.callback_data).action
        for row in pending.inline_keyboard
        for button in row
        if button.callback_data and button.callback_data.startswith("adminuser:")
    }
    assert {"ask_approve", "ask_deny", "ask_ban"} <= pending_actions


def test_logs_keyboard() -> None:
    keyboard = logs_keyboard("error", 1, 3)
    callbacks = [
        LogsCB.unpack(button.callback_data)
        for row in keyboard.inline_keyboard
        for button in row
        if button.callback_data and button.callback_data.startswith("logs:")
    ]
    assert {(item.action, item.level, item.page) for item in callbacks} == {
        ("filter", "all", 0),
        ("filter", "debug", 0),
        ("filter", "info", 0),
        ("filter", "warning", 0),
        ("filter", "error", 0),
        ("filter", "critical", 0),
        ("page", "error", 0),
        ("page", "error", 2),
        ("refresh", "error", 1),
    }
    texts = [button.text for row in keyboard.inline_keyboard for button in row]
    assert "✅ ERROR" in texts
    assert "🔄 Обновить" in texts
    assert "← В админку" in texts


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
    admin = AdminCB(action="users", page=2)
    assert AdminCB.unpack(admin.pack()) == admin
    assert AdminCB.unpack(AdminCB(action="users").pack()).page == 0
    user_callback = AdminUserCB(action="limit_notify", user_id=1001, value=-1, page=3)
    assert AdminUserCB.unpack(user_callback.pack()) == user_callback
    confirm = ConfirmCB(flow="user_ban", action="yes", user_id=1001, page=3)
    assert ConfirmCB.unpack(confirm.pack()) == confirm
    assert ConfirmCB.unpack(ConfirmCB(flow="exit", action="yes").pack()).action == "yes"
    logs = LogsCB(action="filter", level="warning", page=2)
    assert LogsCB.unpack(logs.pack()) == logs
    settings = SettingsCB(action="reminder_set", value=12)
    assert SettingsCB.unpack(settings.pack()) == settings
    assert SettingsCB.unpack(SettingsCB(action="open").pack()).value == 0
