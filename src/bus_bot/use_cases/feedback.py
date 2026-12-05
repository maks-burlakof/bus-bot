from dataclasses import dataclass
from enum import StrEnum

from bus_bot.domain.models import FeedbackMessage, FeedbackStatus, User
from bus_bot.ports.clock import Clock
from bus_bot.ports.database import Database
from bus_bot.ports.notifier import Notifier


class FeedbackResult(StrEnum):
    SENT = "sent"
    FAILED = "failed"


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
        now = self._clock.now()
        feedback = await self._db.feedback.create(user.user_id, text, now)
        delivery = await self._notifier.send_feedback_to_admin(user, text)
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
