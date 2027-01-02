"""Your wins and losses, and the games behind them."""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime
from functools import partial
from heapq import merge
from pathlib import Path

from stonereader.prototype.cards import UNKNOWN_CLASS, Cards
from stonereader.prototype.games import GamePage, Result, load_results, load_some
from stonereader.prototype.pages import Page, Row, notice
from stonereader.prototype.replays import Replays, marked
from stonereader.prototype.wording import count

logger = logging.getLogger(__name__)

_LATEST = 20


class Records:
    """The results of your own games, and of those from files that you counted."""

    def __init__(self, saved_dir: Path, cards: Cards, replays: Replays) -> None:
        self._saved_dir = saved_dir
        self._cards = cards
        self._replays = replays
        # What each file said when it was last read. Its note may not say so yet.
        self._checked: dict[Path | None, GamePage] = {}
        own, self._watched = load_results(saved_dir, cards)
        self._own = self._once(own)

    def all_decks(self) -> Page:
        """Return your whole record, with the games you've counted until now."""
        results = self._once([*self._own, *self._counted()])
        rows = self.rows(results) or notice("No games won or lost yet").rows
        return Page(f"All decks, {record(results)}", rows)

    def check(self, page: GamePage) -> GamePage:
        """Say whether a game from a file counts, and correct what was noted of it.

        Only for the window's own thread, as it can change the note.
        """
        if page.file is None:
            return page
        noted = self._replays.noted(page.file)
        # If it was damaged since, the note is all there is to go by.
        result = noted if page.is_unreadable else page.result
        if result and result.seed in self._watched:
            result = None
        if noted and result and result.against == UNKNOWN_CLASS:
            # There may just be no card data this time.
            result = replace(result, against=noted.against)
        if noted and noted != result:
            # It was watched, or StoneReader knows a card now that it didn't then.
            try:
                self._replays.count(page.file, result)
            except OSError:
                logger.exception("could not correct what %s counts as", page.file)
        started = result.started if result else page.started
        page = replace(page, result=result, started=started)
        self._checked[page.file] = page
        return marked(page, is_counted=noted is not None and result is not None)

    def with_deck(self, numbers: set[str]) -> list[Result]:
        """Return the results of a deck, by any number it has, newest first."""
        return [each for each in self._own if each.deck in numbers]

    def rows(self, results: list[Result]) -> list[Row]:
        """Say a record as a whole, lately, and against each class you met.

        The class you met most comes first. Each row can read the games it counts.
        """
        parts = [("", results)] if results else []
        if len(results) > _LATEST:
            parts.append((f"Last {_LATEST} games, ", results[:_LATEST]))
        for against, _met in Counter(each.against for each in results).most_common():
            met = [each for each in results if each.against == against]
            parts.append((f"Against {against}, ", met))
        rows = []
        for start, its in parts:
            text = start + record(its)
            rows.append(Row(text, text, games=partial(self._games, its)))
        return rows

    def _games(self, results: list[Result]) -> Iterator[GamePage]:
        """Read the games behind a record, newest first."""
        own = (each for each in results if each.file is None)
        logged = load_some(self._saved_dir, self._cards, own)
        # These don't say that they count. You may take one back with this still open.
        files = (
            # One that was damaged since doesn't say when it was played.
            replace(page, started=each.started)
            for each in results
            if each.file
            for page in self._replays.read([each.file], self._cards)
        )
        return merge(logged, files, key=lambda page: page.started, reverse=True)

    def _counted(self) -> list[Result]:
        """Return what the files you counted add, by what each said when last read."""
        found = []
        for noted in self._replays.counted():
            page = self._checked.get(noted.file)
            result = page.result if page else noted
            if result and result.seed not in self._watched:
                found.append(result)
        return found

    def _once(self, results: list[Result]) -> list[Result]:
        """Return each game once, newest first.

        Your own goes before a file of it, and a file before one that can't be read.
        """

        def worth(result: Result) -> tuple[bool, bool, datetime]:
            page = self._checked.get(result.file)
            can_read = page is None or not page.is_unreadable
            return result.file is None, can_read, result.started

        games = {each.seed or each.file: each for each in sorted(results, key=worth)}
        return sorted(games.values(), key=lambda each: each.started, reverse=True)


def record(results: list[Result]) -> str:
    """Say wins, losses and how many percent you won, if there's anything to win."""
    games = len(results)
    wins = sum(result.won for result in results)
    losses = games - wins
    text = f"{count(wins, 'win')}, {losses} {'loss' if losses == 1 else 'losses'}"
    if not games:
        return text
    # Half a percent counts as a whole one.
    percent = (100 * wins + games // 2) // games
    if wins and losses:  # It isn't all of them, or none.
        percent = min(max(percent, 1), 99)
    return f"{text}, {percent} percent"
