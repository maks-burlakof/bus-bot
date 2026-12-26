from __future__ import annotations

from datetime import date, datetime
from html import escape
from typing import TYPE_CHECKING

from bus_bot.domain.models import AutoBookOrder, Ride, TrackedRide
from bus_bot.domain.plural import plural

if TYPE_CHECKING:
    from bus_bot.drivers.telegram.texts import MessageCatalog

MONTHS_GENITIVE = (
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)
MONTHS_SHORT = ("янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек")
MONTHS_CALENDAR = (
    "Январь ❄️",
    "Февраль 🌨",
    "Март 🌤",
    "Апрель ☀️",
    "Май 🏖",
    "Июнь 🌴",
    "Июль 🌞",
    "Август ⛱",
    "Сентябрь 🍁",
    "Октябрь 🍃",
    "Ноябрь 🌧",
    "Декабрь 🎄",
)
WEEKDAYS_SHORT = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")


def format_date_long(value: date) -> str:
    return f"{value.day} {MONTHS_GENITIVE[value.month - 1]} {value.year}г. ({WEEKDAYS_SHORT[value.weekday()]})"


def format_date_track(value: date) -> str:
    return f"{value.day} {MONTHS_GENITIVE[value.month - 1]} ({WEEKDAYS_SHORT[value.weekday()]})"


def format_date_short(value: date) -> str:
    return f"{value.day} {MONTHS_SHORT[value.month - 1]}"


def format_date_parse(value: date) -> str:
    return f"({WEEKDAYS_SHORT[value.weekday()]}) {value.day} {MONTHS_GENITIVE[value.month - 1]} {value.year}г."


def format_date_recent(value: date) -> str:
    return f"({WEEKDAYS_SHORT[value.weekday()]}) {value.day} {MONTHS_SHORT[value.month - 1]}"


def format_calendar_month(year: int, month: int) -> str:
    return f"{MONTHS_CALENDAR[month - 1]} {year}"


def format_system_datetime(value: datetime) -> str:
    return f"{value.day} {MONTHS_SHORT[value.month - 1]}, {WEEKDAYS_SHORT[value.weekday()]}  {value.strftime('%H:%M')}"


def format_relative(value: datetime, now: datetime) -> str:
    difference = now - value
    days = difference.days
    seconds = difference.seconds
    if days > 0:
        return f"{days} д."
    if seconds // 3600 > 0:
        return f"{seconds // 3600} ч."
    if seconds // 60 > 0:
        return f"{seconds // 60} мин."
    return f"{seconds} сек."


def format_system_entry(value: datetime, now: datetime) -> str:
    return f"{format_system_datetime(value)}\n({format_relative(value, now)} назад)"


def format_free_seats(free_seats: int) -> str:
    if free_seats == 0:
        return "Нет мест"
    if free_seats == 1:
        return "Последнее место"
    return f"Свободно {free_seats} {plural(free_seats, 'место,места,мест')}"


def format_notify_line(travel_date: date) -> str:
    return f"📆 {format_date_long(travel_date)}"


def format_track_body(track: TrackedRide) -> str:
    return (
        f"📆 {format_date_track(track.travel_date)}\n"
        f"{track.city_from} → {track.city_to}\n"
        f"🕓 {track.departure_time.strftime('%H:%M')}"
    )


def format_track_notification(track: TrackedRide, *, auto_book: bool = False) -> str:
    text = (
        f"🔔 *Появились свободные места!*\n"
        f"📆 {format_date_long(track.travel_date)}\n"
        f"{track.city_from} → {track.city_to}\n"
        f"🕓 {track.departure_time.strftime('%H:%M')}\n\n"
        "Успей заказать!"
    )
    if auto_book:
        text += "\n\n🤖 Автобронирование включено — бот пытается забронировать билет."
    return text


def format_auto_book_success(order: AutoBookOrder) -> str:
    travel_date = format_date_long(order.travel_date) if order.travel_date else ""
    departure_time = order.departure_time.strftime("%H:%M") if order.departure_time else ""
    lines = [
        "✅ <b>Билет забронирован автоматически!</b>",
        f"🚌 {escape(order.city_from)} → {escape(order.city_to)}",
        f"📆 {escape(travel_date)} в {departure_time}",
        f"📍 Отправление: {escape(order.pickup_stop)}",
        f"🏁 Прибытие: {escape(order.discharge_stop)}",
        f"👤 Пассажир: {escape(order.passenger_name)}",
        f"💰 Оплата: наличными водителю, {order.price} BYN",
    ]
    if order.ticket_number:
        lines.append(f"🎫 Билет: <code>{escape(order.ticket_number)}</code>")
    lines.append(f"🔖 Заказ: <code>{escape(order.atlas_order_id)}</code>")
    return "\n".join(lines)


def format_auto_book_failure(track: TrackedRide, error: str) -> str:
    return (
        "⚠️ <b>Не удалось автоматически забронировать билет</b>\n"
        f"📆 {format_date_long(track.travel_date)}\n"
        f"{escape(track.city_from)} → {escape(track.city_to)}\n"
        f"🕓 {track.departure_time.strftime('%H:%M')}\n\n"
        f"{escape(error)}"
    )


def format_wait_duration(seconds: int) -> str:
    total = max(seconds, 0)
    minutes, secs = divmod(total, 60)
    if minutes >= 60:
        hours, minutes = divmod(minutes, 60)
        return f"{hours} ч {minutes} мин"
    if minutes:
        return f"{minutes} мин {secs} сек"
    return f"{secs} сек"


def format_auto_book_progress(track: TrackedRide, elapsed_seconds: int = 0) -> str:
    lines = [
        "⏳ <b>Бронирую билет…</b>",
        f"📆 {format_date_long(track.travel_date)} в {track.departure_time.strftime('%H:%M')}",
        f"🚌 {escape(track.city_from)} → {escape(track.city_to)}",
        "",
        "Atlasbus подтверждает заказ — это может занять несколько минут. Бот не завис, просто ждёт ответа.",
    ]
    if elapsed_seconds <= 0:
        lines.append("⏱ Начал только что")
    else:
        lines.append(f"⏱ Прошло: {format_wait_duration(elapsed_seconds)}")
    if elapsed_seconds >= 120:
        lines.append("⏳ Atlasbus отвечает дольше обычного — продолжаю ждать.")
    return "\n".join(lines)


def format_notify_notification(travel_date: date) -> str:
    return f"🔔 *Появились маршрутки!* \n📆 {format_date_long(travel_date)}\nНе забудь заказать!"


def format_search_results(
    catalog: MessageCatalog,
    city_from: str,
    city_to: str,
    travel_date: date,
    rides: list[Ride],
) -> str:
    header = catalog.get("parse_response_template") % (
        city_from,
        city_to,
        format_date_parse(travel_date),
    )
    lines: list[str] = [header]
    for ride in rides:
        icon = "⛔️ " if ride.free_seats == 0 else "✅ "
        departure = ride.departure_time.strftime("%H:%M")
        arrival = ride.arrival_time.strftime("%H:%M")
        line = f"{icon}*{departure}* - {arrival} \n{format_free_seats(ride.free_seats)}"
        if ride.free_seats != 0:
            line += f", {ride.price} р.\n\n"
        else:
            line += "\n\n"
        lines.append(line)
    return "".join(lines)
