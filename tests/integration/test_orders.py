from __future__ import annotations

from dataclasses import replace
from datetime import time as dt_time
from datetime import timedelta

import pytest

from bus_bot.adapters.db.sqlite import SqliteDatabase
from bus_bot.adapters.security import FernetTokenCipher
from bus_bot.domain.errors import (
    AtlasNotLinkedError,
    AtlasSessionExpiredError,
    AutoBookError,
    AutoBookNotAllowedError,
)
from bus_bot.domain.models import (
    AtlasAccountStatus,
    AutoBookOrderStatus,
    TelegramProfile,
    UserRole,
)
from bus_bot.use_cases.atlas_auth import GetAtlasIdTokenUseCase
from bus_bot.use_cases.auto_book import CancelAutoBookOrderUseCase
from bus_bot.use_cases.orders import (
    CancelAtlasOrderUseCase,
    CancelAtlasTicketUseCase,
    GetAtlasOrderRideUseCase,
    GetAtlasOrderUseCase,
    GetAtlasRefundQuoteUseCase,
    ListAtlasOrdersUseCase,
    active_tickets,
    is_order_cancellable,
)
from tests.fakes import FakeAtlasClient, FixedClock, make_atlas_order, make_profile

CIPHER = FernetTokenCipher("test-key")


async def _create_user(
    db: SqliteDatabase,
    clock: FixedClock,
    *,
    user_id: int = 4001,
    enabled: bool = True,
    linked: bool = True,
) -> TelegramProfile:
    profile = make_profile(user_id=user_id)
    await db.users.create(
        profile,
        role=UserRole.USER,
        timezone="Europe/Minsk",
        now=clock.now(),
    )
    if enabled:
        await db.users.set_auto_book(user_id, enabled=True, limit=3, now=clock.now())
    if linked:
        await db.atlas_accounts.upsert(
            user_id,
            phone="+375291234567",
            atlas_user_id=1,
            refresh_token=CIPHER.encrypt("refresh-token"),
            now=clock.now(),
        )
    return profile


async def test_cancellability_rules() -> None:
    order = make_atlas_order("order-1")
    ticket = order.tickets[0]
    assert is_order_cancellable(order)
    assert active_tickets(order) == order.tickets
    assert not is_order_cancellable(replace(order, payment_method="card"))
    assert not is_order_cancellable(replace(order, payment_method=None))
    assert not is_order_cancellable(replace(order, status="cancelled"))
    assert not is_order_cancellable(replace(order, tickets=(replace(ticket, paid=13),)))
    assert not is_order_cancellable(replace(order, tickets=()))
    cancelled = replace(ticket, status="cancelled")
    assert active_tickets(replace(order, tickets=(cancelled,))) == ()


async def test_list_orders_permissions_pagination_and_expired_session(
    db: SqliteDatabase,
    clock: FixedClock,
) -> None:
    client = FakeAtlasClient()
    get_token = GetAtlasIdTokenUseCase(db, clock, client, CIPHER)
    use_case = ListAtlasOrdersUseCase(db, clock, client, get_token)

    disabled = await _create_user(db, clock, user_id=4001, enabled=False)
    with pytest.raises(AutoBookNotAllowedError):
        await use_case(disabled.user_id)
    assert client.calls == []

    unlinked = await _create_user(db, clock, user_id=4002, linked=False)
    with pytest.raises(AtlasNotLinkedError):
        await use_case(unlinked.user_id)

    profile = await _create_user(db, clock, user_id=4003)
    upcoming = [make_atlas_order(f"up-{index}") for index in range(7)]
    client.orders = upcoming
    page = await use_case(profile.user_id, kind="upcoming", offset=0, page_size=5)
    assert [order.order_id for order in page.orders] == [f"up-{index}" for index in range(5)]
    assert page.next_offset == 5
    rest = await use_case(profile.user_id, kind="upcoming", offset=5, page_size=5)
    assert [order.order_id for order in rest.orders] == ["up-5", "up-6"]
    assert rest.next_offset is None

    mixed = [
        make_atlas_order("h1", status="cancelled"),
        make_atlas_order("u1"),
        make_atlas_order("h2", status="expired"),
        make_atlas_order("u2"),
        make_atlas_order("h3", status="cancelled"),
    ]
    client.orders = mixed
    history = await use_case(profile.user_id, kind="history", offset=0, page_size=2)
    assert [order.order_id for order in history.orders] == ["h1", "h2"]
    assert history.next_offset == 4
    history_rest = await use_case(profile.user_id, kind="history", offset=4, page_size=2)
    assert [order.order_id for order in history_rest.orders] == ["h3"]
    assert history_rest.next_offset is None

    client.list_orders_error = AtlasSessionExpiredError("expired")
    with pytest.raises(AtlasSessionExpiredError):
        await use_case(profile.user_id)
    account = await db.atlas_accounts.get(profile.user_id)
    assert account is not None and account.status is AtlasAccountStatus.EXPIRED


