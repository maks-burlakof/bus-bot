from __future__ import annotations

import calendar
from collections.abc import Sequence
from datetime import date

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bus_bot.domain.cities import CITIES, find_city
from bus_bot.domain.models import (
    AccessRequestStatus,
    FavoriteRoute,
    NotifySubscription,
    Ride,
    TrackedRideView,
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
from bus_bot.drivers.telegram.formatters import (
    WEEKDAYS_SHORT,
    format_calendar_month,
    format_date_short,
    format_free_seats,
    format_order_button_label,
    format_reminder_hours,
)
from bus_bot.ports.atlas import AtlasOrder, SavedPassenger
from bus_bot.use_cases.users import AdminUserSummary

MAIN_MENU_BUTTON = "🏠 Меню"
AUTOBOOK_BUTTON = "🤖 Автобронирование"
TICKETS_BUTTON = "🎫 Мои билеты"
ACCESS_REQUEST_BUTTON = "🙋 Я кореш, запросить доступ"
ACCESS_CODE_BUTTON = "🔑 Ввести пригласительный код"
ACCESS_FEEDBACK_BUTTON = "✍️ Написать админу"
CANCEL_BUTTON = "❌ Отмена"
MAX_FAVORITE_SHORTCUTS = 3


def access_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text=ACCESS_REQUEST_BUTTON, callback_data=AccessMenuCB(action="request"))
    builder.button(text=ACCESS_CODE_BUTTON, callback_data=AccessMenuCB(action="code"))
    builder.button(text=ACCESS_FEEDBACK_BUTTON, callback_data=AccessMenuCB(action="feedback"))
    builder.adjust(1)
    return builder.as_markup()


def code_cancel_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text=CANCEL_BUTTON, callback_data=AccessMenuCB(action="cancel"))
    return builder.as_markup()


def access_request_keyboard(
    request_id: int,
    *,
    message_label: str = "✉️ Написать",
    show_admin_back: bool = False,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="✅ Разрешить",
        callback_data=AccessCB(action="ask_approve", request_id=request_id),
    )
    builder.button(
        text=message_label,
        callback_data=AccessCB(action="message", request_id=request_id),
    )
    builder.button(
        text="❌ Запретить",
        callback_data=AccessCB(action="reject", request_id=request_id),
    )
    builder.button(
        text="⛔️ Запретить и заблокировать",
        callback_data=AccessCB(action="ban", request_id=request_id),
    )
    if show_admin_back:
        builder.row(
            InlineKeyboardButton(
                text="← В админку",
                callback_data=MenuCB(action="admin").pack(),
            )
        )
    builder.adjust(1)
    return builder.as_markup()


def access_confirm_keyboard(request_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="✅ Да, разрешить",
        callback_data=AccessCB(action="approve", request_id=request_id),
    )
    builder.button(
        text="❌ Отмена",
        callback_data=AdminCB(action="access"),
    )
    builder.adjust(1)
    return builder.as_markup()


def access_history_confirm_keyboard(request_id: int, *, page: int = 0) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="✅ Да, одобрить",
        callback_data=AccessHistoryCB(action="approve", request_id=request_id, page=page),
    )
    builder.button(
        text="❌ Отмена",
        callback_data=AdminCB(action="access_history", page=page),
    )
    builder.adjust(1)
    return builder.as_markup()


def access_reply_keyboard(request_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="💬 Ответить на сообщение",
        callback_data=AccessReplyCB(request_id=request_id),
    )
    return builder.as_markup()


def main_menu_keyboard(is_admin: bool, auto_book_enabled: bool = False) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="🚌 Мои маршрутки", callback_data=MenuCB(action="track"))
    builder.button(text="🔔 Напоминания", callback_data=MenuCB(action="notify"))
    builder.button(text="🔎 Найти рейс", callback_data=MenuCB(action="search"))
    builder.button(text="⭐ Избранное", callback_data=MenuCB(action="favorites"))
    if auto_book_enabled:
        builder.button(text=TICKETS_BUTTON, callback_data=MenuCB(action="tickets"))
        builder.button(text=AUTOBOOK_BUTTON, callback_data=MenuCB(action="autobook"))
    builder.button(text="⚙️ Ещё", callback_data=MenuCB(action="more"))
    if is_admin:
        builder.button(text="🛠 Админ", callback_data=MenuCB(action="admin"))
    if auto_book_enabled and is_admin:
        builder.adjust(2, 2, 2, 1, 1)
    elif auto_book_enabled:
        builder.adjust(2, 2, 2, 1)
    elif is_admin:
        builder.adjust(2, 2, 1, 1)
    else:
        builder.adjust(2, 2, 1)
    return builder.as_markup()


