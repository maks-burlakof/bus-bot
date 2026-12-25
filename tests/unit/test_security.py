from __future__ import annotations

import pytest

from bus_bot.adapters.security import FernetTokenCipher
from bus_bot.ports.security import TokenCipherError


def test_token_cipher_roundtrip() -> None:
    cipher = FernetTokenCipher("test-secret")
    encrypted = cipher.encrypt("refresh-token-value")
    assert encrypted != "refresh-token-value"
    assert cipher.decrypt(encrypted) == "refresh-token-value"


def test_token_cipher_rejects_wrong_key() -> None:
    encrypted = FernetTokenCipher("first").encrypt("value")
    with pytest.raises(TokenCipherError):
        FernetTokenCipher("second").decrypt(encrypted)


def test_token_cipher_requires_key() -> None:
    with pytest.raises(ValueError):
        FernetTokenCipher("")
