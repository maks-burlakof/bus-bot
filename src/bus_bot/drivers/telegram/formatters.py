from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

from bus_bot.domain.models import Ride, TrackedRide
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


def format_log_filename(value: datetime) -> str:
    return f"{value.day} {MONTHS_SHORT[value.month - 1]} {value.year}, {value.strftime('%H:%M:%S')}"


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


def format_track_notification(track: TrackedRide) -> str:
    return (
        f"🔔 *Появились свободные места!*\n"
        f"📆 {format_date_long(track.travel_date)}\n"
        f"{track.city_from} → {track.city_to}\n"
        f"🕓 {track.departure_time.strftime('%H:%M')}\n\n"
        "Успей заказать!"
    )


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
