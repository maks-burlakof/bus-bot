from datetime import datetime

from bus_bot.domain.models import SystemState, SystemStateKey
from bus_bot.ports.clock import Clock
from bus_bot.ports.database import Database


class GetSystemStatusUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(self) -> SystemState:
        return await self._db.system.get(self._clock.now())


class UpdateSystemStateUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(self, key: SystemStateKey, value: str | float | datetime) -> None:
        await self._db.system.set(key, value, self._clock.now())


class InitializeSystemUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(self) -> None:
        now = self._clock.now()
        await self._db.system.ensure_defaults(now)
        await self._db.system.set(SystemStateKey.START_TIME, now, now)
