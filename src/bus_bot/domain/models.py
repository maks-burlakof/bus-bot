from dataclasses import dataclass
from datetime import date, datetime, time
from enum import StrEnum

from bus_bot.domain.constants import (
    DEFAULT_AUTO_BOOK_TRACK_LIMIT,
    DEFAULT_NOTIFY_LIMIT,
    DEFAULT_REMINDER_HOURS,
    DEFAULT_TRACK_LIMIT,
)


class UserRole(StrEnum):
    USER = "user"
    ADMIN = "admin"


class NotifyStatus(StrEnum):
    ACTIVE = "active"
    NOTIFIED = "notified"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class TrackStatus(StrEnum):
    ACTIVE = "active"
    FOUND = "found"
    BOOKED = "booked"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class FeedbackStatus(StrEnum):
    NEW = "new"
    SENT = "sent"
    FAILED = "failed"


class AccessRequestStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    BANNED = "banned"


class SystemStateKey(StrEnum):
    START_TIME = "start_time"
    EXCEPTION_TIME = "exception_time"
    REMINDER_TRACK_TIME = "reminder_track_time"
    REMINDER_TRACK_EXECUTION_TIME = "reminder_track_execution_time"
    REMINDER_NOTIFY_TIME = "reminder_notify_time"


@dataclass(frozen=True, slots=True)
class TelegramProfile:
    user_id: int
    chat_id: int
    username: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    language_code: str | None = None


@dataclass(frozen=True, slots=True)
class User:
    user_id: int
    chat_id: int
    username: str | None
    first_name: str | None
    last_name: str | None
    language_code: str | None
    is_active: bool
    role: UserRole
    timezone: str
    created_at: datetime
    updated_at: datetime
    last_seen_at: datetime | None
    auto_book_enabled: bool = False
    auto_book_track_limit: int = DEFAULT_AUTO_BOOK_TRACK_LIMIT
    notify_limit: int = DEFAULT_NOTIFY_LIMIT
    track_limit: int = DEFAULT_TRACK_LIMIT
    reminder_hours: int = DEFAULT_REMINDER_HOURS

    @property
    def display_name(self) -> str:
        full_name = " ".join(part for part in (self.first_name, self.last_name) if part)
        if full_name:
            return full_name
        if self.username:
            return f"@{self.username}"
        return str(self.user_id)


@dataclass(frozen=True, slots=True)
class NotifySubscription:
    id: int
    user_id: int
    travel_date: date
    status: NotifyStatus
    created_at: datetime
    notified_at: datetime | None


@dataclass(frozen=True, slots=True)
class TrackedRide:
    id: int
    user_id: int
    travel_date: date
    city_from: str
    city_to: str
    departure_time: time
    status: TrackStatus
    checks_count: int
    last_checked_at: datetime | None
    last_free_seats: int | None
    last_price: int | None
    created_at: datetime
    updated_at: datetime
    found_at: datetime | None
    auto_book: bool = False
    retry_at: datetime | None = None
    auto_book_disabled_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class SearchHistoryEntry:
    id: int
    user_id: int
    travel_date: date
    city_from: str
    city_to: str
    use_count: int
    created_at: datetime
    last_used_at: datetime


@dataclass(frozen=True, slots=True)
class FavoriteRoute:
    id: int
    user_id: int
    city_from: str
    city_to: str
    label: str | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class InviteCode:
    code: str
    created_at: datetime
    created_by: int | None
    used_by: int | None
    used_at: datetime | None
    revoked_at: datetime | None

    @property
    def is_available(self) -> bool:
        return self.used_at is None and self.revoked_at is None


@dataclass(frozen=True, slots=True)
class AccessRequest:
    id: int
    user_id: int
    status: AccessRequestStatus
    created_at: datetime
    decided_at: datetime | None
    decided_by: int | None


@dataclass(frozen=True, slots=True)
class BannedUser:
    user_id: int
    banned_at: datetime
    banned_by: int | None


@dataclass(frozen=True, slots=True)
class SystemState:
    start_time: datetime
    exception_time: datetime
    reminder_track_time: datetime
    reminder_track_execution_time: float
    reminder_notify_time: datetime


@dataclass(frozen=True, slots=True)
class City:
    name: str
    external_id: str


@dataclass(frozen=True, slots=True)
class Stop:
    name: str
    time: time


@dataclass(frozen=True, slots=True)
class Ride:
    departure_time: time
    arrival_time: time
    price: int
    free_seats: int
    name: str
    driver: str | None
    departure_stops: tuple[Stop, ...]
    arrival_stops: tuple[Stop, ...]
    status: str
    ride_id: str = ""
    operator_id: str = ""


@dataclass(frozen=True, slots=True)
class FeedbackMessage:
    id: int
    user_id: int
    text: str
    status: FeedbackStatus
    created_at: datetime
    forwarded_at: datetime | None


@dataclass(frozen=True, slots=True)
class Announcement:
    id: int
    text: str
    created_by: int | None
    created_at: datetime
    sent_count: int
    failed_count: int


@dataclass(frozen=True, slots=True)
class TrackedRideView:
    ride: TrackedRide
    same_count: int


class AtlasAccountStatus(StrEnum):
    ACTIVE = "active"
    EXPIRED = "expired"


@dataclass(frozen=True, slots=True)
class AtlasAccount:
    user_id: int
    phone: str
    atlas_user_id: int | None
    status: AtlasAccountStatus
    created_at: datetime
    updated_at: datetime
    verified_at: datetime | None


@dataclass(frozen=True, slots=True)
class PassengerProfile:
    user_id: int
    first_name: str
    last_name: str
    created_at: datetime
    updated_at: datetime


class AutoBookOrderStatus(StrEnum):
    BOOKED = "booked"
    CANCELLED = "cancelled"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class AutoBookOrder:
    id: int
    user_id: int
    track_id: int | None
    atlas_order_id: str
    ride_id: str
    status: AutoBookOrderStatus
    city_from: str
    city_to: str
    travel_date: date | None
    departure_time: time | None
    passenger_name: str
    pickup_stop: str
    discharge_stop: str
    price: int
    ticket_number: str | None
    error: str | None
    created_at: datetime
    updated_at: datetime
    reminder_sent_at: datetime | None = None
