from __future__ import annotations

from bus_bot.config.logging import (
    mask_sensitive_data,
    redact_registered_secrets,
    register_secret,
)


def test_masks_user_data() -> None:
    event = {
        "event": "user.registered",
        "username": "maks_burlakof",
        "first_name": "Максим",
        "user_id": 123456789,
        "chat_id": 123456789,
        "invite_code": "ABCDEFGHIJKLMNOP",
        "token": "secret-token",
        "nested": {"username": "tester", "code": "1234567890"},
        "accessToken": "atlas-access",
        "refreshToken": "atlas-refresh",
        "phoneNumber": "375291234567",
    }
    masked = mask_sensitive_data(None, "info", event)
    assert masked["username"] == "ma" + "*" * 11
    assert masked["first_name"] == "Ма" + "*" * 4
    assert masked["user_id"] == "***789"
    assert masked["chat_id"] == "***789"
    assert masked["invite_code"].startswith("AB")
    assert masked["invite_code"].endswith("*")
    assert masked["token"] == "***"
    assert masked["nested"]["username"] == "te****"
    assert masked["nested"]["code"] == "12********"
    assert masked["accessToken"] == "***"
    assert masked["refreshToken"] == "***"
    assert masked["phoneNumber"] == "***67"


def test_redacts_registered_secret() -> None:
    register_secret("super-secret-token")
    event = {"event": "request failed", "details": "url with super-secret-token inside"}
    redacted = redact_registered_secrets(None, "warning", event)
    assert "super-secret-token" not in redacted["details"]
    assert redacted["details"] == "url with *** inside"
