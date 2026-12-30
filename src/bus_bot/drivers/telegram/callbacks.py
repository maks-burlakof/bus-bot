from __future__ import annotations

from aiogram.filters.callback_data import CallbackData


class MenuCB(CallbackData, prefix="menu"):
    action: str


class SettingsCB(CallbackData, prefix="settings"):
    action: str
    value: int = 0


class CalendarCB(CallbackData, prefix="cal"):
    flow: str
    action: str
    year: int
    month: int
    day: int = 0


class CityCB(CallbackData, prefix="city"):
    flow: str
    action: str
    date: str
    from_id: str = "-"
    to_id: str = "-"
    city_id: str = "-"
    side: str = "-"


class TimeCB(CallbackData, prefix="time"):
    flow: str
    date: str
    from_id: str
    to_id: str
    time: str
    free_seats: int


class NotifyCB(CallbackData, prefix="notify"):
    action: str
    subscription_id: int = 0


class TrackCB(CallbackData, prefix="track"):
    action: str
    track_id: int = 0


class FavoriteCB(CallbackData, prefix="fav"):
    action: str
    from_id: str = "-"
    to_id: str = "-"
    favorite_id: int = 0


class AdminCB(CallbackData, prefix="admin"):
    action: str
    page: int = 0
    autobook: bool = True


class AdminUserCB(CallbackData, prefix="adminuser"):
    action: str
    user_id: int = 0
    value: int = 0
    page: int = 0


class LogsCB(CallbackData, prefix="logs"):
    action: str
    level: str = "all"
    page: int = 0


class AtlasCB(CallbackData, prefix="atlas"):
    action: str
    passenger_id: int = 0


class AutoBookOrderCB(CallbackData, prefix="abook"):
    action: str
    order_id: int = 0


class AccessCB(CallbackData, prefix="access"):
    action: str
    request_id: int


class AccessReplyCB(CallbackData, prefix="areply"):
    request_id: int


class AccessHistoryCB(CallbackData, prefix="ahist"):
    action: str
    request_id: int = 0
    page: int = 0


class AccessMenuCB(CallbackData, prefix="accessmenu"):
    action: str


class ConfirmCB(CallbackData, prefix="confirm"):
    flow: str
    action: str
    user_id: int = 0
    page: int = 0


class TicketsListCB(CallbackData, prefix="tl"):
    action: str
    kind: str = "u"
    offset: int = 0


class TicketsOrderCB(CallbackData, prefix="to"):
    action: str
    order_id: str


class TicketsTicketCB(CallbackData, prefix="tt", sep="|"):
    action: str
    order_id: str
    ticket_id: str
