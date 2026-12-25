from __future__ import annotations

import pytest

from bus_bot.adapters.db.sqlite import SqliteDatabase
from bus_bot.domain.constants import (
    DEFAULT_AUTO_BOOK_TRACK_LIMIT,
    DEFAULT_NOTIFY_LIMIT,
    DEFAULT_TRACK_LIMIT,
    MAX_AUTO_BOOK_TRACK_LIMIT,
    MAX_NOTIFY_LIMIT,
    MAX_TRACK_LIMIT,
)
from bus_bot.domain.models import AccessRequestStatus, UserRole
from bus_bot.use_cases.invites import RegisterResult, RegisterUserUseCase
from bus_bot.use_cases.users import (
    ApproveUserUseCase,
    BanUserUseCase,
    DenyUserUseCase,
    GetStatisticsUseCase,
    GetUserOverviewUseCase,
    SetAutoBookSettingsUseCase,
    SetUserLimitsUseCase,
    StartResult,
    StartUserUseCase,
    UnbanUserUseCase,
)
from tests.fakes import FixedClock, make_profile


async def test_start_creates_and_updates_user(db: SqliteDatabase, clock: FixedClock) -> None:
    use_case = StartUserUseCase(
        db,
        clock,
        admin_chat_id=999999,
        default_timezone="Europe/Minsk",
    )
    profile = make_profile()
    first = await use_case(profile)
    assert first.result is StartResult.NEW
    assert first.user.username == "tester"
    assert not first.user.is_active
    assert first.user.role is UserRole.USER

    second = await use_case(make_profile(username="updated"))
    assert second.result is StartResult.EXISTING
    assert second.user.username == "updated"
    assert second.user.last_seen_at is not None


async def test_start_assigns_admin_role(db: SqliteDatabase, clock: FixedClock) -> None:
    profile = make_profile(user_id=999999, chat_id=999999)
    use_case = StartUserUseCase(
        db,
        clock,
        admin_chat_id=999999,
        default_timezone="Europe/Minsk",
    )
    outcome = await use_case(profile)
    assert outcome.user.role is UserRole.ADMIN


async def test_register_user(db: SqliteDatabase, clock: FixedClock) -> None:
    await db.invites.create_many(["CODE1234"], created_by=None, now=clock.now())
    use_case = RegisterUserUseCase(
        db,
        clock,
        admin_chat_id=999999,
        default_timezone="Europe/Minsk",
    )
    outcome = await use_case(make_profile(), "CODE1234")
    assert outcome.result is RegisterResult.REGISTERED
    assert outcome.created
    assert outcome.user is not None and outcome.user.is_active
    invite = await db.invites.get("CODE1234")
    assert invite is not None and invite.used_by == 1001 and invite.used_at is not None

    again = await use_case(make_profile(), "CODE1234")
    assert again.result is RegisterResult.ALREADY_REGISTERED


async def test_register_invalid_code(db: SqliteDatabase, clock: FixedClock) -> None:
    use_case = RegisterUserUseCase(
        db,
        clock,
        admin_chat_id=999999,
        default_timezone="Europe/Minsk",
    )
    outcome = await use_case(make_profile(), "UNKNOWN")
    assert outcome.result is RegisterResult.INVALID_CODE
    assert outcome.user is None


async def test_register_reactivates_existing_user(db: SqliteDatabase, clock: FixedClock) -> None:
    profile = make_profile()
    await db.users.create(
        profile,
        role=UserRole.USER,
        timezone="Europe/Minsk",
        now=clock.now(),
    )
    await db.users.set_active(profile.user_id, False, clock.now())
    await db.invites.create_many(["CODE1234"], created_by=None, now=clock.now())
    use_case = RegisterUserUseCase(
        db,
        clock,
        admin_chat_id=999999,
        default_timezone="Europe/Minsk",
    )
    outcome = await use_case(profile, "CODE1234")
    assert outcome.result is RegisterResult.REGISTERED
    assert not outcome.created
    assert outcome.user is not None and outcome.user.is_active


async def test_register_admin_without_code(db: SqliteDatabase, clock: FixedClock) -> None:
    profile = make_profile(user_id=999999, chat_id=999999)
    use_case = RegisterUserUseCase(
        db,
        clock,
        admin_chat_id=999999,
        default_timezone="Europe/Minsk",
    )
    outcome = await use_case(profile, "")
    assert outcome.result is RegisterResult.REGISTERED
    assert outcome.user is not None
    assert outcome.user.role is UserRole.ADMIN
    assert outcome.user.is_active


async def test_register_banned_user(db: SqliteDatabase, clock: FixedClock) -> None:
    profile = make_profile()
    await db.users.create(
        profile,
        role=UserRole.USER,
        timezone="Europe/Minsk",
        now=clock.now(),
        is_active=False,
    )
    await db.banned_users.add(profile.user_id, banned_by=None, now=clock.now())
    use_case = RegisterUserUseCase(
        db,
        clock,
        admin_chat_id=999999,
        default_timezone="Europe/Minsk",
    )
    outcome = await use_case(profile, "любой-код-тут")
    assert outcome.result is RegisterResult.BANNED


