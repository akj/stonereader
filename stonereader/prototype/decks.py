"""Your decks, as Hearthstone last listed them, and the cards in each."""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from itertools import groupby
from pathlib import Path

from hearthstone import deckstrings

from stonereader.prototype.cards import Cards
from stonereader.prototype.logs import Deck, decks
from stonereader.prototype.pages import Page, Row, notice
from stonereader.prototype.wording import FORMATS, count, day, listed

logger = logging.getLogger(__name__)


@dataclass
class _Entry:
    """A card in a deck. E.T.C., Band Manager and a few others bring more."""

    card_id: str
    name: str
    # A card newer than the card data has no cost yet.
    cost: int | None
    copies: int
    brings: list[str]


def load_decks(saved_dir: Path, cards: Cards) -> list[Page]:
    """Return a page for each deck, the last one played first."""
    pages = []
    for deck, played in decks(saved_dir):
        try:
            pages.append(_page(deck, played, cards))
        except Exception as exc:  # One odd deck must not hide the others.
            logger.exception("could not read the deck %s", deck.name)
            text = f"StoneReader could not read this deck: {exc!r}"
            pages.append(notice(text, f"{deck.name}, unreadable"))
    return pages


def _page(deck: Deck, played: datetime | None, cards: Cards) -> Page:
    parsed = deckstrings.Deck.from_deckstring(deck.code)
    kind = f"{FORMATS.get(parsed.format, '')} {cards.class_name(cards.id(parsed.heroes[0]))}"
    parts = [deck.name, kind.strip()]
    if played is not None:
        parts.append(f"last played {day(played)}")
    brings: dict[int, list[str]] = defaultdict(list)
    for number, _copies, owner in parsed.sideboards:
        brings[owner].append(cards.id(number))
    entries = []
    for number, copies in parsed.cards:
        card = cards.id(number)
        name, cost = cards.name(card), cards.cost(card)
        brought = brings[number]
        if card and cost is None and brought:
            # Zilliax costs what its modules do. The rest of it is only looks.
            brought = [each for each in brought if cards.name(each) != name]
            costs = [cards.cost(each) for each in brought]
            cost = sum(filter(None, costs)) if None not in costs else None
        entries.append(_Entry(card, name, cost, copies, brought))
    entries.sort(key=lambda entry: (entry.cost is None, entry.cost or 0, entry.name))
    rows = []
    for cost, group in groupby(entries, key=lambda entry: entry.cost):
        same = list(group)
        inside = [_row(entry, cards) for entry in same]
        size = count(sum(entry.copies for entry in same), "card")
        text = f"{'Unknown cost' if cost is None else f'{cost} mana'}, {size}"
        details = "\n".join(row.details for row in inside)
        rows += [Row(text, details, heading=True), *inside]
    title = ", ".join(parts)
    return Page(title, rows) if rows else notice("This deck has no cards yet", title)


def _row(entry: _Entry, cards: Cards) -> Row:
    text = entry.name
    if entry.copies > 1:
        text += f", {entry.copies} copies"
    if entry.brings:
        text += f", with {listed(map(cards.name, entry.brings))}"
    shown = [entry.card_id, *entry.brings]
    return Row(text, "\n".join(cards.describe(card_id, {}) for card_id in shown))
