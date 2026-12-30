#!/usr/bin/env python3
"""Check the documentation site against structural and coverage rules.

Run from the repository root:

    uv run python scripts/check_docs.py
    uv run python scripts/check_docs.py --update-urls

The script itself uses only the standard library; Python example blocks are
type-checked with the project's mypy. The checks guarantee:
- every internal markdown link and heading anchor resolves;
- the configuration, CLI, Telegram command, and data-model reference pages
  cover their sources both ways;
- every reference entry links to Learn;
- every export mention in Learn, Guides, and quick starts links to its entry;
- every fenced code block has an explicit language; Python blocks compile and
  type-check, and JSON blocks parse;
- the committed URL list includes every current page and heading anchor, and
  every removed URL has an entry in docs/_redirects.txt.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
import tempfile
import textwrap
import tomllib
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS_DIR = ROOT / "docs"
SETTINGS_FILE = ROOT / "src/bus_bot/config/settings.py"
MIGRATIONS_SCHEMA_FILE = ROOT / "src/bus_bot/adapters/db/migrations/schema.py"
ROUTERS_DIR = ROOT / "src/bus_bot/drivers/telegram/routers"
PYPROJECT_FILE = ROOT / "pyproject.toml"
ENV_EXAMPLE_FILE = ROOT / ".env.example"
URLS_FILE = DOCS_DIR / "_urls.txt"
REDIRECTS_FILE = DOCS_DIR / "_redirects.txt"

EXTRA_ENV_NAMES = {"HEARTBEAT_PATH"}
NOT_CODE_LANGUAGES = {"bash", "console", "mermaid", "sh", "shell", "text"}
REFERENCE_PAGES = {
    "configuration": ("reference/configuration.md", "env"),
    "cli": ("reference/cli.md", "scripts"),
    "telegram": ("reference/telegram.md", "commands"),
    "data-model": ("reference/data-model.md", "tables"),
    "glossary": ("reference/glossary.md", "none"),
}

LINK_RE = re.compile(r"!?\[([^\]]*)\]\(([^)\s]+)(?:\s+['\"][^'\"]*['\"])?\)")
INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
FENCE_START_RE = re.compile(r"^\s*(`{3,}|~{3,})\s*(.*?)\s*$")


@dataclass
class Heading:
    level: int
    text: str
    line: int
    anchor: str


@dataclass
class Doc:
    path: Path
    rel: str
    lines: list[str]
    cleaned_text: str
    headings: list[Heading] = field(default_factory=list)
    anchors: set[str] = field(default_factory=set)
    fences: list[tuple[int, str, str, bool]] = field(default_factory=list)


def learn_pages() -> set[Path]:
    return {DOCS_DIR / "auto-book.md", *sorted((DOCS_DIR / "learn").glob("*.md"))}


def slugify(text: str) -> str:
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = unicodedata.normalize("NFKD", text)
    text = re.sub(r"[^\w\s-]", "", text).strip().lower()
    return re.sub(r"[-\s]+", "-", text)


def heading_plain(text: str) -> str:
    text = re.sub(r"\s*\{#[^}]+\}\s*$", "", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"<[^>]+>", "", text)
    return text.strip()


def strip_fences(lines: list[str]) -> tuple[list[str], list[tuple[int, str, str, bool]]]:
    """Return lines with fenced blocks blanked and a list of (line, info, code, closed)."""
    cleaned: list[str] = []
    fences: list[tuple[int, str, str, bool]] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    start_line = 0
    info = ""
    content: list[str] = []
    for number, line in enumerate(lines, start=1):
        if not in_fence:
            match = FENCE_START_RE.match(line)
            if match:
                marker, info_text = match.groups()
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                start_line = number
                info = info_text.strip()
                content = []
                cleaned.append("")
            else:
                cleaned.append(line)
            continue
        closing = re.match(rf"^\s*{re.escape(fence_char)}{{{fence_len},}}\s*$", line)
        if closing:
            fences.append((start_line, info, "\n".join(content), True))
            in_fence = False
            cleaned.append("")
        else:
            content.append(line)
            cleaned.append("")
    if in_fence:
        fences.append((start_line, info, "\n".join(content), False))
    return cleaned, fences


def load_doc(path: Path) -> Doc:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    cleaned_lines, fences = strip_fences(lines)
    rel = path.relative_to(DOCS_DIR).as_posix()
    doc = Doc(path=path, rel=rel, lines=lines, cleaned_text="\n".join(cleaned_lines), fences=fences)
    for number, line in enumerate(cleaned_lines, start=1):
        match = HEADING_RE.match(line)
        if not match:
            continue
        level = len(match.group(1))
        raw_text = match.group(2)
        text_plain = heading_plain(raw_text)
        explicit = re.search(r"\{#([^}\s]+)\}", raw_text)
        anchor = explicit.group(1) if explicit else slugify(text_plain)
        doc.headings.append(Heading(level, text_plain, number, anchor))
        doc.anchors.add(anchor)
    return doc


def resolve_target(doc_path: Path, target: str) -> tuple[Path, str | None]:
    path_part, _, fragment = target.partition("#")
    if not path_part:
        return doc_path, fragment or None
    return (doc_path.parent / path_part).resolve(), fragment or None


def line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def expected_env_names() -> set[str]:
    tree = ast.parse(SETTINGS_FILE.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "Settings":
            for item in node.body:
                if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                    names.add(item.target.id.upper())
    return names | EXTRA_ENV_NAMES


def expected_scripts() -> set[str]:
    data = tomllib.loads(PYPROJECT_FILE.read_text(encoding="utf-8"))
    return set(data["project"]["scripts"])


def expected_commands() -> set[str]:
    commands: set[str] = set()
    for path in sorted(ROUTERS_DIR.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        commands.update(re.findall(r'Command\(\s*"([a-z0-9_]+)"\s*\)', text))
        if "CommandStart()" in text:
            commands.add("start")
    return commands


def expected_tables() -> set[str]:
    text = MIGRATIONS_SCHEMA_FILE.read_text(encoding="utf-8")
    tables = set(re.findall(r"CREATE\s+TABLE(?:\s+IF\s+NOT\s+EXISTS)?\s+[\"']?([a-zA-Z_][a-zA-Z0-9_]*)", text, re.I))
    return {name for name in tables if name != "schema_migrations" and not name.startswith("legacy_")}


def check_links(docs: dict[str, Doc], errors: list[str]) -> None:
    for doc in docs.values():
        for match in LINK_RE.finditer(doc.cleaned_text):
            target = match.group(2)
            if target.startswith(("http://", "https://", "mailto:", "tel:")):
                continue
            path, fragment = resolve_target(doc.path, target)
            line = line_of(doc.cleaned_text, match.start())
            if not path.exists():
                errors.append(f"{doc.rel}:{line}: link target does not exist: {target}")
                continue
            try:
                target_rel = path.relative_to(DOCS_DIR).as_posix()
            except ValueError:
                errors.append(f"{doc.rel}:{line}: link target is outside docs/: {target}")
                continue
            if path.suffix == ".md":
                target_doc = docs.get(target_rel)
                if target_doc is None:
                    errors.append(f"{doc.rel}:{line}: target markdown file is not loaded: {target}")
                    continue
                if fragment and fragment not in target_doc.anchors:
                    errors.append(f"{doc.rel}:{line}: anchor does not exist: {target}")
    for extra_name in ("README.md", "GLOSSARY.md", "AGENTS.md"):
        extra = ROOT / extra_name
        if not extra.exists():
            errors.append(f"missing repository document: {extra_name}")
            continue
        text = extra.read_text(encoding="utf-8")
        for match in LINK_RE.finditer(text):
            target = match.group(2)
            if target.startswith(("http://", "https://", "mailto:", "tel:")):
                continue
            path, _ = resolve_target(extra, target)
            line = line_of(text, match.start())
            if not path.exists():
                errors.append(f"{extra_name}:{line}: link target does not exist: {target}")


def check_fences(docs: dict[str, Doc], errors: list[str]) -> list[tuple[str, int, str]]:
    python_blocks: list[tuple[str, int, str]] = []
    for doc in docs.values():
        for line, info, code, closed in doc.fences:
            if not closed:
                errors.append(f"{doc.rel}:{line}: unclosed code fence")
                continue
            if not info:
                errors.append(f"{doc.rel}:{line}: code fence has no explicit language")
                continue
            language = info.split()[0].lower()
            if language in NOT_CODE_LANGUAGES:
                continue
            if language == "python":
                dedented = textwrap.dedent(code)
                try:
                    compile(dedented, f"{doc.rel}:{line}", "exec")
                except SyntaxError as error:
                    errors.append(f"{doc.rel}:{line}: Python block does not compile: {error}")
                else:
                    python_blocks.append((doc.rel, line, dedented))
            elif language == "json":
                try:
                    json.loads(code)
                except json.JSONDecodeError as error:
                    errors.append(f"{doc.rel}:{line}: JSON block does not parse: {error}")
            else:
                errors.append(f"{doc.rel}:{line}: unsupported code block language: {language}")
    return python_blocks


def check_python_examples(blocks: list[tuple[str, int, str]], errors: list[str]) -> None:
    """Type-check every Python example against the current source with mypy."""
    if not blocks:
        return
    with tempfile.TemporaryDirectory(prefix="bus-bot-docs-") as directory:
        temp_dir = Path(directory)
        filenames: list[str] = []
        locations: dict[str, tuple[str, int]] = {}
        for index, (rel, line, code) in enumerate(blocks):
            filename = f"example_{index}.py"
            path = temp_dir / filename
            path.write_text(code, encoding="utf-8")
            filenames.append(str(path))
            locations[filename] = (rel, line)
        command = [
            sys.executable,
            "-m",
            "mypy",
            "--config-file",
            str(PYPROJECT_FILE),
            "--no-error-summary",
            "--show-error-codes",
            "--follow-imports=silent",
            *filenames,
        ]
        result = subprocess.run(  # noqa: S603 - fixed interpreter and temporary files
            command,
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        output = "\n".join(part for part in (result.stdout, result.stderr) if part)
        if result.returncode != 0:
            parsed_any = False
            for raw_line in output.splitlines():
                match = re.match(r".*/(example_\d+\.py):(\d+):\s*(.*)", raw_line)
                if not match:
                    continue
                parsed_any = True
                filename, mypy_line, message = match.groups()
                rel, start_line = locations[filename]
                errors.append(f"{rel}:{start_line + int(mypy_line)}: Python example type check failed: {message}")
            if not parsed_any:
                errors.append(f"docs Python example type check failed: {output.strip()}")


def check_reference_coverage(docs: dict[str, Doc], errors: list[str]) -> None:
    expected = {
        "configuration": expected_env_names(),
        "cli": expected_scripts(),
        "telegram": expected_commands(),
        "data-model": expected_tables(),
    }
    for name, (rel, kind) in REFERENCE_PAGES.items():
        doc = docs.get(rel)
        if doc is None:
            errors.append(f"reference page is missing: {rel}")
            continue
        entries = [heading for heading in doc.headings if heading.level == 2]
        if kind == "none":
            # Glossary entries are vocabulary entries, not exported symbols.
            continue
        found: set[str] = set()
        for heading in entries:
            text = heading.text.strip()
            if kind == "commands":
                text = text.removeprefix("/")
            found.add(text)
        want = expected[name]
        missing = sorted(want - found)
        extra = sorted(found - want)
        if missing:
            errors.append(f"{rel}: missing reference entries: {', '.join(missing)}")
        if extra:
            errors.append(f"{rel}: reference entries without a source symbol: {', '.join(extra)}")


def check_reference_links(docs: dict[str, Doc], errors: list[str]) -> None:
    learn_paths = {path.resolve() for path in learn_pages()}
    for _name, (rel, _kind) in REFERENCE_PAGES.items():
        doc = docs.get(rel)
        if doc is None:
            continue
        lines = doc.lines
        entries = [heading for heading in doc.headings if heading.level == 2]
        for index, heading in enumerate(entries):
            start = heading.line
            end = entries[index + 1].line if index + 1 < len(entries) else len(lines) + 1
            # A top-level heading between entries closes the last section.
            for other in doc.headings:
                if heading.line < other.line < end and other.level <= 1:
                    end = other.line
            section = "\n".join(lines[start - 1 : end - 1])
            found = False
            for match in LINK_RE.finditer(section):
                target = match.group(2)
                if target.startswith(("http://", "https://", "mailto:", "tel:")):
                    continue
                path, _ = resolve_target(doc.path, target)
                if path.resolve() in learn_paths:
                    found = True
                    break
            if not found:
                errors.append(f"{rel}:{heading.line}: reference entry {heading.text!r} has no link to a Learn page")


def export_tokens(docs: dict[str, Doc]) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    env = {name: f"reference/configuration.md#{slugify(name)}" for name in sorted(expected_env_names())}
    scripts = {name: f"reference/cli.md#{slugify(name)}" for name in sorted(expected_scripts())}
    commands = {name: f"reference/telegram.md#{slugify('/' + name)}" for name in sorted(expected_commands())}
    return env, scripts, commands


def check_cross_links(docs: dict[str, Doc], errors: list[str]) -> None:
    env, scripts, commands = export_tokens(docs)
    scanned_prefixes = ("index.md", "quickstart/", "learn/", "guides/", "auto-book.md")
    learn_paths = {path.resolve() for path in learn_pages()}
    for doc in docs.values():
        if not doc.rel.startswith(scanned_prefixes):
            continue
        # Build a version of the text with markdown links blanked, preserving lines.
        spans: list[tuple[int, int]] = []
        for match in LINK_RE.finditer(doc.cleaned_text):
            text = match.group(1)
            target = match.group(2)
            if target.startswith(("http://", "https://", "mailto:", "tel:")):
                continue
            plain = text.replace("`", "").strip()
            expected_target = None
            if plain in env:
                expected_target = env[plain]
            elif plain in scripts:
                expected_target = scripts[plain]
            elif plain.startswith("/") and plain[1:] in commands:
                expected_target = commands[plain[1:]]
            if expected_target is not None:
                actual_path, fragment = resolve_target(doc.path, target)
                try:
                    actual = actual_path.relative_to(DOCS_DIR).as_posix()
                except ValueError:
                    actual = str(actual_path)
                actual_url = f"{actual}#{fragment}" if fragment else actual
                if actual_url != expected_target:
                    errors.append(
                        f"{doc.rel}:{line_of(doc.cleaned_text, match.start())}: "
                        f"link for export {plain} points to {actual_url}, expected {expected_target}"
                    )
            spans.append((match.start(), match.end()))
        blanked_chars = list(doc.cleaned_text)
        for start, end in spans:
            for index in range(start, end):
                if blanked_chars[index] != "\n":
                    blanked_chars[index] = " "
        remaining = "".join(blanked_chars)
        for name in env:
            pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])")
            for match in pattern.finditer(remaining):
                errors.append(
                    f"{doc.rel}:{line_of(remaining, match.start())}: export mention {name} is not linked to {env[name]}"
                )
        for span_match in INLINE_CODE_RE.finditer(remaining):
            token = span_match.group(1).strip()
            if token in scripts:
                errors.append(
                    f"{doc.rel}:{line_of(remaining, span_match.start())}: export mention {token} is not linked "
                    f"to {scripts[token]}"
                )
        command_pattern = re.compile(
            r"(?<![\w/}-])/(" + "|".join(re.escape(name) for name in sorted(commands, key=len, reverse=True)) + r")\b"
        )
        for match in command_pattern.finditer(remaining):
            command = match.group(1)
            errors.append(
                f"{doc.rel}:{line_of(remaining, match.start())}: export mention /{command} is not linked "
                f"to {commands[command]}"
            )
        # A Learn or Guide link may not point at a missing page; the main link
        # check already verifies every target. Keep this assertion cheap.
        for path in learn_paths:
            if path.exists() and path.suffix != ".md":
                errors.append(f"invalid Learn page: {path}")


def check_env_example(errors: list[str]) -> None:
    known = expected_env_names()
    text = ENV_EXAMPLE_FILE.read_text(encoding="utf-8")
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "=" not in stripped:
            errors.append(f".env.example:{number}: line is not KEY=VALUE")
            continue
        key = stripped.split("=", 1)[0].strip()
        if key not in known:
            errors.append(f".env.example:{number}: unknown setting {key}")
    for required in ("BOT_TOKEN", "ADMIN_CHAT_ID"):
        if not re.search(rf"^{required}=", text, re.M):
            errors.append(f".env.example: missing required setting {required}")


def page_url(rel: str) -> str:
    if rel == "index.md":
        return "/"
    if rel.endswith("/index.md"):
        return "/" + rel[: -len("index.md")]
    return "/" + rel[: -len(".md")] + "/"


def current_urls(docs: dict[str, Doc]) -> set[str]:
    urls: set[str] = set()
    for doc in docs.values():
        base = page_url(doc.rel)
        urls.add(base)
        for anchor in doc.anchors:
            urls.add(f"{base}#{anchor}")
    return urls


def read_redirects(errors: list[str]) -> dict[str, str]:
    if not REDIRECTS_FILE.exists():
        return {}
    redirects: dict[str, str] = {}
    for number, line in enumerate(REDIRECTS_FILE.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "->" not in stripped:
            errors.append(f"docs/_redirects.txt:{number}: expected 'old -> new'")
            continue
        old, _, new = stripped.partition("->")
        old = old.strip()
        new = new.strip()
        if old in redirects:
            errors.append(f"docs/_redirects.txt:{number}: duplicate redirect for {old}")
        redirects[old] = new
    return redirects


def resolve_redirect(url: str, redirects: dict[str, str], seen: set[str] | None = None) -> str | None:
    seen = seen or set()
    if url in seen:
        return None
    seen.add(url)
    if url not in redirects:
        return url
    target = redirects[url]
    if "->" in target:
        return None
    return resolve_redirect(target, redirects, seen)


def check_urls(docs: dict[str, Doc], errors: list[str], *, update: bool) -> None:
    urls = current_urls(docs)
    if update:
        existing: set[str] = set()
        if URLS_FILE.exists():
            existing = {
                line.strip()
                for line in URLS_FILE.read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.lstrip().startswith("#")
            }
        existing |= urls
        URLS_FILE.write_text("\n".join(sorted(existing)) + "\n", encoding="utf-8")
        print(f"updated {URLS_FILE.relative_to(ROOT)} with {len(existing)} URLs")
        return
    if not URLS_FILE.exists():
        errors.append("docs/_urls.txt is missing; run scripts/check_docs.py --update-urls")
        return
    published = {
        line.strip()
        for line in URLS_FILE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    missing = sorted(urls - published)
    if missing:
        errors.append(
            f"docs/_urls.txt is missing {len(missing)} current URL(s); run scripts/check_docs.py --update-urls"
        )
    removed = sorted(published - urls)
    redirects = read_redirects(errors)
    for old in removed:
        resolved = resolve_redirect(old, redirects)
        if resolved is None:
            errors.append(f"removed URL has no redirect: {old}")
        elif resolved not in urls:
            errors.append(f"redirect for {old} points to missing URL: {resolved}")
    for old, _new in sorted(redirects.items()):
        if old not in published:
            errors.append(f"docs/_redirects.txt: old URL is not in docs/_urls.txt: {old}")
        if old in urls:
            errors.append(f"docs/_redirects.txt: redirect source is still a current URL: {old}")
        resolved = resolve_redirect(old, redirects)
        if resolved is None or resolved not in urls:
            errors.append(f"docs/_redirects.txt: {old} does not resolve to a current URL")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--update-urls",
        action="store_true",
        help="add current pages and anchors to docs/_urls.txt instead of checking",
    )
    args = parser.parse_args()

    doc_paths = sorted(DOCS_DIR.glob("**/*.md"))
    docs = {path.relative_to(DOCS_DIR).as_posix(): load_doc(path) for path in doc_paths}
    errors: list[str] = []

    for doc in docs.values():
        seen: dict[str, int] = {}
        for heading in doc.headings:
            if heading.anchor in seen:
                errors.append(
                    f"{doc.rel}:{heading.line}: duplicate heading anchor #{heading.anchor} "
                    f"(first at line {seen[heading.anchor]})"
                )
            seen.setdefault(heading.anchor, heading.line)

    check_links(docs, errors)
    python_blocks = check_fences(docs, errors)
    check_python_examples(python_blocks, errors)
    check_reference_coverage(docs, errors)
    check_reference_links(docs, errors)
    check_cross_links(docs, errors)
    check_env_example(errors)
    check_urls(docs, errors, update=args.update_urls)

    if args.update_urls:
        return 0
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        print(f"docs check failed with {len(errors)} error(s)", file=sys.stderr)
        return 1
    print(f"docs check passed: {len(docs)} pages")
    return 0


if __name__ == "__main__":
    sys.exit(main())