def calendar_keyboard(flow: str, year: int, month: int, today: date) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text=format_calendar_month(year, month),
            callback_data=CalendarCB(flow=flow, action="months", year=year, month=month).pack(),
        )
    )
    builder.row(
        *[
            InlineKeyboardButton(
                text=day,
                callback_data=CalendarCB(flow=flow, action="ignore", year=year, month=month).pack(),
            )
            for day in WEEKDAYS_SHORT
        ]
    )
    for week in calendar.monthcalendar(year, month):
        row: list[InlineKeyboardButton] = []
        for day in week:
            if day == 0 or date(year, month, day) < today:
                row.append(
                    InlineKeyboardButton(
                        text=" ",
                        callback_data=CalendarCB(
                            flow=flow,
                            action="ignore",
                            year=year,
                            month=month,
                        ).pack(),
                    )
                )
            else:
                row.append(
                    InlineKeyboardButton(
                        text=str(day),
                        callback_data=CalendarCB(
                            flow=flow,
                            action="day",
                            year=year,
                            month=month,
                            day=day,
                        ).pack(),
                    )
                )
        builder.row(*row)
    navigation: list[InlineKeyboardButton] = []
    if (year, month) != (today.year, today.month):
        navigation.append(
            InlineKeyboardButton(
                text="👈🏼",
                callback_data=CalendarCB(flow=flow, action="prev", year=year, month=month).pack(),
            )
        )
    navigation.append(
        InlineKeyboardButton(
            text="❌ Отмена",
            callback_data=CalendarCB(flow=flow, action="cancel", year=year, month=month).pack(),
        )
    )
    navigation.append(
        InlineKeyboardButton(
            text="👉🏼",
            callback_data=CalendarCB(flow=flow, action="next", year=year, month=month).pack(),
        )
    )
    builder.row(*navigation)
    return builder.as_markup()


def months_keyboard(flow: str, year: int, month: int = 1) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    from bus_bot.drivers.telegram.formatters import MONTHS_CALENDAR

    for index, pair in enumerate(zip(MONTHS_CALENDAR[0::2], MONTHS_CALENDAR[1::2], strict=True)):
        builder.row(
            InlineKeyboardButton(
                text=pair[0],
                callback_data=CalendarCB(
                    flow=flow,
                    action="month",
                    year=year,
                    month=2 * index + 1,
                ).pack(),
            ),
            InlineKeyboardButton(
                text=pair[1],
                callback_data=CalendarCB(
                    flow=flow,
                    action="month",
                    year=year,
                    month=(index + 1) * 2,
                ).pack(),
            ),
        )
    builder.row(
        InlineKeyboardButton(
            text="← Назад",
            callback_data=CalendarCB(flow=flow, action="month", year=year, month=month).pack(),
        ),
        InlineKeyboardButton(
            text="❌ Отмена",
            callback_data=CalendarCB(flow=flow, action="cancel", year=year, month=month).pack(),
        ),
    )
    return builder.as_markup()


