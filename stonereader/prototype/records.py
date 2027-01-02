"""Your wins and losses, and the games behind them."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from functools import partial
from heapq import merge
from pathlib import Path

from stonereader.prototype.cards import Cards
from stonereader.prototype.games import GamePage, Result, load_games, load_results
from stonereader.prototype.pages import Page, Row, notice
from stonereader.prototype.replays import Replays
from stonereader.prototype.wording import count

_LATEST = 20


class Records:
    """The results of your own games, and of those from files that you counted."""

    def __init__(self, saved_dir: Path, cards: Cards, replays: Replays) -> None:
        self._saved_dir = saved_dir
        self._cards = cards
        self._replays = replays
        self._own = load_results(saved_dir, cards)

    def all_decks(self) -> Page:
        """Return your whole record, with the games you've counted until now."""
        # A game of your own can be in a file too, even in two.
        found = [*self._replays.counted(), *self._own]
        games = {each.seed or each.file: each for each in found}
        results = sorted(games.values(), key=lambda each: each.started, reverse=True)
        rows = self.rows(results) or notice("No games won or lost yet").rows
        return Page(f"All decks, {record(results)}", rows)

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
        seeds = {each.seed for each in results if each.file is None}
        own = load_games(self._saved_dir, self._cards, seeds)
        copies = (each.file for each in results if each.file)
        files = self._replays.read(copies, self._cards)
        return merge(own, files, key=lambda page: page.started, reverse=True)


def record(results: list[Result]) -> str:
    """Say wins, losses and how many percent you won, if there's anything to win."""
    games = len(results)
    wins = sum(result.won for result in results)
    losses = games - wins
    text = f"{count(wins, 'win')}, {losses} {'loss' if losses == 1 else 'losses'}"
    # Half a percent counts as a whole one.
    return f"{text}, {(100 * wins + games // 2) // games} percent" if games else text
