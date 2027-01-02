"""Saves Hearthstone's own session logs, and finds the games in them.

Hearthstone keeps a folder per session, named for when it started, and deletes
old ones itself. ``Power.log`` holds every game in the session and
``Decks.log`` names the deck each one was queued with.

``save`` keeps a compressed copy of both. A copy has the log's own lines, and
its games are told from them each time, so whatever StoneReader learns to read
or say better reaches old games too.
"""

from __future__ import annotations

import gzip
import logging
import re
import zlib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta
from itertools import chain, groupby, takewhile
from os import SEEK_END
from pathlib import Path
from threading import Lock
from time import time_ns
from typing import Any

from hslog import LogParser
from hslog.exceptions import NoSuchEnum

from stonereader.prototype.files import write

logger = logging.getLogger(__name__)

_SESSION = "Hearthstone_%Y_%m_%d_%H_%M_%S"
_GAME_STARTS = re.compile(rb"D (\S+) GameState\.DebugPrintPower\(\) - +CREATE_GAME")
# With what follows it, so that one cut short is no seed at all.
_SEED = re.compile(rb"tag=GAME_SEED value=(\d+)\s")
# A deck is listed when you log in, edit it or queue with it.
_DECK = re.compile(
    r"^I (\S+) (Finding Game With Deck:\s*^I \S+ )?### (.+?)\s*"
    r"^I \S+ # Deck ID: (\d+)\s*^I \S+ (\S+)",
    re.MULTILINE,
)
# What Hearthstone logs when you start and stop watching someone else play.
_SPECTATING = b" =========="
_FIRST_TURN = b" Entity=GameEntity tag=STEP value=MAIN_"
_DAMAGED = (gzip.BadGzipFile, EOFError, zlib.error)
_PIECE = 1024 * 1024
# Windows won't replace a copy while another thread reads it.
_copies = Lock()


@dataclass(frozen=True)
class Deck:
    """A deck's name, the code for its cards, and Hearthstone's number for it.

    Only the number stays the same when you edit it.
    """

    name: str
    code: str
    number: str


@dataclass(frozen=True)
class GameLog:
    """One game's packets, and what the log says around them.

    The seed tells it from every other game. A file may not say what it is.
    """

    seed: str
    started: datetime
    deck: Deck | None
    watched: bool
    trees: tuple[Any, ...]
    game_type: int
    format_type: int


@dataclass(frozen=True)
class _Stretch:
    """A game's lines from its start, or from a reconnect, to whatever is next."""

    at: datetime
    seed: bytes
    deck: Deck | None
    log: bytes
    watched: bool = False


@dataclass(frozen=True)
class _Listed:
    """A deck as Hearthstone listed it at one moment."""

    at: datetime
    queued: bool
    deck: Deck


def sessions(folder: Path) -> list[Path]:
    """Return the session folders, newest first. Not all of them have a game."""
    try:
        found = [each for each in folder.iterdir() if _began(each)]
    except FileNotFoundError:  # Nothing has been saved yet.
        return []
    return sorted(found, key=lambda session: session.name, reverse=True)


def _began(session: Path) -> datetime | None:
    """Return when a session started, or None if it isn't Hearthstone's folder."""
    try:
        return datetime.strptime(session.name, _SESSION)
    except ValueError:
        return None


def save(log: Path, copy: Path) -> None:
    """Add to the copy whatever a log says that it doesn't yet."""
    try:
        with log.open("rb") as lines:
            now = b"".join(
                [
                    line
                    for line in lines
                    # Power.log repeats each packet once it's on screen.
                    if log.name != "Power.log"
                    or b"GameState." in line[:40]
                    or _SPECTATING in line[:40]
                ]
            )
    except FileNotFoundError:  # Not every session has both logs.
        return
    saved = damaged = b""
    try:
        saved = _unpack(copy)
    except FileNotFoundError:
        pass
    except _DAMAGED:
        damaged = copy.read_bytes()
    # The first copies left out which games you watched.
    if not now.startswith(saved) and not _unmarked(now).startswith(saved):
        raise OSError(f"Hearthstone's {log.name} no longer has all that was saved")
    if now == saved:
        return
    if damaged:
        # Someone might still rescue what the log no longer has.
        write(copy.with_name(f"{copy.name}.{time_ns()}.damaged"), damaged)
    packed = gzip.compress(now, compresslevel=6)
    with _copies:
        write(copy, packed)


