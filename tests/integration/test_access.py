from __future__ import annotations

from datetime import timedelta

from bus_bot.adapters.db.sqlite import SqliteDatabase
from bus_bot.domain.models import AccessRequestStatus, UserRole
from bus_bot.use_cases.access import (
    AccessDecision,
    AccessRequestResult,
    ListAccessHistoryUseCase,
    RequestAccessUseCase,
    ResolveAccessRequestUseCase,
)
from bus_bot.use_cases.users import (
    ApproveUserUseCase,
    BanUserUseCase,
    DenyUserUseCase,
    IsUserActiveUseCase,
    StartUserUseCase,
    UnbanUserUseCase,
)
from tests.fakes import FixedClock, RecordingNotifier, make_profile


async def _inactive_user(db: SqliteDatabase, clock: FixedClock, user_id: int = 2002) -> None:
    await db.users.create(
        make_profile(user_id=user_id, username=f"user{user_id}"),
        role=UserRole.USER,
        timezone="Europe/Minsk",
        now=clock.now(),
        is_active=False,
    )


async def test_request_access_creates_pending_and_notifies(
    db: SqliteDatabase,
    clock: FixedClock,
    notifier: RecordingNotifier,
) -> None:
    await _inactive_user(db, clock)
    use_case = RequestAccessUseCase(db, clock, notifier)
    outcome = await use_case(2002)
    assert outcome.result is AccessRequestResult.CREATED
    assert outcome.request is not None
    assert outcome.request.status is AccessRequestStatus.PENDING
    assert len(notifier.access) == 1
    assert notifier.access[0][0].user_id == 2002

    again = await use_case(2002)
    assert again.result is AccessRequestResult.PENDING
    assert len(await db.access_requests.list_pending()) == 1


async def test_approve_activates_user(
    db: SqliteDatabase,
    clock: FixedClock,
    notifier: RecordingNotifier,
) -> None:
    await _inactive_user(db, clock)
    request = (await RequestAccessUseCase(db, clock, notifier)(2002)).request
    assert request is not None
    outcome = await ResolveAccessRequestUseCase(db, clock).approve(request.id, 999)
    assert outcome.decision is AccessDecision.APPROVED
    assert outcome.user is not None and outcome.user.is_active
    user = await db.users.get(2002)
    assert user is not None and user.is_active


async def test_reject_starts_cooldown(
    db: SqliteDatabase,
    clock: FixedClock,
    notifier: RecordingNotifier,
) -> None:
    await _inactive_user(db, clock)
    use_case = RequestAccessUseCase(db, clock, notifier)
    request = (await use_case(2002)).request
    assert request is not None
    rejected = await ResolveAccessRequestUseCase(db, clock).reject(request.id, 999)
    assert rejected.decision is AccessDecision.REJECTED
    assert rejected.request is not None and rejected.request.status is AccessRequestStatus.REJECTED

    blocked = await use_case(2002)
    assert blocked.result is AccessRequestResult.COOLDOWN
    assert blocked.cooldown_minutes > 0

    clock.set(clock.now() + timedelta(minutes=11))
    allowed = await use_case(2002)
    assert allowed.result is AccessRequestResult.CREATED


async def test_ban_adds_to_banned_users(
    db: SqliteDatabase,
    clock: FixedClock,
    notifier: RecordingNotifier,
) -> None:
    await _inactive_user(db, clock)
    request = (await RequestAccessUseCase(db, clock, notifier)(2002)).request
    assert request is not None
    outcome = await ResolveAccessRequestUseCase(db, clock).ban(request.id, 999)
    assert outcome.decision is AccessDecision.BANNED
    assert await db.banned_users.get(2002) is not None
    user = await db.users.get(2002)
    assert user is not None and not user.is_active
    assert (await RequestAccessUseCase(db, clock, notifier)(2002)).result is AccessRequestResult.BANNED


async def test_request_access_edge_cases(
    db: SqliteDatabase,
    clock: FixedClock,
    notifier: RecordingNotifier,
) -> None:
    use_case = RequestAccessUseCase(db, clock, notifier)
    assert (await use_case(424242)).result is AccessRequestResult.UNKNOWN

    await db.users.create(
        make_profile(user_id=3003),
        role=UserRole.USER,
        timezone="Europe/Minsk",
        now=clock.now(),
    )
    assert (await use_case(3003)).result is AccessRequestResult.ALREADY_ACTIVE


