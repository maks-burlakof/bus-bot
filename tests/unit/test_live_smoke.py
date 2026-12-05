from __future__ import annotations

from dataclasses import dataclass

from bus_bot.tools.live_smoke import _wait_for_text


@dataclass
class FakeMessage:
    id: int
    text: str | None
    out: bool = False


class FakeClient:
    def __init__(self, messages: list[FakeMessage]) -> None:
        self._messages = messages

    async def get_messages(self, bot: str, limit: int) -> list[FakeMessage]:
        return self._messages


async def test_wait_for_text_skips_messages_without_expected_text() -> None:
    client = FakeClient(
        [
            FakeMessage(1, "old"),
            FakeMessage(2, "#info Test used an invite code"),
            FakeMessage(3, "Код верный! Поздравляю с успешной регистрацией!"),
        ]
    )

    message = await _wait_for_text(client, "bot", last_id=1, contains="регистрац")

    assert message.id == 3


async def test_wait_for_text_returns_first_new_message_without_filter() -> None:
    client = FakeClient([FakeMessage(1, "old"), FakeMessage(2, "#info Test")])

    message = await _wait_for_text(client, "bot", last_id=1)

    assert message.id == 2
