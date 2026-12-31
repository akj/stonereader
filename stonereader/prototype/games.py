"""Turns the logged games into what the window shows: a title and its rows."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from hearthstone.enums import FormatType, GameTag, GameType, PlayState
from hslog.export import FriendlyPlayerExporter

from stonereader.prototype.cards import Cards
from stonereader.prototype.logs import GameLog, games, sessions
from stonereader.prototype.story import Row, tell
from stonereader.prototype.table import Table

logger = logging.getLogger(__name__)

_MODES: dict[int, str] = {
    GameType.GT_VS_AI: "Practice",
    GameType.GT_VS_FRIEND: "Friendly",
    GameType.GT_ARENA: "Arena",
    GameType.GT_UNDERGROUND_ARENA: "Underground Arena",
    GameType.GT_RANKED: "Ranked",
    GameType.GT_CASUAL: "Casual",
    GameType.GT_TAVERNBRAWL: "Tavern Brawl",
}
_BATTLEGROUNDS = {mode for mode in GameType if "BATTLEGROUNDS" in mode.name}
_FORMATS: dict[int, str] = {
    FormatType.FT_WILD: "Wild",
    FormatType.FT_STANDARD: "Standard",
    FormatType.FT_CLASSIC: "Classic",
    FormatType.FT_TWIST: "Twist",
}
_RESULTS: dict[int, str] = {
    PlayState.WON: "Won",
    PlayState.LOST: "Lost",
    PlayState.TIED: "Tied",
}


@dataclass(frozen=True)
class Game:
    """A game as the window lists it."""

    title: str
    rows: list[Row]


def load_games(logs_dir: Path, cards: Cards) -> Iterator[Game]:
    """Yield every game Hearthstone still has a log for, newest first."""
    for session in sessions(logs_dir):
        try:
            for log in games(session):
                yield _read_or_explain(log, cards)
        except Exception:  # One broken session must not hide the others.
            logger.exception("could not read %s", session)


def _read_or_explain(log: GameLog, cards: Cards) -> Game:
    """Keep one unreadable game from hiding the rest."""
    try:
        return read_game(log, cards)
    except Exception as exc:
        logger.exception("could not read the game from %s", log.started)
        text = f"StoneReader could not read this game: {exc!r}"
        return Game(f"Unreadable game, {_when(log)}", [Row(text, text)])


def read_game(log: GameLog, cards: Cards) -> Game:
    """Tell one game, whatever its mode."""
    when = _when(log)
    if log.game_type in _BATTLEGROUNDS:
        text = "Battlegrounds replays aren't readable yet."
        return Game(f"Battlegrounds, {when}", [Row(text, text)])
    # A game that reconnects early may not show whose hand is whose at first.
    found = (FriendlyPlayerExporter(tree).export() for tree in log.trees)
    table = Table(cards, next(filter(None, found), 1))
    rows = tell(log.trees, table)
    result = _RESULTS.get(table.players[True].tag(GameTag.PLAYSTATE), "Unfinished")
    turns = table.players[True].tag(GameTag.TURN)
    mode = _MODES.get(log.game_type, "Other mode")
    if log.game_type in (GameType.GT_RANKED, GameType.GT_CASUAL):
        mode = f"{mode} {_FORMATS.get(log.format_type, '')}".strip()
    parts = [
        f"{result} against {table.classes[False]}",
        log.deck or table.classes[True],
        f"{turns} turn{'s' * (turns != 1)}",
        mode,
        when,
    ]
    return Game(", ".join(parts), rows)


def _when(log: GameLog) -> str:
    at = log.started
    return f"{at:%B} {at.day}, {at.hour % 12 or 12}:{at:%M %p}"
