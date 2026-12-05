import secrets
import string
from dataclasses import dataclass
from enum import StrEnum

from bus_bot.domain.models import InviteCode, TelegramProfile, User, UserRole
from bus_bot.ports.clock import Clock
from bus_bot.ports.database import Database

_CODE_ALPHABET = string.ascii_letters + string.digits
_CODE_LENGTH = 20
_CODES_PER_BATCH = 5


class RegisterResult(StrEnum):
    REGISTERED = "registered"
    ALREADY_REGISTERED = "already_registered"
    INVALID_CODE = "invalid_code"


@dataclass(frozen=True, slots=True)
class RegisterOutcome:
    result: RegisterResult
    user: User | None = None
    created: bool = False


class RegisterUserUseCase:
    def __init__(
        self,
        db: Database,
        clock: Clock,
        *,
        admin_chat_id: int,
        default_timezone: str,
    ) -> None:
        self._db = db
        self._clock = clock
        self._admin_chat_id = admin_chat_id
        self._default_timezone = default_timezone

    async def __call__(self, profile: TelegramProfile, code: str) -> RegisterOutcome:
        normalized = code.strip()
        now = self._clock.now()
        async with self._db.transaction():
            user = await self._db.users.get(profile.user_id)
            if user is not None and user.is_active:
                return RegisterOutcome(RegisterResult.ALREADY_REGISTERED, user)
            invite = await self._db.invites.get(normalized)
            if invite is None or not invite.is_available:
                return RegisterOutcome(RegisterResult.INVALID_CODE)
            if not await self._db.invites.mark_used(normalized, profile.user_id, now):
                return RegisterOutcome(RegisterResult.INVALID_CODE)
            created = user is None
            if user is None:
                role = UserRole.ADMIN if profile.chat_id == self._admin_chat_id else UserRole.USER
                user = await self._db.users.create(
                    profile,
                    role=role,
                    timezone=self._default_timezone,
                    now=now,
                )
            else:
                user = await self._db.users.update_profile(profile, now) or user
                activated = await self._db.users.set_active(profile.user_id, True, now)
                user = activated or user
            return RegisterOutcome(RegisterResult.REGISTERED, user, created)


class GenerateInviteCodesUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(self, created_by: int | None) -> list[str]:
        now = self._clock.now()
        creator = created_by
        if creator is not None and await self._db.users.get(creator) is None:
            creator = None
        generated: list[str] = []
        while len(generated) < _CODES_PER_BATCH:
            code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(_CODE_LENGTH))
            if code not in generated and await self._db.invites.get(code) is None:
                generated.append(code)
        await self._db.invites.create_many(generated, created_by=creator, now=now)
        return generated


class ListInviteCodesUseCase:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def __call__(self) -> list[InviteCode]:
        return await self._db.invites.list_available()
