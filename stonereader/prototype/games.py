"""Turns the logged games into what the window shows: a title and its rows."""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import takewhile
from pathlib import Path

from hearthstone.enums import FormatType, GameTag, GameType, PlayState, Zone
from hslog import packets
from hslog.export import FriendlyPlayerExporter

from stonereader.prototype import battlegrounds
from stonereader.prototype.cards import Cards
from stonereader.prototype.logs import GameLog, games, save, sessions
from stonereader.prototype.story import Row, tell
from stonereader.prototype.table import Table
from stonereader.prototype.wording import count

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
_DUOS = {mode for mode in _BATTLEGROUNDS if "DUO" in mode.name}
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


def save_games(logs_dir: Path, saved_dir: Path) -> list[Game]:
    """Save every game Hearthstone still has a log for.

    What couldn't be saved comes back as games to list, so it isn't lost quietly.
    """
    problems: list[str] = []
    try:
        found = sessions(logs_dir)
    except OSError as exc:
        logger.exception("could not look in %s", logs_dir)
        found = []
        problems.append(f"StoneReader could not look for new games: {exc}")
    for session in found:
        for name in ("Power.log", "Decks.log"):
            try:
                save(session / name, saved_dir / session.name / f"{name}.gz")
            except OSError as exc:
                logger.exception("could not save %s from %s", name, session)
                problems.append(f"StoneReader could not save {session.name}: {exc}")
    return [Game(text, [Row(text, text)]) for text in problems]


def load_games(saved_dir: Path, cards: Cards) -> Iterator[Game]:
    """Yield every saved game, newest first."""
    for log in games(saved_dir):
        yield _read_or_explain(log, cards)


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
    if log.game_type in _DUOS:
        text = "Battlegrounds Duos replays aren't readable yet."
        return Game(f"Battlegrounds Duos, {when}", [Row(text, text)])
    if not log.trees:
        raise ValueError("its log can't be read")
    table = Table(cards, _me(log))
    if log.game_type in _BATTLEGROUNDS:
        rows = battlegrounds.tell(log.trees, table)
        parts = [
            rows[-1].text,
            table.name(table.hero(True)),
            count(battlegrounds.rounds(table), "round"),
            "Battlegrounds",
            when,
        ]
        return Game(", ".join(parts), rows)
    rows = tell(log.trees, table)
    if not rows:
        text = "Hearthstone's log has no plays for this game."
        rows = [Row(text, text)]
    result = _RESULTS.get(table.players[True].tag(GameTag.PLAYSTATE), "Unfinished")
    turns = table.players[True].tag(GameTag.TURN)
    mode = _MODES.get(log.game_type, "Other mode")
    if log.game_type in (GameType.GT_RANKED, GameType.GT_CASUAL):
        mode = f"{mode} {_FORMATS.get(log.format_type, '')}".strip()
    parts = [
        f"{result} against {table.classes[False]}",
        log.deck or table.classes[True],
        count(turns, "turn"),
        mode,
        when,
    ]
    return Game(", ".join(parts), rows)


def _me(log: GameLog) -> int:
    """Return the player whose cards the log can see."""
    for tree in log.trees:
        # A reconnect starts by listing every card, with only your hand face up.
        # A card the opponent shows later must not count as yours.
        listed = takewhile(lambda p: not isinstance(p, packets.Block), tree.packets)
        entities = [p for p in listed if isinstance(p, packets.FullEntity)]
        face_up = Counter(
            dict(entity.tags).get(GameTag.CONTROLLER)
            for entity in entities
            if entity.card_id and dict(entity.tags).get(GameTag.ZONE) == Zone.HAND
        )
        found = max(face_up, key=face_up.__getitem__, default=None)
        # A game that reconnects early may not show either hand at first.
        if found := found or FriendlyPlayerExporter(tree).export():
            return found
    return 1


def _when(log: GameLog) -> str:
    at = log.started
    return f"{at:%B} {at.day}, {at.hour % 12 or 12}:{at:%M %p}"