async def test_order_ride_quote_and_cancel_use_cases(
    db: SqliteDatabase,
    clock: FixedClock,
) -> None:
    profile = await _create_user(db, clock, user_id=4010)
    client = FakeAtlasClient()
    get_token = GetAtlasIdTokenUseCase(db, clock, client, CIPHER)
    order = make_atlas_order("order-1")
    client.order_details["order-1"] = order
    local = await db.auto_book_orders.create(
        profile.user_id,
        track_id=1,
        atlas_order_id="order-1",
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
        ticket_number="6197792",
        error=None,
        now=clock.now(),
    )

    fetched = await GetAtlasOrderUseCase(db, clock, client, get_token)(profile.user_id, "order-1")
    assert fetched.order_id == "order-1"
    ride = await GetAtlasOrderRideUseCase(db, clock, client, get_token)(profile.user_id, "order-1")
    assert [stop.name for stop in ride.stops] == ["ЖД Вокзал", "Автовокзал"]
    quote = await GetAtlasRefundQuoteUseCase(db, clock, client, get_token)(profile.user_id, "ims4:6197792")
    assert quote.available and quote.amounts[0].price == 13

    cancelled = await CancelAtlasOrderUseCase(db, clock, client, get_token)(profile.user_id, "order-1")
    assert cancelled.order.status == "cancelled"
    assert cancelled.auto_book_order is not None
    assert cancelled.auto_book_order.status is AutoBookOrderStatus.CANCELLED
    assert client.canceled_orders == ["order-1"]
    stored = await db.auto_book_orders.get(local.id)
    assert stored is not None and stored.status is AutoBookOrderStatus.CANCELLED

    ticket = order.tickets[0]
    paid = make_atlas_order("order-2", tickets=(replace(ticket, paid=13),))
    client.order_details["order-2"] = paid
    with pytest.raises(AutoBookError):
        await CancelAtlasOrderUseCase(db, clock, client, get_token)(profile.user_id, "order-2")
    assert client.canceled_orders == ["order-1"]

    multi = make_atlas_order(
        "order-3",
        tickets=(ticket, replace(ticket, id="ims4:777", number="777")),
    )
    client.order_details["order-3"] = multi
    with pytest.raises(AutoBookError, match="несколько"):
        await CancelAtlasOrderUseCase(db, clock, client, get_token)(profile.user_id, "order-3")
    second_local = await db.auto_book_orders.create(
        profile.user_id,
        track_id=2,
        atlas_order_id="order-3",
        ride_id="ride-3",
        status=AutoBookOrderStatus.BOOKED,
        city_from="Витебск",
        city_to="Минск",
        travel_date=clock.today() + timedelta(days=2),
        departure_time=dt_time(6, 30),
        passenger_name="Максим Бурлаков",
        pickup_stop="ЖД Вокзал",
        discharge_stop="Автовокзал",
        price=13,
        ticket_number="777",
        error=None,
        now=clock.now(),
    )
    ticket_cancelled = await CancelAtlasTicketUseCase(db, clock, client, get_token)(
        profile.user_id,
        "order-3",
        "ims4:777",
    )
    assert client.canceled_tickets == ["ims4:777"]
    assert ticket_cancelled.auto_book_order is not None
    assert ticket_cancelled.auto_book_order.status is AutoBookOrderStatus.CANCELLED
    stored_second = await db.auto_book_orders.get(second_local.id)
    assert stored_second is not None and stored_second.status is AutoBookOrderStatus.CANCELLED

    client.order_detail_error = AtlasSessionExpiredError("expired")
    with pytest.raises(AtlasSessionExpiredError):
        await GetAtlasOrderUseCase(db, clock, client, get_token)(profile.user_id, "order-1")
    account = await db.atlas_accounts.get(profile.user_id)
    assert account is not None and account.status is AtlasAccountStatus.EXPIRED


async def test_cancel_auto_book_order_not_allowed_when_disabled(
    db: SqliteDatabase,
    clock: FixedClock,
) -> None:
    profile = await _create_user(db, clock, user_id=4020, enabled=False)
    order = await db.auto_book_orders.create(
        profile.user_id,
        track_id=1,
        atlas_order_id="order-1",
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
        ticket_number="6197792",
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
    with pytest.raises(AutoBookNotAllowedError):
        await use_case(order.id, profile.user_id)
    assert client.canceled_orders == []
