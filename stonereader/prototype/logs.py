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
import os
import re
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from itertools import chain, groupby
from pathlib import Path
from typing import Any

from hslog import LogParser
from hslog.exceptions import NoSuchEnum

logger = logging.getLogger(__name__)

_SESSION = "Hearthstone_%Y_%m_%d_%H_%M_%S"
_GAME_STARTS = re.compile(
    rb"^D (\S+) GameState\.DebugPrintPower\(\) - +CREATE_GAME", re.MULTILINE
)
_SEED = re.compile(rb"tag=GAME_SEED value=(\d+)")
_QUEUED = re.compile(
    r"^I (\S+) Finding Game With Deck:\s*^I \S+ ### (.+?)\s*$", re.MULTILINE
)
_UNREADABLE = (OSError, EOFError, ValueError, zlib.error)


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
    return sorted(
        (path.parent for path in folder.glob(f"Hearthstone_*/{log}")),
        key=lambda session: session.name,
        reverse=True,
    )


def save(session: Path, saved_dir: Path) -> None:
    """Copy a session's logs, unless nothing was added since the last copy."""
    for name in ("Power.log", "Decks.log"):
        log, copy = session / name, saved_dir / session.name / f"{name}.gz"
        try:
            changed = log.stat().st_mtime_ns
        except FileNotFoundError:  # Not every session logs decks.
            continue
        if copy.exists() and copy.stat().st_mtime_ns == changed:
            continue
        copy.parent.mkdir(parents=True, exist_ok=True)
        # Another StoneReader may be saving the same session.
        partial = copy.with_suffix(f".{os.getpid()}.partial")
        with log.open("rb") as lines, partial.open("wb") as file:
            with gzip.GzipFile(fileobj=file, mode="wb") as packed:
                # Power.log repeats each packet once it's on screen.
                packed.writelines(
                    line
                    for line in lines
                    if name != "Power.log" or b"GameState." in line[:40]
                )
            # Hearthstone will delete the original, so this must reach the disk.
            file.flush()
            os.fsync(file.fileno())
        os.utime(partial, ns=(changed, changed))
        partial.replace(copy)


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
    try:
        began = datetime.strptime(session.name, _SESSION)
        log = _unpack(session / "Power.log.gz")
    except _UNREADABLE:  # One broken session must not hide the others.
        logger.exception("could not read %s", session)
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
        seed = _SEED.search(log, start, start + 4096)
        yield _Stretch(at, seed[1] if seed else str(at).encode(), deck, log[start:end])
        end = start


def _read(stretches: list[_Stretch]) -> GameLog:
    """Parse one game from its start and any reconnects."""
    parser = LogParser()
    for stretch in stretches:
        for line in stretch.log.decode("utf-8", "replace").splitlines():
            # The options offered to the player aren't part of the story.
            if "Option" not in line[:60]:
                _read_line(parser, line)
    parser.flush()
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
    except _UNREADABLE:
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
    return gzip.decompress(path.read_bytes())