def cities_keyboard(
    flow: str,
    travel_date: date,
    city_from_id: str | None,
    city_to_id: str | None,
    favorites: Sequence[FavoriteRoute] = (),
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    date_text = travel_date.isoformat()
    if city_from_id is None and city_to_id is None:
        shown = 0
        for favorite in favorites:
            if shown >= MAX_FAVORITE_SHORTCUTS:
                break
            favorite_from = find_city(favorite.city_from)
            favorite_to = find_city(favorite.city_to)
            if favorite_from is None or favorite_to is None:
                continue
            builder.row(
                InlineKeyboardButton(
                    text=f"⭐ {favorite_from.name} → {favorite_to.name}",
                    callback_data=CityCB(
                        flow=flow,
                        action="submit",
                        date=date_text,
                        from_id=favorite_from.external_id,
                        to_id=favorite_to.external_id,
                    ).pack(),
                )
            )
            shown += 1
    builder.row(
        InlineKeyboardButton(
            text="Отправление:",
            callback_data=CityCB(
                flow=flow,
                action="ignore",
                date=date_text,
            ).pack(),
        ),
        InlineKeyboardButton(
            text="Прибытие:",
            callback_data=CityCB(
                flow=flow,
                action="ignore",
                date=date_text,
            ).pack(),
        ),
    )
    for city in CITIES:
        from_selected = city.external_id == city_from_id
        to_selected = city.external_id == city_to_id
        from_action = "set" if not from_selected and not to_selected else "ignore"
        to_action = "set" if not to_selected and not from_selected else "ignore"
        builder.row(
            InlineKeyboardButton(
                text=city.name + " 👈" if from_selected else city.name,
                callback_data=CityCB(
                    flow=flow,
                    action=from_action,
                    date=date_text,
                    from_id=city_from_id or "-",
                    to_id=city_to_id or "-",
                    city_id=city.external_id,
                    side="from",
                ).pack(),
            ),
            InlineKeyboardButton(
                text="👉 " + city.name if to_selected else city.name,
                callback_data=CityCB(
                    flow=flow,
                    action=to_action,
                    date=date_text,
                    from_id=city_from_id or "-",
                    to_id=city_to_id or "-",
                    city_id=city.external_id,
                    side="to",
                ).pack(),
            ),
        )
    if city_from_id and city_to_id:
        builder.row(
            InlineKeyboardButton(
                text="✅ Готово!",
                callback_data=CityCB(
                    flow=flow,
                    action="submit",
                    date=date_text,
                    from_id=city_from_id,
                    to_id=city_to_id,
                ).pack(),
            )
        )
    builder.row(
        InlineKeyboardButton(
            text="❌",
            callback_data=CityCB(flow=flow, action="cancel", date=date_text).pack(),
        )
    )
    return builder.as_markup()


def departure_time_keyboard(
    flow: str, travel_date: date, city_from: str, city_to: str, rides: list[Ride]
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    date_text = travel_date.isoformat()
    for ride in rides:
        departure = ride.departure_time.strftime("%H:%M")
        builder.row(
            InlineKeyboardButton(
                text=f"{departure} ({format_free_seats(ride.free_seats)})",
                callback_data=TimeCB(
                    flow=flow,
                    date=date_text,
                    from_id=city_from,
                    to_id=city_to,
                    time=ride.departure_time.strftime("%H%M"),
                    free_seats=ride.free_seats,
                ).pack(),
            )
        )
    builder.row(
        InlineKeyboardButton(
            text="← Назад",
            callback_data=TrackCB(action="list").pack(),
        )
    )
    return builder.as_markup()


def notify_keyboard(subscriptions: list[NotifySubscription]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for subscription in subscriptions:
        builder.row(
            InlineKeyboardButton(
                text=f"🔄 {format_date_short(subscription.travel_date)}",
                callback_data=NotifyCB(action="check", subscription_id=subscription.id).pack(),
            ),
            InlineKeyboardButton(
                text="❌",
                callback_data=NotifyCB(action="delete", subscription_id=subscription.id).pack(),
            ),
        )
    builder.row(
        InlineKeyboardButton(
            text="➕ Добавить",
            callback_data=NotifyCB(action="add").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="← Назад",
            callback_data=MenuCB(action="menu").pack(),
        )
    )
    return builder.as_markup()


def track_keyboard(views: list[TrackedRideView], *, auto_book_enabled: bool = True) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for view in views:
        buttons = [
            InlineKeyboardButton(
                text=f"🔄 {format_date_short(view.ride.travel_date)} {view.ride.departure_time.strftime('%H:%M')}",
                callback_data=TrackCB(action="check", track_id=view.ride.id).pack(),
            )
        ]
        if auto_book_enabled:
            buttons.append(
                InlineKeyboardButton(
                    text="🤖✅" if view.ride.auto_book else "🤖",
                    callback_data=TrackCB(action="autobook", track_id=view.ride.id).pack(),
                )
            )
        buttons.append(
            InlineKeyboardButton(
                text="❌",
                callback_data=TrackCB(action="delete", track_id=view.ride.id).pack(),
            )
        )
        builder.row(*buttons)
    builder.row(
        InlineKeyboardButton(
            text="➕ Добавить",
            callback_data=TrackCB(action="add").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="← Назад",
            callback_data=MenuCB(action="menu").pack(),
        )
    )
    return builder.as_markup()


def favorites_keyboard(favorites: list[FavoriteRoute]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for favorite in favorites:
        builder.row(
            InlineKeyboardButton(
                text=f"{favorite.city_from} → {favorite.city_to}",
                callback_data=FavoriteCB(action="search", favorite_id=favorite.id).pack(),
            ),
            InlineKeyboardButton(
                text="❌",
                callback_data=FavoriteCB(action="delete", favorite_id=favorite.id).pack(),
            ),
        )
    builder.row(
        InlineKeyboardButton(
            text="← Назад",
            callback_data=MenuCB(action="menu").pack(),
        )
    )
    return builder.as_markup()


def more_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="⚙️ Настройки", callback_data=SettingsCB(action="open"))
    builder.button(text="📂 О проекте", callback_data=MenuCB(action="description"))
    builder.button(text="📡 Обратная связь", callback_data=MenuCB(action="feedback"))
    builder.button(text="← Назад", callback_data=MenuCB(action="menu"))
    builder.adjust(1, 2, 1)
    return builder.as_markup()


def settings_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="⏰ Напоминание перед выездом", callback_data=SettingsCB(action="reminder"))
    builder.button(text="← Назад", callback_data=MenuCB(action="more"))
    builder.adjust(1)
    return builder.as_markup()


def reminder_hours_keyboard(current: int) -> InlineKeyboardMarkup:
    from bus_bot.domain.constants import REMINDER_HOUR_OPTIONS

    builder = InlineKeyboardBuilder()
    for hours in REMINDER_HOUR_OPTIONS:
        label = format_reminder_hours(hours)
        if hours == current:
            label = f"✅ {label}"
        builder.button(
            text=label,
            callback_data=SettingsCB(action="reminder_set", value=hours),
        )
    builder.row(
        InlineKeyboardButton(
            text="← Назад",
            callback_data=SettingsCB(action="open").pack(),
        )
    )
    builder.adjust(2, 2, 1, 1)
    return builder.as_markup()


def back_keyboard(action: str = "menu", *, text: str = "← Назад") -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text=text, callback_data=MenuCB(action=action))
    return builder.as_markup()


def autobook_setup_keyboard(*, linked: bool, passenger_set: bool, expired: bool = False) -> InlineKeyboardMarkup:
    if linked and not passenger_set:
        label = "👤 Указать пассажира"
    elif expired:
        label = "🔄 Привязать заново"
    else:
        label = "🚀 Настроить"
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text=label,
            callback_data=AtlasCB(action="setup").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="← Назад",
            callback_data=MenuCB(action="menu").pack(),
        )
    )
    return builder.as_markup()


