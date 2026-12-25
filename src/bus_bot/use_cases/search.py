from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from bus_bot.domain.constants import (
    MAX_SEARCH_HISTORY,
    MAX_SEARCH_HISTORY_STORED,
    TIME_DELTA_DAYS,
)
from bus_bot.domain.models import FavoriteRoute, Ride, SearchHistoryEntry
from bus_bot.ports.clock import Clock
from bus_bot.ports.database import Database
from bus_bot.ports.provider import RideProvider


@dataclass(frozen=True, slots=True)
class SearchOutcome:
    rides: list[Ride]
    too_far: bool = False


class SearchRidesUseCase:
    def __init__(self, db: Database, clock: Clock, provider: RideProvider) -> None:
        self._db = db
        self._clock = clock
        self._provider = provider

    async def __call__(self, user_id: int, city_from: str, city_to: str, travel_date: date) -> SearchOutcome:
        if (travel_date - self._clock.today()).days > TIME_DELTA_DAYS:
            return SearchOutcome(rides=[], too_far=True)
        rides = await self._provider.search(city_from, city_to, travel_date)
        if rides:
            await self._db.search_history.upsert(
                user_id,
                travel_date,
                city_from,
                city_to,
                self._clock.now(),
            )
        return SearchOutcome(rides=rides)


class CleanSearchHistoryUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(self, user_id: int) -> None:
        await self._db.search_history.cleanup(user_id, self._clock.today(), MAX_SEARCH_HISTORY_STORED)


class RecentSearchesUseCase:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def __call__(self, user_id: int) -> list[SearchHistoryEntry]:
        return await self._db.search_history.list_recent(user_id, MAX_SEARCH_HISTORY)


class AddFavoriteResult(StrEnum):
    ADDED = "added"
    ALREADY_EXISTS = "already_exists"


@dataclass(frozen=True, slots=True)
class AddFavoriteOutcome:
    result: AddFavoriteResult
    favorite: FavoriteRoute


class AddFavoriteUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(self, user_id: int, city_from: str, city_to: str) -> AddFavoriteOutcome:
        if await self._db.favorites.exists(user_id, city_from, city_to):
            favorite = await self._db.favorites.add(
                user_id,
                city_from,
                city_to,
                None,
                self._clock.now(),
            )
            return AddFavoriteOutcome(AddFavoriteResult.ALREADY_EXISTS, favorite)
        favorite = await self._db.favorites.add(
            user_id,
            city_from,
            city_to,
            None,
            self._clock.now(),
        )
        return AddFavoriteOutcome(AddFavoriteResult.ADDED, favorite)


class RemoveFavoriteUseCase:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def __call__(self, favorite_id: int, user_id: int) -> bool:
        return await self._db.favorites.remove(favorite_id, user_id)


class ListFavoritesUseCase:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def __call__(self, user_id: int) -> list[FavoriteRoute]:
        return await self._db.favorites.list(user_id)


class IsFavoriteUseCase:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def __call__(self, user_id: int, city_from: str, city_to: str) -> bool:
        return await self._db.favorites.exists(user_id, city_from, city_to)


class GetFavoriteUseCase:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def __call__(self, favorite_id: int, user_id: int) -> FavoriteRoute | None:
        favorite = await self._db.favorites.get(favorite_id)
        if favorite is None or favorite.user_id != user_id:
            return None
        return favorite
