from __future__ import annotations

from dataclasses import dataclass

from bus_bot.domain.errors import (
    AtlasAuthError,
    AtlasNotLinkedError,
    AtlasSessionExpiredError,
    InvalidInputError,
)
from bus_bot.domain.models import AtlasAccount, AtlasAccountStatus
from bus_bot.domain.phone import normalize_belarus_phone, phone_digits
from bus_bot.ports.atlas import AtlasClient
from bus_bot.ports.clock import Clock
from bus_bot.ports.database import Database
from bus_bot.ports.security import TokenCipher, TokenCipherError


@dataclass(frozen=True, slots=True)
class SmsCodeOutcome:
    phone: str
    code_length: int
    next_message: int


class RequestAtlasCodeUseCase:
    def __init__(self, client: AtlasClient) -> None:
        self._client = client

    async def __call__(self, raw_phone: str) -> SmsCodeOutcome:
        phone = normalize_belarus_phone(raw_phone)
        if phone is None:
            raise InvalidInputError("Введите белорусский номер в формате +375XXXXXXXXX")
        digits = phone_digits(phone)
        provider = await self._client.get_auth_provider(digits)
        if provider != "atlas":
            raise AtlasAuthError("Вход через этот способ пока не поддерживается")
        requested = await self._client.request_code(digits)
        return SmsCodeOutcome(
            phone=phone,
            code_length=requested.code_length,
            next_message=requested.next_message,
        )


class VerifyAtlasCodeUseCase:
    def __init__(
        self,
        db: Database,
        clock: Clock,
        client: AtlasClient,
        cipher: TokenCipher,
    ) -> None:
        self._db = db
        self._clock = clock
        self._client = client
        self._cipher = cipher

    async def __call__(self, user_id: int, phone: str, code: str) -> AtlasAccount:
        tokens = await self._client.verify_code(phone_digits(phone), code)
        user = await self._client.get_user(tokens.id_token)
        if phone_digits(user.phone) != phone_digits(phone):
            raise AtlasAuthError("Телефон аккаунта Atlasbus не совпал с введённым номером")
        encrypted = self._cipher.encrypt(tokens.refresh_token)
        return await self._db.atlas_accounts.upsert(
            user_id,
            phone=phone,
            atlas_user_id=user.atlas_user_id,
            refresh_token=encrypted,
            now=self._clock.now(),
        )


class ExpireAtlasAccountUseCase:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    async def __call__(self, user_id: int) -> AtlasAccount | None:
        return await self._db.atlas_accounts.set_status(
            user_id,
            AtlasAccountStatus.EXPIRED,
            self._clock.now(),
        )


class GetAtlasIdTokenUseCase:
    def __init__(
        self,
        db: Database,
        clock: Clock,
        client: AtlasClient,
        cipher: TokenCipher,
    ) -> None:
        self._db = db
        self._clock = clock
        self._client = client
        self._cipher = cipher

    async def __call__(self, user_id: int) -> str:
        account = await self._db.atlas_accounts.get(user_id)
        if account is None or account.status is not AtlasAccountStatus.ACTIVE:
            raise AtlasNotLinkedError("Аккаунт Atlasbus не привязан")
        encrypted = await self._db.atlas_accounts.get_refresh_token(user_id)
        if not encrypted:
            raise AtlasNotLinkedError("Аккаунт Atlasbus не привязан")
        try:
            refresh_token = self._cipher.decrypt(encrypted)
        except TokenCipherError as error:
            await self._db.atlas_accounts.set_status(user_id, AtlasAccountStatus.EXPIRED, self._clock.now())
            raise AtlasSessionExpiredError("Не удалось расшифровать токен Atlasbus") from error
        try:
            tokens = await self._client.refresh_id_token(refresh_token)
        except AtlasSessionExpiredError:
            await self._db.atlas_accounts.set_status(user_id, AtlasAccountStatus.EXPIRED, self._clock.now())
            raise
        await self._db.atlas_accounts.update_tokens(
            user_id,
            refresh_token=self._cipher.encrypt(tokens.refresh_token),
            atlas_user_id=account.atlas_user_id,
            now=self._clock.now(),
        )
        return tokens.id_token
