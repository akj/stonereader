"""Card names and text from HearthstoneJSON, cached between runs."""

from __future__ import annotations

import gzip
import json
import logging
import re
import time
import unicodedata
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from itertools import chain
from math import inf
from pathlib import Path
from typing import Any

from hearthstone.enums import GameTag, Zone

from stonereader.models.card import (
    CARD_CLASS_NAMES,
    card_text,
    race_name,
    set_name,
)
from stonereader.prototype.files import write
from stonereader.prototype.pages import Card, Row

logger = logging.getLogger(__name__)

CARDS_URL = "https://api.hearthstonejson.com/v1/latest/enUS/cards.json"
CACHE_PATH = Path.home() / ".stonereader" / "cards.json"
_MAX_AGE_SECONDS = 24 * 60 * 60
_SCRIPT_DATA = tuple(GameTag[f"TAG_SCRIPT_DATA_NUM_{n}"] for n in range(1, 7))
# The facts about a card that are used here, by what each should be.
_TEXTS = {"id", "name", "type", "set", "text", "flavor", "rarity"}
_TEXTS |= {"cardClass", "spellSchool", "artist"}
_NUMBERS = {"dbfId", "cost", "attack", "health", "durability", "techLevel"}
_NUMBERS |= {"armor", "heroPowerDbfId", "battlegroundsNormalDbfId"}
_LISTS = {"classes", "races"}
UNKNOWN_CLASS = "unknown class"
# What you can filter by. The last cost has every higher one too.
CLASSES = sorted(CARD_CLASS_NAMES.values())
COSTS = [*(f"{cost} mana" for cost in range(10)), "10 or more mana"]
# No card's name is near this long, even with what comes along when you copy it.
_LONGEST_NAME = 200


