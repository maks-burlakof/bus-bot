from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date, datetime
from html import escape, unescape
from typing import TYPE_CHECKING

from bus_bot.domain.models import AutoBookOrder, Ride, TrackedRide
from bus_bot.domain.plural import plural
from bus_bot.ports.atlas import (
    AtlasBus,
    AtlasOrder,
    AtlasRefundQuote,
    AtlasRideDetails,
    AtlasTicket,
)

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


def format_track_notification(
    track: TrackedRide,
    *,
    auto_book: bool = False,
    retry: bool = False,
) -> str:
    if retry:
        return (
            f"🔄 *Место снова появилось!*\n"
            f"📆 {format_date_long(track.travel_date)}\n"
            f"{track.city_from} → {track.city_to}\n"
            f"🕓 {track.departure_time.strftime('%H:%M')}\n\n"
            "🤖 пробую забронировать билет."
        )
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


def _order_when(order: AutoBookOrder) -> str:
    travel_date = format_date_long(order.travel_date) if order.travel_date else ""
    departure_time = order.departure_time.strftime("%H:%M") if order.departure_time else ""
    when = f"📆 {escape(travel_date)}"
    if departure_time:
        when += f" в {departure_time}"
    return when


def format_auto_book_success(order: AutoBookOrder) -> str:
    lines = [
        "✅ <b>Билет забронирован автоматически!</b>",
        f"🚌 {escape(order.city_from)} → {escape(order.city_to)}",
        _order_when(order),
        f"📍 Отправление: {escape(order.pickup_stop)}",
        f"🏁 Прибытие: {escape(order.discharge_stop)}",
        f"👤 Пассажир: {escape(order.passenger_name)}",
        f"💰 Оплата: наличными водителю, {order.price} BYN",
    ]
    return "\n".join(lines)


def format_auto_book_cancel_confirmation(order: AutoBookOrder) -> str:
    return "\n".join(
        [
            "❓ <b>Отменить бронь?</b>",
            "",
            f"🚌 {escape(order.city_from)} → {escape(order.city_to)}",
            _order_when(order),
            f"📍 Отправление: {escape(order.pickup_stop)}",
            f"🏁 Прибытие: {escape(order.discharge_stop)}",
            f"👤 Пассажир: {escape(order.passenger_name)}",
            "",
            "Бронь будет отменена. Точно хочешь её отменить?",
        ]
    )


def format_auto_book_cancelled(order: AutoBookOrder) -> str:
    return "\n".join(
        [
            "❌ <b>Бронь отменена.</b>",
            f"🚌 {escape(order.city_from)} → {escape(order.city_to)}",
            _order_when(order),
        ]
    )


def format_departure_reminder(order: AutoBookOrder) -> str:
    return "\n".join(
        [
            "⏰ <b>Напоминание о поездке</b>",
            f"🚌 {escape(order.city_from)} → {escape(order.city_to)}",
            _order_when(order),
            f"📍 Отправление: {escape(order.pickup_stop)}",
            f"🏁 Прибытие: {escape(order.discharge_stop)}",
            f"👤 Пассажир: {escape(order.passenger_name)}",
            f"💰 Оплата: наличными водителю, {order.price} BYN",
            "",
            "Не забудь про поездку!",
        ]
    )


def format_reminder_hours(hours: int) -> str:
    return f"{hours} {plural(hours, 'час,часа,часов')}"


def format_auto_book_failure(track: TrackedRide, error: str) -> str:
    return (
        "⚠️ <b>Не удалось автоматически забронировать билет</b>\n"
        f"📆 {format_date_long(track.travel_date)}\n"
        f"{escape(track.city_from)} → {escape(track.city_to)}\n"
        f"🕓 {track.departure_time.strftime('%H:%M')}\n\n"
        f"{escape(error)}\n\n"
        "🔄 Продолжаю следить за местами и попробую снова."
    )


