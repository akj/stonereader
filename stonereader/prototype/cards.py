"""Card names and text from HearthstoneJSON, cached between runs."""

from __future__ import annotations

import gzip
import json
import logging
import time
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from hearthstone.enums import GameTag, Zone

from stonereader.models.card import CARD_CLASS_NAMES, card_text
from stonereader.prototype.files import write

logger = logging.getLogger(__name__)

CARDS_URL = "https://api.hearthstonejson.com/v1/latest/enUS/cards.json"
CACHE_PATH = Path.home() / ".stonereader" / "cards.json"
_MAX_AGE_SECONDS = 24 * 60 * 60
_SCRIPT_DATA = tuple(GameTag[f"TAG_SCRIPT_DATA_NUM_{n}"] for n in range(1, 7))


class Cards:
    """Looks up cards by id. An id the data lacks reads as "unknown card"."""

    def __init__(self, cards: list[dict[str, Any]]) -> None:
        self._cards = {card["id"]: card for card in cards}

    def name(self, card_id: str) -> str:
        card = self._cards.get(card_id, {})
        name = card.get("name", "unknown card")
        # A golden Battlegrounds minion shares its name with the normal one.
        return f"Golden {name}" if "battlegroundsNormalDbfId" in card else name

    def class_name(self, card_id: str) -> str:
        """Return a hero's class, such as "Death Knight"."""
        card_class = self._cards.get(card_id, {}).get("cardClass", "")
        return CARD_CLASS_NAMES.get(card_class, "unknown class")

    def describe(self, card_id: str, tags: Mapping[int, int]) -> str:
        """Return a card as one line: name, cost or tier, stats, kind and text.

        ``tags`` are the card's tags in the game, which fill the numbers its
        text leaves open.
        """
        card = self._cards.get(card_id)
        if card is None:
            return "unknown card"
        parts = [self.name(card_id)]
        kind = card.get("type", "")
        costs = "cost" in card and not card.get("hideCost")
        if card.get("set") == "BATTLEGROUNDS":
            if "techLevel" in card:
                parts.append(f"tier {card['techLevel']}")
            is_timewarped = card.get("battlegroundsTimewarpCard")
            # Every minion in the tavern costs the same.
            if costs and (is_timewarped or kind != "MINION"):
                in_health = tags.get(GameTag.BACON_COSTS_HEALTH_TO_BUY)
                currency = "health" if in_health else "gold"
                # In your hand it costs nothing more, so say the usual price.
                for_sale = tags.get(GameTag.ZONE) == Zone.PLAY
                price = (
                    tags.get(GameTag.COST, card["cost"]) if for_sale else card["cost"]
                )
                parts.append(f"{price} {'Chronum' if is_timewarped else currency}")
        elif costs:
            parts.append(f"{card['cost']} mana")
        if "attack" in card:
            life = card.get("health", card.get("durability", 0))
            parts.append(f"{card['attack']}/{life}")
        kind = kind.removeprefix("BATTLEGROUND_").replace("_", " ").lower()
        tribes = [race.replace("_", " ").title() for race in card.get("races", [])]
        # A trinket's school is LESSER_TRINKET or GREATER_TRINKET.
        school = card.get("spellSchool", "").removesuffix("_TRINKET").title()
        parts.append(" ".join(filter(None, [*tribes, school, kind])))
        data = [tags.get(tag) for tag in _SCRIPT_DATA]
        # A Triple Reward has its tier in the log. Its text here says 0.
        template = card.get("text", "").replace(
            "Tier 0", f"Tier {data[0] or 'unknown'}"
        )
        text = card_text(template, data)
        return ", ".join(filter(None, parts)) + "." + (f" {text}" if text else "")


def load_cards(path: Path = CACHE_PATH) -> Cards:
    """Return the cached cards, downloading them first when a day old.

    A failed download falls back to the cache, however old. With no cache
    either, every card reads as unknown, and the games still open.
    """
    try:
        fresh = time.time() - path.stat().st_mtime < _MAX_AGE_SECONDS
    except OSError:
        fresh = False
    if not fresh:
        try:
            _download(path)
        except Exception as exc:  # A dropped connection has many names.
            logger.warning("could not download card data: %s", exc)
    try:
        return Cards(_cached(path))
    except OSError as exc:
        logger.warning("no card data: %s", exc)
        return Cards([])


def _cached(path: Path) -> list[dict[str, Any]]:
    try:
        cards = json.loads(path.read_bytes())
        # Keep whatever is still a card, if the file was ever damaged.
        return [
            card
            for card in cards
            if isinstance(card, dict) and isinstance(card.get("id"), str)
        ]
    except (FileNotFoundError, TypeError, ValueError):
        return []


def _download(path: Path) -> None:
    request = urllib.request.Request(CARDS_URL, headers={"Accept-Encoding": "gzip"})
    with urllib.request.urlopen(request, timeout=10) as response:
        body = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
    # Cards leave the data over time, but saved games still have them.
    cards = {card["id"]: card for card in [*_cached(path), *json.loads(body)]}
    write(path, json.dumps([*cards.values()]).encode())
