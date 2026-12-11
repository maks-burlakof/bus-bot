from __future__ import annotations

from pathlib import Path
from typing import Literal

from bus_bot.adapters.db.factory import build_database
from bus_bot.adapters.db.mongodb import MongoDatabase
from bus_bot.adapters.db.sqlite import SqliteDatabase
from bus_bot.config.settings import Settings


def _settings(tmp_path: Path, backend: Literal["sqlite", "mongodb"]) -> Settings:
    return Settings(
        bot_token="42:TEST",
        admin_chat_id=999999,
        database_path=tmp_path / "test.db",
        db_backend=backend,
        environment="test",
    )


def test_sqlite_backend(tmp_path: Path) -> None:
    db = build_database(_settings(tmp_path, "sqlite"))
    assert isinstance(db, SqliteDatabase)


async def test_mongodb_backend(tmp_path: Path) -> None:
    db = build_database(_settings(tmp_path, "mongodb"))
    assert isinstance(db, MongoDatabase)
    await db.close()