def _unmarked(log: bytes) -> bytes:
    """Return a log without what it says about watching."""
    kept, at = [], 0
    for start, end in _lines(log, _SPECTATING):
        kept.append(log[at:start])
        at = end
    return b"".join([*kept, log[at:]])


def games(folder: Path) -> Iterator[GameLog]:
    """Yield every game in Hearthstone's sessions or the saved ones, newest first."""
    return map(_read, _by_game(folder))


def some_games(
    folder: Path, wanted: Iterable[tuple[str, datetime]]
) -> Iterator[GameLog]:
    """Yield the games with these seeds and starts, newest first, and read no further.

    A seed isn't enough, as a game you left and came back to can be there twice.
    """
    left = set(wanted)
    for found in _by_game(folder) if left else ():
        key = found[0].seed.decode(), found[0].at
        if key in left:
            yield _read(found)
            left.remove(key)
            if not left:
                return


def brief_games(folder: Path) -> Iterator[GameLog]:
    """Yield the games you queued a deck for or watched, cut down to who won.

    That takes a moment, where reading every game takes half a minute.
    """
    return (
        _read([_brief(each) for each in found])
        for found in _by_game(folder)
        if found[0].deck or any(each.watched for each in found)
    )


def _by_game(folder: Path) -> Iterator[list[_Stretch]]:
    """Yield each game's start and reconnects, in order. The newest game is first."""
    stretches = chain.from_iterable(map(_stretches, sessions(folder)))
    # A reconnect starts the same game again, which its seed gives away. If
    # Hearthstone had to restart, it does so in the next session.
    for _, again in groupby(stretches, key=lambda stretch: stretch.seed):
        yield [*again][::-1]


def lone_game(log: bytes, written: datetime) -> GameLog:
    """Read a game whose log was saved by itself, within a day of its start."""
    first = next(_starts(log), None)
    if first is None:
        raise ValueError("no game in this log")
    stamp = first[1].decode("utf-8", "replace")
    # A ZIP rounds its times, so the log can seem older than its first line.
    [started] = _dated(written - timedelta(hours=23), [stamp])
    start = first.start()
    seed = _seed(log, start, len(log)) or b""
    marks = _marks(log)
    # It may only have the end of it, if it was cut from where the game starts.
    ends = next((not on for mark, on in marks if mark > start), False)
    watched = ends or _is_watched(marks, start)
    return _read([_Stretch(started, seed, deck=None, log=log, watched=watched)])


def current(logs_dir: Path) -> GameLog | None:
    """Return the last game in the newest session, over or not."""
    found = sessions(logs_dir)
    newest = chain.from_iterable(_stretches(each, whole=False) for each in found[:1])
    older = chain.from_iterable(_stretches(each, whole=False) for each in found[1:])
    last = next(newest, None)
    if last is None:
        return None
    if last.deck is not None:
        return _read([last])  # It was queued just before, so it's all here.
    # It may have begun in the session before, if Hearthstone had to restart.
    before = takewhile(lambda each: each.seed == last.seed, chain(newest, older))
    return _read([last, *before][::-1])


