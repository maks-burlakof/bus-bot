from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import cast

from bus_bot.domain.models import (
    AutoBookOrder,
    AutoBookOrderStatus,
    TrackedRide,
    TrackStatus,
    User,
)

TRACK_STATUS_CHANGE_FROM: tuple[TrackStatus, ...] = (TrackStatus.ACTIVE,)
TRACK_REACTIVATE_FROM: tuple[TrackStatus, ...] = (
    TrackStatus.FOUND,
    TrackStatus.BOOKED,
    TrackStatus.CANCELLED,
)
TRACK_RETRY_FROM: tuple[TrackStatus, ...] = (TrackStatus.ACTIVE, TrackStatus.FOUND)
TRACK_FOUND_AT_STATUSES = frozenset({TrackStatus.FOUND, TrackStatus.BOOKED})


@dataclass(frozen=True, slots=True)
class TrackMutation:
    """Storage-neutral guards and field updates for a **Tracked ride** transition."""

    allowed_statuses: tuple[TrackStatus, ...]
    values: dict[str, object]
    require_auto_book: bool = False
    require_auto_book_disabled_at_unset: bool = False


def track_status_update(status: TrackStatus, now: datetime) -> TrackMutation:
    values: dict[str, object] = {"status": status.value, "updated_at": now}
    if status in TRACK_FOUND_AT_STATUSES:
        values["found_at"] = now
    return TrackMutation(allowed_statuses=TRACK_STATUS_CHANGE_FROM, values=values)


def track_reactivation(now: datetime) -> TrackMutation:
    return TrackMutation(
        allowed_statuses=TRACK_REACTIVATE_FROM,
        values={
            "status": TrackStatus.ACTIVE.value,
            "checks_count": 0,
            "found_at": None,
            "retry_at": now,
            "updated_at": now,
        },
    )


def track_retry(retry_at: datetime, now: datetime) -> TrackMutation:
    return TrackMutation(
        allowed_statuses=TRACK_RETRY_FROM,
        values={
            "status": TrackStatus.ACTIVE.value,
            "retry_at": retry_at,
            "updated_at": now,
        },
    )


def track_auto_book_cutoff(now: datetime) -> TrackMutation:
    return TrackMutation(
        allowed_statuses=TRACK_STATUS_CHANGE_FROM,
        values={
            "auto_book": False,
            "auto_book_disabled_at": now,
            "updated_at": now,
        },
        require_auto_book=True,
        require_auto_book_disabled_at_unset=True,
    )


@dataclass(frozen=True, slots=True)
class TrackCleanupPlan:
    kept: list[TrackedRide]
    removed_ids: list[int]


def plan_track_cleanup(
    inactive: Sequence[TrackedRide],
    today: date,
    max_history: int,
) -> TrackCleanupPlan:
    """Choose the inactive **Tracked rides** to keep and delete.

    Inactive tracks are considered newest first. Past departures and older
    duplicates of the same route and date are removed, then only the newest
    ``max_history`` remaining tracks are kept.
    """

    ordered = sorted(inactive, key=lambda track: (track.created_at, track.id), reverse=True)
    seen: set[tuple[date, str, str]] = set()
    keep: list[TrackedRide] = []
    removed_ids: list[int] = []
    for track in ordered:
        if track.travel_date < today:
            removed_ids.append(track.id)
            continue
        key = (track.travel_date, track.city_from, track.city_to)
        if key in seen:
            removed_ids.append(track.id)
            continue
        seen.add(key)
        keep.append(track)
    retained = keep[:max_history]
    removed_ids.extend(track.id for track in keep[max_history:])
    return TrackCleanupPlan(kept=retained, removed_ids=removed_ids)


@dataclass(frozen=True, slots=True)
class PendingReminderQuery:
    """Storage prefilter for **Departure reminder** candidates."""

    status: AutoBookOrderStatus
    reminder_sent_at: None
    min_travel_date: date


def pending_reminder_query(today: date) -> PendingReminderQuery:
    return PendingReminderQuery(
        status=AutoBookOrderStatus.BOOKED,
        reminder_sent_at=None,
        min_travel_date=today,
    )


def is_pending_departure_reminder(
    order: AutoBookOrder,
    user: User,
    today: date,
) -> bool:
    return (
        order.status is AutoBookOrderStatus.BOOKED
        and order.reminder_sent_at is None
        and order.travel_date is not None
        and order.departure_time is not None
        and order.travel_date >= today
        and user.is_active
    )


def _pending_reminder_sort_key(order: AutoBookOrder) -> tuple[date, time, int]:
    return (
        cast(date, order.travel_date),
        cast(time, order.departure_time),
        order.id,
    )


def select_pending_departure_reminders(
    rows: Iterable[tuple[AutoBookOrder, User]],
    today: date,
) -> list[tuple[AutoBookOrder, User]]:
    selected = [(order, user) for order, user in rows if is_pending_departure_reminder(order, user, today)]
    selected.sort(key=lambda row: _pending_reminder_sort_key(row[0]))
    return selected


def reminder_sent_update(now: datetime) -> dict[str, object]:
    return {"reminder_sent_at": now, "updated_at": now}
