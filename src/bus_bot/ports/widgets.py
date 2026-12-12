from __future__ import annotations

from enum import StrEnum


class WidgetDelivery(StrEnum):
    SENT = "sent"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"
