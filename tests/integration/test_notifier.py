from __future__ import annotations

import random
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import structlog
from aiogram.exceptions import TelegramAPIError

from bus_bot.adapters.telegram.notifier import AiogramNotifier
from bus_bot.domain.models import TrackedRide, TrackStatus, User, UserRole
from bus_bot.drivers.telegram.texts import MessageCatalog

NOW = datetime(2026, 12, 5, tzinfo=ZoneInfo("UTC"))


class FakeBot:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.messages: list[tuple[int, str, dict[str, object]]] = []

    async def send_message(self, chat_id: int, text: str, **kwargs: object) -> None:
        if self.fail:
            raise TelegramAPIError(None, "boom")
        self.messages.append((chat_id, text, kwargs))


def _user() -> User:
    return User(
        user_id=1001,
        chat_id=1001,
        username="tester",
        first_name="Test",
        last_name="User",
        language_code="ru",
        is_active=True,
        role=UserRole.USER,
        timezone="Europe/Minsk",
        created_at=NOW,
        updated_at=NOW,
        last_seen_at=NOW,
    )


def _track() -> TrackedRide:
    return TrackedRide(
        id=1,
        user_id=1001,
        travel_date=date(2026, 12, 10),
        city_from="Витебск",
        city_to="Минск",
        departure_time=time(4, 30),
        status=TrackStatus.ACTIVE,
        checks_count=0,
        last_checked_at=None,
        last_free_seats=None,
        last_price=None,
        created_at=NOW,
        updated_at=NOW,
        found_at=None,
    )


async def test_notifier_success() -> None:
    bot = FakeBot()
    notifier = AiogramNotifier(
        bot,
        MessageCatalog(random.Random(0)),
        admin_chat_id=999,
        logger=structlog.get_logger("test"),
    )
    user = _user()
    track = _track()
    assert (await notifier.send_notify_available(user, track.travel_date)).ok
    assert (await notifier.send_seats_available(user, track, "https://ticket")).ok
    assert (await notifier.send_announcement(user, "Hello")).ok
    assert (await notifier.send_feedback_to_admin(user, "Feedback")).ok
    assert (await notifier.send_admin_message("#error")).ok
    assert len(bot.messages) == 5
    assert bot.messages[-1][0] == 999
    assert "Витебск → Минск" in bot.messages[1][1]
    assert bot.messages[3][1] == "#info:Test User\nFeedback"
    assert "намяукал" not in bot.messages[3][1]


async def test_notifier_failure() -> None:
    notifier = AiogramNotifier(
        FakeBot(fail=True),
        MessageCatalog(random.Random(0)),
        admin_chat_id=999,
        logger=structlog.get_logger("test"),
    )
    result = await notifier.send_notify_available(_user(), date(2026, 12, 10))
    assert result.ok is False
    assert result.error
