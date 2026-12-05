from dataclasses import dataclass
from datetime import date

from bus_bot.domain.models import TrackedRide, User
from bus_bot.ports.database import Database


@dataclass(frozen=True, slots=True)
class UserDatabaseView:
    user: User
    notify_dates: list[date]
    tracks: list[TrackedRide]


class GetDatabaseViewUseCase:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def __call__(self, include_inactive: bool) -> list[UserDatabaseView]:
        users = await self._db.users.list_all()
        views: list[UserDatabaseView] = []
        for user in users:
            subscriptions = await self._db.notifications.list_active(user.user_id)
            tracks = await self._db.tracks.list_active(user.user_id)
            if include_inactive:
                tracks = tracks + await self._db.tracks.list_inactive(user.user_id)
            views.append(
                UserDatabaseView(
                    user=user,
                    notify_dates=[item.travel_date for item in subscriptions],
                    tracks=tracks,
                )
            )
        return views