async def test_resolve_edge_cases(
    db: SqliteDatabase,
    clock: FixedClock,
    notifier: RecordingNotifier,
) -> None:
    resolve = ResolveAccessRequestUseCase(db, clock)
    assert (await resolve.approve(999, 1)).decision is AccessDecision.NOT_FOUND

    await _inactive_user(db, clock)
    request = (await RequestAccessUseCase(db, clock, notifier)(2002)).request
    assert request is not None
    assert (await resolve.approve(request.id, 999)).decision is AccessDecision.APPROVED
    assert (await resolve.approve(request.id, 999)).decision is AccessDecision.ALREADY_DECIDED
    assert (await resolve.reject(request.id, 999)).decision is AccessDecision.ALREADY_DECIDED

    admin = make_profile(user_id=999999, chat_id=999999)
    start = StartUserUseCase(db, clock, admin_chat_id=999999, default_timezone="Europe/Minsk")
    await start(admin)
    await db.users.set_active(admin.user_id, False, clock.now())
    admin_request = await db.access_requests.create(admin.user_id, clock.now())
    assert (await resolve.ban(admin_request.id, 999)).decision is AccessDecision.FORBIDDEN
    assert (await resolve.ban(admin_request.id, admin.user_id)).decision is AccessDecision.FORBIDDEN


async def test_access_resolution_branches(
    db: SqliteDatabase,
    clock: FixedClock,
    notifier: RecordingNotifier,
) -> None:
    await _inactive_user(db, clock, user_id=5001)
    request = (await RequestAccessUseCase(db, clock, notifier)(5001)).request
    assert request is not None
    await db.banned_users.add(5001, banned_by=999, now=clock.now())
    assert (await ResolveAccessRequestUseCase(db, clock).approve(request.id, 999)).decision is (
        AccessDecision.FORBIDDEN
    )

    await _inactive_user(db, clock, user_id=5002)
    pending = (await RequestAccessUseCase(db, clock, notifier)(5002)).request
    assert pending is not None
    await db.access_requests.decide(pending.id, AccessRequestStatus.BANNED, 999, clock.now())
    assert (await RequestAccessUseCase(db, clock, notifier)(5002)).result is AccessRequestResult.BANNED
    assert (await ResolveAccessRequestUseCase(db, clock).ban(pending.id, 999)).decision is (
        AccessDecision.ALREADY_DECIDED
    )

    await _inactive_user(db, clock, user_id=5003)
    pending = (await RequestAccessUseCase(db, clock, notifier)(5003)).request
    assert pending is not None
    banned = await BanUserUseCase(db, clock)(5003, banned_by=999)
    assert banned is not None and not banned.is_active
    decided = await db.access_requests.get(pending.id)
    assert decided is not None and decided.status is AccessRequestStatus.BANNED
    assert (await ApproveUserUseCase(db, clock)(5003)) is None
    assert (await DenyUserUseCase(db, clock)(5003)) is None
    assert (await UnbanUserUseCase(db, clock)(5003)) is not None
    assert (await UnbanUserUseCase(db, clock)(5003)) is None
    assert (await ApproveUserUseCase(db, clock)(424242)) is None
    assert (await DenyUserUseCase(db, clock)(424242)) is None
    assert (await DenyUserUseCase(db, clock, admin_chat_id=999999)(999999)) is None


async def test_admin_is_always_active_and_cannot_be_banned(
    db: SqliteDatabase,
    clock: FixedClock,
) -> None:
    admin = make_profile(user_id=999999, chat_id=999999)
    start = StartUserUseCase(db, clock, admin_chat_id=999999, default_timezone="Europe/Minsk")
    outcome = await start(admin)
    assert outcome.user.role is UserRole.ADMIN
    assert outcome.user.is_active
    assert await IsUserActiveUseCase(db, admin_chat_id=999999)(999999)
    assert await BanUserUseCase(db, clock, admin_chat_id=999999)(999999) is None
    assert await IsUserActiveUseCase(db, admin_chat_id=999999)(999999)


