from __future__ import annotations

from dataclasses import replace
from datetime import time as dt_time
from datetime import timedelta

import pytest

from bus_bot.adapters.db.sqlite import SqliteDatabase
from bus_bot.adapters.security import FernetTokenCipher
from bus_bot.domain.errors import (
    AtlasAuthError,
    AtlasError,
    AtlasNotLinkedError,
    AtlasRateLimitError,
    AtlasSeatTakenError,
    AtlasSessionExpiredError,
    AutoBookError,
    AutoBookNotAllowedError,
    InvalidInputError,
)
from bus_bot.domain.models import (
    AtlasAccountStatus,
    AutoBookOrderStatus,
    TelegramProfile,
    TrackStatus,
    UserRole,
)
from bus_bot.ports.atlas import (
    AtlasOrderSummary,
    AtlasOrderVerification,
    AtlasRideBookingInfo,
    AtlasStop,
    AtlasTokens,
    AtlasUser,
    SavedPassenger,
)
from bus_bot.use_cases.atlas_auth import (
    ExpireAtlasAccountUseCase,
    GetAtlasIdTokenUseCase,
    RequestAtlasCodeUseCase,
    VerifyAtlasCodeUseCase,
)
from bus_bot.use_cases.auto_book import (
    AutoBookTicketUseCase,
    AutoBookToggleResult,
    CancelAutoBookOrderUseCase,
    CancelAutoBookResult,
    SetPassengerProfileUseCase,
    SetTrackAutoBookUseCase,
    describe_auto_book_error,
)
from bus_bot.use_cases.tracking import MarkTrackBookedUseCase
from tests.fakes import FakeAtlasClient, FixedClock, make_profile, make_ride

CIPHER = FernetTokenCipher("test-key")


async def _create_user(
    db: SqliteDatabase,
    clock: FixedClock,
    *,
    user_id: int = 1001,
    enabled: bool = True,
    limit: int = 3,
) -> TelegramProfile:
    profile = make_profile(user_id=user_id)
    await db.users.create(
        profile,
        role=UserRole.USER,
        timezone="Europe/Minsk",
        now=clock.now(),
    )
    if enabled:
        await db.users.set_auto_book(user_id, enabled=True, limit=limit, now=clock.now())
    return profile


async def _link_account(
    db: SqliteDatabase,
    clock: FixedClock,
    user_id: int,
    *,
    phone: str = "+375291234567",
    refresh_token: str | None = None,
) -> None:
    token = refresh_token or "refresh-token"
    await db.atlas_accounts.upsert(
        user_id,
        phone=phone,
        atlas_user_id=1,
        refresh_token=CIPHER.encrypt(token),
        now=clock.now(),
    )


def _ride():
    return replace(make_ride("04:30", "08:40", 13, 2), ride_id="ride-1", operator_id="652")


