from __future__ import annotations

import pytest

from bus_bot.domain.plural import plural


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1, "место"),
        (2, "места"),
        (5, "мест"),
        (11, "мест"),
        (21, "место"),
        (22, "места"),
        (25, "мест"),
        (101, "место"),
    ],
)
def test_plural(value: int, expected: str) -> None:
    assert plural(value, "место,места,мест") == expected
