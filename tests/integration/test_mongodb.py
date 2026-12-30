from __future__ import annotations

import os
import uuid
from datetime import time, timedelta

import pytest

from bus_bot.adapters.db.mongodb import MongoDatabase
from bus_bot.domain.models import (
    AccessRequestStatus,
    AtlasAccountStatus,
    AutoBookOrderStatus,
    FeedbackStatus,
    SystemStateKey,
    TrackStatus,
    UserRole,
)
from tests.fakes import FixedClock, make_profile

MONGO_URL = os.environ.get("MONGO_TEST_URL")

pytestmark = pytest.mark.skipif(not MONGO_URL, reason="MONGO_TEST_URL is not set")


async def test_mongodb_repositories() -> None:
    assert MONGO_URL is not None
    db = MongoDatabase(MONGO_URL, f"bus_bot_test_{uuid.uuid4().hex}")
    clock = FixedClock()
    connected = False
    try:
        report = await db.prepare()
        connected = True
        assert report is None
        await db.connect()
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
        assert [item.id for item in await db.access_requests.list_history()] == [request.id]

        rejected_request = await db.access_requests.create(profile.user_id, clock.now())
        rejected = await db.access_requests.decide(
            rejected_request.id,
            AccessRequestStatus.REJECTED,
            999,
            clock.now(),
        )
        assert rejected is not None
        approved_again = await db.access_requests.approve_rejected(rejected_request.id, 999, clock.now())
        assert approved_again is not None and approved_again.status is AccessRequestStatus.APPROVED
        await db.banned_users.add(profile.user_id, banned_by=999, now=clock.now())
        assert await db.banned_users.get(profile.user_id) is not None
        assert await db.banned_users.remove(profile.user_id)
        assert await db.banned_users.get(profile.user_id) is None
        await db.users.set_active(profile.user_id, True, clock.now())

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
        active_all = await db.tracks.list_active_all()
        assert len(active_all) == 1 and active_all[0][0].id == track.id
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
        newer = await db.search_history.upsert(
            profile.user_id,
            clock.today() + timedelta(days=2),
            "Витебск",
            "Минск",
            clock.now(),
        )
        await db.search_history.cleanup(profile.user_id, clock.today(), 1)
        recent_searches = await db.search_history.list_recent(profile.user_id, 10)
        assert len(recent_searches) == 1 and recent_searches[0].id == newer.id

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

        account = await db.atlas_accounts.upsert(
            profile.user_id,
            phone="+375291234567",
            atlas_user_id=10,
            refresh_token="encrypted",
            now=clock.now(),
        )
        assert account.status is AtlasAccountStatus.ACTIVE
        assert await db.atlas_accounts.get_refresh_token(profile.user_id) == "encrypted"
        rotated = await db.atlas_accounts.update_tokens(
            profile.user_id,
            refresh_token="rotated",
            atlas_user_id=None,
            now=clock.now(),
        )
        assert rotated is not None and rotated.atlas_user_id == 10
        expired_account = await db.atlas_accounts.set_status(
            profile.user_id,
            AtlasAccountStatus.EXPIRED,
            clock.now(),
        )
        assert expired_account is not None and expired_account.status is AtlasAccountStatus.EXPIRED
        assert await db.atlas_accounts.delete(profile.user_id)

        passenger = await db.passenger_profiles.save(profile.user_id, "Максим", "Бурлаков", clock.now())
        assert passenger.first_name == "Максим"
        updated_passenger = await db.passenger_profiles.save(profile.user_id, "Иван", "Иванов", clock.now())
        assert updated_passenger.last_name == "Иванов"
        assert await db.passenger_profiles.delete(profile.user_id)

        order = await db.auto_book_orders.create(
            profile.user_id,
            track_id=track.id,
            atlas_order_id="order-1",
            ride_id="ride-1",
            status=AutoBookOrderStatus.BOOKED,
            city_from="Витебск",
            city_to="Минск",
            travel_date=clock.today() + timedelta(days=2),
            departure_time=time(4, 30),
            passenger_name="Максим Бурлаков",
            pickup_stop="ЖД Вокзал",
            discharge_stop="Автовокзал",
            price=13,
            ticket_number="ims4:1",
            error=None,
            now=clock.now(),
        )
        assert order.status is AutoBookOrderStatus.BOOKED
        assert (await db.auto_book_orders.get(order.id)) is not None
        booked = await db.auto_book_orders.get_booked_for_track(track.id)
        assert booked is not None and booked.id == order.id
        assert (await db.auto_book_orders.get_by_atlas_order_id(profile.user_id, "order-1")) is not None
        cancelled_order = await db.auto_book_orders.update_status(
            order.id,
            AutoBookOrderStatus.CANCELLED,
            now=clock.now(),
        )
        assert cancelled_order is not None and cancelled_order.status is AutoBookOrderStatus.CANCELLED
        assert await db.auto_book_orders.get_booked_for_track(track.id) is None

        assert await db.tracks.cleanup_inactive(profile.user_id, clock.today(), 0) == []
        assert await db.tracks.get(track.id) is None
    finally:
        if connected:
            await db.drop()
        await db.close()


async def test_mongodb_transactions() -> None:
    assert MONGO_URL is not None
    db = MongoDatabase(MONGO_URL, f"bus_bot_test_{uuid.uuid4().hex}")
    clock = FixedClock()
    connected = False
    try:
        await db.connect()
        connected = True
        profile = make_profile()
        await db.users.create(
            profile,
            role=UserRole.USER,
            timezone="Europe/Minsk",
            now=clock.now(),
        )
        await db.invites.create_many(["кот-пёс-дом"], created_by=None, now=clock.now())
        with pytest.raises(RuntimeError, match="rollback"):
            async with db.transaction():
                assert await db.invites.mark_used("кот-пёс-дом", profile.user_id, clock.now())
                await db.users.set_active(profile.user_id, False, clock.now())
                raise RuntimeError("rollback")
        invite = await db.invites.get("кот-пёс-дом")
        assert invite is not None and invite.is_available
        user = await db.users.get(profile.user_id)
        assert user is not None and user.is_active

        async with db.transaction():
            assert await db.invites.mark_used("кот-пёс-дом", profile.user_id, clock.now())
        invite = await db.invites.get("кот-пёс-дом")
        assert invite is not None and not invite.is_available

        with pytest.raises(RuntimeError, match="Nested transactions"):
            async with db.transaction(), db.transaction():
                pass
    finally:
        if connected:
            await db.drop()
        await db.close()
