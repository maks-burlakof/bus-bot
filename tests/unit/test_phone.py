from __future__ import annotations

import pytest

from bus_bot.domain.phone import normalize_belarus_phone, phone_digits


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("+375291234567", "+375291234567"),
        ("375291234567", "+375291234567"),
        ("80291234567", "+375291234567"),
        ("0291234567", "+375291234567"),
        ("291234567", "+375291234567"),
        (" +375 (29) 123-45-67 ", "+375291234567"),
        ("8 044 123 45 67", "+375441234567"),
        ("33 123-45-67", "+375331234567"),
        ("25-1234567", "+375251234567"),
    ],
)
def test_normalize_belarus_phone(raw: str, expected: str) -> None:
    assert normalize_belarus_phone(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["", "123", "+375171234567", "+375991234567", "8029123456", "3752912345678", "abc"],
)
def test_normalize_belarus_phone_rejects_non_mobile(raw: str) -> None:
    assert normalize_belarus_phone(raw) is None


def test_phone_digits() -> None:
    assert phone_digits("+375 (29) 123-45-67") == "375291234567"
