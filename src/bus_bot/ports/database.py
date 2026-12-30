from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import Path
from typing import Protocol

from bus_bot.domain.models import (
    AccessRequest,
    AccessRequestStatus,
    Announcement,
    AtlasAccount,
    AtlasAccountStatus,
    AutoBookOrder,
    AutoBookOrderStatus,
    BannedUser,
    FavoriteRoute,
    FeedbackMessage,
    FeedbackStatus,
    InviteCode,
    NotifySubscription,
    PassengerProfile,
    SearchHistoryEntry,
    SystemState,
    SystemStateKey,
    TelegramProfile,
    TrackedRide,
    TrackStatus,
    User,
    UserRole,
)


class UserRepository(Protocol):
    async def get(self, user_id: int) -> User | None: ...

    async def get_by_chat_id(self, chat_id: int) -> User | None: ...

    async def list_all(self) -> list[User]: ...

    async def list_active(self) -> list[User]: ...

    async def create(
        self,
        profile: TelegramProfile,
        *,
        role: UserRole,
        timezone: str,
        now: datetime,
        is_active: bool = True,
    ) -> User: ...

    async def update_profile(self, profile: TelegramProfile, now: datetime) -> User | None: ...

    async def touch(self, user_id: int, now: datetime) -> None: ...

    async def set_active(self, user_id: int, active: bool, now: datetime) -> User | None: ...

    async def set_auto_book(
        self,
        user_id: int,
        *,
        enabled: bool,
        limit: int,
        now: datetime,
    ) -> User | None: ...

    async def set_limits(
        self,
        user_id: int,
        *,
        notify_limit: int,
        track_limit: int,
        now: datetime,
    ) -> User | None: ...

    async def set_reminder_hours(
        self,
        user_id: int,
        *,
        hours: int,
        now: datetime,
    ) -> User | None: ...

    async def count(self) -> int: ...


class InviteCodeRepository(Protocol):
    async def get(self, code: str) -> InviteCode | None: ...

    async def list_available(self) -> list[InviteCode]: ...

    async def create_many(
        self,
        codes: list[str],
        *,
        created_by: int | None,
        now: datetime,
    ) -> None: ...

    async def mark_used(self, code: str, user_id: int, now: datetime) -> bool: ...

    async def revoke(self, code: str, now: datetime) -> bool: ...

    async def clear(self) -> int: ...

    async def count_available(self) -> int: ...


class AccessRequestRepository(Protocol):
    async def get(self, request_id: int) -> AccessRequest | None: ...

    async def latest(self, user_id: int) -> AccessRequest | None: ...

    async def get_pending(self, user_id: int) -> AccessRequest | None: ...

    async def list_pending(self) -> list[AccessRequest]: ...

    async def list_history(self) -> list[AccessRequest]: ...

    async def create(self, user_id: int, now: datetime) -> AccessRequest: ...

    async def decide(
        self,
        request_id: int,
        status: AccessRequestStatus,
        decided_by: int | None,
        now: datetime,
    ) -> AccessRequest | None: ...

    async def approve_rejected(
        self,
        request_id: int,
        decided_by: int | None,
        now: datetime,
    ) -> AccessRequest | None: ...

    async def count_pending(self) -> int: ...


class BannedUserRepository(Protocol):
    async def get(self, user_id: int) -> BannedUser | None: ...

    async def list_all(self) -> list[BannedUser]: ...

    async def add(self, user_id: int, *, banned_by: int | None, now: datetime) -> BannedUser: ...

    async def remove(self, user_id: int) -> bool: ...


class NotifyRepository(Protocol):
    async def get(self, subscription_id: int) -> NotifySubscription | None: ...

    async def list_active(self, user_id: int) -> list[NotifySubscription]: ...

    async def get_active_for_date(self, user_id: int, travel_date: date) -> NotifySubscription | None: ...

    async def create(self, user_id: int, travel_date: date, now: datetime) -> NotifySubscription: ...

    async def cancel(self, subscription_id: int, user_id: int, now: datetime) -> NotifySubscription | None: ...

    async def mark_notified(self, subscription_id: int, now: datetime) -> None: ...

    async def expire(self, subscription_id: int) -> None: ...

    async def list_due(self, horizon: date) -> list[tuple[NotifySubscription, User]]: ...

    async def count_active(self) -> int: ...


