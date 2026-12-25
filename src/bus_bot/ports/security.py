from typing import Protocol


class TokenCipherError(Exception):
    pass


class TokenCipher(Protocol):
    def encrypt(self, value: str) -> str: ...

    def decrypt(self, value: str) -> str: ...
