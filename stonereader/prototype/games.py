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

_MODES = {
    GameType.GT_VS_AI: "Practice",
    GameType.GT_VS_FRIEND: "Friendly",
    GameType.GT_ARENA: "Arena",
    GameType.GT_UNDERGROUND_ARENA: "Underground Arena",
    GameType.GT_RANKED: "Ranked",
    GameType.GT_CASUAL: "Casual",
    GameType.GT_TAVERNBRAWL: "Tavern Brawl",
}
_FORMATS = {
    FormatType.FT_WILD: "Wild",
    FormatType.FT_STANDARD: "Standard",
    FormatType.FT_CLASSIC: "Classic",
    FormatType.FT_TWIST: "Twist",
}
_RESULTS = {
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
        except (OSError, ValueError) as exc:
            logger.warning("could not read %s: %s", session, exc)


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
    if "BATTLEGROUNDS" in GameType(log.game_type).name:
        text = "Battlegrounds replays aren't readable yet."
        return Game(f"Battlegrounds, {when}", [Row(text, text)])
    table = Table(cards, FriendlyPlayerExporter(log.trees[0]).export() or 1)
    rows = tell(log.trees, table)
    result = _RESULTS.get(PlayState(table.players[True].tag(GameTag.PLAYSTATE)))
    opponent = cards.class_name(table.hero(False).card_id)
    turns = table.players[True].tag(GameTag.TURN)
    mode = _MODES.get(GameType(log.game_type), "Other mode")
    if log.game_type in (GameType.GT_RANKED, GameType.GT_CASUAL):
        mode = f"{mode} {_FORMATS.get(FormatType(log.format_type), '')}".strip()
    parts = [
        f"{result or 'Unfinished'} against {opponent}",
        log.deck or cards.class_name(table.hero(True).card_id),
        f"{turns} turn{'s' * (turns != 1)}",
        mode,
        when,
    ]
    return Game(", ".join(parts), rows)


def _when(log: GameLog) -> str:
    at = log.started
    return f"{at:%B} {at.day}, {at.hour % 12 or 12}:{at:%M %p}"