def autobook_menu_keyboard(*, linked: bool, passenger_set: bool) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🔄 Перепривязать аккаунт" if linked else "🔗 Привязать аккаунт",
            callback_data=AtlasCB(action="link").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="✏️ Изменить пассажира" if passenger_set else "👤 Указать пассажира",
            callback_data=AtlasCB(action="passenger").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="← Назад",
            callback_data=MenuCB(action="menu").pack(),
        )
    )
    return builder.as_markup()


def autobook_cancel_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="❌ Отмена",
            callback_data=AtlasCB(action="cancel").pack(),
        )
    )
    return builder.as_markup()


def autobook_passengers_keyboard(passengers: list[SavedPassenger]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for passenger in passengers:
        name = f"{passenger.first_name} {passenger.last_name}".strip()
        builder.row(
            InlineKeyboardButton(
                text=f"👤 {name}"[:64],
                callback_data=AtlasCB(
                    action="pick_passenger",
                    passenger_id=passenger.id,
                ).pack(),
            )
        )
    builder.row(
        InlineKeyboardButton(
            text="❌ Отмена",
            callback_data=AtlasCB(action="cancel").pack(),
        )
    )
    return builder.as_markup()


def autobook_code_keyboard(login_url: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🌐 Открыть Atlasbus",
            url=login_url,
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="❌ Отмена",
            callback_data=AtlasCB(action="cancel").pack(),
        )
    )
    return builder.as_markup()


def autobook_done_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🚌 Мои маршрутки",
            callback_data=MenuCB(action="track").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="← В автобронирование",
            callback_data=MenuCB(action="autobook").pack(),
        )
    )
    return builder.as_markup()


def auto_book_success_keyboard(
    order_id: int,
    order_url: str,
    *,
    track_id: int | None = None,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="🚌 Открыть заказ", url=order_url),
        InlineKeyboardButton(
            text="❌ Отменить бронь",
            callback_data=AutoBookOrderCB(action="cancel", order_id=order_id).pack(),
        ),
    )
    if track_id is not None:
        builder.row(reactivate_track_button(track_id))
    return builder.as_markup()


