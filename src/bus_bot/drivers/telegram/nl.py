from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from bus_bot.domain.cities import CITIES
from bus_bot.domain.models import City

_DATE_DOTTED = re.compile(r"\b(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?\b")
_DATE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")


@dataclass(frozen=True, slots=True)
class ParsedRouteQuery:
    city_from: City
    city_to: City
    travel_date: date | None


def _parse_date(text: str, today: date) -> date | None:
    lowered = text.casefold()
    if "послезавтра" in lowered:
        return today + timedelta(days=2)
    if "завтра" in lowered:
        return today + timedelta(days=1)
    if "сегодня" in lowered:
        return today
    iso_match = _DATE_ISO.search(lowered)
    if iso_match:
        try:
            return date(int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3)))
        except ValueError:
            return None
    dotted_match = _DATE_DOTTED.search(lowered)
    if dotted_match:
        try:
            day = int(dotted_match.group(1))
            month = int(dotted_match.group(2))
            year = int(dotted_match.group(3)) if dotted_match.group(3) else today.year
            parsed = date(year, month, day)
        except ValueError:
            return None
        if dotted_match.group(3) is None and parsed < today:
            try:
                parsed = parsed.replace(year=parsed.year + 1)
            except ValueError:
                return None
        return parsed
    return None


def parse_route_query(text: str, today: date) -> ParsedRouteQuery | None:
    if not text or text.startswith("/"):
        return None
    lowered = text.casefold()
    found: list[tuple[int, City]] = []
    for city in CITIES:
        position = lowered.find(city.name.casefold())
        if position >= 0:
            found.append((position, city))
    if len(found) != 2:
        return None
    found.sort(key=lambda item: item[0])
    city_from = found[0][1]
    city_to = found[1][1]
    if city_from.external_id == city_to.external_id:
        return None
    return ParsedRouteQuery(
        city_from=city_from,
        city_to=city_to,
        travel_date=_parse_date(text, today),
    )
