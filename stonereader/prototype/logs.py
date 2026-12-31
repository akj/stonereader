"""Finds the games in Hearthstone's own session logs.

Hearthstone keeps a folder per session, named for when it started, and deletes
old ones itself. ``Power.log`` holds every game in the session and
``Decks.log`` names the deck each one was queued with.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, time, timedelta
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
_QUEUED = re.compile(r"^I (\S+) Finding Game With Deck:\s*^I \S+ ### (.+?)\s*$", re.M)


@dataclass(frozen=True)
class GameLog:
    """One game's packets, and what the log says around them."""

    started: datetime
    deck: str
    trees: tuple[Any, ...]
    game_type: int
    format_type: int


def sessions(logs_dir: Path) -> list[Path]:
    """Return the session folders that recorded a game, newest first."""
    return sorted(
        (path.parent for path in logs_dir.glob("Hearthstone_*/Power.log")),
        key=lambda session: session.name,
        reverse=True,
    )


def games(session: Path) -> Iterator[GameLog]:
    """Yield a session's games in the order they were played."""
    began = datetime.strptime(session.name, _SESSION)
    log = (session / "Power.log").read_bytes()
    starts = [(match.start(), match[1]) for match in _GAME_STARTS.finditer(log)]
    ends = [start for start, _ in starts[1:]] + [len(log)]
    queued = _queued_decks(session, began)
    previous = began
    pending: list[tuple[int, int, datetime]] = []
    for (start, stamp), end in zip(starts, ends, strict=True):
        at = _moment(began, stamp.decode())
        if pending and _seed(log, start) != _seed(log, pending[0][0]):
            yield _read(log, pending, queued, previous)
            previous = pending[-1][2]
            pending = []
        pending.append((start, end, at))
    if pending:
        yield _read(log, pending, queued, previous)


def _read(
    log: bytes,
    spans: list[tuple[int, int, datetime]],
    queued: list[tuple[datetime, str]],
    previous: datetime,
) -> GameLog:
    """Parse one game. A reconnect starts the same game again in a new span."""
    parser = LogParser()
    for start, end, _ in spans:
        for line in log[start:end].decode("utf-8", "replace").splitlines():
            # Each packet is logged twice. PowerTaskList repeats it on screen.
            # The options offered to the player aren't part of the story.
            if "GameState." in line[:40] and "Option" not in line[:60]:
                _read_line(parser, line)
    parser.flush()
    started = spans[0][2]
    deck = next((n for at, n in reversed(queued) if previous <= at <= started), "")
    return GameLog(
        started=started,
        deck=deck,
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
        text = (session / "Decks.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return [(_moment(began, stamp), name) for stamp, name in _QUEUED.findall(text)]


def _moment(began: datetime, stamp: str) -> datetime:
    """Date a log time. Logs have no date, and a session can pass midnight."""
    at = datetime.combine(began, time.fromisoformat(stamp[:15]))
    return at if at >= began.replace(microsecond=0) else at + timedelta(days=1)


def _seed(log: bytes, start: int) -> bytes:
    match = _SEED.search(log, start, start + 4096)
    return match[1] if match else str(start).encode()
