from dataclasses import dataclass

from bus_bot.domain.models import Announcement
from bus_bot.ports.clock import Clock
from bus_bot.ports.database import Database
from bus_bot.ports.notifier import Notifier


@dataclass(frozen=True, slots=True)
class AnnouncementOutcome:
    announcement: Announcement
    sent: int
    failed: int


class SendAnnouncementUseCase:
    def __init__(self, db: Database, clock: Clock, notifier: Notifier) -> None:
        self._db = db
        self._clock = clock
        self._notifier = notifier

    async def __call__(self, text: str, created_by: int | None) -> AnnouncementOutcome:
        announcement = await self._db.announcements.create(text, created_by, self._clock.now())
        users = await self._db.users.list_active()
        sent = 0
        failed = 0
        for user in users:
            delivery = await self._notifier.send_announcement(user, text)
            if delivery.ok:
                sent += 1
            else:
                failed += 1
        await self._db.announcements.update_counts(announcement.id, sent, failed)
        return AnnouncementOutcome(
            announcement=Announcement(
                id=announcement.id,
                text=announcement.text,
                created_by=announcement.created_by,
                created_at=announcement.created_at,
                sent_count=sent,
                failed_count=failed,
            ),
            sent=sent,
            failed=failed,
        )
