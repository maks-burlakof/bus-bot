from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

RESET = "\033[0m"
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
COMPOSE_PREFIX_RE = re.compile(r"^(?P<container>[A-Za-z0-9][A-Za-z0-9_.-]*)\s+\|\s?(?P<line>.*)$")

BOLD = "1"
DIM = "2"
RED = "31"
GREEN = "32"
YELLOW = "33"
MAGENTA = "35"
CYAN = "36"
WHITE = "97"
RED_BACKGROUND = "41"

LEVELS = ("debug", "info", "warning", "error", "critical")
LEVEL_RANK = {name: rank for rank, name in enumerate(LEVELS)}
LEVEL_STYLES: dict[str, tuple[str, ...]] = {
    "debug": (DIM,),
    "info": (GREEN,),
    "warning": (BOLD, YELLOW),
    "error": (BOLD, RED),
    "critical": (BOLD, WHITE, RED_BACKGROUND),
}

TIME_WIDTH = 8
LEVEL_WIDTH = 8
SEPARATOR = " │ "
SEPARATOR_WIDTH = 3
DEFAULT_WIDTH = 160
DEFAULT_MAX_VALUE = 200
MAX_LEVEL_RANK_DEFAULT = 1

RESERVED_KEYS = {"timestamp", "level", "logger", "event", "exception"}
PRIORITY_KEYS = (
    "error",
    "status",
    "method",
    "url",
    "user_id",
    "chat_id",
    "travel_date",
    "order_id",
    "duration_ms",
    "detail",
    "params",
    "body",
)

FAILURE_EVENT_MARKERS = ("fail", "error", "exception", "timeout", "denied", "invalid", "expired")
HIGHLIGHT_EVENTS = {
    "bot.connected",
    "bot.stopped",
    "database.backup_created",
    "database.migrated",
    "scheduler.started",
    "scheduler.stopped",
}
RAW_ERROR_MARKERS = ("traceback", "error", "exception", "critical", "fatal")


@dataclass(frozen=True)
class Span:
    text: str
    style: tuple[str, ...] = ()


Token = list[Span]


@dataclass(frozen=True)
class Palette:
    enabled: bool = True

    def paint(self, text: str, *styles: str) -> str:
        if not self.enabled or not styles or not text:
            return text
        codes = "".join(f"\033[{style}m" for style in styles)
        return f"{codes}{text}{RESET}"


def _char_width(character: str) -> int:
    if unicodedata.combining(character):
        return 0
    if unicodedata.east_asian_width(character) in {"W", "F"}:
        return 2
    return 1


def display_width(text: str) -> int:
    visible = ANSI_RE.sub("", text)
    return sum(_char_width(character) for character in visible)


def truncate(text: str, width: int, ellipsis: str = "…") -> str:
    if width <= 0:
        return ""
    if display_width(text) <= width:
        return text
    if width <= display_width(ellipsis):
        return ellipsis[:width]
    budget = width - display_width(ellipsis)
    pieces: list[str] = []
    used = 0
    for character in text:
        char_width = _char_width(character)
        if used + char_width > budget:
            break
        pieces.append(character)
        used += char_width
    return "".join(pieces) + ellipsis


def pad(text: str, width: int) -> str:
    return text + " " * max(0, width - display_width(text))


def strip_compose_prefix(line: str) -> tuple[str | None, str]:
    match = COMPOSE_PREFIX_RE.match(line)
    if match is None:
        return None, line
    return match.group("container"), match.group("line")


def parse_json_record(line: str) -> dict[str, Any] | None:
    stripped = line.strip()
    if not stripped.startswith("{"):
        return None
    try:
        payload = json.loads(stripped)
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    return payload


def parse_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _short_logger(name: str) -> str:
    if name.startswith("bus_bot."):
        return name[len("bus_bot.") :]
    return name


def _level_rank(level: str) -> int:
    return LEVEL_RANK.get(level.casefold(), MAX_LEVEL_RANK_DEFAULT)


def event_style(level: str, event: str) -> tuple[str, ...]:
    lowered = event.casefold()
    if level in {"error", "critical"} or any(marker in lowered for marker in FAILURE_EVENT_MARKERS):
        return (BOLD, RED)
    if level == "warning":
        return (BOLD, YELLOW)
    if lowered.startswith("autobook."):
        return (BOLD, MAGENTA)
    if lowered in HIGHLIGHT_EVENTS:
        return (BOLD, GREEN)
    return (BOLD, CYAN)