class TrackRepository(Protocol):
    async def get(self, track_id: int) -> TrackedRide | None: ...

    async def get_active(self, track_id: int, user_id: int) -> TrackedRide | None: ...

    async def list_active(self, user_id: int) -> list[TrackedRide]: ...

    async def list_active_all(self) -> list[tuple[TrackedRide, User]]: ...

    async def find_active(
        self,
        user_id: int,
        travel_date: date,
        city_from: str,
        city_to: str,
        departure_time: time,
    ) -> TrackedRide | None: ...

    async def find_inactive(
        self,
        user_id: int,
        travel_date: date,
        city_from: str,
        city_to: str,
    ) -> TrackedRide | None: ...

    async def find_any(
        self,
        user_id: int,
        travel_date: date,
        city_from: str,
        city_to: str,
    ) -> TrackedRide | None: ...

    async def list_inactive(self, user_id: int) -> list[TrackedRide]: ...

    async def create(
        self,
        user_id: int,
        travel_date: date,
        city_from: str,
        city_to: str,
        departure_time: time,
        now: datetime,
    ) -> TrackedRide: ...

    async def update_status(
        self,
        track_id: int,
        status: TrackStatus,
        now: datetime,
    ) -> TrackedRide | None:
        """Move an active **Tracked ride** to ``status``.

        Stamps ``updated_at`` and, for ``found`` and ``booked``, ``found_at``.
        Returns ``None`` when the track is missing or not active.
        """
        ...

    async def reactivate(
        self,
        track_id: int,
        user_id: int,
        now: datetime,
    ) -> TrackedRide | None:
        """Return a ``found``, ``booked``, or ``cancelled`` **Tracked ride** to ``active``.

        Resets the check counter, clears ``found_at``, and schedules the next
        check at ``now``. Returns ``None`` when the guard does not match.
        """
        ...

    async def schedule_retry(
        self,
        track_id: int,
        retry_at: datetime,
        now: datetime,
    ) -> TrackedRide | None:
        """Pause an ``active`` or ``found`` **Tracked ride** until ``retry_at``."""
        ...

    async def disable_auto_book_for_departure(
        self,
        track_id: int,
        now: datetime,
    ) -> TrackedRide | None:
        """Apply the one-time auto-book cutoff to an active **Tracked ride**."""
        ...

    async def delete(self, track_id: int) -> bool: ...

    async def cleanup_inactive(
        self,
        user_id: int,
        today: date,
        max_history: int,
    ) -> list[TrackedRide]:
        """Delete stale and duplicate inactive **Tracked rides** and return the kept history."""
        ...

    async def list_recent_inactive(
        self,
        user_id: int,
        today: date,
        limit: int,
    ) -> list[TrackedRide]: ...

    async def update_check(
        self,
        track_id: int,
        *,
        checks_count: int,
        checked_at: datetime,
        free_seats: int | None,
        price: int | None,
        now: datetime,
    ) -> None: ...

    async def mark_found(
        self,
        track_id: int,
        *,
        free_seats: int,
        price: int | None,
        now: datetime,
    ) -> None: ...

    async def set_auto_book(
        self,
        track_id: int,
        user_id: int,
        enabled: bool,
        now: datetime,
    ) -> TrackedRide | None: ...

    async def count_active_auto_book(self, user_id: int) -> int: ...

    async def count_active(self) -> int: ...

    async def count_same_route(
        self,
        user_id: int,
        travel_date: date,
        city_from: str,
        city_to: str,
        departure_time: time,
    ) -> int: ...

    async def list_history(self, user_id: int, limit: int) -> list[TrackedRide]: ...


class SearchHistoryRepository(Protocol):
    async def list_recent(self, user_id: int, limit: int) -> list[SearchHistoryEntry]: ...

    async def upsert(
        self,
        user_id: int,
        travel_date: date,
        city_from: str,
        city_to: str,
        now: datetime,
    ) -> SearchHistoryEntry: ...

    async def cleanup(self, user_id: int, today: date, keep_stored: int) -> None: ...


class FavoriteRepository(Protocol):
    async def list(self, user_id: int) -> list[FavoriteRoute]: ...

    async def get(self, favorite_id: int) -> FavoriteRoute | None: ...

    async def add(
        self,
        user_id: int,
        city_from: str,
        city_to: str,
        label: str | None,
        now: datetime,
    ) -> FavoriteRoute: ...

    async def remove(self, favorite_id: int, user_id: int) -> bool: ...

    async def exists(self, user_id: int, city_from: str, city_to: str) -> bool: ...


class SystemStateRepository(Protocol):
    async def get(self, now: datetime) -> SystemState: ...

    async def set(self, key: SystemStateKey, value: str | float | datetime, now: datetime) -> None: ...

    async def ensure_defaults(self, now: datetime) -> None: ...


class FeedbackRepository(Protocol):
    async def create(self, user_id: int, text: str, now: datetime) -> FeedbackMessage: ...

    async def update_status(
        self,
        feedback_id: int,
        status: FeedbackStatus,
        now: datetime,
    ) -> None: ...

    async def list_recent(self, limit: int) -> list[FeedbackMessage]: ...


