from __future__ import annotations

import random
import re
from types import SimpleNamespace
from typing import cast

from aiogram import Bot

from bus_bot.adapters.telegram.widgets import (
    COMPRESSED_LIMIT,
    RAW_LIMIT,
    BusBetWidget,
    busbet_html,
    compressed_size,
    load_busbet_html,
)
from bus_bot.drivers.telegram.commands import GAME_DESCRIPTION, default_commands

PREDICTIONS = (
    "Тебе достанется место у окна.",
    "Сегодня фраза «мест нет» — не про тебя.",
    "Твой ритуал обновления страницы официально отменяется.",
    "Ты найдёшь свободное место раньше, чем успеешь рассмотреть поезд как альтернативу.",
    "Попутчик в наушниках. Редкий случай уважения к обществу.",
    "Твоё «я уже выезжаю» сегодня совпадёт с реальностью.",
    "Сегодня без экскурсии по всем заправкам страны.",
    "Человек впереди не откинет спинку до твоих коленей.",
    "Твой чемодан поместится в багажник без участия профессионального игрока в тетрис.",
    "Температура в салоне устроит всех. Исторический момент.",
    "На остановке «на пять минут» действительно пройдёт пять минут.",
    "Маршрутка отправится вовремя. Скринь, такое бывает редко.",
    "Ты поспишь в дороге и проснёшься без боли в шее.",
    "Ты приедешь раньше, чем Google Maps успеет пересчитать время прибытия.",
    "Свободное место рядом с тобой останется свободным всю дорогу.",
    "Маршрутка приедет вовремя, интернет не пропадёт, сосед будет молчать. Джекпот.",
)

TIERS = {
    "COMMON": (50, "#D6E7EF", 4),
    "UNCOMMON": (30, "#A9FF68", 4),
    "RARE": (15, "#6BD7FF", 3),
    "EPIC": (4, "#EF9AFF", 3),
    "LEGENDARY": (1, "#FFDB54", 2),
}


class RecordingBot:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[dict[str, object]] = []
        self.error = error

    async def send_widget(self, **kwargs: object) -> SimpleNamespace:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(message_id=1)


def make_bot(error: Exception | None = None) -> tuple[RecordingBot, BusBetWidget]:
    bot = RecordingBot(error)
    return bot, BusBetWidget(cast(Bot, bot))


def test_widget_resource_is_available() -> None:
    html = load_busbet_html()
    assert html
    assert "BUS<b>BET</b>" in html
    assert "МАРШРУТКА" in html
    assert html == busbet_html()


def test_all_approved_predictions_are_present() -> None:
    html = busbet_html()
    for prediction in PREDICTIONS:
        assert html.count(prediction) == 1, prediction


def test_tiers_keep_approved_probabilities_and_colors() -> None:
    html = busbet_html()
    found = re.findall(r'\{name:"([A-Z]+)",p:(\d+),color:"(#[0-9A-F]{6})"', html)
    assert [(name, int(weight), color) for name, weight, color in found] == [
        (name, weight, color) for name, (weight, color, _) in TIERS.items()
    ]


def test_probabilities_sum_to_one_hundred() -> None:
    html = busbet_html()
    found = re.findall(r'\{name:"([A-Z]+)",p:(\d+),color:"(#[0-9A-F]{6})"', html)
    weights = [int(weight) for _, weight, _ in found]
    assert weights == [weight for weight, _, _ in TIERS.values()]
    assert sum(weights) == 100


def test_payload_fits_telegram_limits() -> None:
    html = busbet_html()
    assert len(html.encode("utf-8")) <= RAW_LIMIT
    assert compressed_size(html) <= COMPRESSED_LIMIT


def test_widget_avoids_removed_telegram_apis() -> None:
    html = busbet_html()
    for unavailable in (
        "getImageData",
        "putImageData",
        "globalCompositeOperation",
        "destination-out",
        "touchstart",
        "touchmove",
        "touchend",
        "text-shadow",
        "position:sticky",
        "position: sticky",
        "overflow:auto",
        "overflow: auto",
        "clip-path",
        "mix-blend-mode",
        "localStorage",
        "requestAnimationFrame",
    ):
        assert unavailable not in html, unavailable
    assert re.search(r"\d+vh\b", html) is None


def test_widget_has_no_external_resources() -> None:
    html = busbet_html()
    assert re.search(r"https?://|@import|<link\b|<script[^>]*\bsrc=|<img\b", html) is None


def test_widget_uses_pointer_scratching() -> None:
    html = busbet_html()
    assert "pointerdown" in html
    assert "pointermove" in html
    assert "touch-action:none" in html


def test_confetti_is_not_gated_by_rarity() -> None:
    html = busbet_html()
    completion = html.index("if(pc>=100)")
    block = html[completion : completion + 160]
    assert "party()" in block
    assert "t.name" not in block


async def test_send_passes_html_and_chat() -> None:
    bot, widget = make_bot()
    assert await widget.send(42) is True
    assert len(bot.calls) == 1
    call = bot.calls[0]
    assert call["chat_id"] == 42
    assert call["disable_notification"] is True
    assert call["html"] == busbet_html()


async def test_send_swallows_telegram_errors() -> None:
    bot, widget = make_bot(error=RuntimeError("telegram is down"))
    assert await widget.send(42) is False
    assert len(bot.calls) == 1


async def test_send_rejects_raw_overflow() -> None:
    bot = RecordingBot()
    widget = BusBetWidget(cast(Bot, bot), html_loader=lambda: "x" * (RAW_LIMIT + 1))
    assert await widget.send(42) is False
    assert bot.calls == []


async def test_send_rejects_compressed_overflow() -> None:
    payload = "".join(random.Random(1).choices("0123456789abcdef", k=9_000))
    assert len(payload.encode("utf-8")) <= RAW_LIMIT
    assert compressed_size(payload) > COMPRESSED_LIMIT
    bot = RecordingBot()
    widget = BusBetWidget(cast(Bot, bot), html_loader=lambda: payload)
    assert await widget.send(42) is False
    assert bot.calls == []


async def test_send_handles_loader_errors() -> None:
    bot = RecordingBot()

    def broken_loader() -> str:
        raise OSError("resource is missing")

    widget = BusBetWidget(cast(Bot, bot), html_loader=broken_loader)
    assert await widget.send(42) is False
    assert bot.calls == []


def test_default_commands_include_game() -> None:
    commands = {command.command: command.description for command in default_commands()}
    assert commands["game"] == GAME_DESCRIPTION == "Маршрутка удачи"