async def test_register_normalizes_word_code(db: SqliteDatabase, clock: FixedClock) -> None:
    await db.invites.create_many(["пиво-маршрутка-пятница"], created_by=None, now=clock.now())
    use_case = RegisterUserUseCase(
        db,
        clock,
        admin_chat_id=999999,
        default_timezone="Europe/Minsk",
    )
    outcome = await use_case(make_profile(), "Пиво Маршрутка Пятница")
    assert outcome.result is RegisterResult.REGISTERED
    assert outcome.user is not None and outcome.user.is_active


async def test_ban_and_statistics(db: SqliteDatabase, clock: FixedClock) -> None:
    profile = make_profile()
    await db.users.create(
        profile,
        role=UserRole.USER,
        timezone="Europe/Minsk",
        now=clock.now(),
    )
    ban = BanUserUseCase(db, clock)
    banned = await ban(profile.user_id)
    assert banned is not None and not banned.is_active
    assert await db.banned_users.get(profile.user_id) is not None

    statistics = await GetStatisticsUseCase(db)()
    assert statistics.users == 1
    assert statistics.notify_dates == 0
    assert statistics.tracked_rides == 0

    overview = await GetUserOverviewUseCase(db)(profile.user_id)
    assert overview.notify_dates == 0
    assert overview.tracked_rides == 0
    assert overview.favorites == 0


async def test_autobook_settings(db: SqliteDatabase, clock: FixedClock) -> None:
    profile = make_profile()
    created = await db.users.create(
        profile,
        role=UserRole.USER,
        timezone="Europe/Minsk",
        now=clock.now(),
    )
    assert not created.auto_book_enabled
    assert created.auto_book_track_limit == DEFAULT_AUTO_BOOK_TRACK_LIMIT

    use_case = SetAutoBookSettingsUseCase(db, clock)
    updated = await use_case(profile.user_id, enabled=True, limit=5)
    assert updated is not None
    assert updated.user.auto_book_enabled
    assert updated.user.auto_book_track_limit == 5

    updated = await use_case(profile.user_id, enabled=False, limit=0)
    assert updated is not None
    assert not updated.user.auto_book_enabled
    assert updated.user.auto_book_track_limit == 0

    assert await use_case(424242, enabled=True, limit=1) is None
    with pytest.raises(ValueError):
        await use_case(profile.user_id, enabled=True, limit=-1)
    with pytest.raises(ValueError):
        await use_case(profile.user_id, enabled=True, limit=MAX_AUTO_BOOK_TRACK_LIMIT + 1)


async def test_user_limits(db: SqliteDatabase, clock: FixedClock) -> None:
    profile = make_profile()
    created = await db.users.create(
        profile,
        role=UserRole.USER,
        timezone="Europe/Minsk",
        now=clock.now(),
    )
    assert created.notify_limit == DEFAULT_NOTIFY_LIMIT
    assert created.track_limit == DEFAULT_TRACK_LIMIT
    use_case = SetUserLimitsUseCase(db, clock)
    updated = await use_case(profile.user_id, notify_limit=7, track_limit=4)
    assert updated is not None
    assert updated.notify_limit == 7
    assert updated.track_limit == 4
    assert await use_case(424242, notify_limit=1, track_limit=1) is None
    with pytest.raises(ValueError):
        await use_case(profile.user_id, notify_limit=-1, track_limit=1)
    with pytest.raises(ValueError):
        await use_case(profile.user_id, notify_limit=MAX_NOTIFY_LIMIT + 1, track_limit=1)
    with pytest.raises(ValueError):
        await use_case(profile.user_id, notify_limit=1, track_limit=MAX_TRACK_LIMIT + 1)


async def test_user_access_decisions(db: SqliteDatabase, clock: FixedClock) -> None:
    profile = make_profile()
    await db.users.create(
        profile,
        role=UserRole.USER,
        timezone="Europe/Minsk",
        now=clock.now(),
        is_active=False,
    )
    pending = await db.access_requests.create(profile.user_id, clock.now())
    approved = await ApproveUserUseCase(db, clock)(profile.user_id, admin_id=999999)
    assert approved is not None and approved.is_active
    decided = await db.access_requests.get(pending.id)
    assert decided is not None and decided.status is AccessRequestStatus.APPROVED

    denied = await DenyUserUseCase(db, clock, admin_chat_id=999999)(profile.user_id, admin_id=999999)
    assert denied is not None and not denied.is_active

    banned = await BanUserUseCase(db, clock, admin_chat_id=999999)(profile.user_id, banned_by=999999)
    assert banned is not None and not banned.is_active
    assert await db.banned_users.get(profile.user_id) is not None

    unbanned = await UnbanUserUseCase(db, clock)(profile.user_id)
    assert unbanned is not None and unbanned.is_active
    assert await db.banned_users.get(profile.user_id) is None
    assert await UnbanUserUseCase(db, clock)(profile.user_id) is None


async def test_pending_access_request_rejected_by_deny(db: SqliteDatabase, clock: FixedClock) -> None:
    profile = make_profile()
    await db.users.create(
        profile,
        role=UserRole.USER,
        timezone="Europe/Minsk",
        now=clock.now(),
        is_active=False,
    )
    pending = await db.access_requests.create(profile.user_id, clock.now())
    denied = await DenyUserUseCase(db, clock)(profile.user_id, admin_id=999999)
    assert denied is not None and not denied.is_active
    decided = await db.access_requests.get(pending.id)
    assert decided is not None and decided.status is AccessRequestStatus.REJECTED
