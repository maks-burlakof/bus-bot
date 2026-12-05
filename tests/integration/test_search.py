from __future__ import annotations

from datetime import timedelta

from bus_bot.adapters.db.sqlite import SqliteDatabase
from bus_bot.domain.models import TelegramProfile
from bus_bot.use_cases.search import (
    AddFavoriteResult,
    AddFavoriteUseCase,
    CleanSearchHistoryUseCase,
    GetFavoriteUseCase,
    ListFavoritesUseCase,
    RecentSearchesUseCase,
    RemoveFavoriteUseCase,
    SearchRidesUseCase,
)
from tests.fakes import FakeRideProvider, FixedClock


async def test_search_too_far(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
    provider: FakeRideProvider,
) -> None:
    outcome = await SearchRidesUseCase(db, clock, provider)(
        user.user_id,
        "Витебск",
        "Минск",
        clock.today() + timedelta(days=30),
    )
    assert outcome.too_far
    assert outcome.rides == []
    assert provider.searches == []


async def test_search_records_history(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
    provider: FakeRideProvider,
) -> None:
    travel_date = clock.today() + timedelta(days=5)
    outcome = await SearchRidesUseCase(db, clock, provider)(
        user.user_id,
        "Витебск",
        "Минск",
        travel_date,
    )
    assert len(outcome.rides) == 2
    history = await RecentSearchesUseCase(db)(user.user_id)
    assert len(history) == 1
    assert history[0].travel_date == travel_date
    assert history[0].use_count == 1


async def test_search_history_cleanup(
    db: SqliteDatabase,
    clock: FixedClock,
    user: TelegramProfile,
) -> None:
    for offset in range(12):
        await db.search_history.upsert(
            user.user_id,
            clock.today() + timedelta(days=offset + 1),
            "Витебск",
            "Минск",
            clock.now(),
        )
    await db.search_history.upsert(
        user.user_id,
        clock.today() - timedelta(days=1),
        "Минск",
        "Витебск",
        clock.now(),
    )
    await CleanSearchHistoryUseCase(db, clock)(user.user_id)
    stored = await db.search_history.list_recent(user.user_id, 100)
    assert len(stored) == 10
    assert all(item.travel_date >= clock.today() for item in stored)
    recent = await RecentSearchesUseCase(db)(user.user_id)
    assert len(recent) == 3


async def test_favorites(db: SqliteDatabase, clock: FixedClock, user: TelegramProfile) -> None:
    add = AddFavoriteUseCase(db, clock)
    first = await add(user.user_id, "Витебск", "Минск")
    assert first.result is AddFavoriteResult.ADDED
    second = await add(user.user_id, "Витебск", "Минск")
    assert second.result is AddFavoriteResult.ALREADY_EXISTS

    favorites = await ListFavoritesUseCase(db)(user.user_id)
    assert len(favorites) == 1
    favorite = await GetFavoriteUseCase(db)(favorites[0].id, user.user_id)
    assert favorite is not None
    assert await GetFavoriteUseCase(db)(favorites[0].id, 999) is None

    assert await RemoveFavoriteUseCase(db)(favorites[0].id, user.user_id)
    assert await ListFavoritesUseCase(db)(user.user_id) == []
