from __future__ import annotations

import pytest

from bus_bot.adapters.db.sqlite import SqliteDatabase
from bus_bot.domain.constants import MAX_FEEDBACK_LENGTH
from bus_bot.domain.models import FeedbackStatus, SystemStateKey, TelegramProfile, UserRole
from bus_bot.use_cases.announcements import SendAnnouncementUseCase
from bus_bot.use_cases.feedback import (
    FeedbackResult,
    FeedbackValidation,
    SubmitFeedbackUseCase,
    validate_feedback_text,
)
from bus_bot.use_cases.invites import GenerateInviteCodesUseCase, ListInviteCodesUseCase, RegisterUserUseCase
from bus_bot.use_cases.system import (
    GetSystemStatusUseCase,
    InitializeSystemUseCase,
    UpdateSystemStateUseCase,
)
from tests.fakes import FixedClock, RecordingNotifier, make_profile


async def test_generate_invite_codes(db: SqliteDatabase, clock: FixedClock) -> None:
    await db.users.create(
        make_profile(user_id=1001),
        role=UserRole.USER,
        timezone="Europe/Minsk",
        now=clock.now(),
    )
    generated = await GenerateInviteCodesUseCase(db, clock)(created_by=1001)
    assert len(generated) == 10
    assert len(set(generated)) == 10
    assert all(len(code.split("-")) == 3 for code in generated)
    available = await ListInviteCodesUseCase(db)()
    assert len(available) == 10
    assert await db.invites.mark_used(generated[0], 1001, clock.now())
    available = await ListInviteCodesUseCase(db)()
    assert len(available) == 9


async def test_prune_invite_codes(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
) -> None:
    use_case = GenerateInviteCodesUseCase(db, clock)
    await use_case(created_by=None, count=3)
    await db.invites.mark_used((await db.invites.list_available())[0].code, user.user_id, clock.now())
    replaced = await use_case(created_by=None, count=2, prune=True)
    assert len(replaced) == 2
    available = await ListInviteCodesUseCase(db)()
    assert len(available) == 2
    assert {item.code for item in available} == set(replaced)


async def test_generate_invite_codes_rejects_bad_count(
    db: SqliteDatabase,
    clock: FixedClock,
) -> None:
    use_case = GenerateInviteCodesUseCase(db, clock)
    with pytest.raises(ValueError):
        await use_case(created_by=None, count=0)
    with pytest.raises(ValueError):
        await use_case(created_by=None, count=101)


async def test_register_admin_twice_updates_profile(db: SqliteDatabase, clock: FixedClock) -> None:
    use_case = RegisterUserUseCase(
        db,
        clock,
        admin_chat_id=999999,
        default_timezone="Europe/Minsk",
    )
    profile = make_profile(user_id=999999, chat_id=999999, username="admin")
    first = await use_case(profile, "")
    assert first.created and first.user is not None and first.user.role is UserRole.ADMIN
    await db.users.set_active(profile.user_id, False, clock.now())
    updated = make_profile(user_id=999999, chat_id=999999, username="admin2")
    second = await use_case(updated, "")
    assert not second.created and second.user is not None
    assert second.user.username == "admin2" and second.user.is_active


async def test_send_announcement(
    db: SqliteDatabase,
    clock: FixedClock,
    notifier: RecordingNotifier,
    user: TelegramProfile,
) -> None:
    second = make_profile(user_id=2002, username="second")
    await db.users.create(
        second,
        role=UserRole.USER,
        timezone="Europe/Minsk",
        now=clock.now(),
    )
    outcome = await SendAnnouncementUseCase(db, clock, notifier)("Test announcement", 1001)
    assert outcome.sent == 2
    assert outcome.failed == 0
    assert len(notifier.announcements) == 2


def test_feedback_text_validation() -> None:
    assert validate_feedback_text("  Hello admin  ") == (FeedbackValidation.OK, "Hello admin")
    assert validate_feedback_text("   \n ") == (FeedbackValidation.EMPTY, "")
    too_long = "x" * (MAX_FEEDBACK_LENGTH + 1)
    validation, normalized = validate_feedback_text(too_long)
    assert validation is FeedbackValidation.TOO_LONG
    assert normalized == too_long
    assert validate_feedback_text("x" * MAX_FEEDBACK_LENGTH)[0] is FeedbackValidation.OK


async def test_submit_feedback(
    db: SqliteDatabase,
    clock: FixedClock,
    notifier: RecordingNotifier,
    user: TelegramProfile,
) -> None:
    stored = await db.users.get(user.user_id)
    assert stored is not None
    use_case = SubmitFeedbackUseCase(db, clock, notifier)
    outcome = await use_case(stored, "  Hello admin  ")
    assert outcome.result is FeedbackResult.SENT
    assert outcome.feedback.status is FeedbackStatus.SENT
    assert outcome.feedback.text == "Hello admin"
    assert notifier.feedback == [(stored, "Hello admin")]

    with pytest.raises(ValueError):
        await use_case(stored, "   ")
    with pytest.raises(ValueError):
        await use_case(stored, "x" * (MAX_FEEDBACK_LENGTH + 1))
    assert len(await db.feedback.list_recent(10)) == 1
    assert len(notifier.feedback) == 1


async def test_system_state(db: SqliteDatabase, clock: FixedClock) -> None:
    await InitializeSystemUseCase(db, clock)()
    state = await GetSystemStatusUseCase(db, clock)()
    assert state.start_time == clock.now()
    await UpdateSystemStateUseCase(db, clock)(SystemStateKey.EXCEPTION_TIME, clock.now())
    state = await GetSystemStatusUseCase(db, clock)()
    assert state.exception_time == clock.now()


async def test_database_view(db: SqliteDatabase, clock: FixedClock, user: TelegramProfile) -> None:
    from datetime import time, timedelta

    from bus_bot.domain.models import TrackStatus
    from bus_bot.use_cases.database_view import GetDatabaseViewUseCase

    await db.notifications.create(user.user_id, clock.today() + timedelta(days=30), clock.now())
    active = await db.tracks.create(
        user.user_id,
        clock.today() + timedelta(days=5),
        "Витебск",
        "Минск",
        time(4, 30),
        clock.now(),
    )
    inactive = await db.tracks.create(
        user.user_id,
        clock.today() + timedelta(days=6),
        "Минск",
        "Витебск",
        time(5, 30),
        clock.now(),
    )
    await db.tracks.update_status(inactive.id, TrackStatus.CANCELLED, clock.now())
    compact = await GetDatabaseViewUseCase(db)(False)
    assert len(compact) == 1
    assert len(compact[0].notify_dates) == 1
    assert [track.id for track in compact[0].tracks] == [active.id]
    full = await GetDatabaseViewUseCase(db)(True)
    assert len(full[0].tracks) == 2