async def test_history_lists_decided_requests_newest_first(
    db: SqliteDatabase,
    clock: FixedClock,
    notifier: RecordingNotifier,
) -> None:
    await _inactive_user(db, clock, user_id=6001)
    await _inactive_user(db, clock, user_id=6002)
    first = (await RequestAccessUseCase(db, clock, notifier)(6001)).request
    assert first is not None
    second = (await RequestAccessUseCase(db, clock, notifier)(6002)).request
    assert second is not None
    history = ListAccessHistoryUseCase(db)
    assert await history() == []

    resolve = ResolveAccessRequestUseCase(db, clock)
    await resolve.reject(first.id, 999)
    clock.set(clock.now() + timedelta(minutes=5))
    await resolve.approve(second.id, 999)
    entries = await history()
    assert [item.request.id for item in entries] == [second.id, first.id]
    assert [item.request.status for item in entries] == [
        AccessRequestStatus.APPROVED,
        AccessRequestStatus.REJECTED,
    ]
    assert entries[1].user is not None and entries[1].user.user_id == 6001
    assert entries[1].can_approve_rejected
    assert not entries[0].can_approve_rejected
    assert not any(item.is_banned for item in entries)


async def test_approve_rejected_activates_user_and_closes_pending(
    db: SqliteDatabase,
    clock: FixedClock,
    notifier: RecordingNotifier,
) -> None:
    await _inactive_user(db, clock, user_id=6003)
    request = (await RequestAccessUseCase(db, clock, notifier)(6003)).request
    assert request is not None
    resolve = ResolveAccessRequestUseCase(db, clock)
    assert (await resolve.reject(request.id, 999)).decision is AccessDecision.REJECTED

    clock.set(clock.now() + timedelta(minutes=11))
    pending = (await RequestAccessUseCase(db, clock, notifier)(6003)).request
    assert pending is not None and pending.id != request.id

    outcome = await resolve.approve_rejected(request.id, 777)
    assert outcome.decision is AccessDecision.APPROVED
    assert outcome.request is not None and outcome.request.status is AccessRequestStatus.APPROVED
    assert outcome.request.decided_by == 777
    assert outcome.user is not None and outcome.user.is_active
    user = await db.users.get(6003)
    assert user is not None and user.is_active
    updated_pending = await db.access_requests.get(pending.id)
    assert updated_pending is not None and updated_pending.status is AccessRequestStatus.APPROVED
    assert await db.access_requests.list_pending() == []

    again = await resolve.approve_rejected(request.id, 777)
    assert again.decision is AccessDecision.NOT_REJECTED


async def test_approve_rejected_edge_cases(
    db: SqliteDatabase,
    clock: FixedClock,
    notifier: RecordingNotifier,
) -> None:
    resolve = ResolveAccessRequestUseCase(db, clock)
    assert (await resolve.approve_rejected(999, 777)).decision is AccessDecision.NOT_FOUND

    await _inactive_user(db, clock, user_id=6004)
    pending = (await RequestAccessUseCase(db, clock, notifier)(6004)).request
    assert pending is not None
    assert (await resolve.approve_rejected(pending.id, 777)).decision is AccessDecision.NOT_REJECTED

    await resolve.reject(pending.id, 999)
    await db.banned_users.add(6004, banned_by=999, now=clock.now())
    assert (await resolve.approve_rejected(pending.id, 777)).decision is AccessDecision.FORBIDDEN

    await _inactive_user(db, clock, user_id=6005)
    active_request = (await RequestAccessUseCase(db, clock, notifier)(6005)).request
    assert active_request is not None
    await resolve.reject(active_request.id, 999)
    await db.users.set_active(6005, True, clock.now())
    assert (await resolve.approve_rejected(active_request.id, 777)).decision is AccessDecision.ALREADY_ACTIVE

    admin = make_profile(user_id=999999, chat_id=999999)
    start = StartUserUseCase(db, clock, admin_chat_id=999999, default_timezone="Europe/Minsk")
    await start(admin)
    admin_request = await db.access_requests.create(admin.user_id, clock.now())
    await db.access_requests.decide(admin_request.id, AccessRequestStatus.REJECTED, 999, clock.now())
    assert (await resolve.approve_rejected(admin_request.id, admin.user_id)).decision is AccessDecision.FORBIDDEN
