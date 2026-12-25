import logging
import sys
from logging.handlers import RotatingFileHandler
from typing import Any

import structlog
from structlog.types import EventDict, Processor

from bus_bot.config.settings import Settings

_NAME_KEYS = {
    "username",
    "first_name",
    "last_name",
    "full_name",
    "display_name",
    "name",
    "firstname",
    "lastname",
    "surname",
}
_ID_KEYS = {"user_id", "chat_id", "admin_chat_id", "used_by", "created_by"}
_CODE_KEYS = {"code", "invite_code"}
_SECRET_KEYS = {
    "token",
    "bot_token",
    "password",
    "secret",
    "session",
    "api_hash",
    "accesstoken",
    "idtoken",
    "refreshtoken",
    "smstoken",
}
_PHONE_KEYS = {"phone", "phone_number", "phonenumber"}
_EMAIL_KEYS = {"email"}

_SECRETS: set[str] = set()


def register_secret(value: str) -> None:
    if value:
        _SECRETS.add(value)


def _mask_name(value: str) -> str:
    words = value.split()
    if not words:
        return value
    masked: list[str] = []
    for word in words:
        keep = min(2, max(1, len(word) - 1))
        masked.append(word[:keep] + "*" * max(0, len(word) - keep))
    return " ".join(masked)


def _mask_id(value: str) -> str:
    digits = "".join(character for character in value if character.isdigit())
    if len(digits) <= 3:
        return "***"
    return f"***{digits[-3:]}"


def _mask_code(value: str) -> str:
    if len(value) <= 2:
        return "***"
    return value[:2] + "*" * (len(value) - 2)


def _mask_phone(value: str) -> str:
    digits = "".join(character for character in value if character.isdigit())
    return f"***{digits[-2:]}" if digits else "***"


def _mask_email(value: str) -> str:
    local, separator, domain = value.partition("@")
    if not separator:
        return "***"
    return f"{local[:2]}***@{domain}"


def _mask_value(key: str, value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return _mask_nested(value)
    if not isinstance(value, (str, int)):
        return value
    text = str(value)
    lowered = key.casefold()
    if lowered in _SECRET_KEYS:
        return "***"
    if lowered in _NAME_KEYS:
        return _mask_name(text)
    if lowered in _ID_KEYS:
        return _mask_id(text)
    if lowered in _CODE_KEYS:
        return _mask_code(text)
    if lowered in _PHONE_KEYS:
        return _mask_phone(text)
    if lowered in _EMAIL_KEYS:
        return _mask_email(text)
    return value


def _mask_nested(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _mask_value(str(key), item) for key, item in value.items()}
    if isinstance(value, list):
        return [_mask_nested(item) for item in value]
    return value


def mask_sensitive_data(logger: Any, method_name: str, event_dict: EventDict) -> EventDict:
    return {key: _mask_value(key, value) for key, value in event_dict.items()}


def _redact_text(value: str) -> str:
    for secret in _SECRETS:
        value = value.replace(secret, "***")
    return value


def _redact_nested(value: Any) -> Any:
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, dict):
        return {key: _redact_nested(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_nested(item) for item in value]
    return value


def redact_registered_secrets(logger: Any, method_name: str, event_dict: EventDict) -> EventDict:
    return {key: _redact_nested(value) for key, value in event_dict.items()}


def setup_logging(settings: Settings) -> None:
    level = getattr(logging, settings.log_level.upper(), logging.INFO)
    register_secret(settings.bot_token.get_secret_value())

    shared_processors: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True, key="timestamp"),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        mask_sensitive_data,
        redact_registered_secrets,
    ]

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        processor=structlog.processors.JSONRenderer(ensure_ascii=False, sort_keys=True),
        foreign_pre_chain=shared_processors,
    )

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)

    log_path = settings.resolved_log_file
    file_handler: RotatingFileHandler | None = None
    file_error: OSError | None = None
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_path,
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
    except OSError as error:
        file_error = error

    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(level)
    root.addHandler(console_handler)
    if file_handler is not None:
        root.addHandler(file_handler)
    root.propagate = False

    if file_error is not None:
        logging.getLogger(__name__).warning("Log file is unavailable: %s", log_path)

    logging.getLogger("aiogram").setLevel(logging.WARNING)
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)


def configure_test_logging() -> None:
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="%(message)s")