def auto_book_cancel_confirm_keyboard(order_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="✅ Да, отменить",
            callback_data=AutoBookOrderCB(action="cancel_yes", order_id=order_id).pack(),
        ),
        InlineKeyboardButton(
            text="❌ Нет, оставить",
            callback_data=AutoBookOrderCB(action="cancel_no", order_id=order_id).pack(),
        ),
    )
    return builder.as_markup()


def departure_reminder_keyboard(order_url: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="🚌 Открыть заказ", url=order_url))
    return builder.as_markup()


def auto_book_cancelled_keyboard(track_id: int | None = None) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    if track_id is not None:
        builder.row(reactivate_track_button(track_id))
    return builder.as_markup()


def auto_book_disabled_keyboard(track_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🤖 Включить автобронирование",
            callback_data=TrackCB(action="autobook_on", track_id=track_id).pack(),
        )
    )
    return builder.as_markup()


def reactivate_track_button(track_id: int) -> InlineKeyboardButton:
    return InlineKeyboardButton(
        text="🔄 Вернуть в отслеживание",
        callback_data=TrackCB(action="reactivate", track_id=track_id).pack(),
    )


def tickets_list_keyboard(
    orders: Sequence[AtlasOrder],
    *,
    kind: str,
    offset: int,
    next_offset: int | None,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    kind_code = "u" if kind == "upcoming" else "h"
    for order in orders:
        builder.row(
            InlineKeyboardButton(
                text=format_order_button_label(order),
                callback_data=TicketsOrderCB(action="v", order_id=order.order_id).pack(),
            )
        )
    if next_offset is not None:
        builder.row(
            InlineKeyboardButton(
                text="⬇️ Показать ещё",
                callback_data=TicketsListCB(action="more", kind=kind_code, offset=next_offset).pack(),
            )
        )
    builder.row(
        InlineKeyboardButton(
            text="📜 История" if kind == "upcoming" else "⏭ Предстоящие",
            callback_data=TicketsListCB(
                action="open",
                kind="h" if kind == "upcoming" else "u",
                offset=0,
            ).pack(),
        ),
        InlineKeyboardButton(
            text="🔄 Обновить",
            callback_data=TicketsListCB(action="refresh", kind=kind_code, offset=offset).pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="← Назад",
            callback_data=MenuCB(action="menu").pack(),
        )
    )
    return builder.as_markup()


def tickets_order_keyboard(
    order: AtlasOrder,
    *,
    order_url: str,
    can_cancel_order: bool,
    cancellable_ticket_ids: Sequence[str] = (),
    reactivate_track_id: int | None = None,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    if order_url:
        builder.row(InlineKeyboardButton(text="🚌 Открыть заказ", url=order_url))
    ticket_buttons = [
        InlineKeyboardButton(
            text=("🎫 Открыть билет" if len(order.tickets) == 1 else f"🎫 Билет {index}"),
            url=ticket.url or "",
        )
        for index, ticket in enumerate(order.tickets, start=1)
        if ticket.url
    ]
    for start in range(0, len(ticket_buttons), 2):
        builder.row(*ticket_buttons[start : start + 2])
    builder.row(
        InlineKeyboardButton(
            text="🚏 О рейсе",
            callback_data=TicketsOrderCB(action="r", order_id=order.order_id).pack(),
        ),
        InlineKeyboardButton(
            text="🔄 Обновить",
            callback_data=TicketsOrderCB(action="rf", order_id=order.order_id).pack(),
        ),
    )
    if can_cancel_order:
        builder.row(
            InlineKeyboardButton(
                text="❌ Отменить бронь",
                callback_data=TicketsOrderCB(action="c", order_id=order.order_id).pack(),
            )
        )
    elif cancellable_ticket_ids:
        for index, ticket in enumerate(order.tickets, start=1):
            if ticket.id in cancellable_ticket_ids:
                builder.row(
                    InlineKeyboardButton(
                        text=f"❌ Отменить билет {index}",
                        callback_data=TicketsTicketCB(
                            action="c",
                            order_id=order.order_id,
                            ticket_id=ticket.id,
                        ).pack(),
                    )
                )
    if reactivate_track_id is not None:
        builder.row(reactivate_track_button(reactivate_track_id))
    builder.row(
        InlineKeyboardButton(
            text="← Назад",
            callback_data=TicketsListCB(action="back").pack(),
        )
    )
    return builder.as_markup()


def tickets_ride_keyboard(order_id: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="← Назад к заказу",
            callback_data=TicketsOrderCB(action="v", order_id=order_id).pack(),
        )
    )
    return builder.as_markup()


def tickets_confirm_keyboard(order_id: str, *, ticket_id: str | None = None) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    if ticket_id is None:
        confirm_data = TicketsOrderCB(action="y", order_id=order_id).pack()
    else:
        confirm_data = TicketsTicketCB(action="y", order_id=order_id, ticket_id=ticket_id).pack()
    builder.row(
        InlineKeyboardButton(
            text="✅ Да, отменить",
            callback_data=confirm_data,
        ),
        InlineKeyboardButton(
            text="← Назад",
            callback_data=TicketsOrderCB(action="v", order_id=order_id).pack(),
        ),
    )
    return builder.as_markup()


def tickets_expired_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🔄 Войти заново",
            callback_data=AtlasCB(action="relink_tickets").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="← Назад",
            callback_data=MenuCB(action="menu").pack(),
        )
    )
    return builder.as_markup()


