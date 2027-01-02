"""Your decks, as Hearthstone last listed them: their cards and their record."""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import groupby
from pathlib import Path

from hearthstone import deckstrings

from stonereader.prototype.cards import Cards
from stonereader.prototype.kept import Kept
from stonereader.prototype.logs import Deck, decks
from stonereader.prototype.pages import Page, Row, notice
from stonereader.prototype.records import Records, record
from stonereader.prototype.wording import FORMATS, count, day, listed

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DeckPage(Page):
    """One deck. Hearthstone has it, unless StoneReader keeps it."""

    deck: Deck
    is_kept: bool


@dataclass
class _Entry:
    """A card in a deck. E.T.C., Band Manager and a few others bring more."""

    card_id: str
    name: str
    # A card newer than the card data has no cost yet.
    cost: int | None
    copies: int
    brings: list[str]


def load_decks(saved_dir: Path, cards: Cards, records: Records) -> list[Page]:
    """Return a page for each deck Hearthstone has, last played first."""
    pages = []
    for same, played in decks(saved_dir):
        results = records.with_deck({each.number for each in same})
        if played is None:
            about = ["no games yet"]
        else:
            about = [record(results), f"last played {day(played)}"]
        pages.append(_read_or_explain(same[0], about, cards, records.rows(results)))
    return pages


def load_kept(kept: Kept, cards: Cards) -> list[Page]:
    """Return a page for each deck StoneReader keeps itself."""
    try:
        return [kept_page(deck, cards) for deck in kept.decks()]
    except Exception as exc:
        logger.exception("could not read the kept decks")
        return [notice(f"StoneReader could not read the decks it keeps: {exc}")]


def kept_page(deck: Deck, cards: Cards) -> DeckPage:
    return _read_or_explain(deck, ["kept in StoneReader"], cards, [], is_kept=True)


def copied_page(deck: Deck, kept: Kept, cards: Cards) -> DeckPage:
    """Return the page of a deck you copied, which may be kept already."""
    # If that can't be read, you can still look, and trying to keep it says what's wrong.
    try:
        same, about = kept.same(deck), "not kept"
    except Exception:
        logger.exception("could not read the kept decks")
        same, about = None, "couldn't check if it's kept"
    if same:
        return kept_page(same, cards)
    return _read_or_explain(deck, [about], cards, [])


def _read_or_explain(
    deck: Deck,
    about: list[str],
    cards: Cards,
    its_record: list[Row],
    is_kept: bool = False,
) -> DeckPage:
    """Keep one odd deck from hiding the others."""
    try:
        page = _page(deck, about, cards, its_record)
    except Exception as exc:
        logger.exception("could not read the deck %s", deck.name)
        text = f"StoneReader could not read this deck: {exc!r}"
        page = notice(text, ", ".join([deck.name, "unreadable", *about]))
    return DeckPage(page.title, page.rows, deck, is_kept)


def _page(deck: Deck, about: list[str], cards: Cards, its_record: list[Row]) -> Page:
    parsed = deckstrings.Deck.from_deckstring(deck.code)
    kind = f"{FORMATS.get(parsed.format, '')} {cards.class_name(cards.id(parsed.heroes[0]))}"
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
        details = "\n\n".join(row.details for row in inside)
        rows += [Row(text, details, heading=True), *inside]
    rows = rows or notice("This deck has no cards yet").rows
    if its_record:
        whole, *parts = its_record
        details = "\n".join(row.details for row in parts)
        rows += [replace(whole, details=details, heading=True), *parts]
    return Page(", ".join([deck.name, kind.strip(), *about]), rows)


def _row(entry: _Entry, cards: Cards) -> Row:
    text = entry.name
    if entry.copies > 1:
        text += f", {entry.copies} copies"
    if entry.brings:
        text += f", with {listed(map(cards.name, entry.brings))}"
    shown = [entry.card_id, *entry.brings]
    details = [cards.details(entry.card_id, {}, entry.copies)]
    details += [cards.details(card_id, {}) for card_id in entry.brings]
    return Row(text, "\n\n".join(details), cards=cards.about(*shown))