def decks(saved_dir: Path) -> list[tuple[list[Deck], datetime | None]]:
    """Return the decks Hearthstone has now, and when each was last played.

    The last one played comes first, and any never seen played come last. Decks
    that share a name and every card come together.
    """
    current: dict[str, Deck] = {}
    played: dict[str, datetime] = {}
    for session in sessions(saved_dir):
        found = _listed(session)
        current = current or {listed.deck.number: listed.deck for listed in found}
        for listed in reversed(found):
            if listed.queued:
                played.setdefault(listed.deck.number, listed.at)
    alike: dict[tuple[str, str], list[Deck]] = {}
    for deck in sorted(current.values(), key=lambda deck: deck.name):
        alike.setdefault((deck.name, deck.code), []).append(deck)
    found = [
        (
            same,
            max((played[d.number] for d in same if d.number in played), default=None),
        )
        for same in alike.values()
    ]
    return sorted(found, key=lambda each: each[1] or datetime.min, reverse=True)


def _stretches(session: Path, whole: bool = True) -> Iterator[_Stretch]:
    """Yield a session's games and reconnects, newest first.

    Unless you want the whole session, this stops a game or more before the last.
    """
    began = datetime.strptime(session.name, _SESSION)
    try:
        if whole:
            log = _contents(session, "Power.log")
        else:
            log = _end(session / "Power.log", began)
    except FileNotFoundError:  # You logged in without playing a game.
        return
    except (OSError, *_DAMAGED):
        # A game without a log is listed as unreadable, which says what's gone.
        logger.exception("could not read %s", session)
        yield _Stretch(began, session.name.encode(), deck=None, log=b"")
        return
    found = list(_starts(log))
    times = _dated(began, [match[1].decode("utf-8", "replace") for match in found])
    queued = [listed for listed in _listed(session) if listed.queued]
    marks = _marks(log)
    end = len(log)
    for number in reversed(range(len(found))):
        start, at = found[number].start(), times[number]
        # A game's deck was queued since the one before it began.
        previous = times[number - 1] if number else began
        decks = [each.deck for each in queued if previous <= each.at <= at]
        seed = _seed(log, start, end) or f"{session.name} {number}".encode()
        deck = decks[-1] if decks else None
        yield _Stretch(at, seed, deck, log[start:end], _is_watched(marks, start))
        end = start


def _marks(log: bytes) -> list[tuple[int, bool]]:
    """Find where you start watching someone else play, and where you stop."""
    return [
        (start, b" End Spectator " not in log[start:end])
        for start, end in _lines(log, _SPECTATING)
    ]


def _is_watched(marks: list[tuple[int, bool]], start: int) -> bool:
    """Return whether you were watching when a game started."""
    return next((on for mark, on in reversed(marks) if mark < start), False)


def _starts(log: bytes) -> Iterator[re.Match[bytes]]:
    """Find where games start."""
    for start, _end in _lines(log, b"CREATE_GAME"):
        if match := _GAME_STARTS.match(log, start):
            yield match


def _lines(log: bytes, text: bytes, start: int = 0) -> Iterator[tuple[int, int]]:
    """Find the lines with a text, in a moment even in a log of 100 MB."""
    at = log.find(text, start)
    while at >= 0:
        end = log.find(b"\n", at) + 1 or len(log)
        yield log.rfind(b"\n", 0, at) + 1, end
        at = log.find(text, end)


def _seed(log: bytes, start: int, end: int) -> bytes | None:
    """Return what tells the game that starts here from every other."""
    match = _SEED.search(log, start, min(end, start + 4096))
    return match[1] if match else None


def _brief(stretch: _Stretch) -> _Stretch:
    """Cut a game down to its opening, which shows who's who, and who won."""
    log = stretch.log
    turn, _end = next(_lines(log, _FIRST_TURN), (len(log), 0))
    won = [log[start:end] for start, end in _lines(log, b" tag=PLAYSTATE ", turn)]
    return replace(stretch, log=b"".join([log[:turn], *won]))


