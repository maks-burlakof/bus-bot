# Run tests and type checks

The task: run the same checks as CI locally before pushing.

## Prerequisites

```bash
uv sync
```

The command installs project dependencies and the `dev` group, including pytest,
mypy, ruff, and pre-commit.

## Steps

1. Run the test suite with coverage:

   ```bash
   uv run pytest --cov=bus_bot
   ```

   CI fails below 85% branch coverage. The suite includes unit tests, real
   temporary SQLite integration tests, provider tests against a local aiohttp
   server, and aiogram 3.34 `aiogram.test` Telegram flow tests that use a real
   dispatcher and fake Telegram with no network or bot token.

2. Type-check the source:

   ```bash
   uv run mypy src
   ```

3. Lint and format-check:

   ```bash
   uv run ruff check src tests
   uv run ruff format --check src tests
   ```

4. Run all pre-commit hooks:

   ```bash
   uv run pre-commit run --all-files
   ```

   The pre-push pytest hook runs when you push; the all-files command also runs
   the YAML/TOML/whitespace hooks, ruff, mypy, and the documentation check.

## Optional checks

Run the MongoDB adapter test against MongoDB Atlas (`bus-bot-dev`) or a local
replica set. Transactions require a replica set, so a standalone `mongod` is
not sufficient:

```bash
MONGO_TEST_URL='mongodb+srv://USER:PASSWORD@bus-bot.xxxxx.mongodb.net/?retryWrites=true&w=majority&appName=bus-bot' \
  uv run pytest tests/integration/test_mongodb.py
```

Run the documentation checks explicitly:

```bash
uv run python scripts/check_docs.py
uv run --group docs mkdocs build --strict
```

The checks cover documentation links, anchors, configuration and CLI reference
coverage, Telegram command coverage, code blocks, and the published URL list.
On every push to `main`, the `Docs` workflow runs the same checks, builds the
site with `mkdocs build --strict`, and deploys it to GitHub Pages at
<https://maks-burlakof.github.io/bus-bot/>. See
[Architecture](../learn/architecture.md) and
[Guide to adding a database migration](add-database-migration.md) for where
tests fit in the codebase.

## Check

All four commands finish with exit code 0. For the live end-to-end check, see
[Run the live Telegram smoke test](live-smoke-test.md).