def _format_value(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, str):
        if value == "":
            return '""'
        if any(character.isspace() for character in value) or any(marker in value for marker in ("=", '"')):
            return json.dumps(value, ensure_ascii=False)
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _truncate_value(text: str, limit: int) -> str:
    if display_width(text) <= limit:
        return text
    clipped = truncate(text, limit, ellipsis="")
    removed = max(0, len(text) - len(clipped))
    return f"{clipped}… (+{removed} chars)"


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    return None


def value_style(key: str, value: Any) -> tuple[str, ...]:
    lowered = key.casefold()
    if lowered == "error" and value not in (None, ""):
        return (BOLD, RED)
    if lowered == "status":
        number = _number(value)
        if number is not None:
            if number >= 500:
                return (BOLD, RED)
            if number >= 400:
                return (BOLD, YELLOW)
            if 200 <= number < 300:
                return (GREEN,)
            if 300 <= number < 400:
                return (CYAN,)
    if lowered.endswith("duration_ms") or lowered == "duration":
        number = _number(value)
        if number is not None:
            if number >= 5000:
                return (BOLD, RED)
            if number >= 1000:
                return (BOLD, YELLOW)
    if lowered == "failed" or lowered.endswith("_failed"):
        number = _number(value)
        if number is not None and number > 0:
            return (BOLD, RED)
        if isinstance(value, bool) and value:
            return (BOLD, RED)
    if lowered in {"booked", "sent", "notified"}:
        number = _number(value)
        if number is not None and number > 0:
            return (BOLD, GREEN)
    if lowered in {"url", "method", "path"}:
        return (CYAN,)
    return ()


def ordered_field_keys(payload: dict[str, Any]) -> list[str]:
    keys = [key for key in payload if key not in RESERVED_KEYS]
    priority = [key for key in PRIORITY_KEYS if key in payload]
    rest = sorted(key for key in keys if key not in priority)
    return [*priority, *rest]


def _token_width(token: Token) -> int:
    return sum(display_width(span.text) for span in token)


def _split_token(token: Token, width: int) -> list[Token]:
    width = max(1, width)
    if _token_width(token) <= width:
        return [token]
    chunks: list[Token] = []
    current: Token = []
    used = 0
    for span in token:
        buffer = ""
        for character in span.text:
            char_width = _char_width(character)
            if used + char_width > width and (buffer or current):
                if buffer:
                    current.append(Span(buffer, span.style))
                    buffer = ""
                chunks.append(current)
                current = []
                used = 0
            buffer += character
            used += char_width
        if buffer:
            current.append(Span(buffer, span.style))
    if current:
        chunks.append(current)
    return chunks or [token]


def wrap_tokens(tokens: list[Token], width: int) -> list[Token]:
    width = max(1, width)
    lines: list[Token] = []
    current: Token = []
    used = 0
    for token in tokens:
        if not token or _token_width(token) == 0:
            continue
        for chunk in _split_token(token, width):
            chunk_width = _token_width(chunk)
            if current and used + 1 + chunk_width > width:
                lines.append(current)
                current = []
                used = 0
            if current:
                current.append(Span(" "))
                used += 1
            current.extend(chunk)
            used += chunk_width
    if current or not lines:
        lines.append(current)
    return lines


def _wrap_plain(text: str, width: int, style: tuple[str, ...]) -> list[Token]:
    lines: list[Token] = []
    for source_line in text.splitlines():
        if not source_line:
            lines.append([Span("", style)])
            continue
        lines.extend(_split_token([Span(source_line, style)], max(1, width)))
    return lines or [[Span("", style)]]


