from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from bus_bot.ports.security import TokenCipherError


class FernetTokenCipher:
    def __init__(self, key: str) -> None:
        if not key:
            raise ValueError("ATLAS_TOKEN_KEY must not be empty")
        derived = base64.urlsafe_b64encode(hashlib.sha256(key.encode("utf-8")).digest())
        self._fernet = Fernet(derived)

    def encrypt(self, value: str) -> str:
        return self._fernet.encrypt(value.encode("utf-8")).decode("ascii")

    def decrypt(self, value: str) -> str:
        try:
            return self._fernet.decrypt(value.encode("ascii")).decode("utf-8")
        except InvalidToken as error:
            raise TokenCipherError("failed to decrypt atlas token") from error
