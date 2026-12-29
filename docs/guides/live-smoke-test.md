# Run the live Telegram smoke test

The task: verify a real Telegram registration flow against a disposable test
bot. `.github/workflows/live-smoke.yml` runs nightly at 03:00 UTC and on demand.
Without its secrets it is skipped with a warning.

## Configure secrets

Add these repository secrets:

| Secret | Description |
| --- | --- |
| `TELEGRAM_TEST_BOT_TOKEN` | Token of a disposable test bot |
| `TELEGRAM_API_ID` | Telegram API id from my.telegram.org |
| `TELEGRAM_API_HASH` | Telegram API hash |
| `TELEGRAM_TEST_SESSION` | Telethon `StringSession` of a test user |

Create the test user's session once. Save this script as `create_session.py`
and run it with the smoke dependency group:

```python
from telethon.sync import TelegramClient
from telethon.sessions import StringSession

api_id = int(input("TELEGRAM_API_ID: "))
api_hash = input("TELEGRAM_API_HASH: ")

with TelegramClient(StringSession(), api_id, api_hash) as client:
    print(client.session.save())
```

```bash
uv sync --group smoke
uv run python create_session.py
```

Paste the printed string into `TELEGRAM_TEST_SESSION`. The test user must be
able to message the test bot.

## Run the workflow

Trigger it from GitHub Actions or with `gh`:

```bash
gh workflow run live-smoke.yml --ref main
```

The workflow installs the `smoke` group, seeds an invite code, starts the bot,
sends [`/start`](../reference/telegram.md#start) and
[`/register`](../reference/telegram.md#register), sends the invite code, and
asserts the registration confirmation. The bot runs against a throwaway SQLite
database in a temporary directory, with
[`DB_BACKEND`](../reference/configuration.md#db_backend)=`sqlite`; the smoke
never touches the real configured database or the MongoDB backend. Invite-code
and registration behavior is described in
[Users and access](../learn/users-and-access.md#registration).

## Check

The workflow run finishes green and the test user receives the registration
confirmation. For the regular test suite see
[Run tests and type checks](run-tests-and-checks.md).
