"""Your decks, as Hearthstone last listed them: their cards and their record."""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path

from hearthstone import deckstrings

from stonereader.prototype.cards import Cards
from stonereader.prototype.games import Result
from stonereader.prototype.kept import Kept
from stonereader.prototype.logs import Deck, decks
from stonereader.prototype.pages import Page, Row, notice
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


def load_decks(saved_dir: Path, cards: Cards, results: list[Result]) -> list[Page]:
    """Return a page for all your decks, then one for each, last played first."""
    pages = []
    for same, played in decks(saved_dir):
        deck, numbers = same[0], {each.number for each in same}
        its = [result for result in results if result.deck in numbers]
        if played is None:
            about = ["no games yet"]
        else:
            about = [_record(its), f"last played {day(played)}"]
        pages.append(_read_or_explain(deck, about, cards, its))
    if pages:
        rows = _against(results) or notice("No games won or lost yet").rows
        pages.insert(0, Page(f"All decks, {_record(results)}", rows))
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


def _read_or_explain(
    deck: Deck,
    about: list[str],
    cards: Cards,
    results: list[Result],
    is_kept: bool = False,
) -> DeckPage:
    """Keep one odd deck from hiding the others."""
    try:
        page = _page(deck, about, cards, results)
    except Exception as exc:
        logger.exception("could not read the deck %s", deck.name)
        text = f"StoneReader could not read this deck: {exc!r}"
        page = notice(text, f"{deck.name}, unreadable")
    return DeckPage(page.title, page.rows, deck, is_kept)


def _record(results: list[Result]) -> str:
    wins = sum(result.won for result in results)
    losses = len(results) - wins
    return f"{count(wins, 'win')}, {losses} {'loss' if losses == 1 else 'losses'}"


def _against(results: list[Result]) -> list[Row]:
    """Return the record against each class, the one you met most first."""
    rows = []
    for against, _met in Counter(each.against for each in results).most_common():
        record = _record([each for each in results if each.against == against])
        text = f"Against {against}, {record}"
        rows.append(Row(text, text))
    return rows


def _page(deck: Deck, about: list[str], cards: Cards, results: list[Result]) -> Page:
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
    if against := _against(results):
        details = "\n".join(row.details for row in against)
        rows += [Row(_record(results), details, heading=True), *against]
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
