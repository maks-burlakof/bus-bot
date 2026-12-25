from dataclasses import dataclass
from enum import StrEnum

from bus_bot.domain.constants import MAX_FEEDBACK_LENGTH
from bus_bot.domain.models import FeedbackMessage, FeedbackStatus, User
from bus_bot.ports.clock import Clock
from bus_bot.ports.database import Database
from bus_bot.ports.notifier import Notifier


class FeedbackResult(StrEnum):
    SENT = "sent"
    FAILED = "failed"


class FeedbackValidation(StrEnum):
    OK = "ok"
    EMPTY = "empty"
    TOO_LONG = "too_long"


def validate_feedback_text(text: str) -> tuple[FeedbackValidation, str]:
    normalized = text.strip()
    if not normalized:
        return FeedbackValidation.EMPTY, ""
    if len(normalized) > MAX_FEEDBACK_LENGTH:
        return FeedbackValidation.TOO_LONG, normalized
    return FeedbackValidation.OK, normalized


@dataclass(frozen=True, slots=True)
class FeedbackOutcome:
    result: FeedbackResult
    feedback: FeedbackMessage


class SubmitFeedbackUseCase:
    def __init__(self, db: Database, clock: Clock, notifier: Notifier) -> None:
        self._db = db
        self._clock = clock
        self._notifier = notifier

    async def __call__(self, user: User, text: str) -> FeedbackOutcome:
        validation, normalized = validate_feedback_text(text)
        if validation is not FeedbackValidation.OK:
            raise ValueError("Invalid feedback message")
        now = self._clock.now()
        feedback = await self._db.feedback.create(user.user_id, normalized, now)
        delivery = await self._notifier.send_feedback_to_admin(user, normalized)
        status = FeedbackStatus.SENT if delivery.ok else FeedbackStatus.FAILED
        await self._db.feedback.update_status(feedback.id, status, self._clock.now())
        return FeedbackOutcome(
            result=FeedbackResult.SENT if delivery.ok else FeedbackResult.FAILED,
            feedback=FeedbackMessage(
                id=feedback.id,
                user_id=feedback.user_id,
                text=feedback.text,
                status=status,
                created_at=feedback.created_at,
                forwarded_at=now if delivery.ok else None,
            ),
        )
