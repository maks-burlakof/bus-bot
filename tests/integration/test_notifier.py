from __future__ import annotations

import random
from datetime import date, datetime, time
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import structlog
from aiogram.exceptions import TelegramAPIError

from bus_bot.adapters.telegram.notifier import AiogramNotifier
from bus_bot.domain.models import AutoBookOrder, AutoBookOrderStatus, TrackedRide, TrackStatus, User, UserRole
from bus_bot.drivers.telegram.texts import MessageCatalog

NOW = datetime(2026, 12, 5, tzinfo=ZoneInfo("UTC"))


class FakeBot:
    def __init__(self, fail: bool = False, fail_edit: bool = False) -> None:
        self.fail = fail
        self.fail_edit = fail_edit
        self.messages: list[tuple[int, str, dict[str, object]]] = []
        self.edits: list[tuple[int, int, str, dict[str, object]]] = []
        self._next_message_id = 100

    async def send_message(self, chat_id: int, text: str, **kwargs: object) -> object:
        if self.fail:
            raise TelegramAPIError(None, "boom")
        self._next_message_id += 1
        self.messages.append((chat_id, text, kwargs))
        return SimpleNamespace(message_id=self._next_message_id)

    async def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        **kwargs: object,
    ) -> bool:
        if self.fail_edit:
            raise TelegramAPIError(None, "boom")
        self.edits.append((chat_id, message_id, text, kwargs))
        return True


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


def _order() -> AutoBookOrder:
    return AutoBookOrder(
        id=7,
        user_id=1001,
        track_id=1,
        atlas_order_id="atlas-order-1",
        ride_id="ride-1",
        status=AutoBookOrderStatus.BOOKED,
        city_from="Витебск",
        city_to="Минск",
        travel_date=date(2026, 12, 10),
        departure_time=time(4, 30),
        passenger_name="Максим Бурлаков",
        pickup_stop="ЖД Вокзал",
        discharge_stop="Автовокзал",
        price=13,
        ticket_number="ims4:123",
        error=None,
        created_at=NOW,
        updated_at=NOW,
    )


async def test_notifier_auto_book_progress_and_result() -> None:
    bot = FakeBot()
    notifier = AiogramNotifier(
        bot,
        MessageCatalog(random.Random(0)),
        admin_chat_id=999,
        logger=structlog.get_logger("test"),
    )
    user = _user()
    track = _track()

    progress = await notifier.send_auto_book_progress(user, track, 0)
    assert progress.ok is True
    assert progress.message_id is not None
    assert len(bot.messages) == 1
    progress_text = bot.messages[0][1]
    assert "Бронирую билет" in progress_text
    assert "Бот не завис" in progress_text
    assert "Начал только что" in progress_text

    updated = await notifier.update_auto_book_progress(user, progress.message_id, track, 125)
    assert updated.ok is True
    assert len(bot.edits) == 1
    assert bot.edits[0][0] == user.chat_id
    assert bot.edits[0][1] == progress.message_id
    assert "Прошло: 2 мин 5 сек" in bot.edits[0][2]
    assert "дольше обычного" in bot.edits[0][2]

    failed = await notifier.send_auto_book_failure(
        user,
        track,
        "boom",
        message_id=progress.message_id,
    )
    assert failed.ok is True
    assert len(bot.messages) == 1
    assert len(bot.edits) == 2
    assert "Не удалось автоматически забронировать" in bot.edits[1][2]
    assert "boom" in bot.edits[1][2]


async def test_notifier_auto_book_success_edit_and_fallback() -> None:
    bot = FakeBot()
    notifier = AiogramNotifier(
        bot,
        MessageCatalog(random.Random(0)),
        admin_chat_id=999,
        logger=structlog.get_logger("test"),
    )
    user = _user()
    progress = await notifier.send_auto_book_progress(user, _track(), 0)
    assert progress.message_id is not None

    result = await notifier.send_auto_book_success(
        user,
        _order(),
        "https://atlasbus.by/order/1",
        message_id=progress.message_id,
    )
    assert result.ok is True
    assert len(bot.messages) == 1
    assert len(bot.edits) == 1
    assert "Билет забронирован автоматически" in bot.edits[0][2]
    assert bot.edits[0][3]["reply_markup"] is not None

    fallback_bot = FakeBot(fail_edit=True)
    fallback = AiogramNotifier(
        fallback_bot,
        MessageCatalog(random.Random(0)),
        admin_chat_id=999,
        logger=structlog.get_logger("test"),
    )
    sent = await fallback.send_auto_book_success(
        user,
        _order(),
        "https://atlasbus.by/order/1",
        message_id=42,
    )
    assert sent.ok is True
    assert len(fallback_bot.messages) == 1
    assert "Билет забронирован автоматически" in fallback_bot.messages[0][1]


async def test_notifier_retry_and_cutoff_messages() -> None:
    bot = FakeBot()
    notifier = AiogramNotifier(
        bot,
        MessageCatalog(random.Random(0)),
        admin_chat_id=999,
        logger=structlog.get_logger("test"),
    )
    user = _user()
    track = _track()

    retry = await notifier.send_seats_available(user, track, "https://ticket", auto_book=True, retry=True)
    assert retry.ok is True
    assert "снова появилось" in bot.messages[-1][1]
    assert "пробую забронировать" in bot.messages[-1][1]

    cutoff = await notifier.send_auto_book_disabled_before_departure(user, track)
    assert cutoff.ok is True
    assert "Отслеживание всё ещё включено" in bot.messages[-1][1]
    assert "Автобронирование выключено ботом" in bot.messages[-1][1]
    markup = bot.messages[-1][2]["reply_markup"]
    assert markup is not None

    found = await notifier.send_seats_available(user, track, "https://ticket")
    assert found.ok is True
    found_markup = bot.messages[-1][2]["reply_markup"]
    assert found_markup is not None
    assert any(button.text == "🔄 Вернуть в отслеживание" for row in found_markup.inline_keyboard for button in row)
