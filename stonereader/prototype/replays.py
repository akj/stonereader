"""Opens replay files from other programs, and keeps a copy of each one.

There are two kinds. HSReplay is XML. Hearthstone Deck Tracker's is a ZIP with
the game's own log in it. Games the old app saved are kept the same way.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import time
import zipfile
from codecs import BOM_UTF8
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime
from itertools import chain
from pathlib import Path
from threading import get_ident
from typing import Any
from xml.etree import ElementTree

from hearthstone.enums import BlockType, GameTag, PlayState
from hslog.packets import Block, TagChange
from hsreplay.document import HSReplayDocument

from stonereader.prototype.cards import Cards
from stonereader.prototype.files import old_app, write
from stonereader.prototype.games import GamePage, read_game
from stonereader.prototype.logs import GameLog, lone_game
from stonereader.prototype.pages import Page, notice
from stonereader.prototype.table import walk

logger = logging.getLogger(__name__)

KINDS = ("*.hsreplay", "*.xml", "*.hdtreplay")
_LOG = "output_log.txt"
_OLD_GAMES = "SELECT file_path FROM replays"
_COPY = re.compile(r"[0-9a-f]{32}")


class Replays:
    """The replay files StoneReader has a copy of, each once."""

    def __init__(self, home: Path) -> None:
        self._home = home
        self._folder = home / "files"

    def load(self, cards: Cards) -> Iterator[Page]:
        try:
            self._bring_over()
        except Exception as exc:
            logger.exception("could not bring over the old app's games")
            yield notice(f"StoneReader could not bring over your old games: {exc}")
        # Something else put there isn't a copy, which Remove would delete.
        kept = [each for each in self._folder.iterdir() if _COPY.fullmatch(each.name)]
        for path in kept:
            try:
                yield _page(path, cards)
            except FileNotFoundError:  # You've removed it since.
                continue
            except Exception as exc:
                logger.exception("could not read %s", path)
                text = f"StoneReader could not read this file: {exc!r}"
                page = notice(text, "From a file, Unreadable game")
                yield GamePage(page.title, page.rows, _written(path), path)

    def open(self, path: Path, cards: Cards) -> GamePage:
        """Read a game from a file and keep it. Without a game it raises ValueError."""
        self._folder.mkdir(parents=True, exist_ok=True)
        copy = self._folder / _name(path)
        # A copy that was damaged since has another name by now.
        is_kept = copy.exists() and _name(copy) == copy.name
        try:
            page = _page(copy if is_kept else path, cards)
        except OSError:
            raise
        except Exception as exc:
            logger.warning("could not open %s: %r", path, exc)
            raise ValueError("no game StoneReader can read") from exc
        if not is_kept:
            _copy(path, copy)
        return replace(page, file=copy)

    def remove(self, file: Path) -> None:
        """Delete a copy. The file it came from isn't touched."""
        file.unlink()

    def _bring_over(self) -> None:
        """Copy each game the old app saved, once. Then you can remove them too."""
        self._folder.mkdir(parents=True, exist_ok=True)
        list_of_done = self._folder / "old games.json"
        done = json.loads(list_of_done.read_bytes()) if list_of_done.exists() else []
        found = [saved for (saved,) in old_app(self._home, _OLD_GAMES)]
        for saved in [saved for saved in found if saved not in done]:
            path = Path(saved)
            try:
                _copy(path, self._folder / _name(path))
            except FileNotFoundError:
                logger.warning("the old app's %s is gone", path)
            except OSError:  # Another program may have it open, so try next time.
                logger.exception("could not bring over %s", path)
                continue
            write(list_of_done, json.dumps(done := [*done, saved]).encode())


def _name(path: Path) -> str:
    """Name a copy by what's in it, so the same game is never kept twice."""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:32]


def _copy(path: Path, copy: Path) -> None:
    """Copy a file and when it was written, which may be all that dates a game.

    Nothing else comes along, such as being read-only.
    """
    # The same file can be opened while the old app's games come over.
    partial = copy.with_name(f"{copy.name}.{get_ident()}.partial")
    shutil.copyfile(path, partial)
    os.utime(partial, ns=(time.time_ns(), path.stat().st_mtime_ns))
    partial.replace(copy)


def _written(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime)


def _page(path: Path, cards: Cards) -> GamePage:
    log = _read_log(path) if zipfile.is_zipfile(path) else _read_xml(path)
    # A reconnect makes it two, but still the same game.
    seeds = [dict(tree.packets[0].tags).get(GameTag.GAME_SEED) for tree in log.trees]
    if len(seeds) > 1 and (None in seeds or len({*seeds}) > 1):
        raise ValueError("more than one game in a file")
    # A file that's cut short can still start like a game.
    if not any(map(_is_news, chain.from_iterable(tree.packets for tree in log.trees))):
        raise ValueError("nothing happens in this game")
    page = read_game(log, cards)
    return replace(page, title=f"From a file, {page.title}", file=path)


def _is_news(packet: Any) -> bool:
    """Return whether someone plays a card, attacks or ends the game here."""
    return any(
        each.type in (BlockType.PLAY, BlockType.ATTACK)
        if isinstance(each, Block)
        else isinstance(each, TagChange)
        and each.tag == GameTag.PLAYSTATE
        and each.value in (PlayState.WON, PlayState.LOST, PlayState.TIED)
        for each in walk(packet)
    )


def _read_log(path: Path) -> GameLog:
    with zipfile.ZipFile(path) as packed:
        written = datetime(*packed.getinfo(_LOG).date_time)
        return lone_game(packed.read(_LOG).removeprefix(BOM_UTF8), written)


def _read_xml(path: Path) -> GameLog:
    xml = ElementTree.parse(path)
    # The library writes these, but doesn't read them back.
    about = next(xml.iter("Game")).attrib
    # It's said to be UTC, but it's the time it was where the game was played.
    at = about.get("ts")
    started = datetime.fromisoformat(at).replace(tzinfo=None) if at else _written(path)
    return GameLog(
        started=started,
        deck=None,
        watched=False,
        trees=tuple(HSReplayDocument.from_xml(xml).to_packet_tree()),
        game_type=int(about.get("type") or 0),
        format_type=int(about.get("format") or 0),
    )