async def test_repositories_atlas_and_autombook(db: SqliteDatabase, clock: FixedClock) -> None:
    profile = await _create_user(db, clock)
    user = await db.users.get(profile.user_id)
    assert user is not None and user.auto_book_enabled and user.auto_book_track_limit == 3

    travel_date = clock.today() + timedelta(days=2)
    track = await db.tracks.create(profile.user_id, travel_date, "Витебск", "Минск", dt_time(4, 30), clock.now())
    assert not track.auto_book
    updated = await db.tracks.set_auto_book(track.id, profile.user_id, True, clock.now())
    assert updated is not None and updated.auto_book
    assert await db.tracks.count_active_auto_book(profile.user_id) == 1
    assert await db.tracks.set_auto_book(track.id, 999999, True, clock.now()) is None
    await db.tracks.update_status(track.id, TrackStatus.BOOKED, clock.now())
    assert await db.tracks.count_active_auto_book(profile.user_id) == 0
    assert await db.tracks.set_auto_book(track.id, profile.user_id, False, clock.now()) is None

    account = await db.atlas_accounts.upsert(
        profile.user_id,
        phone="+375291234567",
        atlas_user_id=10,
        refresh_token="encrypted",
        now=clock.now(),
    )
    assert account.status is AtlasAccountStatus.ACTIVE
    assert await db.atlas_accounts.get_refresh_token(profile.user_id) == "encrypted"
    tokens_updated = await db.atlas_accounts.update_tokens(
        profile.user_id,
        refresh_token="rotated",
        atlas_user_id=None,
        now=clock.now(),
    )
    assert tokens_updated is not None and tokens_updated.atlas_user_id == 10
    assert await db.atlas_accounts.get_refresh_token(profile.user_id) == "rotated"
    expired = await db.atlas_accounts.set_status(profile.user_id, AtlasAccountStatus.EXPIRED, clock.now())
    assert expired is not None and expired.status is AtlasAccountStatus.EXPIRED
    assert await db.atlas_accounts.delete(profile.user_id)
    assert await db.atlas_accounts.get(profile.user_id) is None

    passenger = await db.passenger_profiles.save(profile.user_id, "Максим", "Бурлаков", clock.now())
    assert passenger.first_name == "Максим"
    stored = await db.passenger_profiles.get(profile.user_id)
    assert stored is not None and stored.last_name == "Бурлаков"
    assert (await db.passenger_profiles.save(profile.user_id, "Иван", "Иванов", clock.now())).first_name == "Иван"
    assert await db.passenger_profiles.delete(profile.user_id)
    assert await db.passenger_profiles.get(profile.user_id) is None

    order = await db.auto_book_orders.create(
        profile.user_id,
        track_id=track.id,
        atlas_order_id="order-1",
        ride_id="ride-1",
        status=AutoBookOrderStatus.BOOKED,
        city_from="Витебск",
        city_to="Минск",
        travel_date=travel_date,
        departure_time=dt_time(4, 30),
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
    booked_for_track = await db.auto_book_orders.get_booked_for_track(track.id)
    assert booked_for_track is not None and booked_for_track.id == order.id
    cancelled = await db.auto_book_orders.update_status(
        order.id,
        AutoBookOrderStatus.CANCELLED,
        now=clock.now(),
    )
    assert cancelled is not None and cancelled.status is AutoBookOrderStatus.CANCELLED
    # a cancelled order becomes bookable again for the same track
    assert await db.auto_book_orders.get_booked_for_track(track.id) is None


async def test_auth_use_cases(db: SqliteDatabase, clock: FixedClock) -> None:
    profile = await _create_user(db, clock)
    client = FakeAtlasClient()
    request = RequestAtlasCodeUseCase(client)
    outcome = await request("8 (029) 123-45-67")
    assert outcome.phone == "+375291234567"
    assert outcome.code_length == 4
    assert outcome.next_message == 30
    assert client.phones_requested == ["375291234567"]

    with pytest.raises(InvalidInputError):
        await request("123")
    client.provider = "firebase"
    with pytest.raises(AtlasAuthError):
        await request("+375291234567")
    client = FakeAtlasClient(request_code_error=AtlasRateLimitError(29))
    with pytest.raises(AtlasRateLimitError):
        await RequestAtlasCodeUseCase(client)("+375291234567")

    client = FakeAtlasClient(user=AtlasUser(atlas_user_id=7499803, phone="375291234567"))
    verify = VerifyAtlasCodeUseCase(db, clock, client, CIPHER)
    account = await verify(profile.user_id, "+375291234567", "1234")
    assert account.user_id == profile.user_id
    assert account.phone == "+375291234567"
    assert account.atlas_user_id == 7499803
    assert account.status is AtlasAccountStatus.ACTIVE
    encrypted = await db.atlas_accounts.get_refresh_token(profile.user_id)
    assert encrypted is not None and encrypted != "refresh-token"
    assert CIPHER.decrypt(encrypted) == "refresh-token"
    assert client.verified == [("375291234567", "1234")]

    mismatch_client = FakeAtlasClient(user=AtlasUser(atlas_user_id=1, phone="375441234567"))
    with pytest.raises(AtlasAuthError):
        await VerifyAtlasCodeUseCase(db, clock, mismatch_client, CIPHER)(profile.user_id, "+375291234567", "1234")

    client = FakeAtlasClient(
        tokens=AtlasTokens(id_token="id-token", refresh_token="refresh-token"),
        refreshed_tokens=AtlasTokens(id_token="new-id", refresh_token="new-refresh"),
    )
    token_use_case = GetAtlasIdTokenUseCase(db, clock, client, CIPHER)
    assert await token_use_case(profile.user_id) == "new-id"
    encrypted = await db.atlas_accounts.get_refresh_token(profile.user_id)
    assert encrypted is not None and CIPHER.decrypt(encrypted) == "new-refresh"

    client.refresh_error = AtlasSessionExpiredError("expired")
    with pytest.raises(AtlasSessionExpiredError):
        await token_use_case(profile.user_id)
    refreshed = await db.atlas_accounts.get(profile.user_id)
    assert refreshed is not None and refreshed.status is AtlasAccountStatus.EXPIRED
    with pytest.raises(AtlasNotLinkedError):
        await token_use_case(profile.user_id)

    missing = await _create_user(db, clock, user_id=2002)
    with pytest.raises(AtlasNotLinkedError):
        await token_use_case(missing.user_id)

    await _link_account(db, clock, missing.user_id, refresh_token="refresh-token")
    with pytest.raises(AtlasSessionExpiredError):
        await GetAtlasIdTokenUseCase(
            db,
            clock,
            FakeAtlasClient(refresh_error=AtlasSessionExpiredError("expired")),
            CIPHER,
        )(missing.user_id)
    account = await db.atlas_accounts.get(missing.user_id)
    assert account is not None and account.status is AtlasAccountStatus.EXPIRED
    assert await ExpireAtlasAccountUseCase(db, clock)(missing.user_id) is not None


async def test_passenger_profile_and_track_autobook_use_cases(
    db: SqliteDatabase,
    clock: FixedClock,
) -> None:
    profile = await _create_user(db, clock, enabled=True, limit=1)
    set_profile = SetPassengerProfileUseCase(db, clock)
    saved = await set_profile(profile.user_id, "  Максим ", " Бурлаков ")
    assert saved.first_name == "Максим" and saved.last_name == "Бурлаков"
    with pytest.raises(InvalidInputError):
        await set_profile(profile.user_id, " ", "Бурлаков")
    with pytest.raises(InvalidInputError):
        await set_profile(profile.user_id, "Максим", "x" * 65)

    toggle = SetTrackAutoBookUseCase(db, clock)
    travel_date = clock.today() + timedelta(days=2)
    first = await db.tracks.create(profile.user_id, travel_date, "Витебск", "Минск", dt_time(4, 30), clock.now())
    second = await db.tracks.create(profile.user_id, travel_date, "Витебск", "Минск", dt_time(6, 0), clock.now())
    assert (await toggle(profile.user_id, first.id, True)).result is AutoBookToggleResult.NEEDS_ACCOUNT
    await _link_account(db, clock, profile.user_id)
    assert (await toggle(profile.user_id, first.id, True)).result is AutoBookToggleResult.ENABLED
    repeated = await toggle(profile.user_id, first.id, True)
    assert repeated.result is AutoBookToggleResult.ALREADY_ENABLED
    exceeded = await toggle(profile.user_id, second.id, True)
    assert exceeded.result is AutoBookToggleResult.LIMIT_EXCEEDED
    assert exceeded.limit == 1
    disabled = await toggle(profile.user_id, first.id, False)
    assert disabled.result is AutoBookToggleResult.DISABLED
    assert (await toggle(profile.user_id, first.id, False)).result is AutoBookToggleResult.ALREADY_DISABLED
    assert (await toggle(profile.user_id, 9999, True)).result is AutoBookToggleResult.NOT_FOUND

    blocked = await _create_user(db, clock, user_id=2002, enabled=False)
    other = await db.tracks.create(blocked.user_id, travel_date, "Витебск", "Минск", dt_time(6, 0), clock.now())
    denied = await toggle(blocked.user_id, other.id, True)
    assert denied.result is AutoBookToggleResult.NOT_ALLOWED
    assert (await toggle(999999, other.id, True)).result is AutoBookToggleResult.NOT_FOUND


async def test_auto_book_ticket_success_and_passengers(db: SqliteDatabase, clock: FixedClock) -> None:
    profile = await _create_user(db, clock)
    await SetPassengerProfileUseCase(db, clock)(profile.user_id, "максим", "бурлаков")
    await _link_account(db, clock, profile.user_id)
    track = await db.tracks.create(
        profile.user_id,
        clock.today() + timedelta(days=2),
        "Витебск",
        "Минск",
        dt_time(4, 30),
        clock.now(),
    )
    await db.tracks.set_auto_book(track.id, profile.user_id, True, clock.now())
    user = await db.users.get(profile.user_id)
    assert user is not None

    client = FakeAtlasClient()
    use_case = AutoBookTicketUseCase(
        db,
        clock,
        client,
        GetAtlasIdTokenUseCase(db, clock, client, CIPHER),
    )
    order = await use_case(track, user, _ride())
    assert order.status is AutoBookOrderStatus.BOOKED
    assert order.ticket_number == "ims4:6197792"
    assert order.price == 13
    assert order.passenger_name == "Максим Бурлаков"
    assert order.pickup_stop == "ЖД Вокзал"
    assert order.discharge_stop == "Автовокзал"
    assert order.atlas_order_id == "atlas-order-1"
    request = client.order_requests[0]
    assert request.ride_id == "ride-1"
    assert request.operator_id == "652"
    assert request.seat_codes == ()
    passenger = request.passengers[0]
    assert passenger.id == 0
    assert passenger.first_name == "Максим"
    assert passenger.last_name == "Бурлаков"
    assert passenger.phone == "375291234567"
    assert passenger.pickup_stop_id == "pickup-1"
    assert passenger.discharge_stop_id == "drop-1"
    assert passenger.ticket_type_code == "ticket-type-1"
    assert client.calls == [
        "refresh",
        "get_booking_info",
        "get_saved_passengers",
        "create_order",
        "verify_order",
        "get_order_summary",
        "confirm_order",
        "mark_waiting_confirmation",
        "get_order_summary",
    ]
    assert client.confirmed_orders == ["atlas-order-1"]
    assert client.verified_orders == ["atlas-order-1"]

    existing_client = FakeAtlasClient(
        saved_passengers=[SavedPassenger(id=555, first_name="МАКСИМ", last_name="Бурлаков")],
        order_id="atlas-order-2",
        order_summary=AtlasOrderSummary("x", "ticket-2", None, "booked"),
    )
    existing_use_case = AutoBookTicketUseCase(
        db,
        clock,
        existing_client,
        GetAtlasIdTokenUseCase(db, clock, existing_client, CIPHER),
    )
    second_order = await existing_use_case(track, user, _ride())
    assert existing_client.order_requests[0].passengers[0].id == 555
    assert second_order.price == 13
    assert second_order.ticket_number == "ticket-2"


async def test_auto_book_waits_until_order_is_ready(db: SqliteDatabase, clock: FixedClock) -> None:
    profile = await _create_user(db, clock)
    await SetPassengerProfileUseCase(db, clock)(profile.user_id, "Максим", "Бурлаков")
    await _link_account(db, clock, profile.user_id)
    track = await db.tracks.create(
        profile.user_id,
        clock.today() + timedelta(days=2),
        "Витебск",
        "Минск",
        dt_time(4, 30),
        clock.now(),
    )
    await db.tracks.set_auto_book(track.id, profile.user_id, True, clock.now())
    user = await db.users.get(profile.user_id)
    assert user is not None

    client = FakeAtlasClient(
        order_summary_responses=[
            AtlasOrderSummary("atlas-order-1", None, None, "unknown"),
            AtlasOrderSummary("atlas-order-1", None, None, "unknown"),
            AtlasOrderSummary("atlas-order-1", "ticket-ready", 13, "booked"),
            AtlasOrderSummary("atlas-order-1", "ticket-ready", 13, "waiting_confirmation"),
        ],
    )
    use_case = AutoBookTicketUseCase(
        db,
        clock,
        client,
        GetAtlasIdTokenUseCase(db, clock, client, CIPHER),
        order_ready_timeout=60,
        order_ready_poll_interval=0,
    )
    order = await use_case(track, user, _ride())
    assert order.ticket_number == "ticket-ready"
    assert order.status is AutoBookOrderStatus.BOOKED
    assert client.confirmed_orders == ["atlas-order-1"]
    assert client.calls == [
        "refresh",
        "get_booking_info",
        "get_saved_passengers",
        "create_order",
        "verify_order",
        "get_order_summary",
        "verify_order",
        "get_order_summary",
        "verify_order",
        "get_order_summary",
        "confirm_order",
        "mark_waiting_confirmation",
        "get_order_summary",
    ]


async def test_auto_book_order_ready_failures(db: SqliteDatabase, clock: FixedClock) -> None:
    profile = await _create_user(db, clock)
    await SetPassengerProfileUseCase(db, clock)(profile.user_id, "Максим", "Бурлаков")
    await _link_account(db, clock, profile.user_id)
    track = await db.tracks.create(
        profile.user_id,
        clock.today() + timedelta(days=2),
        "Витебск",
        "Минск",
        dt_time(4, 30),
        clock.now(),
    )
    user = await db.users.get(profile.user_id)
    assert user is not None

    pending = AtlasOrderSummary("atlas-order-1", None, None, "unknown")
    client = FakeAtlasClient(order_summary=pending)
    use_case = AutoBookTicketUseCase(
        db,
        clock,
        client,
        GetAtlasIdTokenUseCase(db, clock, client, CIPHER),
        order_ready_timeout=0,
        order_ready_poll_interval=0,
    )
    with pytest.raises(AutoBookError, match="не подтвердил"):
        await use_case(track, user, _ride())
    assert client.confirmed_orders == []
    assert client.canceled_orders == ["atlas-order-1"]

    client = FakeAtlasClient(order_summary=AtlasOrderSummary("atlas-order-1", None, None, "error"))
    use_case = AutoBookTicketUseCase(
        db,
        clock,
        client,
        GetAtlasIdTokenUseCase(db, clock, client, CIPHER),
        order_ready_timeout=60,
        order_ready_poll_interval=0,
    )
    with pytest.raises(AutoBookError, match="не смог"):
        await use_case(track, user, _ride())
    assert client.confirmed_orders == []
    assert client.canceled_orders == ["atlas-order-1"]

    client = FakeAtlasClient(
        verification=AtlasOrderVerification(status="booking-refused", booking_failed=True),
    )
    use_case = AutoBookTicketUseCase(
        db,
        clock,
        client,
        GetAtlasIdTokenUseCase(db, clock, client, CIPHER),
        order_ready_timeout=60,
        order_ready_poll_interval=0,
    )
    with pytest.raises(AutoBookError, match="не смог"):
        await use_case(track, user, _ride())
    assert client.confirmed_orders == []
    assert client.canceled_orders == ["atlas-order-1"]


async def test_auto_book_ticket_validation_and_errors(db: SqliteDatabase, clock: FixedClock) -> None:
    profile = await _create_user(db, clock)
    track = await db.tracks.create(
        profile.user_id,
        clock.today() + timedelta(days=2),
        "Витебск",
        "Минск",
        dt_time(4, 30),
        clock.now(),
    )
    await db.tracks.set_auto_book(track.id, profile.user_id, True, clock.now())
    user = await db.users.get(profile.user_id)
    assert user is not None

    client = FakeAtlasClient()
    use_case = AutoBookTicketUseCase(
        db,
        clock,
        client,
        GetAtlasIdTokenUseCase(db, clock, client, CIPHER),
    )
    with pytest.raises(AutoBookError):
        await use_case(track, user, _ride())
    await SetPassengerProfileUseCase(db, clock)(profile.user_id, "Максим", "Бурлаков")
    with pytest.raises(AtlasNotLinkedError):
        await use_case(track, user, _ride())
    await _link_account(db, clock, profile.user_id)

    info = AtlasRideBookingInfo(
        ride_id="ride-1",
        operator_id="652",
        book_fields=("phone", "name", "surname", "document"),
        pickup_stops=(AtlasStop("p1", "P"),),
        discharge_stops=(AtlasStop("d1", "D"),),
        seating_required=False,
        seats=(),
        default_ticket_type_code="t",
        price=10,
        payment_types=("cash",),
    )
    client.booking_info = info
    with pytest.raises(AutoBookError, match="дополнительные данные"):
        await use_case(track, user, _ride())
    client.booking_info = replace(info, book_fields=("phone", "name", "surname"), payment_types=("card",))
    with pytest.raises(AutoBookError, match="наличными"):
        await use_case(track, user, _ride())
    client.booking_info = replace(info, book_fields=("phone", "name", "surname"), pickup_stops=())
    with pytest.raises(AutoBookError, match="остановки"):
        await use_case(track, user, _ride())
    client.booking_info = replace(
        info,
        book_fields=("phone", "name", "surname"),
        seating_required=True,
        seats=(),
    )
    with pytest.raises(AutoBookError, match="свободных мест"):
        await use_case(track, user, _ride())
    client.booking_info = replace(info, book_fields=("phone", "name", "surname"), seating_required=True, seats=("18",))
    order = await use_case(track, user, _ride())
    assert client.order_requests[-1].seat_codes == ("18",)
    assert order.status is AutoBookOrderStatus.BOOKED

    client.confirm_error = AtlasSeatTakenError("gone")
    with pytest.raises(AtlasSeatTakenError):
        await use_case(track, user, _ride())
    assert client.canceled_orders
    client.confirm_error = None
    client.booking_error = AtlasSessionExpiredError("expired")
    with pytest.raises(AtlasSessionExpiredError):
        await use_case(track, user, _ride())
    account = await db.atlas_accounts.get(profile.user_id)
    assert account is not None and account.status is AtlasAccountStatus.EXPIRED

    blocked = await _create_user(db, clock, user_id=3003, enabled=False)
    blocked_user = await db.users.get(blocked.user_id)
    assert blocked_user is not None
    with pytest.raises(AutoBookNotAllowedError):
        await use_case(track, blocked_user, _ride())


async def test_cancel_auto_book_order_use_case(db: SqliteDatabase, clock: FixedClock) -> None:
    profile = await _create_user(db, clock)
    await _link_account(db, clock, profile.user_id)
    order = await db.auto_book_orders.create(
        profile.user_id,
        track_id=1,
        atlas_order_id="atlas-order-1",
        ride_id="ride-1",
        status=AutoBookOrderStatus.BOOKED,
        city_from="Витебск",
        city_to="Минск",
        travel_date=clock.today() + timedelta(days=2),
        departure_time=dt_time(4, 30),
        passenger_name="Максим Бурлаков",
        pickup_stop="ЖД Вокзал",
        discharge_stop="Автовокзал",
        price=13,
        ticket_number="ims4:1",
        error=None,
        now=clock.now(),
    )
    client = FakeAtlasClient()
    use_case = CancelAutoBookOrderUseCase(
        db,
        clock,
        client,
        GetAtlasIdTokenUseCase(db, clock, client, CIPHER),
    )
    assert (await use_case(order.id, 999)).result is CancelAutoBookResult.NOT_FOUND
    assert (await use_case(999, profile.user_id)).result is CancelAutoBookResult.NOT_FOUND
    cancelled = await use_case(order.id, profile.user_id)
    assert cancelled.result is CancelAutoBookResult.CANCELLED
    assert cancelled.order is not None and cancelled.order.status is AutoBookOrderStatus.CANCELLED
    assert client.canceled_orders == ["atlas-order-1"]
    again = await use_case(order.id, profile.user_id)
    assert again.result is CancelAutoBookResult.NOT_BOOKED

    client.cancel_error = AtlasError("cancel failed")
    second = await db.auto_book_orders.create(
        profile.user_id,
        track_id=2,
        atlas_order_id="atlas-order-2",
        ride_id="ride-2",
        status=AutoBookOrderStatus.BOOKED,
        city_from="Витебск",
        city_to="Минск",
        travel_date=clock.today() + timedelta(days=2),
        departure_time=dt_time(6, 0),
        passenger_name="Максим Бурлаков",
        pickup_stop="ЖД Вокзал",
        discharge_stop="Автовокзал",
        price=13,
        ticket_number="ims4:2",
        error=None,
        now=clock.now(),
    )
    with pytest.raises(AtlasError):
        await use_case(second.id, profile.user_id)

    client.cancel_error = None
    client.refresh_error = AtlasSessionExpiredError("expired")
    with pytest.raises(AtlasSessionExpiredError):
        await use_case(second.id, profile.user_id)
    account = await db.atlas_accounts.get(profile.user_id)
    assert account is not None and account.status is AtlasAccountStatus.EXPIRED


async def test_mark_track_booked_and_error_descriptions(
    db: SqliteDatabase,
    clock: FixedClock,
) -> None:
    profile = await _create_user(db, clock)
    track = await db.tracks.create(
        profile.user_id,
        clock.today() + timedelta(days=2),
        "Витебск",
        "Минск",
        dt_time(4, 30),
        clock.now(),
    )
    await MarkTrackBookedUseCase(db, clock)(track.id)
    stored = await db.tracks.get(track.id)
    assert stored is not None and stored.status is TrackStatus.BOOKED
    assert "Atlasbus не привязан" in describe_auto_book_error(AtlasNotLinkedError("x"))
    assert "истекла" in describe_auto_book_error(AtlasSessionExpiredError("x"))
    assert "29" in describe_auto_book_error(AtlasRateLimitError(29))
    assert "отключено" in describe_auto_book_error(AutoBookNotAllowedError("x"))
    assert "заняли" in describe_auto_book_error(AtlasSeatTakenError("x"))
    assert "boom" in describe_auto_book_error(AtlasError("boom"))
    assert "Не удалось" in describe_auto_book_error(RuntimeError("unexpected"))


async def test_admin_autobook_settings_disable_excess_tracks(
    db: SqliteDatabase,
    clock: FixedClock,
) -> None:
    from bus_bot.use_cases.users import SetAutoBookSettingsUseCase

    profile = await _create_user(db, clock, enabled=True, limit=10)
    travel_date = clock.today() + timedelta(days=3)
    tracks = []
    for hour in (4, 6, 8):
        track = await db.tracks.create(
            profile.user_id,
            travel_date,
            "Витебск",
            "Минск",
            dt_time(hour, 0),
            clock.now(),
        )
        await db.tracks.set_auto_book(track.id, profile.user_id, True, clock.now())
        tracks.append(track)

    use_case = SetAutoBookSettingsUseCase(db, clock)
    outcome = await use_case(profile.user_id, enabled=True, limit=1)
    assert outcome is not None
    assert outcome.disabled_track_ids == (tracks[1].id, tracks[2].id)
    stored = [await db.tracks.get(track.id) for track in tracks]
    assert [bool(item and item.auto_book) for item in stored] == [True, False, False]

    outcome = await use_case(profile.user_id, enabled=False, limit=1)
    assert outcome is not None
    assert outcome.disabled_track_ids == ()
    first = await db.tracks.get(tracks[0].id)
    assert first is not None and first.auto_book
    restored = await use_case(profile.user_id, enabled=True, limit=1)
    assert restored is not None
    assert restored.disabled_track_ids == ()
    first = await db.tracks.get(tracks[0].id)
    assert first is not None and first.auto_book
    assert await use_case(999999, enabled=True, limit=1) is None


async def test_track_autobook_needs_profile(db: SqliteDatabase, clock: FixedClock) -> None:
    profile = await _create_user(db, clock, user_id=2010)
    await _link_account(db, clock, profile.user_id)
    track = await db.tracks.create(
        profile.user_id,
        clock.today() + timedelta(days=2),
        "Витебск",
        "Минск",
        dt_time(4, 30),
        clock.now(),
    )
    outcome = await SetTrackAutoBookUseCase(db, clock)(profile.user_id, track.id, True)
    assert outcome.result is AutoBookToggleResult.NEEDS_PROFILE
