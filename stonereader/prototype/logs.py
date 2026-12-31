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
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from itertools import chain, groupby
from pathlib import Path
from time import time_ns
from typing import Any

from hslog import LogParser
from hslog.exceptions import NoSuchEnum

from stonereader.prototype.files import write

logger = logging.getLogger(__name__)

_SESSION = "Hearthstone_%Y_%m_%d_%H_%M_%S"
_GAME_STARTS = re.compile(
    rb"^D (\S+) GameState\.DebugPrintPower\(\) - +CREATE_GAME", re.MULTILINE
)
_SEED = re.compile(rb"tag=GAME_SEED value=(\d+)")
_QUEUED = re.compile(
    r"^I (\S+) Finding Game With Deck:\s*^I \S+ ### (.+?)\s*$", re.MULTILINE
)
_DAMAGED = (gzip.BadGzipFile, EOFError, zlib.error)


@dataclass(frozen=True)
class GameLog:
    """One game's packets, and what the log says around them."""

    started: datetime
    deck: str
    trees: tuple[Any, ...]
    game_type: int
    format_type: int


@dataclass(frozen=True)
class _Stretch:
    """A game's lines from its start, or from a reconnect, to whatever is next."""

    at: datetime
    seed: bytes
    deck: str
    log: bytes


def sessions(folder: Path, log: str = "Power.log") -> list[Path]:
    """Return the session folders that recorded a game, newest first."""
    try:
        found = [each for each in folder.iterdir() if _began(each)]
    except FileNotFoundError:  # Nothing has been saved yet.
        return []
    found = [session for session in found if (session / log).exists()]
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
                    if log.name != "Power.log" or b"GameState." in line[:40]
                ]
            )
    except FileNotFoundError:  # Not every session logs decks.
        return
    saved = damaged = b""
    try:
        saved = _unpack(copy)
    except FileNotFoundError:
        pass
    except _DAMAGED:
        damaged = copy.read_bytes()
    if not now.startswith(saved):
        raise OSError(f"Hearthstone's {log.name} no longer has all that was saved")
    if now == saved:
        return
    if damaged:
        # Someone might still rescue what the log no longer has.
        write(copy.with_name(f"{copy.name}.{time_ns()}.damaged"), damaged)
    write(copy, gzip.compress(now, compresslevel=6))


def games(saved_dir: Path) -> Iterator[GameLog]:
    """Yield every saved game, newest first."""
    saved = sessions(saved_dir, "Power.log.gz")
    stretches = chain.from_iterable(map(_stretches, saved))
    # A reconnect starts the same game again, which its seed gives away. If
    # Hearthstone had to restart, it does so in the next session.
    for _, again in groupby(stretches, key=lambda stretch: stretch.seed):
        yield _read([*again][::-1])


def _stretches(session: Path) -> Iterator[_Stretch]:
    """Yield a session's games and reconnects, newest first."""
    began = datetime.strptime(session.name, _SESSION)
    try:
        log = _unpack(session / "Power.log.gz")
    except (OSError, *_DAMAGED):
        # A game without a log is listed as unreadable, which says what's gone.
        logger.exception("could not read %s", session)
        yield _Stretch(began, session.name.encode(), deck="", log=b"")
        return
    found = list(_GAME_STARTS.finditer(log))
    times = _dated(began, [match[1].decode("utf-8", "replace") for match in found])
    queued = _queued_decks(session, began)
    end = len(log)
    for number in reversed(range(len(found))):
        start, at = found[number].start(), times[number]
        # A game's deck was queued since the one before it began.
        previous = times[number - 1] if number else began
        deck = next((name for t, name in reversed(queued) if previous <= t <= at), "")
        match = _SEED.search(log, start, min(end, start + 4096))
        seed = match[1] if match else f"{session.name} {number}".encode()
        yield _Stretch(at, seed, deck, log[start:end])
        end = start


def _read(stretches: list[_Stretch]) -> GameLog:
    """Parse one game from its start and any reconnects."""
    parser = LogParser()
    for stretch in stretches:
        for line in stretch.log.decode("utf-8", "replace").splitlines():
            # The options offered to the player aren't part of the story.
            if "Option" not in line[:60]:
                _read_line(parser, line)
    try:
        parser.flush()
    except Exception as exc:  # The game broke off in a line hslog waits to finish.
        logger.debug("skipped the end of a log: %s", exc)
    return GameLog(
        started=stretches[0].at,
        deck=stretches[0].deck,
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


def _queued_decks(session: Path, began: datetime) -> list[tuple[datetime, str]]:
    try:
        text = _unpack(session / "Decks.log.gz").decode("utf-8", "replace")
    except (OSError, *_DAMAGED):
        return []
    found = _QUEUED.findall(text)
    times = _dated(began, [stamp for stamp, _ in found])
    return [(at, name) for at, (_, name) in zip(times, found, strict=True)]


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


def _unpack(path: Path) -> bytes:
    packed = path.read_bytes()
    if not packed:  # gzip would call this an empty log.
        raise EOFError(f"{path} is empty")
    return gzip.decompress(packed)
