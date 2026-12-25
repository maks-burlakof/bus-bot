from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from bus_bot.tools.logs import parse_json_record, parse_timestamp

LOG_LEVELS = ("all", "debug", "info", "warning", "error", "critical")
LOG_LEVEL_ALIASES = {"warn": "warning", "err": "error", "fatal": "critical"}
LOG_RESERVED_FIELDS = {"timestamp", "level", "logger", "event", "exception"}


@dataclass(frozen=True, slots=True)
class LogEntry:
    timestamp: datetime | None
    level: str
    logger: str
    event: str
    fields: dict[str, Any]
    exception: str | None = None
    raw: str | None = None


def normalize_log_level(value: str) -> str:
    lowered = value.strip().casefold()
    if not lowered:
        return "info"
    return LOG_LEVEL_ALIASES.get(lowered, lowered)


def parse_log_line(line: str) -> LogEntry | None:
    stripped = line.strip()
    if not stripped:
        return None
    payload = parse_json_record(stripped)
    if payload is None:
        return LogEntry(
            timestamp=None,
            level="raw",
            logger="",
            event="",
            fields={},
            raw=stripped,
        )
    fields = {str(key): value for key, value in payload.items() if key not in LOG_RESERVED_FIELDS}
    exception = payload.get("exception")
    return LogEntry(
        timestamp=parse_timestamp(payload.get("timestamp")),
        level=normalize_log_level(str(payload.get("level", "info"))),
        logger=str(payload.get("logger", "") or ""),
        event=str(payload.get("event", "") or ""),
        fields=fields,
        exception=str(exception) if exception not in (None, "") else None,
    )


class ReadLogsUseCase:
    def __init__(self, path: Path, *, max_lines: int = 2000) -> None:
        self._path = path
        self._max_lines = max_lines

    async def __call__(self, level: str = "all") -> list[LogEntry]:
        normalized = normalize_log_level(level)
        if normalized not in LOG_LEVELS:
            normalized = "all"
        lines = await asyncio.to_thread(self._read_lines)
        entries: list[LogEntry] = []
        for line in lines:
            entry = parse_log_line(line)
            if entry is not None:
                entries.append(entry)
        entries.reverse()
        if normalized != "all":
            entries = [entry for entry in entries if entry.level == normalized]
        return entries

    def _read_lines(self) -> list[str]:
        try:
            with self._path.open("r", encoding="utf-8", errors="replace") as handle:
                return [line.rstrip("\r\n") for line in deque(handle, maxlen=self._max_lines) if line.strip()]
        except OSError:
            return []