class Cards:
    """Looks up cards by id. An id the data lacks reads as "unknown card"."""

    def __init__(self, cards: list[dict[str, Any]]) -> None:
        self._cards = {card["id"]: card for card in cards}
        self._ids = {card["dbfId"]: card["id"] for card in cards if "dbfId" in card}
        # These take a while, so they're done as cards load, not at the first search.
        self._printed = self._find_printed()
        self._playable = self._find_playable()
        self._named = self._find_named()

    def __bool__(self) -> bool:
        return bool(self._cards)

    def id(self, number: int) -> str:
        """Return the id of a card in a deck code, or "" when it's unknown."""
        return self._ids.get(number, "")

    def cost(self, card_id: str) -> int | None:
        """Return a card's cost, or None if it's new or its cost varies."""
        card = self._cards.get(card_id, {})
        return None if card.get("hideCost") else card.get("cost")

    def name(self, card_id: str) -> str:
        card = self._cards.get(card_id, {})
        name = card.get("name", "unknown card")
        # A golden Battlegrounds minion shares its name with the normal one.
        return f"Golden {name}" if "battlegroundsNormalDbfId" in card else name

    def about(self, *card_ids: str) -> tuple[Card, ...]:
        """Return each different card for a row, leaving out any without an id."""
        found: dict[tuple[str, frozenset[str]], Card] = {}
        for card_id in filter(None, card_ids):
            card = self._cards.get(card_id, {})
            # Most reprints and every golden minion sound like the one they copy. Only
            # a golden one says which that is.
            copied = self.id(card.get("battlegroundsNormalDbfId", 0))
            named = self._printed.get((card.get("name"), card.get("type")), [])
            alike = [each for each in named if _is_reprint(card, self._cards[each])]
            ids = tuple(dict.fromkeys(filter(None, [card_id, copied, *alike])))
            about = Card(self.name(card_id), ids, self._cards.keys())
            # Two printings of a card each have their own id first.
            found.setdefault((about.name, frozenset(ids)), about)
        return tuple(found.values())

    def _find_printed(self) -> dict[tuple[str | None, str | None], list[str]]:
        """Return every id each name has, by type, those you can collect first."""
        printed: dict[tuple[str | None, str | None], list[str]] = {}
        cards = self._cards.items()
        for card_id, card in sorted(cards, key=lambda c: not c[1].get("collectible")):
            if "name" in card:
                key = card["name"], card.get("type")
                printed.setdefault(key, []).append(card_id)
        return printed

    def class_name(self, card_id: str) -> str:
        """Return a hero's class, such as "Death Knight"."""
        card_class = self._cards.get(card_id, {}).get("cardClass", "")
        return CARD_CLASS_NAMES.get(card_class, UNKNOWN_CLASS)

    def named(self, text: str) -> str:
        """Return the name of the card that a whole text names, or "".

        Only letters and digits count, without case or accents.
        """
        return "" if len(text) > _LONGEST_NAME else self._named.get(_plain(text), "")

    def _find_named(self) -> dict[str, str]:
        """Return the name of each card the search finds, by its letters and digits."""
        named: dict[str, str] = {}
        for *_, row in self._playable:
            name = row.cards[0].name
            if plain := _plain(name):
                named.setdefault(plain, name)
        return named

    def search(self, words: str, *filters: str) -> list[Row]:
        """Return the cards that have every word and fit every filter.

        Names that fit best come first. Without words, the cheapest cards do.
        """
        spelled = _spelled(words)
        if not re.search(r"\w", spelled) and (words or not filters):
            return []
        sought = [f" {word}" for word in spelled.split()]
        whole = spelled.replace(" ", "")
        found = [
            (
                0 if words else cost,
                name != whole,
                not name.startswith(whole),
                whole not in name,
                name,
                row,
            )
            for name, starts, everything, fits, cost, row in self._playable
            if fits.issuperset(filters)
            # You can't hear where a name has a space or a hyphen.
            and (all(word in everything for word in sought) or f" {whole}" in starts)
        ]
        return [row for *_, row in sorted(found, key=lambda each: each[:-1])]

    def _find_playable(self) -> list[tuple[str, str, str, set[str], float, Row]]:
        """Return each card you can put in a deck or buy in Battlegrounds once.

        Each comes with its name run together, its name run together from each
        word on, every word it can be found by, the filters it fits and its cost.
        """
        # Printings that read the same are one card, from every set they're in.
        printed: dict[tuple[str, ...], list[dict[str, Any]]] = {}
        for card_id, card in self._cards.items():
            if _is_playable(card):
                facts = tuple(self._facts(card_id, {}))
                printed.setdefault(facts, []).append(card)
        playable = []
        for facts, cards in printed.items():
            line = self.describe(cards[0]["id"], {})
            belongs = _belongs(cards)
            # What you find can be from either game, and only one has sets.
            where = [belongs] if _is_battlegrounds(cards[0]) else _printings(cards)
            details = [*facts, *filter(None, where)]
            # One card's flavor text looks like markup, and nothing is left of it.
            if flavor := card_text(cards[0].get("flavor", ""), []):
                details.append(flavor)
            name = _spelled(self.name(cards[0]["id"])).split()
            starts = "".join(f" {''.join(name[n:])}" for n in range(len(name)))
            everything = f" {_spelled(f'{line} {belongs}')}"
            about = self.about(cards[0]["id"])
            row = Row(line, "\n".join(details), cards=about)
            cost = self.cost(cards[0]["id"])
            fits = _fits(cards[0], cost)
            order = inf if cost is None else cost
            playable.append(("".join(name), starts, everything, fits, order, row))
        return playable

    def describe(self, card_id: str, tags: Mapping[int, int]) -> str:
        """Return a card as one line: name, cost or tier, stats, kind and text.

        ``tags`` are the card's tags in the game, which fill the numbers its
        text leaves open.
        """
        card = self._cards.get(card_id)
        if card is None:
            return "unknown card"
        parts = [self.name(card_id), _tier(card), _price(card, tags)]
        if "attack" in card:
            parts.append(f"{card['attack']}/{_life(card)}")
        kind = " ".join(filter(None, [*_tribes(card), _school(card), _kind(card)]))
        text = _text(card, tags)
        said = ", ".join(filter(None, [*parts, kind]))
        return f"{said}." + (f" {text}" if text else "")

    def details(self, card_id: str, tags: Mapping[int, int], copies: int = 0) -> str:
        """Return a card a fact to a line, as Hearthstone Access reads it."""
        card = self._cards.get(card_id)
        if card is None:
            return "unknown card"
        rarity, *rest = _printings([card])[:2]
        size = f"{copies} {'copy' if copies == 1 else 'copies'}" if copies else ""
        lines = [*self._facts(card_id, tags), rarity, size, *rest]
        return "\n".join(filter(None, lines))

    def _facts(self, card_id: str, tags: Mapping[int, int]) -> list[str]:
        """Return what every printing of a card has in common, a fact to a line.

        The order is what a player who uses Hearthstone Access every day hears.
        """
        card = self._cards[card_id]
        kind, text = _first_up(_kind(card)), _text(card, tags)
        above = [self.name(card_id), _first_up(_tier(card)), _price(card, tags)]
        above.append(_runes(card))
        if card.get("type") == "HERO":
            armor = f"{card['armor']} armor" if "armor" in card else ""
            lines = [*above, kind, armor, text, *self._hero_power(card)]
        else:
            school = _school(card)
            # "Tavern spell" and "Lesser trinket" are one thing, not two.
            if _is_battlegrounds(card) and school:
                kind, school = f"{school} {kind.lower()}", ""
            tribe = _and(_tribes(card)) or school
            lines = [*above, _stats(card), text, tribe, kind]
        return [line for line in lines if line]

    def _hero_power(self, card: dict[str, Any]) -> list[str]:
        card_id = self.id(card.get("heroPowerDbfId", 0))
        power = self._cards.get(card_id)
        if power is None:
            return []
        name = f"Hero Power. {self.name(card_id)}"
        return [name, _price(power, {}), _text(power, {})]


