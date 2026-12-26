import secrets
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from bus_bot.domain.invite_words import INVITE_WORDS
from bus_bot.domain.models import AccessRequestStatus, InviteCode, TelegramProfile, User, UserRole
from bus_bot.ports.clock import Clock
from bus_bot.ports.database import Database

_WORDS_PER_CODE = 3
_DEFAULT_CODES = 10
_MAX_CODES = 100
_RNG = secrets.SystemRandom()


class RegisterResult(StrEnum):
    REGISTERED = "registered"
    ALREADY_REGISTERED = "already_registered"
    INVALID_CODE = "invalid_code"
    BANNED = "banned"


@dataclass(frozen=True, slots=True)
class RegisterOutcome:
    result: RegisterResult
    user: User | None = None
    created: bool = False


def normalize_invite_code(raw: str) -> str:
    words = raw.strip().lower().replace("_", " ").replace("-", " ").split()
    return "-".join(words)


def _code_candidates(raw: str) -> list[str]:
    stripped = raw.strip()
    normalized = normalize_invite_code(raw)
    if not normalized:
        return []
    if stripped == normalized:
        return [normalized]
    return [stripped, normalized]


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
        now = self._clock.now()
        if await self._db.banned_users.get(profile.user_id) is not None:
            return RegisterOutcome(RegisterResult.BANNED)
        if profile.chat_id == self._admin_chat_id:
            return await self._register_admin(profile, now)
        async with self._db.transaction():
            user = await self._db.users.get(profile.user_id)
            if user is not None and user.is_active:
                await self._close_pending_request(profile.user_id, now)
                return RegisterOutcome(RegisterResult.ALREADY_REGISTERED, user)
            invite = await self._find_invite(code)
            if invite is None or not invite.is_available:
                return RegisterOutcome(RegisterResult.INVALID_CODE)
            if not await self._db.invites.mark_used(invite.code, profile.user_id, now):
                return RegisterOutcome(RegisterResult.INVALID_CODE)
            created = user is None
            if user is None:
                user = await self._db.users.create(
                    profile,
                    role=UserRole.USER,
                    timezone=self._default_timezone,
                    now=now,
                )
            else:
                user = await self._db.users.update_profile(profile, now) or user
                activated = await self._db.users.set_active(profile.user_id, True, now)
                user = activated or user
            await self._close_pending_request(profile.user_id, now)
            return RegisterOutcome(RegisterResult.REGISTERED, user, created)

    async def _register_admin(self, profile: TelegramProfile, now: datetime) -> RegisterOutcome:
        async with self._db.transaction():
            user = await self._db.users.get(profile.user_id)
            created = user is None
            if user is None:
                user = await self._db.users.create(
                    profile,
                    role=UserRole.ADMIN,
                    timezone=self._default_timezone,
                    now=now,
                )
            else:
                user = await self._db.users.update_profile(profile, now) or user
                activated = await self._db.users.set_active(profile.user_id, True, now)
                user = activated or user
            await self._close_pending_request(profile.user_id, now)
            return RegisterOutcome(RegisterResult.REGISTERED, user, created)

    async def _close_pending_request(self, user_id: int, now: datetime) -> None:
        pending = await self._db.access_requests.get_pending(user_id)
        if pending is not None:
            await self._db.access_requests.decide(
                pending.id,
                AccessRequestStatus.APPROVED,
                None,
                now,
            )

    async def _find_invite(self, code: str) -> InviteCode | None:
        for candidate in _code_candidates(code):
            invite = await self._db.invites.get(candidate)
            if invite is not None:
                return invite
        return None


class GenerateInviteCodesUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(
        self,
        created_by: int | None,
        *,
        count: int = _DEFAULT_CODES,
        prune: bool = False,
    ) -> list[str]:
        if count < 1 or count > _MAX_CODES:
            raise ValueError(f"count must be between 1 and {_MAX_CODES}")
        now = self._clock.now()
        creator = created_by
        if creator is not None and await self._db.users.get(creator) is None:
            creator = None
        async with self._db.transaction():
            if prune:
                await self._db.invites.clear()
            generated: list[str] = []
            while len(generated) < count:
                code = "-".join(_RNG.sample(INVITE_WORDS, _WORDS_PER_CODE))
                if code not in generated and await self._db.invites.get(code) is None:
                    generated.append(code)
            await self._db.invites.create_many(generated, created_by=creator, now=now)
            return generated


class ListInviteCodesUseCase:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def __call__(self) -> list[InviteCode]:
        return await self._db.invites.list_available()
