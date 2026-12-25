from __future__ import annotations

import os
import uuid
from datetime import time, timedelta

import pytest

from bus_bot.adapters.db.mongodb import MongoDatabase
from bus_bot.domain.models import AccessRequestStatus, FeedbackStatus, SystemStateKey, TrackStatus, UserRole
from tests.fakes import FixedClock, make_profile

MONGO_URL = os.environ.get("MONGO_TEST_URL")

pytestmark = pytest.mark.skipif(not MONGO_URL, reason="MONGO_TEST_URL is not set")


async def test_mongodb_repositories() -> None:
    assert MONGO_URL is not None
    db = MongoDatabase(MONGO_URL, f"bus_bot_test_{uuid.uuid4().hex}")
    clock = FixedClock()
    connected = False
    try:
        await db.connect()
        connected = True
        profile = make_profile()
        created = await db.users.create(
            profile,
            role=UserRole.USER,
            timezone="Europe/Minsk",
            now=clock.now(),
        )
        assert created.user_id == profile.user_id
        assert not created.auto_book_enabled
        assert created.auto_book_track_limit == 10
        assert created.notify_limit == 50
        assert created.track_limit == 10
        auto = await db.users.set_auto_book(profile.user_id, enabled=True, limit=5, now=clock.now())
        assert auto is not None and auto.auto_book_enabled and auto.auto_book_track_limit == 5
        limited = await db.users.set_limits(
            profile.user_id,
            notify_limit=7,
            track_limit=4,
            now=clock.now(),
        )
        assert limited is not None and limited.notify_limit == 7 and limited.track_limit == 4
        assert (await db.users.get(profile.user_id)) is not None
        assert (await db.users.get_by_chat_id(profile.chat_id)) is not None
        assert await db.users.count() == 1

        await db.invites.create_many(["кот-пёс-дом"], created_by=None, now=clock.now())
        invite = await db.invites.get("кот-пёс-дом")
        assert invite is not None and invite.is_available
        assert await db.invites.mark_used("кот-пёс-дом", profile.user_id, clock.now())
        assert await db.invites.count_available() == 0
        await db.invites.clear()
        assert await db.invites.get("кот-пёс-дом") is None

        await db.users.set_active(profile.user_id, False, clock.now())
        request = await db.access_requests.create(profile.user_id, clock.now())
        assert request.status is AccessRequestStatus.PENDING
        assert await db.access_requests.count_pending() == 1
        decided = await db.access_requests.decide(
            request.id,
            AccessRequestStatus.APPROVED,
            999,
            clock.now(),
        )
        assert decided is not None and decided.status is AccessRequestStatus.APPROVED
        await db.banned_users.add(profile.user_id, banned_by=999, now=clock.now())
        assert await db.banned_users.get(profile.user_id) is not None
        assert await db.banned_users.remove(profile.user_id)
        assert await db.banned_users.get(profile.user_id) is None

        await db.notifications.create(profile.user_id, clock.today() + timedelta(days=3), clock.now())
        assert await db.notifications.count_active() == 1
        due = await db.notifications.list_due(clock.today() + timedelta(days=4))
        assert len(due) == 1 and due[0][1].user_id == profile.user_id

        track = await db.tracks.create(
            profile.user_id,
            clock.today() + timedelta(days=5),
            "Витебск",
            "Минск",
            time(4, 30),
            clock.now(),
        )
        assert (await db.tracks.list_active(profile.user_id))[0].id == track.id
        updated = await db.tracks.update_status(track.id, TrackStatus.CANCELLED, clock.now())
        assert updated is not None and updated.status is TrackStatus.CANCELLED

        first = await db.search_history.upsert(
            profile.user_id,
            clock.today() + timedelta(days=1),
            "Витебск",
            "Минск",
            clock.now(),
        )
        second = await db.search_history.upsert(
            profile.user_id,
            clock.today() + timedelta(days=1),
            "Витебск",
            "Минск",
            clock.now(),
        )
        assert first.id == second.id and second.use_count == 2

        favorite = await db.favorites.add(profile.user_id, "Витебск", "Минск", None, clock.now())
        assert await db.favorites.exists(profile.user_id, "Витебск", "Минск")
        assert await db.favorites.remove(favorite.id, profile.user_id)

        await db.system.ensure_defaults(clock.now())
        await db.system.set(SystemStateKey.EXCEPTION_TIME, clock.now(), clock.now())
        state = await db.system.get(clock.now())
        assert state.exception_time == clock.now()

        feedback = await db.feedback.create(profile.user_id, "hello", clock.now())
        await db.feedback.update_status(feedback.id, FeedbackStatus.SENT, clock.now())
        stored = await db.feedback.list_recent(10)
        assert stored[0].status is FeedbackStatus.SENT

        announcement = await db.announcements.create("test", None, clock.now())
        await db.announcements.update_counts(announcement.id, 2, 1)
        assert announcement.id > 0
    finally:
        if connected:
            await db.drop()
        await db.close()
