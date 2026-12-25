from __future__ import annotations

import json
from pathlib import Path
from zoneinfo import ZoneInfo

from bus_bot.tools.logs import (
    BOLD,
    RED,
    Palette,
    Renderer,
    _run_file,
    _truncate_value,
    build_parser,
    display_width,
    event_style,
    ordered_field_keys,
    parse_json_record,
    parse_timestamp,
    strip_compose_prefix,
    truncate,
    value_style,
)


def _renderer(*, color: bool = False, min_level: str = "debug", width: int = 130) -> Renderer:
    return Renderer(
        palette=Palette(enabled=color),
        timezone=ZoneInfo("UTC"),
        min_level=min_level,
        width=width,
        max_value=40,
    )


def test_parser_follow_enabled_by_default() -> None:
    parser = build_parser()
    assert parser.parse_args([]).follow is True
    assert parser.parse_args(["-f"]).follow is True
    assert parser.parse_args(["--no-follow"]).follow is False


def test_parse_json_record() -> None:
    payload = {"event": "bot.connected", "level": "info"}
    assert parse_json_record(json.dumps(payload)) == payload
    assert parse_json_record("plain line") is None
    assert parse_json_record("{broken") is None
    assert parse_json_record("[1, 2]") is None


def test_strip_compose_prefix() -> None:
    container, line = strip_compose_prefix('bot-1  | {"event": "x"}')
    assert container == "bot-1"
    assert line == '{"event": "x"}'
    assert strip_compose_prefix('{"event": "x"}') == (None, '{"event": "x"}')


def test_parse_timestamp() -> None:
    parsed = parse_timestamp("2026-12-25T20:36:00.541946Z")
    assert parsed is not None
    assert parsed.utcoffset() is not None
    assert parsed.utcoffset().total_seconds() == 0
    assert parse_timestamp("not-a-timestamp") is None
    assert parse_timestamp(None) is None


def test_ordered_field_keys_prioritizes_important_fields() -> None:
    payload = {
        "timestamp": "2026-12-25T20:36:00Z",
        "level": "error",
        "logger": "bus_bot.bootstrap",
        "event": "job.failed",
        "zeta": 1,
        "alpha": 2,
        "error": "Boom",
        "status": 500,
    }
    assert ordered_field_keys(payload) == ["error", "status", "alpha", "zeta"]


def test_highlights() -> None:
    assert RED in value_style("error", "Boom")
    assert BOLD in event_style("error", "job.failed")
    assert value_style("status", 503) != ()
    assert value_style("status", 200) != ()
    assert value_style("duration_ms", 6500) != ()
    assert value_style("duration_ms", 50) == ()
    assert value_style("booked", 1) != ()
    assert value_style("booked", 0) == ()
    assert event_style("info", "autobook.booked") != ()


def test_display_width_and_truncate() -> None:
    assert display_width("привет") == 6
    assert display_width("a\x1b[31mb\x1b[0m") == 2
    assert truncate("abcdef", 4) == "abc…"
    assert _truncate_value("x" * 300, 50).endswith("… (+250 chars)")


def test_renderer_formats_columns_and_highlights(capsys) -> None:
    record = {
        "timestamp": "2026-12-25T20:38:00Z",
        "level": "error",
        "logger": "bus_bot.bootstrap",
        "event": "job.failed",
        "error": "ValueError",
        "status": 503,
        "duration_ms": 6500,
        "exception": 'Traceback (most recent call last):\n  File "x.py", line 1\nValueError: boom',
    }
    renderer = _renderer(color=True)
    renderer.render_line("bot-1  | " + json.dumps(record))
    output = capsys.readouterr().out
    assert "TIME" in output
    assert "LEVEL" in output
    assert "LOGGER" in output
    assert "EVENT" in output
    assert "DETAILS" in output
    assert "20:38:00" in output
    assert "ERROR" in output
    assert "bootstrap" in output
    assert "job.failed" in output
    assert "error=" in output
    assert "ValueError" in output
    assert "Traceback" in output
    assert "\x1b[" in output


def test_renderer_no_color_filters_levels_and_raw_lines(capsys) -> None:
    renderer = _renderer(min_level="warning", width=120)
    renderer.render_line(json.dumps({"timestamp": "2026-12-25T20:38:00Z", "level": "info", "event": "hidden"}))
    renderer.render_line(
        json.dumps(
            {
                "timestamp": "2026-12-25T20:39:00Z",
                "level": "warning",
                "logger": "bus_bot.provider",
                "event": "provider.request_failed",
            }
        )
    )
    renderer.render_line("plain line")
    output = capsys.readouterr().out
    assert "hidden" not in output
    assert "provider.request_failed" in output
    assert "plain line" in output
    assert "\x1b[" not in output


def test_run_file_no_follow_tail(tmp_path: Path, capsys) -> None:
    path = tmp_path / "app.log"
    lines = [
        json.dumps(
            {
                "timestamp": "2026-12-25T20:38:00Z",
                "level": "info",
                "logger": "bus_bot.test",
                "event": f"event.{index}",
            }
        )
        for index in range(3)
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    renderer = _renderer(width=120)
    code = _run_file(path, renderer, follow=False, tail=2)
    output = capsys.readouterr().out
    assert code == 0
    assert "event.0" not in output
    assert "event.1" in output
    assert "event.2" in output