@dataclass(frozen=True)
class Search:
    """A search to open: the cards to look in, and the words to start with, if any."""

    cards: Cards
    words: str


def _is_battlegrounds(card: dict[str, Any]) -> bool:
    return card.get("set") == "BATTLEGROUNDS"


def _tier(card: dict[str, Any]) -> str:
    is_tiered = _is_battlegrounds(card) and "techLevel" in card
    return f"tier {card['techLevel']}" if is_tiered else ""


def _price(card: dict[str, Any], tags: Mapping[int, int]) -> str:
    """Say what a card costs, unless that varies or goes without saying."""
    if "cost" not in card or card.get("hideCost"):
        return ""
    if not _is_battlegrounds(card):
        return f"{card['cost']} mana"
    is_timewarped = card.get("battlegroundsTimewarpCard")
    # Every minion in the tavern costs the same.
    if card.get("type") == "MINION" and not is_timewarped:
        return ""
    # In your hand it costs nothing more, so say the usual price.
    for_sale = tags.get(GameTag.ZONE) == Zone.PLAY
    price = tags.get(GameTag.COST, card["cost"]) if for_sale else card["cost"]
    if is_timewarped:
        return f"{price} chronum"
    in_health = tags.get(GameTag.BACON_COSTS_HEALTH_TO_BUY)
    return f"{price} {'health' if in_health else 'gold'}"


def _runes(card: dict[str, Any]) -> str:
    runes = card.get("runeCost", {}).items()
    return ", ".join(f"{number} {rune.title()}" for rune, number in runes if number)


def _life(card: dict[str, Any]) -> int:
    return card.get("health", card.get("durability", 0))


def _stats(card: dict[str, Any]) -> str:
    if card.get("type") == "LOCATION":
        return f"{_life(card)} durability"
    return f"{card['attack']} {_life(card)}" if "attack" in card else ""


def _text(card: dict[str, Any], tags: Mapping[int, int]) -> str:
    data = tuple(tags.get(tag) for tag in _SCRIPT_DATA)
    # A Triple Reward has its tier in the log. Its text here says 0.
    template = card.get("text", "").replace("Tier 0", f"Tier {data[0] or 'unknown'}")
    return _filled(template, data)


@cache
def _filled(template: str, data: tuple[int | None, ...]) -> str:
    """Fill in a card's text, which takes a while for every card there is."""
    return card_text(template, data)


def _tribes(card: dict[str, Any]) -> list[str]:
    return [race_name(race) for race in card.get("races", [])]


def _school(card: dict[str, Any]) -> str:
    # A trinket's school is LESSER_TRINKET or GREATER_TRINKET.
    return card.get("spellSchool", "").removesuffix("_TRINKET").title()


def _kind(card: dict[str, Any]) -> str:
    kind = card.get("type", "").removeprefix("BATTLEGROUND_")
    return kind.replace("_", " ").lower()


def _first_up(text: str) -> str:
    return text[:1].upper() + text[1:]


def _is_reprint(card: dict[str, Any], other: dict[str, Any]) -> bool:
    """Return whether another card of the same name and type should sound the same.

    For one you can collect, that's another you can collect, not its token or a boss.
    Heroes share names more than any: Lady Vashj is a skin, a boss and a tavern hero,
    each with her own lines. So they need the same artist too, and it has to be known.
    """
    both = card.get("collectible") and other.get("collectible")
    if card.get("type") == "HERO":
        artist = card.get("artist")
        return bool(both and artist and artist == other.get("artist"))
    return bool(both or not card.get("collectible"))


