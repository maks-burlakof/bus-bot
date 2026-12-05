from __future__ import annotations

import asyncio
import os
import secrets
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

import aiohttp
import aiosqlite

from bus_bot.adapters.db.migrations import run_migrations


def _require(name: str) -> str | None:
    value = os.environ.get(name)
    return value if value else None


async def _bot_username(session: aiohttp.ClientSession, token: str) -> str:
    async with session.get(f"https://api.telegram.org/bot{token}/getMe") as response:
        payload = await response.json()
    if not payload.get("ok"):
        raise RuntimeError("getMe failed")
    return str(payload["result"]["username"])


async def _wait_for_text(
    client: Any,
    bot: str,
    last_id: int,
    wait_seconds: float = 30.0,
    contains: str | None = None,
) -> Any:
    needle = contains.lower() if contains is not None else None
    loop = asyncio.get_running_loop()
    deadline = loop.time() + wait_seconds
    while loop.time() < deadline:
        messages = await client.get_messages(bot, limit=10)
        for message in reversed(messages):
            if message.out or not message.text or message.id <= last_id:
                continue
            if needle is not None and needle not in message.text.lower():
                continue
            return message
        await asyncio.sleep(1)
    raise TimeoutError("bot did not answer in time")


async def _last_message_id(client: Any, bot: str) -> int:
    messages = await client.get_messages(bot, limit=1)
    return messages[0].id if messages else 0


async def _run() -> int:
    token = _require("TELEGRAM_TEST_BOT_TOKEN")
    api_id = _require("TELEGRAM_API_ID")
    api_hash = _require("TELEGRAM_API_HASH")
    session_string = _require("TELEGRAM_TEST_SESSION")
    if not all((token, api_id, api_hash, session_string)):
        print(
            "::warning::live smoke skipped: set TELEGRAM_TEST_BOT_TOKEN, "
            "TELEGRAM_API_ID, TELEGRAM_API_HASH and TELEGRAM_TEST_SESSION"
        )
        return 0
    assert token is not None and api_id is not None and api_hash is not None
    assert session_string is not None

    from telethon import TelegramClient
    from telethon.sessions import StringSession

    workspace = Path(tempfile.mkdtemp(prefix="bus-bot-smoke-"))
    database_path = workspace / "smoke.db"
    log_path = workspace / "bot.log"
    process: asyncio.subprocess.Process | None = None
    client: TelegramClient | None = None
    async with aiohttp.ClientSession() as http:
        try:
            client = TelegramClient(StringSession(session_string), int(api_id), api_hash)
            await client.connect()
            if not await client.is_user_authorized():
                raise RuntimeError("test user session is not authorized")
            me = await client.get_me()
            bot = await _bot_username(http, token)
            await run_migrations(database_path)
            code = "SMOKE" + secrets.token_hex(6).upper()
            async with aiosqlite.connect(database_path) as connection:
                await connection.execute(
                    "INSERT INTO invite_codes (code) VALUES (?)",
                    (code,),
                )
                await connection.commit()

            env = os.environ.copy()
            env.update(
                {
                    "BOT_TOKEN": token,
                    "ADMIN_CHAT_ID": str(me.id),
                    "DATABASE_PATH": str(database_path),
                    "LOG_DIR": str(workspace / "logs"),
                    "ENVIRONMENT": "test",
                    "SCHEDULER_ENABLED": "false",
                    "AUTO_MIGRATE": "true",
                    "LOG_LEVEL": "INFO",
                    "TZ": "Europe/Minsk",
                }
            )
            with log_path.open("wb") as log_file:
                process = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-m",
                    "bus_bot",
                    env=env,
                    stdout=log_file,
                    stderr=asyncio.subprocess.STDOUT,
                )
                deadline = asyncio.get_running_loop().time() + 60
                while asyncio.get_running_loop().time() < deadline:
                    if process.returncode is not None:
                        raise RuntimeError("bot process exited before polling started")
                    try:
                        async with http.get(f"https://api.telegram.org/bot{token}/getMe") as response:
                            if response.status == 200:
                                break
                    except aiohttp.ClientError:
                        pass
                    await asyncio.sleep(1)

                last_id = await _last_message_id(client, bot)
                await client.send_message(bot, "/start")
                start_message = await _wait_for_text(client, bot, last_id)
                if "зарегистрироваться" not in start_message.text:
                    raise AssertionError("anonymous /start response is unexpected")

                last_id = await _last_message_id(client, bot)
                await client.send_message(bot, "/register")
                register_message = await _wait_for_text(client, bot, last_id)
                if "пригласительный код" not in register_message.text:
                    raise AssertionError("register prompt is unexpected")

                last_id = await _last_message_id(client, bot)
                await client.send_message(bot, code)
                await _wait_for_text(client, bot, last_id, contains="регистрац")
            print("live smoke passed")
            return 0
        except Exception as error:
            print(f"live smoke failed: {type(error).__name__}: {error}")
            if log_path.exists():
                print(log_path.read_text(encoding="utf-8", errors="replace")[-8000:])
            return 1
        finally:
            if process is not None and process.returncode is None:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), timeout=15)
                except TimeoutError:
                    process.kill()
                    await process.wait()
            if client is not None:
                await client.disconnect()
            shutil.rmtree(workspace, ignore_errors=True)


def main() -> None:
    raise SystemExit(asyncio.run(_run()))


if __name__ == "__main__":
    main()
