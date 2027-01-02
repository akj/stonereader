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
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from itertools import chain
from pathlib import Path
from threading import get_ident
from typing import Any
from xml.etree import ElementTree

from hearthstone.enums import BlockType, CardType, GameTag, GameType, PlayState
from hslog.packets import Block, CreateGame, FullEntity, TagChange
from hsreplay.document import HSReplayDocument

from stonereader.prototype.cards import Cards
from stonereader.prototype.files import old_app, write
from stonereader.prototype.games import GamePage, read_game
from stonereader.prototype.logs import GameLog, lone_game
from stonereader.prototype.pages import Page, notice
from stonereader.prototype.table import entity_id, walk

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
                if _name(path) != path.name:
                    raise ValueError("it was damaged since it was copied")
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
        with self._snapshot(path) as (snapshot, copy):
            try:
                # Once it's kept, the copy says when it was written.
                page = _page(copy if _is_whole(copy) else snapshot, cards)
            except Exception as exc:
                logger.warning("could not read a game in %s: %r", path, exc)
                raise ValueError("no game StoneReader can read") from exc
            _keep(snapshot, copy)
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
                with self._snapshot(path) as (snapshot, copy):
                    _keep(snapshot, copy)
            except OSError:
                # Another program may have it open, or its drive isn't there now.
                logger.exception("could not bring over %s", path)
                continue
            write(list_of_done, json.dumps(done := [*done, saved]).encode())

    @contextmanager
    def _snapshot(self, path: Path) -> Iterator[tuple[Path, Path]]:
        """Copy a file, so that the same one is named, read and kept.

        When it was written comes along, which may be all that dates a game. Nothing
        else does, such as being read-only.
        """
        self._folder.mkdir(parents=True, exist_ok=True)
        # Another file can come in at the same time.
        snapshot = self._folder / f"{get_ident()}.partial"
        try:
            shutil.copyfile(path, snapshot)
            os.utime(snapshot, ns=(time.time_ns(), path.stat().st_mtime_ns))
            yield snapshot, self._folder / _name(snapshot)
        finally:
            snapshot.unlink(missing_ok=True)


def _name(path: Path) -> str:
    """Name a copy by what's in it, so the same game is never kept twice."""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:32]


def _is_whole(copy: Path) -> bool:
    """Return whether there's a copy that hasn't been damaged since."""
    try:
        return _name(copy) == copy.name
    except FileNotFoundError:
        return False


def _keep(snapshot: Path, copy: Path) -> None:
    if not _is_whole(copy):
        snapshot.replace(copy)


def _written(path: Path) -> datetime:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime)
    except OSError:  # Windows knows no time before 1970, or after 3000.
        return datetime.min


def _page(path: Path, cards: Cards) -> GamePage:
    log = _read_log(path) if zipfile.is_zipfile(path) else _read_xml(path)
    # A reconnect makes it two, but still the same game.
    seeds = [dict(tree.packets[0].tags).get(GameTag.GAME_SEED) for tree in log.trees]
    if len(seeds) > 1 and (None in seeds or len({*seeds}) > 1):
        raise ValueError("more than one game in a file")
    if not all(map(_adds_up, log.trees)):
        raise ValueError("it isn't one game for two players, or it's damaged")
    # A file that's cut short can still start like a game.
    if not any(map(_is_news, chain.from_iterable(tree.packets for tree in log.trees))):
        raise ValueError("nothing happens in this game")
    page = read_game(replace(log, game_type=log.game_type or _mode(log)), cards)
    return replace(page, title=f"From a file, {page.title}", file=path)


def _adds_up(tree: Any) -> bool:
    """Return whether this is one game for two, and says who's who twice alike.

    Nothing else in it shows that a file is damaged.
    """
    start, *rest = tree.packets
    # Mercenaries has more. In XML, those after the second aren't with the others.
    players = [*start.players, *(p for p in rest if isinstance(p, CreateGame.Player))]
    cards = [each for each in rest if isinstance(each, FullEntity)]
    listed = [
        (entity_id(each.entity), dict(each.tags)) for each in (start, *players, *cards)
    ]
    known = dict(listed)
    right: list[tuple[int, int, int | None]] = [
        (entity_id(start.entity), CardType.GAME, None)
    ]
    for player in players:
        place, number = entity_id(player.entity), player.player_id
        hero = known[place].get(GameTag.HERO_ENTITY, 0)
        right += [(place, CardType.PLAYER, number), (hero, CardType.HERO, number)]
    said = []
    for place, _kind, _number in right:
        tags = known.get(place, {})
        said.append((place, tags.get(GameTag.CARDTYPE), tags.get(GameTag.CONTROLLER)))
    return (
        not any(isinstance(each, CreateGame) for each in rest)
        and len(players) == len({player.player_id for player in players}) == 2
        and right == said
        and all(tags.get(GameTag.ENTITY_ID, place) == place for place, tags in listed)
    )


def _mode(log: GameLog) -> GameType:
    """Tell Battlegrounds by its players, for an older file that doesn't say."""
    players = chain.from_iterable(tree.packets[0].players for tree in log.trees)
    tags = {tag for player in players for tag, value in player.tags if value}
    if GameTag.BACON_DUO_TEAM_ID in tags:
        return GameType.GT_BATTLEGROUNDS_DUO
    if GameTag.PLAYER_TECH_LEVEL in tags:
        return GameType.GT_BATTLEGROUNDS
    return GameType.GT_UNKNOWN


def _is_news(packet: Any) -> bool:
    """Return whether a card is played, an attack is over or the game ends here."""
    return any(
        # The XML ones all say they're over, even if they stop right there.
        each.ended and each.packets and each.type in (BlockType.PLAY, BlockType.ATTACK)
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