def _is_playable(card: dict[str, Any]) -> bool:
    if "set" not in card:
        return False
    if card.get("isBattlegroundsPoolMinion") or card.get("isBattlegroundsPoolSpell"):
        return True
    # A hero without a cost is only a portrait. The Classic format's copies of
    # old cards went away with it, and a set without a name is hidden.
    return bool(
        card.get("collectible")
        and "cost" in card
        and card["set"] != "VANILLA"
        and set_name(card["set"])
    )


def _fits(card: dict[str, Any], cost: int | None) -> set[str]:
    """Return the filters a card is found under."""
    if card["set"] == "BATTLEGROUNDS":
        return set()  # Its class is only for looks, and it costs gold.
    costs = [] if cost is None else [COSTS[min(cost, len(COSTS) - 1)]]
    return {*_classes(card), *costs}


def _classes(card: dict[str, Any]) -> list[str]:
    classes = card.get("classes") or [card.get("cardClass", "")]
    return [CARD_CLASS_NAMES.get(each) or UNKNOWN_CLASS for each in classes]


def _printings(cards: list[dict[str, Any]]) -> list[str]:
    """Return the rarity, sets and class of a card's printings, a line each.

    Battlegrounds has none of these. What its data says is left from the card's
    other game, or only for looks.
    """
    if _is_battlegrounds(cards[0]):
        return ["", "", ""]
    rarities = [card.get("rarity", "").capitalize() for card in cards]
    sets = [set_name(card.get("set", ""), short=True) for card in cards]
    return [_and(rarities), _and(sets), _and(_classes(cards[0]))]


def _belongs(cards: list[dict[str, Any]]) -> str:
    """Say which class, sets and rarity a card can be found by."""
    if cards[0]["set"] == "BATTLEGROUNDS":
        return "Battlegrounds"  # Its minions have a class, but only for looks.
    parts = [
        _classes(cards[0]),
        [set_name(card["set"]) for card in cards],
        [card.get("rarity", "").capitalize() for card in cards],
    ]
    return ", ".join(filter(None, map(_and, parts)))


def _and(names: list[str]) -> str:
    """Join different names: "Druid, Rogue and Shaman"."""
    different = [*dict.fromkeys(filter(None, names))]
    return " and ".join(filter(None, [", ".join(different[:-1]), *different[-1:]]))


def _plain(text: str) -> str:
    """Return only the letters and digits of a text, without case or accents."""
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(filter(str.isalnum, text))


def _spelled(text: str) -> str:
    """Return text the way it's looked up, however someone who heard it types it.

    Accents, apostrophes, full stops and hyphens don't count. "3 mana" is a cost.
    """
    text = unicodedata.normalize("NFKD", text.lower())
    text = re.sub(r"[\u0300-\u036f'’.]", "", text)
    text = re.sub(r"(?<=\w)-(?=\w)", " ", text)
    # Keep the word by itself too, so "refresh mana" finds "Refresh 2 Mana".
    text = re.sub(r"(\d+) (mana|gold)\b", r"\1\2 \2", text)
    text = re.sub(r"\btier (\d+)", r"tier\1 tier", text)
    return " ".join(re.findall(r"[\w/+-]+", text))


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
        return [card for card in cards if _is_card(card)]
    except (FileNotFoundError, TypeError, ValueError):
        return []


def _is_card(card: Any) -> bool:
    """Return whether every fact used here is what it should be."""
    if not isinstance(card, dict) or not {"id", "name"} <= card.keys():
        return False
    lists = [card[fact] for fact in _LISTS & card.keys()]
    texts = [card[fact] for fact in _TEXTS & card.keys()]
    numbers = [card[fact] for fact in _NUMBERS & card.keys()]
    runes = card.get("runeCost", {})
    return (
        card["id"] != ""
        and all(isinstance(each, list) for each in lists)
        and all(isinstance(text, str) for text in chain(texts, *lists))
        and isinstance(runes, dict)
        # True and False are numbers too, to Python.
        and all(type(n) is int and n >= 0 for n in chain(numbers, runes.values()))
    )


def _download(path: Path) -> None:
    request = urllib.request.Request(CARDS_URL, headers={"Accept-Encoding": "gzip"})
    with urllib.request.urlopen(request, timeout=10) as response:
        body = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
    # Cards leave the data over time, but saved games still have them.
    new = filter(_is_card, json.loads(body))
    cards = {card["id"]: card for card in [*_cached(path), *new]}
    write(path, json.dumps([*cards.values()]).encode())