def format_auto_book_disabled_before_departure(track: TrackedRide) -> str:
    return (
        "⏰ <b>До отправления меньше часа</b>\n"
        f"📆 {format_date_long(track.travel_date)}\n"
        f"🚌 {escape(track.city_from)} → {escape(track.city_to)}\n"
        f"🕓 {track.departure_time.strftime('%H:%M')}\n\n"
        "👀 Отслеживание всё ещё включено — я продолжаю следить за свободными местами.\n"
        "🤖 Автобронирование выключено ботом, чтобы билет не забронировался автоматически, "
        "если ты уже не планируешь ехать на этом рейсе.\n\n"
        "Хочешь включить автобронирование обратно на этот рейс?"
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


_ORDER_STATUS_LABELS = {
    "active": "✅ Активен",
    "booked": "🟡 Забронирован",
    "waiting_confirmation": "🟡 Ожидает подтверждения",
    "confirmed": "✅ Подтверждён",
    "unknown": "⏳ Обрабатывается",
    "cancelled": "❌ Отменён",
    "expired": "⌛ Истёк",
    "error": "⚠️ Ошибка",
    "landing": "🚌 Посадка",
    "not_come": "🚫 Не пришёл",
}
_PAYMENT_LABELS = {
    "cash": "наличными водителю",
    "card": "картой онлайн",
    "reccur": "картой (рекуррентно)",
    "oplati": "Oplati",
    "cash_desk": "в кассе",
    "miles": "бонусами",
}
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def format_atlas_order_status(status: str) -> str:
    return _ORDER_STATUS_LABELS.get(status, status or "—")


def payment_method_label(payment_method: str | None) -> str:
    if not payment_method:
        return "не указан"
    return _PAYMENT_LABELS.get(payment_method, payment_method)


def _format_bus(bus: AtlasBus | None) -> str:
    if bus is None:
        return ""
    model = " ".join(part for part in (bus.mark, bus.model) if part)
    parts = [part for part in (model, bus.reg, bus.color) if part]
    return " · ".join(parts)


def _format_order_datetime(value: datetime | None) -> str:
    if value is None:
        return ""
    return f"{format_date_long(value.date())} в {value.strftime('%H:%M')}"


def format_order_button_label(order: AtlasOrder) -> str:
    route = f"{order.city_from} → {order.city_to}".strip(" →")
    when = format_date_short(order.departure.date()) if order.departure else ""
    status = _ORDER_STATUS_LABELS.get(order.status, order.status)
    parts = [part for part in (when, route, status) if part]
    return " · ".join(parts)[:64]


def format_tickets_list(orders: Sequence[AtlasOrder], *, kind: str) -> str:
    header = "🎫 <b>Мои билеты</b>"
    if kind == "history":
        header += "\n<i>История заказов</i>"
    if not orders:
        empty = "История пока пуста." if kind == "history" else "Предстоящих поездок нет."
        return header + "\n\n" + empty
    blocks = [header]
    for index, order in enumerate(orders, start=1):
        route = f"{escape(order.city_from or '—')} → {escape(order.city_to or '—')}"
        lines = [f"<b>{index}. {route}</b>"]
        when = _format_order_datetime(order.departure)
        if when:
            lines.append(f"📆 {when}")
        lines.append(f"{format_atlas_order_status(order.status)} · {order.price} {escape(order.currency)}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def format_atlas_order_card(order: AtlasOrder) -> str:
    lines = [
        "🎫 <b>Заказ Atlasbus</b>",
        f"Статус: {format_atlas_order_status(order.status)}",
        "",
    ]
    route = f"{escape(order.city_from or '—')} → {escape(order.city_to or '—')}"
    lines.append(f"🚌 <b>{route}</b>")
    if order.route_name:
        lines.append(f"<i>{escape(order.route_name)}</i>")
    when = _format_order_datetime(order.departure)
    if when:
        lines.append(f"📆 {when}")
    if order.pickup_stop:
        lines.append(f"📍 Отправление: {escape(order.pickup_stop)}")
    if order.discharge_stop:
        lines.append(f"🏁 Прибытие: {escape(order.discharge_stop)}")
    lines.append(f"💰 {order.price} {escape(order.currency)} · {escape(payment_method_label(order.payment_method))}")
    if order.carrier_name:
        lines.append(f"🚍 Перевозчик: {escape(order.carrier_name)}")
    bus = _format_bus(order.bus)
    if bus:
        lines.append(f"🚐 Автобус: {escape(bus)}")
    if order.driver_phone:
        lines.append(f"📞 Водитель: {escape(order.driver_phone)}")
    if order.tickets:
        lines.append("")
        lines.append("<b>Билеты:</b>")
        for ticket in order.tickets:
            parts = []
            if ticket.passenger_name:
                parts.append(escape(ticket.passenger_name))
            if ticket.seat:
                parts.append(f"место {escape(ticket.seat)}")
            if ticket.ticket_type:
                parts.append(escape(ticket.ticket_type))
            line = "👤 " + (" · ".join(parts) if parts else "Билет")
            if ticket.status and ticket.status != order.status:
                line += f" · {format_atlas_order_status(ticket.status)}"
            if ticket.price:
                line += f" · {ticket.price} {escape(order.currency)}"
            lines.append(line)
    return "\n".join(lines)


def format_refund_confirmation(
    order: AtlasOrder,
    quote: AtlasRefundQuote,
    *,
    ticket: AtlasTicket | None = None,
) -> str:
    title = "❌ <b>Отменить билет?</b>" if ticket is not None else "❌ <b>Отменить бронь?</b>"
    lines = [title, ""]
    route = f"{escape(order.city_from or '—')} → {escape(order.city_to or '—')}"
    lines.append(f"🚌 {route}")
    when = _format_order_datetime(order.departure)
    if when:
        lines.append(f"📆 {when}")
    if ticket is not None and ticket.passenger_name:
        lines.append(f"🎫 {escape(ticket.passenger_name)}")
    if quote.available and quote.amounts:
        total = sum(amount.price for amount in quote.amounts)
        methods = ", ".join(dict.fromkeys(payment_method_label(amount.payment_type) for amount in quote.amounts))
        lines.append("")
        lines.append(f"Возврат: <b>{total} {escape(order.currency)}</b> ({escape(methods)})")
    else:
        lines.append("")
        lines.append("Возврат недоступен.")
    lines.append("")
    lines.append("Подтверди отмену.")
    return "\n".join(lines)


def _clean_api_html(raw: str) -> str:
    if not raw:
        return ""
    text = re.sub(r"(?i)<li[^>]*>", "\n• ", raw)
    text = re.sub(r"(?i)</p\s*>", "\n", text)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = _HTML_TAG_RE.sub("", text)
    text = unescape(text)
    lines = [line.strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def format_atlas_ride_details(order: AtlasOrder, ride: AtlasRideDetails) -> str:
    lines = ["🚌 <b>О рейсе</b>", ""]
    route = f"{escape(order.city_from or '—')} → {escape(order.city_to or '—')}"
    lines.append(f"<b>{route}</b>")
    if ride.route_name:
        lines.append(f"<i>{escape(ride.route_name)}</i>")
    when = _format_order_datetime(order.departure)
    if when:
        lines.append(f"📆 {when}")
    if ride.carrier_name:
        lines.append(f"🚍 Перевозчик: {escape(ride.carrier_name)}")
    if ride.legal_name and ride.legal_name != ride.carrier_name:
        lines.append(f"🏢 {escape(ride.legal_name)}")
    if ride.legal_address:
        lines.append(f"📍 {escape(ride.legal_address)}")
    if ride.carrier_phones:
        phones = ", ".join(escape(phone) for phone in ride.carrier_phones)
        lines.append(f"📞 {phones}")
    bus = _format_bus(ride.bus)
    if bus:
        lines.append(f"🚐 Автобус: {escape(bus)}")
    if ride.stops:
        lines.append("")
        lines.append("<b>Остановки:</b>")
        for stop in ride.stops:
            time_text = stop.datetime.strftime("%H:%M") if stop.datetime else "—"
            city = stop.city.strip()
            name = stop.name.strip()
            label = name if not city else (name if name == city else f"{city} — {name}")
            lines.append(f"• {time_text} {escape(label or '—')}")
    sections = (
        ("Условия возврата", ride.refund_conditions),
        ("Багаж", ride.luggage_rules),
        ("Животные", ride.animals_rules),
    )
    for title, raw in sections:
        cleaned = _clean_api_html(raw)
        if not cleaned:
            continue
        lines.append("")
        lines.append(f"<b>{title}:</b>")
        lines.append(escape(cleaned))
    return "\n".join(lines)


def format_tickets_expired(phone: str | None = None) -> str:
    text = "⌛ <b>Сессия Atlasbus истекла</b>\n\nВойди в аккаунт Atlasbus заново, чтобы снова видеть свои билеты."
    if phone:
        text += f"\n\nСохранённый номер: <code>{escape(phone)}</code>"
    return text


def format_tickets_no_account() -> str:
    return "🎫 <b>Мои билеты</b>\n\nЧтобы смотреть билеты и отменять брони, привяжи аккаунт Atlasbus."


def format_tickets_unavailable() -> str:
    return "Функции автобронирования недоступны. Попроси администратора включить доступ."


def format_tickets_error() -> str:
    return "Не удалось загрузить билеты. Попробуй ещё раз."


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