def tickets_no_account_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🔗 Привязать аккаунт",
            callback_data=AtlasCB(action="link_tickets").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="← Назад",
            callback_data=MenuCB(action="menu").pack(),
        )
    )
    return builder.as_markup()


def tickets_error_keyboard(*, kind_code: str = "u", offset: int = 0) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🔄 Повторить",
            callback_data=TicketsListCB(action="refresh", kind=kind_code, offset=offset).pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="← Назад",
            callback_data=MenuCB(action="menu").pack(),
        )
    )
    return builder.as_markup()


def admin_user_keyboard(summary: AdminUserSummary, *, page: int = 0) -> InlineKeyboardMarkup:
    user = summary.user
    builder = InlineKeyboardBuilder()
    for action, emoji in (
        ("limit_notify", "🔔"),
        ("limit_track", "🚌"),
        ("limit_autobook", "🤖"),
    ):
        builder.row(
            InlineKeyboardButton(
                text=f"{emoji} −",
                callback_data=AdminUserCB(
                    action=action,
                    user_id=user.user_id,
                    value=-1,
                    page=page,
                ).pack(),
            ),
            InlineKeyboardButton(
                text=f"{emoji} +",
                callback_data=AdminUserCB(
                    action=action,
                    user_id=user.user_id,
                    value=1,
                    page=page,
                ).pack(),
            ),
        )
    builder.row(
        InlineKeyboardButton(
            text="⛔ Выключить автобронирование" if user.auto_book_enabled else "✅ Включить автобронирование",
            callback_data=AdminUserCB(
                action="autobook_toggle",
                user_id=user.user_id,
                page=page,
            ).pack(),
        )
    )
    if not summary.is_banned and user.role is not UserRole.ADMIN:
        if user.is_active:
            builder.row(
                InlineKeyboardButton(
                    text="❌ Забрать доступ",
                    callback_data=AdminUserCB(
                        action="ask_deny",
                        user_id=user.user_id,
                        page=page,
                    ).pack(),
                ),
                InlineKeyboardButton(
                    text="🚫 Забанить",
                    callback_data=AdminUserCB(
                        action="ask_ban",
                        user_id=user.user_id,
                        page=page,
                    ).pack(),
                ),
            )
        else:
            builder.row(
                InlineKeyboardButton(
                    text="✅ Одобрить",
                    callback_data=AdminUserCB(
                        action="ask_approve",
                        user_id=user.user_id,
                        page=page,
                    ).pack(),
                ),
                InlineKeyboardButton(
                    text="❌ Отклонить" if summary.access_status is AccessRequestStatus.PENDING else "🚫 Забанить",
                    callback_data=AdminUserCB(
                        action="ask_deny" if summary.access_status is AccessRequestStatus.PENDING else "ask_ban",
                        user_id=user.user_id,
                        page=page,
                    ).pack(),
                ),
            )
            if summary.access_status is AccessRequestStatus.PENDING:
                builder.row(
                    InlineKeyboardButton(
                        text="🚫 Забанить",
                        callback_data=AdminUserCB(
                            action="ask_ban",
                            user_id=user.user_id,
                            page=page,
                        ).pack(),
                    )
                )
    elif summary.is_banned:
        builder.row(
            InlineKeyboardButton(
                text="✅ Разбанить",
                callback_data=AdminUserCB(
                    action="ask_unban",
                    user_id=user.user_id,
                    page=page,
                ).pack(),
            )
        )
    builder.row(
        InlineKeyboardButton(
            text="← К списку пользователей",
            callback_data=AdminUserCB(action="back_list", page=page).pack(),
        )
    )
    return builder.as_markup()


