from __future__ import annotations

from datetime import date

from bus_bot.drivers.telegram.nl import parse_route_query

TODAY = date(2026, 12, 5)


def test_route_with_tomorrow() -> None:
    parsed = parse_route_query("Витебск Минск завтра", TODAY)
    assert parsed is not None
    assert parsed.city_from.name == "Витебск"
    assert parsed.city_to.name == "Минск"
    assert parsed.travel_date == date(2026, 12, 6)


def test_route_with_dotted_date() -> None:
    parsed = parse_route_query("Минск Витебск 12.12", TODAY)
    assert parsed is not None
    assert parsed.city_from.name == "Минск"
    assert parsed.city_to.name == "Витебск"
    assert parsed.travel_date == date(2026, 12, 12)


def test_route_without_date() -> None:
    parsed = parse_route_query("Шумилино Лепель", TODAY)
    assert parsed is not None
    assert parsed.travel_date is None


def test_past_date_rolls_to_next_year() -> None:
    parsed = parse_route_query("Витебск Минск 01.01", TODAY)
    assert parsed is not None
    assert parsed.travel_date == date(2027, 1, 1)


def test_unknown_text() -> None:
    assert parse_route_query("Привет", TODAY) is None
    assert parse_route_query("/start Витебск Минск", TODAY) is None
    assert parse_route_query("Витебск", TODAY) is None


def test_route_with_iso_date() -> None:
    parsed = parse_route_query("Витебск Минск 2026-12-10", TODAY)
    assert parsed is not None
    assert parsed.travel_date == date(2026, 12, 10)


def test_route_with_day_after_tomorrow() -> None:
    parsed = parse_route_query("Витебск Минск послезавтра", TODAY)
    assert parsed is not None
    assert parsed.travel_date == date(2026, 12, 7)


def test_invalid_date_is_ignored() -> None:
    parsed = parse_route_query("Витебск Минск 99.99", TODAY)
    assert parsed is not None
    assert parsed.travel_date is None


def test_three_cities_are_rejected() -> None:
    assert parse_route_query("Витебск Минск Лепель", TODAY) is None
