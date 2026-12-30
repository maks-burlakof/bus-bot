from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from bus_bot.domain.constants import DEFAULT_TIMEZONE


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    bot_token: SecretStr = Field(validation_alias=AliasChoices("BOT_TOKEN", "TOKEN"))
    admin_chat_id: int = Field(validation_alias=AliasChoices("ADMIN_CHAT_ID", "ADMIN_ID"))
    database_path: Path = Path("data/users.db")
    log_file: Path | None = None
    db_backend: Literal["sqlite", "mongodb"] = "mongodb"
    mongodb_url: str = "mongodb://localhost:27017"
    mongodb_database: str = "bus_bot"
    routeby_base_url: str = "https://atlasbus.by"
    routeby_fallback_urls: str = "https://route.by"
    atlas_base_url: str = "https://atlasbus.by"
    atlas_firebase_api_key: str = "AIzaSyBVoZgNfRL-I8qapE6CK5AWzgz5ZDHk2-U"
    atlas_app_version: str = "2.72.0"
    atlas_token_key: SecretStr = SecretStr("dev-atlas-token-key")
    log_level: str = "INFO"
    timezone: str = DEFAULT_TIMEZONE
    environment: Literal["development", "production", "test"] = "production"
    notify_check_from: str = "Шумилино"
    notify_check_to: str = "Минск"
    scheduler_enabled: bool = True
    auto_migrate: bool = True
    request_timeout_seconds: float = 20.0
    notify_hour: int = 0
    notify_minute: int = 0
    track_interval_seconds: int = 60
    autobook_order_ready_timeout_seconds: float = 300.0
    autobook_order_ready_poll_interval_seconds: float = 5.0
    autobook_progress_interval_seconds: float = 15.0

    @property
    def fallback_urls(self) -> tuple[str, ...]:
        urls = [item.strip() for item in self.routeby_fallback_urls.split(",") if item.strip()]
        return tuple(url for url in urls if url.rstrip("/") != self.routeby_base_url.rstrip("/"))

    @property
    def resolved_log_file(self) -> Path:
        if self.log_file is not None:
            return self.log_file
        return self.database_path.parent / "logs" / "bot.jsonl"

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def is_production(self) -> bool:
        return self.environment == "production"
