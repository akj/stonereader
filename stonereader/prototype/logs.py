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
_QUEUED = re.compile(
    r"^I (\S+) Finding Game With Deck:\s*^I \S+ ### (.+?)\s*$", re.MULTILINE
)


@dataclass(frozen=True)
class GameLog:
    """One game's packets, and what the log says around them."""

    started: datetime
    deck: str
    trees: tuple[Any, ...]
    game_type: int
    format_type: int


@dataclass(frozen=True)
class _Span:
    """Where one game's lines are in the log."""

    start: int
    end: int
    at: datetime
    seed: bytes


def sessions(logs_dir: Path) -> list[Path]:
    """Return the session folders that recorded a game, newest first."""
    return sorted(
        (path.parent for path in logs_dir.glob("Hearthstone_*/Power.log")),
        key=lambda session: session.name,
        reverse=True,
    )


def games(session: Path) -> Iterator[GameLog]:
    """Yield a session's games, newest first."""
    began = datetime.strptime(session.name, _SESSION)
    log = (session / "Power.log").read_bytes()
    found = list(_GAME_STARTS.finditer(log))
    starts = [match.start() for match in found]
    times = _dated(began, [match[1].decode("utf-8", "replace") for match in found])
    # A reconnect starts the same game again, which its seed gives away.
    spans: list[list[_Span]] = []
    for start, end, at in zip(starts, [*starts[1:], len(log)], times, strict=True):
        seed = _seed(log, start)
        if not spans or spans[-1][0].seed != seed:
            spans.append([])
        spans[-1].append(_Span(start, end, at, seed))
    queued = _queued_decks(session, began)
    for number in reversed(range(len(spans))):
        previous = spans[number - 1][-1].at if number else began
        yield _read(log, spans[number], queued, previous)


def _read(
    log: bytes,
    spans: list[_Span],
    queued: list[tuple[datetime, str]],
    previous: datetime,
) -> GameLog:
    """Parse one game. Its deck was queued since the game before it began."""
    parser = LogParser()
    for span in spans:
        for line in log[span.start : span.end].decode("utf-8", "replace").splitlines():
            # Each packet is logged twice. PowerTaskList repeats it on screen.
            # The options offered to the player aren't part of the story.
            if "GameState." in line[:40] and "Option" not in line[:60]:
                _read_line(parser, line)
    parser.flush()
    started = spans[0].at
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


def _seed(log: bytes, start: int) -> bytes:
    match = _SEED.search(log, start, start + 4096)
    return match[1] if match else str(start).encode()
