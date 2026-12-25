from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from bus_bot.drivers.telegram.helpers import (
    format_log_entry,
    format_logs_page,
    paginate_log_entries,
)
from bus_bot.use_cases.logs import (
    LogEntry,
    ReadLogsUseCase,
    normalize_log_level,
    parse_log_line,
)


def _entry(index: int, level: str = "info") -> LogEntry:
    return LogEntry(
        timestamp=datetime(2026, 12, 25, 20, index % 60, tzinfo=UTC),
        level=level,
        logger="bus_bot.bootstrap",
        event=f"event.{index}",
        fields={"index": index, "message": f"value {index}"},
    )


async def test_read_logs_filters_orders_and_handles_raw(tmp_path: Path) -> None:
    path = tmp_path / "bot.jsonl"
    records = [
        {"timestamp": "2026-12-25T10:00:00Z", "level": "info", "event": "event.info"},
        {"timestamp": "2026-12-25T10:01:00Z", "level": "warn", "event": "event.warn"},
        {"timestamp": "2026-12-25T10:02:00Z", "level": "error", "event": "event.error"},
        {"timestamp": "2026-12-25T10:03:00Z", "level": "critical", "event": "event.critical"},
    ]
    path.write_text(
        "\n".join([*(json.dumps(item) for item in records), "{broken"]) + "\n",
        encoding="utf-8",
    )
    use_case = ReadLogsUseCase(path)
    entries = await use_case()
    assert [entry.level for entry in entries[:2]] == ["raw", "critical"]
    assert [entry.event for entry in entries[2:]] == ["event.error", "event.warn", "event.info"]
    assert entries[0].raw == "{broken"
    assert entries[-1].level == "info"

    errors = await use_case("ERROR")
    assert [entry.event for entry in errors] == ["event.error"]
    warnings = await use_case("warning")
    assert [entry.event for entry in warnings] == ["event.warn"]
    fallback = await use_case("unknown")
    assert len(fallback) == len(entries)
    assert await ReadLogsUseCase(tmp_path / "missing.jsonl")() == []


def test_parse_and_normalize_log_levels() -> None:
    assert normalize_log_level("WARN") == "warning"
    assert normalize_log_level("fatal") == "critical"
    assert normalize_log_level("") == "info"
    assert parse_log_line("") is None
    entry = parse_log_line('{"level": "error", "event": "boom", "error": "bad", "exception": "Traceback"}')
    assert entry is not None
    assert entry.level == "error"
    assert entry.fields == {"error": "bad"}
    assert entry.exception == "Traceback"


def test_format_log_entry_and_pagination() -> None:
    entry = LogEntry(
        timestamp=datetime(2026, 12, 25, 20, 0, tzinfo=UTC),
        level="error",
        logger="bus_bot.bootstrap",
        event="job.failed",
        fields={
            "error": "Boom",
            "status": 503,
            "alpha": "<x>",
            "duration_ms": 1200,
            "extra": "a" * 200,
        },
        exception='Traceback\nFile "<x>"\nValueError: boom',
    )
    text = format_log_entry(entry, timezone=ZoneInfo("Europe/Minsk"))
    assert "⛔" in text
    assert "ERROR" in text
    assert "23:00:00" in text
    assert "bootstrap" in text
    assert "job.failed" in text
    assert "<code>error=Boom</code>" in text
    assert "<code>alpha=&lt;x&gt;</code>" in text
    assert "<pre>Traceback" in text
    assert "…" in text

    raw = LogEntry(timestamp=None, level="raw", logger="", event="", fields={}, raw="plain line")
    assert "RAW" in format_log_entry(raw, timezone=ZoneInfo("Europe/Minsk"))
    assert "plain line" in format_log_entry(raw, timezone=ZoneInfo("Europe/Minsk"))

    pages = paginate_log_entries(
        [_entry(index) for index in range(5)],
        timezone=ZoneInfo("Europe/Minsk"),
        per_page=2,
    )
    assert len(pages) == 3
    assert "event.0" in pages[0]
    assert "event.4" in pages[2]
    assert paginate_log_entries([], timezone=ZoneInfo("Europe/Minsk")) == [""]
    assert "Записей нет" in format_logs_page(
        "",
        level="error",
        page=0,
        total_pages=1,
        total_entries=0,
    )
    page_text = format_logs_page(
        pages[0],
        level="all",
        page=0,
        total_pages=3,
        total_entries=5,
    )
    assert "все уровни" in page_text
    assert "стр. 1/3" in page_text
    assert "Записей: 5" in page_text