@dataclass
class Renderer:
    palette: Palette
    timezone: ZoneInfo
    min_level: str
    width: int
    max_value: int | None
    logger_width: int = 0
    event_width: int = 0
    details_width: int = 0
    _last_date: str | None = None
    _header_printed: bool = False

    def __post_init__(self) -> None:
        self._compute_widths()

    def _compute_widths(self) -> None:
        if self.width >= 150:
            logger_width, event_width = 32, 30
        elif self.width >= 120:
            logger_width, event_width = 26, 26
        elif self.width >= 100:
            logger_width, event_width = 20, 22
        else:
            logger_width, event_width = 14, 16
        fixed = TIME_WIDTH + LEVEL_WIDTH + 4 * SEPARATOR_WIDTH
        details_width = self.width - fixed - logger_width - event_width
        if details_width < 24:
            deficit = 24 - details_width
            shrink_logger = min(max(0, logger_width - 10), (deficit + 1) // 2)
            logger_width -= shrink_logger
            deficit -= shrink_logger
            shrink_event = min(max(0, event_width - 12), deficit)
            event_width -= shrink_event
            details_width = self.width - fixed - logger_width - event_width
        self.logger_width = max(10, logger_width)
        self.event_width = max(12, event_width)
        self.details_width = max(16, details_width)

    def _write(self, text: str) -> None:
        sys.stdout.write(text)
        sys.stdout.flush()

    def _join(self, columns: list[str]) -> str:
        separator = self.palette.paint(SEPARATOR, DIM)
        return separator.join(columns)

    def _column(self, text: str, width: int, *styles: str) -> str:
        clipped = truncate(text, width)
        painted = self.palette.paint(clipped, *styles)
        return painted + " " * max(0, width - display_width(clipped))

    def _detail_text(self, spans: Token) -> str:
        return "".join(self.palette.paint(span.text, *span.style) for span in spans)

    def print_header(self) -> None:
        if self._header_printed:
            return
        self._header_printed = True
        columns = [
            self.palette.paint(pad("TIME", TIME_WIDTH), BOLD, CYAN),
            self.palette.paint(pad("LEVEL", LEVEL_WIDTH), BOLD, CYAN),
            self.palette.paint(pad("LOGGER", self.logger_width), BOLD, CYAN),
            self.palette.paint(pad("EVENT", self.event_width), BOLD, CYAN),
            self.palette.paint("DETAILS", BOLD, CYAN),
        ]
        header = self._join(columns)
        parts = [
            "─" * TIME_WIDTH,
            "─" * LEVEL_WIDTH,
            "─" * self.logger_width,
            "─" * self.event_width,
            "─" * self.details_width,
        ]
        rule = self.palette.paint("─┼─".join(parts), DIM)
        self._write(f"{header}\n{rule}\n")

    def _ensure_date(self, date_text: str | None) -> None:
        if date_text is None or date_text == self._last_date:
            return
        self._last_date = date_text
        label = f" {date_text} "
        if self.width > len(label):
            side = (self.width - len(label)) // 2
            rule = "─" * side + label + "─" * (self.width - len(label) - side)
        else:
            rule = label
        self._write(self.palette.paint(rule, DIM, CYAN) + "\n")

    def _field_tokens(self, payload: dict[str, Any]) -> list[Token]:
        tokens: list[Token] = []
        for key in ordered_field_keys(payload):
            value = payload[key]
            text = _format_value(value)
            if self.max_value is not None:
                text = _truncate_value(text, self.max_value)
            tokens.append([Span(f"{key}=", (DIM,)), Span(text, value_style(key, value))])
        return tokens

    def render_line(self, raw: str) -> None:
        self.print_header()
        _, line = strip_compose_prefix(raw.rstrip("\r\n"))
        if not line:
            return
        payload = parse_json_record(line)
        if payload is None:
            self._render_raw(line)
            return
        level = str(payload.get("level", "info")).casefold()
        if _level_rank(level) < _level_rank(self.min_level):
            return
        timestamp = parse_timestamp(payload.get("timestamp"))
        time_text = ""
        if timestamp is not None:
            local = timestamp.astimezone(self.timezone)
            time_text = local.strftime("%H:%M:%S")
            self._ensure_date(local.strftime("%Y-%m-%d"))
        event = str(payload.get("event", ""))
        logger_name = _short_logger(str(payload.get("logger", "")))
        exception_value = payload.get("exception")
        exception_text = str(exception_value) if exception_value not in (None, "") else None
        tokens = self._field_tokens(payload)
        detail_lines = wrap_tokens(tokens, self.details_width) if tokens else []
        if not detail_lines and exception_text is None:
            detail_lines = [[Span("-", (DIM,))]]
        self._write_record(time_text, level, logger_name, event, detail_lines, exception_text)

    def _write_record(
        self,
        time_text: str,
        level: str,
        logger_name: str,
        event: str,
        detail_lines: list[Token],
        exception_text: str | None,
    ) -> None:
        first_cols = [
            self._column(time_text, TIME_WIDTH, DIM),
            self._column(level.upper(), LEVEL_WIDTH, *LEVEL_STYLES.get(level, (BOLD,))),
            self._column(logger_name, self.logger_width, DIM),
            self._column(event, self.event_width, *event_style(level, event)),
        ]
        blank_cols = [
            " " * TIME_WIDTH,
            " " * LEVEL_WIDTH,
            " " * self.logger_width,
            " " * self.event_width,
        ]
        rows: list[str] = []
        if not detail_lines:
            detail_lines = [[]]
        for index, spans in enumerate(detail_lines):
            columns = [*(first_cols if index == 0 else blank_cols), self._detail_text(spans)]
            rows.append(self._join(columns))
        if exception_text is not None:
            for spans in _wrap_plain(exception_text, self.details_width, (RED,)):
                rows.append(self._join([*blank_cols, self._detail_text(spans)]))
        self._write("\n".join(rows) + "\n")

    def _render_raw(self, line: str) -> None:
        lowered = line.casefold()
        styles: tuple[str, ...]
        if any(marker in lowered for marker in RAW_ERROR_MARKERS):
            label, styles = "ERR", (BOLD, RED)
        elif "warning" in lowered or "warn" in lowered:
            label, styles = "WARN", (BOLD, YELLOW)
        else:
            label, styles = "RAW", (DIM,)
        blank_cols = [
            " " * TIME_WIDTH,
            " " * LEVEL_WIDTH,
            " " * self.logger_width,
            " " * self.event_width,
        ]
        first_cols = [
            " " * TIME_WIDTH,
            self._column(label, LEVEL_WIDTH, *styles),
            " " * self.logger_width,
            " " * self.event_width,
        ]
        rows: list[str] = []
        for index, spans in enumerate(_wrap_plain(line, self.details_width, styles)):
            columns = [*(first_cols if index == 0 else blank_cols), self._detail_text(spans)]
            rows.append(self._join(columns))
        self._write("\n".join(rows) + "\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="logs",
        description="Pretty-print Bus Bot JSON logs with coloured, tabulated output.",
        epilog=(
            "By default the command follows Docker Compose logs of the 'bot' service. "
            "Pass a path to read a JSONL log file (also followed by default) or use --stdin to read a pipe."
        ),
    )
    parser.add_argument("path", nargs="?", help="JSONL log file to read; '-' reads standard input")
    parser.add_argument("--stdin", action="store_true", help="read logs from standard input")
    parser.add_argument(
        "-f",
        "--follow",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="follow log output (default: enabled; use --no-follow to print and exit)",
    )
    parser.add_argument("-n", "--tail", type=int, metavar="N", help="show only the last N lines")
    parser.add_argument("--service", default="bot", help="Docker Compose service name (default: bot)")
    parser.add_argument(
        "--compose-file",
        action="append",
        metavar="FILE",
        help="Docker Compose file to use; may be repeated (default: COMPOSE_FILE from .env/environment)",
    )
    parser.add_argument(
        "--level",
        default="DEBUG",
        metavar="LEVEL",
        help="minimum level to show: DEBUG, INFO, WARNING, ERROR or CRITICAL (default: DEBUG)",
    )
    parser.add_argument(
        "--color",
        choices=("auto", "always", "never"),
        default="auto",
        help="colour mode (default: auto)",
    )
    parser.add_argument("--no-color", action="store_true", help="disable colours (same as --color never)")
    parser.add_argument(
        "--width",
        type=int,
        help="table width in columns (default: terminal width, or 160 when piped)",
    )
    parser.add_argument(
        "--timezone",
        metavar="ZONE",
        help="timezone for timestamps (default: TIMEZONE env or Europe/Minsk)",
    )
    parser.add_argument("--full", action="store_true", help="do not truncate long field values")
    return parser


def _default_width() -> int:
    if sys.stdout.isatty():
        return max(80, shutil.get_terminal_size((DEFAULT_WIDTH, 24)).columns)
    columns_value = os.environ.get("COLUMNS")
    if columns_value:
        try:
            columns = int(columns_value)
        except ValueError:
            columns = 0
        if columns >= 80:
            return columns
    return DEFAULT_WIDTH


def _resolve_timezone(name: str | None, parser: argparse.ArgumentParser) -> ZoneInfo:
    zone_name = name or os.environ.get("TIMEZONE") or "Europe/Minsk"
    try:
        return ZoneInfo(zone_name)
    except ZoneInfoNotFoundError:
        parser.error(f"unknown timezone: {zone_name}")


def _color_enabled(mode: str) -> bool:
    if mode == "always":
        return True
    if mode == "never":
        return False
    if os.environ.get("NO_COLOR") is not None:
        return False
    return sys.stdout.isatty()


def _find_project_root() -> Path:
    current = Path.cwd().resolve()
    for candidate in (current, *current.parents):
        if (candidate / "pyproject.toml").is_file():
            return candidate
    return current


def _compose_command(args: argparse.Namespace, compose_files: list[str]) -> list[str]:
    command = ["docker", "compose"]
    for compose_file in compose_files:
        command.extend(["-f", compose_file])
    command.extend(["logs", "--no-color"])
    if args.follow:
        command.append("--follow")
    if args.tail is not None:
        command.extend(["--tail", str(args.tail)])
    command.append(str(args.service))
    return command


def _run_compose(args: argparse.Namespace, renderer: Renderer, compose_files: list[str]) -> int:
    if shutil.which("docker") is None:
        print("logs: docker command not found", file=sys.stderr)
        return 1
    command = _compose_command(args, compose_files)
    try:
        process = subprocess.Popen(
            command,
            cwd=_find_project_root(),
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except OSError as error:
        print(f"logs: failed to run docker compose: {error}", file=sys.stderr)
        return 1
    if process.stdout is None:
        print("logs: docker compose has no output stream", file=sys.stderr)
        return 1
    try:
        for line in process.stdout:
            renderer.render_line(line)
        return process.wait()
    except KeyboardInterrupt:
        return 0
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def _run_file(path: Path, renderer: Renderer, follow: bool, tail: int | None) -> int:
    try:
        handle = path.open("rb")
    except OSError as error:
        print(f"logs: cannot open {path}: {error}", file=sys.stderr)
        return 1
    try:
        if tail is not None:
            if tail > 0:
                lines: deque[bytes] = deque(handle, maxlen=tail)
            else:
                handle.seek(0, os.SEEK_END)
                lines = deque()
            for raw_line in lines:
                renderer.render_line(raw_line.decode("utf-8", errors="replace").rstrip("\r\n"))
        else:
            for raw_line in handle:
                renderer.render_line(raw_line.decode("utf-8", errors="replace").rstrip("\r\n"))
        if not follow:
            return 0
        inode = path.stat().st_ino
        while True:
            raw_line = handle.readline()
            if raw_line:
                renderer.render_line(raw_line.decode("utf-8", errors="replace").rstrip("\r\n"))
                continue
            time.sleep(0.25)
            try:
                status = path.stat()
            except FileNotFoundError:
                continue
            if status.st_ino != inode:
                handle.close()
                handle = path.open("rb")
                inode = status.st_ino
            elif status.st_size < handle.tell():
                handle.seek(0)
    except FileNotFoundError:
        print(f"logs: {path} disappeared", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        handle.close()


def _run_stdin(renderer: Renderer) -> int:
    try:
        for raw_line in sys.stdin:
            renderer.render_line(raw_line.rstrip("\r\n"))
        return 0
    except KeyboardInterrupt:
        return 0


def _silence_broken_pipe() -> None:
    with contextlib.suppress(OSError):
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        os.close(devnull)


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    if args.path is not None and args.stdin:
        parser.error("pass either a log file path or --stdin, not both")
    if args.path == "-":
        args.stdin = True
        args.path = None
    if args.tail is not None and args.tail < 0:
        parser.error("--tail must be zero or positive")
    level = str(args.level).upper()
    if level.casefold() not in LEVEL_RANK:
        parser.error(f"unknown level: {args.level} (expected one of {', '.join(name.upper() for name in LEVELS)})")
    timezone = _resolve_timezone(args.timezone, parser)
    width = int(args.width) if args.width is not None else _default_width()
    if width < 80:
        parser.error("--width must be at least 80")
    color_mode = "never" if args.no_color else str(args.color)
    renderer = Renderer(
        palette=Palette(enabled=_color_enabled(color_mode)),
        timezone=timezone,
        min_level=level.casefold(),
        width=width,
        max_value=None if args.full else DEFAULT_MAX_VALUE,
    )
    try:
        if args.stdin:
            code = _run_stdin(renderer)
        elif args.path is not None:
            tail = int(args.tail) if args.tail is not None else None
            code = _run_file(Path(args.path).expanduser(), renderer, follow=bool(args.follow), tail=tail)
        else:
            compose_files = [str(Path(item).expanduser().resolve()) for item in (args.compose_file or [])]
            code = _run_compose(args, renderer, compose_files)
    except BrokenPipeError:
        _silence_broken_pipe()
        code = 0
    if code:
        raise SystemExit(code)


if __name__ == "__main__":
    main()