def db_keyboard(*, full: bool) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="📄 Кратко" if full else "🗄 Полностью",
            callback_data=AdminCB(action="db" if full else "db_full").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="← Назад",
            callback_data=MenuCB(action="admin").pack(),
        )
    )
    return builder.as_markup()


def invites_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="➕ Создать 10 кодов", callback_data=AdminCB(action="invites_create"))
    builder.button(text="♻️ Пересоздать 10 кодов", callback_data=AdminCB(action="invites_prune"))
    builder.button(text="← Назад", callback_data=MenuCB(action="admin"))
    builder.adjust(1, 1, 1)
    return builder.as_markup()


def access_requests_keyboard(entries: list[tuple[int, str]]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for request_id, label in entries:
        builder.row(
            InlineKeyboardButton(
                text=f"✅ {label}",
                callback_data=AccessCB(action="ask_approve", request_id=request_id).pack(),
            ),
            InlineKeyboardButton(
                text="✉️",
                callback_data=AccessCB(action="message", request_id=request_id).pack(),
            ),
            InlineKeyboardButton(
                text="❌",
                callback_data=AccessCB(action="reject", request_id=request_id).pack(),
            ),
            InlineKeyboardButton(
                text="⛔",
                callback_data=AccessCB(action="ban", request_id=request_id).pack(),
            ),
        )
    builder.row(
        InlineKeyboardButton(
            text="🕘 Просмотр истории",
            callback_data=AdminCB(action="access_history").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="← Назад",
            callback_data=MenuCB(action="admin").pack(),
        )
    )
    return builder.as_markup()


def access_history_keyboard(
    entries: list[tuple[int, str]],
    *,
    page: int = 0,
    total_pages: int = 1,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for request_id, label in entries:
        builder.row(
            InlineKeyboardButton(
                text=f"✅ Одобрить {label}"[:64],
                callback_data=AccessHistoryCB(action="ask_approve", request_id=request_id, page=page).pack(),
            )
        )
    navigation: list[InlineKeyboardButton] = []
    if page > 0:
        navigation.append(
            InlineKeyboardButton(
                text="◀️",
                callback_data=AdminCB(action="access_history", page=page - 1).pack(),
            )
        )
    if page < total_pages - 1:
        navigation.append(
            InlineKeyboardButton(
                text="▶️",
                callback_data=AdminCB(action="access_history", page=page + 1).pack(),
            )
        )
    if navigation:
        builder.row(*navigation)
    builder.row(
        InlineKeyboardButton(
            text="← К заявкам",
            callback_data=AdminCB(action="access").pack(),
        )
    )
    return builder.as_markup()


def users_keyboard(
    page: int,
    total_pages: int,
    users: list[tuple[int, str]] | None = None,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for user_id, label in users or []:
        builder.row(
            InlineKeyboardButton(
                text=f"⚙️ {label}"[:64],
                callback_data=AdminUserCB(action="open", user_id=user_id, page=page).pack(),
            )
        )
    navigation: list[InlineKeyboardButton] = []
    if page > 0:
        navigation.append(
            InlineKeyboardButton(
                text="◀️",
                callback_data=AdminCB(action="users", page=page - 1).pack(),
            )
        )
    if page < total_pages - 1:
        navigation.append(
            InlineKeyboardButton(
                text="▶️",
                callback_data=AdminCB(action="users", page=page + 1).pack(),
            )
        )
    if navigation:
        builder.row(*navigation)
    builder.row(
        InlineKeyboardButton(
            text="← В админку",
            callback_data=MenuCB(action="admin").pack(),
        )
    )
    return builder.as_markup()


def admin_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="👥 Пользователи", callback_data=AdminCB(action="users"))
    builder.button(text="📨 Заявки", callback_data=AdminCB(action="access"))
    builder.button(text="🔐 Коды", callback_data=AdminCB(action="invites"))
    builder.button(text="🗄 База данных", callback_data=AdminCB(action="db"))
    builder.button(text="⚙️ Система", callback_data=AdminCB(action="system"))
    builder.button(text="📜 Логи", callback_data=AdminCB(action="logs"))
    builder.button(text="🔔 Объявление", callback_data=AdminCB(action="announcement"))
    builder.button(text="🧪 Тест", callback_data=AdminCB(action="test"))
    builder.button(text="← Назад", callback_data=MenuCB(action="menu"))
    builder.adjust(2, 2, 2, 2, 1)
    return builder.as_markup()


def admin_test_settings_keyboard(*, autobook: bool) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="✅ Track + Autobook" if autobook else "Track + Autobook",
            callback_data=AdminCB(action="test_settings", autobook=True).pack(),
        ),
        InlineKeyboardButton(
            text="✅ Только Track" if not autobook else "Только Track",
            callback_data=AdminCB(action="test_settings", autobook=False).pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="▶️ Запустить тест",
            callback_data=AdminCB(action="test_run", autobook=autobook).pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="← В админку",
            callback_data=MenuCB(action="admin").pack(),
        )
    )
    return builder.as_markup()


