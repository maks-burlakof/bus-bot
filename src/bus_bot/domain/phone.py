from __future__ import annotations

import re

_BELARUS_MOBILE_RE = re.compile(r"^375(25|29|33|44)\d{7}$")


def normalize_belarus_phone(raw: str) -> str | None:
    digits = re.sub(r"\D", "", raw.strip())
    if len(digits) == 11 and digits.startswith("80"):
        digits = "375" + digits[2:]
    elif len(digits) == 10 and digits.startswith("0"):
        digits = "375" + digits[1:]
    elif len(digits) == 9 and digits[:2] in {"25", "29", "33", "44"}:
        digits = "375" + digits
    if not _BELARUS_MOBILE_RE.fullmatch(digits):
        return None
    return f"+{digits}"


def phone_digits(phone: str) -> str:
    return re.sub(r"\D", "", phone)
