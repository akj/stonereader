"""Your wins and losses, and the games behind them."""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Iterator
from dataclasses import replace
from functools import partial
from heapq import merge
from pathlib import Path

from stonereader.prototype.cards import Cards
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
        own, self._watched = load_results(saved_dir, cards)
        self._own = _once(own)

    def all_decks(self) -> Page:
        """Return your whole record, with the games you've counted until now."""
        files = self._replays.counted()
        played = [each for each in files if each.seed not in self._watched]
        results = _once([*self._own, *played])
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
        if noted and noted != result:
            # It was watched, or StoneReader knows a card now that it didn't then.
            try:
                self._replays.count(page.file, result)
            except OSError:
                logger.exception("could not correct what %s counts as", page.file)
        started = result.started if result else page.started
        page = replace(page, result=result, started=started)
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
        files = (
            # One that was damaged since doesn't say when it was played.
            marked(replace(page, started=each.started), is_counted=True)
            for each in results
            if each.file
            for page in self._replays.read([each.file], self._cards)
        )
        return merge(logged, files, key=lambda page: page.started, reverse=True)


def _once(results: list[Result]) -> list[Result]:
    """Return each game once, newest first. Your own goes before a file of it."""
    best_last = sorted(results, key=lambda each: (each.file is None, each.started))
    games = {each.seed or each.file: each for each in best_last}
    return sorted(games.values(), key=lambda each: each.started, reverse=True)


def record(results: list[Result]) -> str:
    """Say wins, losses and how many percent you won, if there's anything to win."""
    games = len(results)
    wins = sum(result.won for result in results)
    losses = games - wins
    text = f"{count(wins, 'win')}, {losses} {'loss' if losses == 1 else 'losses'}"
    # Half a percent counts as a whole one.
    return f"{text}, {(100 * wins + games // 2) // games} percent" if games else text
