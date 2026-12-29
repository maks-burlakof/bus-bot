import math
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum

from bus_bot.domain.models import AccessRequest, AccessRequestStatus, User, UserRole
from bus_bot.ports.clock import Clock
from bus_bot.ports.database import Database
from bus_bot.ports.notifier import Notifier

ACCESS_REQUEST_COOLDOWN = timedelta(minutes=10)


class AccessRequestResult(StrEnum):
    CREATED = "created"
    PENDING = "pending"
    ALREADY_ACTIVE = "already_active"
    COOLDOWN = "cooldown"
    BANNED = "banned"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class AccessRequestOutcome:
    result: AccessRequestResult
    request: AccessRequest | None = None
    cooldown_minutes: int = 0
    admin_notified: bool = True


class RequestAccessUseCase:
    def __init__(
        self,
        db: Database,
        clock: Clock,
        notifier: Notifier,
        *,
        cooldown: timedelta = ACCESS_REQUEST_COOLDOWN,
    ) -> None:
        self._db = db
        self._clock = clock
        self._notifier = notifier
        self._cooldown = cooldown

    async def __call__(self, user_id: int) -> AccessRequestOutcome:
        now = self._clock.now()
        user = await self._db.users.get(user_id)
        if user is None:
            return AccessRequestOutcome(AccessRequestResult.UNKNOWN)
        if await self._db.banned_users.get(user_id) is not None:
            return AccessRequestOutcome(AccessRequestResult.BANNED)
        if user.is_active:
            return AccessRequestOutcome(AccessRequestResult.ALREADY_ACTIVE)
        pending = await self._db.access_requests.get_pending(user_id)
        if pending is not None:
            return AccessRequestOutcome(AccessRequestResult.PENDING, pending)
        latest = await self._db.access_requests.latest(user_id)
        if latest is not None and latest.status is AccessRequestStatus.BANNED:
            return AccessRequestOutcome(AccessRequestResult.BANNED, latest)
        if latest is not None and latest.status is AccessRequestStatus.REJECTED and latest.decided_at is not None:
            elapsed = now - latest.decided_at
            if elapsed < self._cooldown:
                remaining = max(1, math.ceil((self._cooldown - elapsed).total_seconds() / 60))
                return AccessRequestOutcome(
                    AccessRequestResult.COOLDOWN,
                    latest,
                    cooldown_minutes=remaining,
                )
        request = await self._db.access_requests.create(user_id, now)
        delivery = await self._notifier.send_access_request(user, request.id)
        return AccessRequestOutcome(
            AccessRequestResult.CREATED,
            request,
            admin_notified=delivery.ok,
        )


@dataclass(frozen=True, slots=True)
class AccessHistoryEntry:
    request: AccessRequest
    user: User | None
    is_banned: bool = False

    @property
    def can_approve_rejected(self) -> bool:
        return (
            self.request.status is AccessRequestStatus.REJECTED
            and self.user is not None
            and not self.user.is_active
            and not self.is_banned
        )


class ListAccessHistoryUseCase:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def __call__(self) -> list[AccessHistoryEntry]:
        requests = await self._db.access_requests.list_history()
        users = {user.user_id: user for user in await self._db.users.list_all()}
        banned_ids = {item.user_id for item in await self._db.banned_users.list_all()}
        return [
            AccessHistoryEntry(
                request=request,
                user=users.get(request.user_id),
                is_banned=request.user_id in banned_ids,
            )
            for request in requests
        ]


class AccessDecision(StrEnum):
    APPROVED = "approved"
    REJECTED = "rejected"
    BANNED = "banned"
    NOT_FOUND = "not_found"
    ALREADY_DECIDED = "already_decided"
    ALREADY_ACTIVE = "already_active"
    NOT_REJECTED = "not_rejected"
    FORBIDDEN = "forbidden"


@dataclass(frozen=True, slots=True)
class AccessDecisionOutcome:
    decision: AccessDecision
    request: AccessRequest | None = None
    user: User | None = None


class ResolveAccessRequestUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def approve(self, request_id: int, admin_id: int) -> AccessDecisionOutcome:
        async with self._db.transaction():
            request = await self._prepare(request_id, admin_id)
            if isinstance(request, AccessDecisionOutcome):
                return request
            now = self._clock.now()
            user = await self._db.users.get(request.user_id)
            if user is None:
                return AccessDecisionOutcome(AccessDecision.NOT_FOUND, request)
            if await self._db.banned_users.get(request.user_id) is not None:
                return AccessDecisionOutcome(AccessDecision.FORBIDDEN, request, user)
            updated = await self._db.access_requests.decide(
                request.id,
                AccessRequestStatus.APPROVED,
                admin_id,
                now,
            )
        if updated is None:
            return AccessDecisionOutcome(AccessDecision.ALREADY_DECIDED, request, user)
        activated = await self._db.users.set_active(request.user_id, True, now)
        return AccessDecisionOutcome(AccessDecision.APPROVED, updated, activated or user)

    async def approve_rejected(self, request_id: int, admin_id: int) -> AccessDecisionOutcome:
        async with self._db.transaction():
            request = await self._db.access_requests.get(request_id)
            if request is None:
                return AccessDecisionOutcome(AccessDecision.NOT_FOUND)
            if request.status is not AccessRequestStatus.REJECTED:
                return AccessDecisionOutcome(AccessDecision.NOT_REJECTED, request)
            if request.user_id == admin_id:
                return AccessDecisionOutcome(AccessDecision.FORBIDDEN, request)
            user = await self._db.users.get(request.user_id)
            if user is None:
                return AccessDecisionOutcome(AccessDecision.NOT_FOUND, request)
            if await self._db.banned_users.get(request.user_id) is not None:
                return AccessDecisionOutcome(AccessDecision.FORBIDDEN, request, user)
            if user.is_active:
                return AccessDecisionOutcome(AccessDecision.ALREADY_ACTIVE, request, user)
            now = self._clock.now()
            updated = await self._db.access_requests.approve_rejected(request.id, admin_id, now)
            if updated is None:
                return AccessDecisionOutcome(AccessDecision.NOT_REJECTED, request, user)
            pending = await self._db.access_requests.get_pending(request.user_id)
            if pending is not None:
                await self._db.access_requests.decide(
                    pending.id,
                    AccessRequestStatus.APPROVED,
                    admin_id,
                    now,
                )
            activated = await self._db.users.set_active(request.user_id, True, now)
            return AccessDecisionOutcome(AccessDecision.APPROVED, updated, activated or user)

    async def reject(self, request_id: int, admin_id: int) -> AccessDecisionOutcome:
        request = await self._prepare(request_id, admin_id)
        if isinstance(request, AccessDecisionOutcome):
            return request
        updated = await self._db.access_requests.decide(
            request.id,
            AccessRequestStatus.REJECTED,
            admin_id,
            self._clock.now(),
        )
        if updated is None:
            return AccessDecisionOutcome(AccessDecision.ALREADY_DECIDED, request)
        return AccessDecisionOutcome(AccessDecision.REJECTED, updated)

    async def ban(self, request_id: int, admin_id: int) -> AccessDecisionOutcome:
        async with self._db.transaction():
            request = await self._prepare(request_id, admin_id)
            if isinstance(request, AccessDecisionOutcome):
                return request
            user = await self._db.users.get(request.user_id)
            if user is None:
                return AccessDecisionOutcome(AccessDecision.NOT_FOUND, request)
            if user.role is UserRole.ADMIN or user.user_id == admin_id:
                return AccessDecisionOutcome(AccessDecision.FORBIDDEN, request, user)
            now = self._clock.now()
            updated = await self._db.access_requests.decide(
                request.id,
                AccessRequestStatus.BANNED,
                admin_id,
                now,
            )
            if updated is None:
                return AccessDecisionOutcome(AccessDecision.ALREADY_DECIDED, request, user)
            await self._db.banned_users.add(user.user_id, banned_by=admin_id, now=now)
            blocked = await self._db.users.set_active(user.user_id, False, now)
            return AccessDecisionOutcome(AccessDecision.BANNED, updated, blocked or user)

    async def _prepare(self, request_id: int, admin_id: int) -> AccessRequest | AccessDecisionOutcome:
        request = await self._db.access_requests.get(request_id)
        if request is None:
            return AccessDecisionOutcome(AccessDecision.NOT_FOUND)
        if request.status is not AccessRequestStatus.PENDING:
            return AccessDecisionOutcome(AccessDecision.ALREADY_DECIDED, request)
        if request.user_id == admin_id:
            return AccessDecisionOutcome(AccessDecision.FORBIDDEN, request)
        return request