def track_test_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🚌 Мои маршрутки",
            callback_data=MenuCB(action="track").pack(),
        ),
        InlineKeyboardButton(
            text="← В админку",
            callback_data=MenuCB(action="admin").pack(),
        ),
    )
    return builder.as_markup()


def system_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="🔄 Обновить", callback_data=AdminCB(action="system_refresh"))
    builder.button(text="♻️ Перезагрузить", callback_data=AdminCB(action="restart"))
    builder.button(text="⛔️ Выключить", callback_data=AdminCB(action="exit"))
    builder.button(text="← Назад", callback_data=MenuCB(action="admin"))
    builder.adjust(1, 1, 1, 1)
    return builder.as_markup()


def logs_keyboard(level: str, page: int, total_pages: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    filters = (
        ("all", "Все"),
        ("debug", "DEBUG"),
        ("info", "INFO"),
        ("warning", "WARN"),
        ("error", "ERROR"),
        ("critical", "CRIT"),
    )
    for row_items in (filters[:3], filters[3:]):
        builder.row(
            *[
                InlineKeyboardButton(
                    text=f"✅ {label}" if level == value else label,
                    callback_data=LogsCB(action="filter", level=value, page=0).pack(),
                )
                for value, label in row_items
            ]
        )
    navigation: list[InlineKeyboardButton] = []
    if page > 0:
        navigation.append(
            InlineKeyboardButton(
                text="◀️",
                callback_data=LogsCB(action="page", level=level, page=page - 1).pack(),
            )
        )
    if page < total_pages - 1:
        navigation.append(
            InlineKeyboardButton(
                text="▶️",
                callback_data=LogsCB(action="page", level=level, page=page + 1).pack(),
            )
        )
    if navigation:
        builder.row(*navigation)
    builder.row(
        InlineKeyboardButton(
            text="🔄 Обновить",
            callback_data=LogsCB(action="refresh", level=level, page=page).pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="← В админку",
            callback_data=MenuCB(action="admin").pack(),
        )
    )
    return builder.as_markup()


def restart_confirm_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="✅ Да, перезагрузить",
        callback_data=ConfirmCB(flow="restart", action="yes"),
    )
    builder.button(text="❌ Отмена", callback_data=AdminCB(action="system"))
    builder.adjust(2)
    return builder.as_markup()


def confirm_keyboard(
    flow: str,
    yes_text: str,
    no_text: str,
    *,
    user_id: int = 0,
    page: int = 0,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text=yes_text,
        callback_data=ConfirmCB(flow=flow, action="yes", user_id=user_id, page=page),
    )
    builder.button(
        text=no_text,
        callback_data=ConfirmCB(flow=flow, action="no", user_id=user_id, page=page),
    )
    builder.adjust(2)
    return builder.as_markup()


def cancel_confirm_keyboard(flow: str, text: str = "❌ Отмена") -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text=text, callback_data=ConfirmCB(flow=flow, action="no"))
    return builder.as_markup()


def buy_ticket_keyboard(url: str, *, back_callback: str | None = None) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="💳 Заказать на сайте", url=url)
    if back_callback is not None:
        builder.row(InlineKeyboardButton(text="← Назад", callback_data=back_callback))
    return builder.as_markup()


def search_results_keyboard(
    url: str,
    city_from_id: str,
    city_to_id: str,
    is_favorite: bool = False,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="💳 Заказать на сайте", url=url)
    if not is_favorite:
        builder.button(
            text="⭐ В избранное",
            callback_data=FavoriteCB(action="add", from_id=city_from_id, to_id=city_to_id),
        )
    builder.button(text="← Назад", callback_data=MenuCB(action="menu"))
    builder.adjust(1)
    return builder.as_markup()


def buy_ticket_reminder_keyboard(
    url: str,
    *,
    track_id: int | None = None,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="💳 Бронировать", url=url)
    if track_id is not None:
        builder.row(reactivate_track_button(track_id))
    return builder.as_markup()
