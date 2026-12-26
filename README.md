# Bus Bot

[![CI](https://github.com/maks-burlakof/bus-bot/actions/workflows/ci.yml/badge.svg)](https://github.com/maks-burlakof/bus-bot/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/maks-burlakof/bus-bot?label=release)](https://github.com/maks-burlakof/bus-bot/releases/latest)
[![Python](https://img.shields.io/badge/python-3.15-3776AB?logo=python&logoColor=white)](https://www.python.org/downloads/)
[![Ruff](https://img.shields.io/badge/linting-ruff-261230)](https://docs.astral.sh/ruff/)
[![mypy](https://img.shields.io/badge/type--checked-mypy-blue)](https://mypy-lang.org/)
[![Docker](https://img.shields.io/badge/ghcr.io-bus--bot-2496ED?logo=docker&logoColor=white)](https://github.com/maks-burlakof/bus-bot/pkgs/container/bus-bot)
[![License](https://img.shields.io/github/license/maks-burlakof/bus-bot)](COPYING)

Telegram bot for [atlasbus.by](https://atlasbus.by) minibus tickets, with
route.by as a fallback. It searches rides, watches for open dates and free seats,
sends Telegram notifications, and can auto-book a cash seat through the user's
Atlasbus account.

Built with Clean Architecture, aiogram 3, MongoDB Atlas (with SQLite kept for
legacy imports and tests), pydantic-settings, structlog, uv, Docker and GitHub
Actions.

## Documentation

The documentation is published at <https://maks-burlakof.github.io/bus-bot/> and
updated automatically on every push to `main`.

- [Quick start: Docker Compose](docs/index.md)
- [Quick start: Local development](docs/quickstart/local-development.md)
- [Learn](docs/learn/index.md) — concepts in learning order, starting with
  [how Bus Bot works](docs/learn/index.md)
- [Auto-book](docs/auto-book.md) — user flow, Atlasbus API, booking flow, data
  model, pitfalls, troubleshooting, and code map
- [My tickets](docs/learn/my-tickets.md) — live Atlasbus orders and tickets,
  order details, cancellation, and refunds
- [Guides](docs/guides/configure-the-bot.md) — configure the bot, run tests,
  MongoDB, migrations, Telegram flows, providers, jobs, deployment, releases,
  and the live smoke test
- [Reference](docs/reference/configuration.md) — [configuration](docs/reference/configuration.md),
  [CLI commands](docs/reference/cli.md),
  [Telegram commands](docs/reference/telegram.md),
  [data model](docs/reference/data-model.md), and
  [glossary](docs/reference/glossary.md)

The documentation is a MkDocs site configured in `mkdocs.yml`:

```bash
uv sync --group docs
uv run --group docs mkdocs serve
```

Documentation checks run in CI and are available locally:

```bash
uv run python scripts/check_docs.py
uv run --group docs mkdocs build --strict
```

The `Docs` workflow builds and publishes the site to GitHub Pages on pushes to
`main`; it can also be run manually with the `workflow_dispatch` trigger.

## License

GNU General Public License v3. See [COPYING](COPYING).