class AnnouncementRepository(Protocol):
    async def create(self, text: str, created_by: int | None, now: datetime) -> Announcement: ...

    async def update_counts(self, announcement_id: int, sent: int, failed: int) -> None: ...


class AtlasAccountRepository(Protocol):
    async def get(self, user_id: int) -> AtlasAccount | None: ...

    async def get_refresh_token(self, user_id: int) -> str | None: ...

    async def upsert(
        self,
        user_id: int,
        *,
        phone: str,
        atlas_user_id: int | None,
        refresh_token: str,
        now: datetime,
    ) -> AtlasAccount: ...

    async def update_tokens(
        self,
        user_id: int,
        *,
        refresh_token: str,
        atlas_user_id: int | None,
        now: datetime,
    ) -> AtlasAccount | None: ...

    async def set_status(
        self,
        user_id: int,
        status: AtlasAccountStatus,
        now: datetime,
    ) -> AtlasAccount | None: ...

    async def delete(self, user_id: int) -> bool: ...


class PassengerProfileRepository(Protocol):
    async def get(self, user_id: int) -> PassengerProfile | None: ...

    async def save(
        self,
        user_id: int,
        first_name: str,
        last_name: str,
        now: datetime,
    ) -> PassengerProfile: ...

    async def delete(self, user_id: int) -> bool: ...


class AutoBookOrderRepository(Protocol):
    async def create(
        self,
        user_id: int,
        *,
        track_id: int | None,
        atlas_order_id: str,
        ride_id: str,
        status: AutoBookOrderStatus,
        city_from: str,
        city_to: str,
        travel_date: date | None,
        departure_time: time | None,
        passenger_name: str,
        pickup_stop: str,
        discharge_stop: str,
        price: int,
        ticket_number: str | None,
        error: str | None,
        now: datetime,
    ) -> AutoBookOrder: ...

    async def get(self, order_id: int) -> AutoBookOrder | None: ...

    async def update_status(
        self,
        order_id: int,
        status: AutoBookOrderStatus,
        *,
        ticket_number: str | None = None,
        error: str | None = None,
        now: datetime,
    ) -> AutoBookOrder | None: ...

    async def get_booked_for_track(self, track_id: int) -> AutoBookOrder | None: ...

    async def get_by_atlas_order_id(self, user_id: int, atlas_order_id: str) -> AutoBookOrder | None: ...

    async def list_booked_pending_reminders(self, today: date) -> list[tuple[AutoBookOrder, User]]:
        """Return booked unsent **Auto-book orders** for active users, not departed before ``today``."""
        ...

    async def mark_reminder_sent(self, order_id: int, now: datetime) -> AutoBookOrder | None:
        """Record the **Departure reminder** for an unsent **Auto-book order**.

        Sets ``reminder_sent_at`` and ``updated_at`` to ``now`` only when the
        order exists and ``reminder_sent_at`` is still unset. Returns the
        updated order, or ``None`` when the update matched no unsent order
        (missing order or reminder already recorded). Never overwrites an
        existing reminder timestamp.
        """
        ...


@dataclass(slots=True)
class MigrationReport:
    applied: list[int] = field(default_factory=list)
    imported_users: int = 0
    imported_notify: int = 0
    imported_tracks: int = 0
    imported_searches: int = 0
    imported_invites: int = 0
    warnings: list[str] = field(default_factory=list)
    backup_path: Path | None = None


class Database(Protocol):
    @property
    def users(self) -> UserRepository: ...

    @property
    def invites(self) -> InviteCodeRepository: ...

    @property
    def access_requests(self) -> AccessRequestRepository: ...

    @property
    def banned_users(self) -> BannedUserRepository: ...

    @property
    def notifications(self) -> NotifyRepository: ...

    @property
    def tracks(self) -> TrackRepository: ...

    @property
    def search_history(self) -> SearchHistoryRepository: ...

    @property
    def favorites(self) -> FavoriteRepository: ...

    @property
    def system(self) -> SystemStateRepository: ...

    @property
    def feedback(self) -> FeedbackRepository: ...

    @property
    def announcements(self) -> AnnouncementRepository: ...

    @property
    def atlas_accounts(self) -> AtlasAccountRepository: ...

    @property
    def passenger_profiles(self) -> PassengerProfileRepository: ...

    @property
    def auto_book_orders(self) -> AutoBookOrderRepository: ...

    async def prepare(self) -> MigrationReport | None:
        """Make storage ready before use; adapters own migrations and schema setup."""
        ...

    async def connect(self) -> None: ...

    async def close(self) -> None: ...

    def transaction(self) -> AbstractAsyncContextManager[None]: ...
