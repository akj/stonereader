"""Turns the logged games into pages for the window."""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from datetime import datetime
from itertools import chain, takewhile
from pathlib import Path

from hearthstone.enums import GameTag, GameType, PlayState, Zone
from hslog import packets
from hslog.export import FriendlyPlayerExporter

from stonereader.prototype import battlegrounds
from stonereader.prototype.cards import Cards
from stonereader.prototype.logs import (
    GameLog,
    brief_games,
    games,
    save,
    sessions,
    some_games,
)
from stonereader.prototype.pages import Page, Row, notice
from stonereader.prototype.story import tell
from stonereader.prototype.table import Table, walk
from stonereader.prototype.wording import FORMATS, count, day

logger = logging.getLogger(__name__)

_MODES: dict[int, str] = {
    GameType.GT_UNKNOWN: "Unknown mode",
    GameType.GT_VS_AI: "Practice",
    GameType.GT_VS_FRIEND: "Friendly",
    GameType.GT_ARENA: "Arena",
    GameType.GT_UNDERGROUND_ARENA: "Underground Arena",
    GameType.GT_RANKED: "Ranked",
    GameType.GT_CASUAL: "Casual",
    GameType.GT_TAVERNBRAWL: "Tavern Brawl",
}
BATTLEGROUNDS = {mode for mode in GameType if "BATTLEGROUNDS" in mode.name}
_DUOS = {mode for mode in BATTLEGROUNDS if "DUO" in mode.name}
_COUNTED = (GameType.GT_RANKED, GameType.GT_CASUAL)
_RESULTS: dict[int, str] = {
    PlayState.WON: "Won",
    PlayState.LOST: "Lost",
    PlayState.TIED: "Tied",
}


@dataclass(frozen=True)
class Result:
    """A game you won or lost, and where to find it again.

    That's by its seed and start, or in StoneReader's copy of the file it came from.
    A file doesn't say which of your decks you played, so then the deck is "".
    """

    seed: str
    started: datetime
    deck: str
    against: str
    won: bool
    file: Path | None = None


@dataclass(frozen=True)
class GamePage(Page):
    """One game, and its result if it's of a kind that counts in your record.

    One from a file has StoneReader's copy of it, and only counts if you say so.
    """

    started: datetime
    result: Result | None = None
    file: Path | None = None
    is_counted: bool = False
    is_unreadable: bool = False


# You can log in, which lists your decks, without playing a game.
_LOGS = ("Power.log", "Decks.log")


def save_logs(logs_dir: Path, saved_dir: Path) -> list[Page]:
    """Save every game and deck list Hearthstone still has a log for.

    What couldn't be saved comes back as pages to list, so it isn't lost quietly.
    """
    problems: list[str] = []
    try:
        found = sessions(logs_dir)
    except OSError as exc:
        logger.exception("could not look in %s", logs_dir)
        found = []
        problems.append(f"StoneReader could not look for new games: {exc}")
    for session in found:
        for name in _LOGS:
            try:
                save(session / name, saved_dir / session.name / f"{name}.gz")
            except OSError as exc:
                logger.exception("could not save %s from %s", name, session)
                problems.append(f"StoneReader could not save {session.name}: {exc}")
    return [notice(text) for text in problems]


def load_games(saved_dir: Path, cards: Cards) -> Iterator[GamePage]:
    """Yield every saved game, newest first."""
    for log in games(saved_dir):
        yield _read_or_explain(log, cards)


def load_some(
    saved_dir: Path, cards: Cards, results: Iterable[Result]
) -> Iterator[GamePage]:
    """Yield the saved games with these results, newest first."""
    for log in some_games(saved_dir, ((each.seed, each.started) for each in results)):
        yield _read_or_explain(log, cards)


def load_results(saved_dir: Path, cards: Cards) -> tuple[list[Result], set[str]]:
    """Return each Ranked or Casual game you won or lost with your decks.

    And the seeds of the games you watched, which never count.
    """
    results, watched = [], set()
    for log in brief_games(saved_dir):
        if log.watched:
            watched.add(log.seed)
        if log.deck is None or log.game_type not in _COUNTED:
            continue
        try:
            table = Table(cards, me(log))
            for tree in log.trees:
                for packet in chain.from_iterable(map(walk, tree.packets)):
                    table.apply(packet)
        except Exception:  # The games list says that this one can't be read.
            logger.exception("could not tell who won the game from %s", log.started)
            continue
        if result := _result(log, table):
            results.append(result)
    # You can have a game twice, if you only watched the rest of it.
    return [each for each in results if each.seed not in watched], watched


def _result(log: GameLog, table: Table) -> Result | None:
    """Return what a game adds to a record, or None if it's not one that counts."""
    state = table.players[True].tag(GameTag.PLAYSTATE)
    is_over = state in (PlayState.WON, PlayState.LOST)
    if log.watched or log.game_type not in _COUNTED or not is_over:
        return None
    deck = log.deck.number if log.deck else ""
    won = state == PlayState.WON
    return Result(log.seed, log.started, deck, table.classes[False], won)


def _read_or_explain(log: GameLog, cards: Cards) -> GamePage:
    """Keep one unreadable game from hiding the rest."""
    try:
        return read_game(log, cards)
    except Exception as exc:
        logger.exception("could not read the game from %s", log.started)
        text = f"StoneReader could not read this game: {exc!r}"
        return _told(log, [Row(text, text)], "Unreadable game")


def read_game(log: GameLog, cards: Cards) -> GamePage:
    """Tell one game, whatever its mode."""
    if log.game_type in _DUOS:
        text = "Battlegrounds Duos replays aren't readable yet."
        return _told(log, [Row(text, text)], "Battlegrounds Duos")
    if not log.trees:
        raise ValueError("its log can't be read")
    table = Table(cards, me(log))
    if log.game_type in BATTLEGROUNDS:
        rows = battlegrounds.tell(log.trees, table)
        return _told(
            log,
            rows,
            rows[-1].text,
            table.name(table.hero(True)),
            count(battlegrounds.rounds(table), "round"),
            "Battlegrounds",
        )
    rows = tell(log.trees, table)
    if not rows:
        text = "Hearthstone's log has no plays for this game."
        rows = [Row(text, text)]
    result = _RESULTS.get(table.players[True].tag(GameTag.PLAYSTATE), "Unfinished")
    turns = table.turn(True)
    mode = _MODES.get(log.game_type, "Other mode")
    if log.game_type in _COUNTED:
        mode = f"{mode} {FORMATS.get(log.format_type, '')}".strip()
    page = _told(
        log,
        rows,
        f"{result} against {table.classes[False]}",
        log.deck.name if log.deck else table.classes[True],
        count(turns, "turn"),
        mode,
    )
    return replace(page, result=_result(log, table))


def _told(log: GameLog, rows: list[Row], *parts: str) -> GamePage:
    """Title a game with what tells it from the others, then when it was."""
    watched = ["Watched"] if log.watched else []
    title = ", ".join([*watched, *parts, _when(log)])
    return GamePage(title, rows, log.started)


def me(log: GameLog) -> int:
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
    return f"{day(at)}, {at.hour % 12 or 12}:{at:%M %p}"