def _read(stretches: list[_Stretch]) -> GameLog:
    """Parse one game from its start and any reconnects."""
    parser = LogParser()
    for stretch in stretches:
        for line in stretch.log.decode("utf-8", "replace").splitlines():
            # The options offered aren't part of the story, and Hearthstone's own log
            # repeats each packet, which would only take twice as long to read.
            if "GameState." in line[:40] and "Option" not in line[:60]:
                _read_line(parser, line)
    try:
        parser.flush()
    except Exception as exc:  # The game broke off in a line hslog waits to finish.
        logger.debug("skipped the end of a log: %s", exc)
    # A copy may say so after a reconnect, but not at the start.
    watched = any(stretch.watched for stretch in stretches)
    return GameLog(
        seed=stretches[0].seed.decode(),
        started=stretches[0].at,
        # Whatever you queued with before isn't what you watched.
        deck=None if watched else stretches[0].deck,
        watched=watched,
        trees=tuple(parser.games),
        game_type=int(parser.game_meta.get("GameType", 0)),
        format_type=int(parser.game_meta.get("FormatType", 0)),
    )


def _read_line(parser: LogParser, line: str) -> None:
    try:
        parser.read_line(line)
    except NoSuchEnum as exc:
        # Every expansion adds names hslog doesn't know yet. Skipping a line
        # that opens a block would close the wrong block later, so read it
        # again with the name as a number, which hslog accepts.
        known = line.replace(f"={exc.value}", "=0")
        if known != line:
            _read_line(parser, known)
    except Exception as exc:  # One odd line must not lose the whole game.
        logger.debug("skipped a log line: %s", exc)


def _listed(session: Path) -> list[_Listed]:
    """Return every deck a session listed, in order, repeats included."""
    try:
        began = datetime.strptime(session.name, _SESSION)
        text = _contents(session, "Decks.log").decode("utf-8", "replace")
    except (ValueError, OSError, *_DAMAGED):
        return []
    found = list(_DECK.finditer(text))
    times = _dated(began, [match[1] for match in found])
    return [
        _Listed(at, bool(match[2]), deck=Deck(match[3], match[5], number=match[4]))
        for at, match in zip(times, found, strict=True)
    ]


def _dated(began: datetime, stamps: list[str]) -> list[datetime]:
    """Date a log's times, which have no date. Midnight sets the clock back.

    A garbled time counts as the one before it.
    """
    dated = []
    last = began
    for stamp in stamps:
        try:
            at = datetime.combine(last, time.fromisoformat(stamp[:15]))
            last = at if at >= last else at + timedelta(days=1)
        except (TypeError, ValueError):  # Not a time, or one with a time zone.
            pass
        dated.append(last)
    return dated


def _contents(session: Path, name: str) -> bytes:
    """Read a log, whether it's Hearthstone's own or a saved copy."""
    try:
        return (session / name).read_bytes()
    except FileNotFoundError:
        return _unpack(session / f"{name}.gz")


def _end(path: Path, began: datetime) -> bytes:
    """Read a log's last game and the one before it, and maybe some of an older one.

    An evening can fill 600 MB, which takes half a second to read.
    """
    with path.open("rb") as log:
        # Its times have no date. Past a day, only the whole log tells which it is.
        is_dated = datetime.now() - began < timedelta(days=1)
        at = log.seek(0, SEEK_END) if is_dated else 0
        seeds: set[bytes] = set()
        while at and len(seeds) < 2:
            at = log.seek(max(0, at - _PIECE))
            # A start split between two pieces is missed, so this reads on past it.
            piece = log.read(_PIECE)
            found = (
                _seed(piece, start.start(), len(piece)) for start in _starts(piece)
            )
            seeds.update(filter(None, found))
        log.seek(at)
        return log.read()


def _unpack(path: Path) -> bytes:
    with _copies:
        packed = path.read_bytes()
    if not packed:  # gzip would call this an empty log.
        raise EOFError(f"{path} is empty")
    return gzip.decompress(packed)
