"""Replay files from other programs, made here from a real game without its names."""

from __future__ import annotations

import sqlite3
import zipfile
from datetime import datetime
from pathlib import Path

import pytest
from hslog import LogParser
from hsreplay.document import HSReplayDocument

from stonereader.prototype.logs import _read_line
from stonereader.prototype.replays import Replays
from tests.test_prototype import CARDS, REWIND, WIN, play

TITLE = (
    "From a file, Won against Death Knight, Warrior, 9 turns, Ranked Wild, "
    "January 3, 2:27 AM"
)


def hsreplay(path: Path, *logs: str) -> Path:
    parser = LogParser()
    # Other programs know the date, which the log itself doesn't say.
    parser._current_date = datetime(2026, 1, 3, 2)
    for line in "".join(logs).splitlines():
        _read_line(parser, line)
    about = {"hs_game_type": "7", "format": "1"}
    document = HSReplayDocument.from_parser(parser, game_meta=about)
    path.write_text(document.to_xml(), "utf-8")
    return path


def hdtreplay(path: Path, log: str) -> Path:
    with zipfile.ZipFile(path, "w") as packed:
        ended = zipfile.ZipInfo("output_log.txt", (2026, 1, 3, 2, 45, 0))
        packed.writestr(ended, log)
    return path


def kept(home: Path) -> list[str]:
    return [page.title for page in Replays(home).load(CARDS)]


def test_both_kinds_of_file_read_like_your_own_games(tmp_path: Path) -> None:
    [own] = play(tmp_path, WIN)
    for file in (
        hsreplay(tmp_path / "friend.hsreplay", WIN),
        hdtreplay(tmp_path / "friend.hdtreplay", WIN),
    ):
        page = Replays(tmp_path).open(file, CARDS)

        assert page.title == TITLE
        assert page.rows == own.rows


def test_a_game_is_kept_once_until_you_remove_it(tmp_path: Path) -> None:
    file = hdtreplay(tmp_path / "friend.hdtreplay", WIN)
    Replays(tmp_path).open(file, CARDS)
    again = Replays(tmp_path).open(file.rename(tmp_path / "again.hdtreplay"), CARDS)
    assert kept(tmp_path) == [TITLE]

    assert again.file
    Replays(tmp_path).remove(again.file)

    assert kept(tmp_path) == []
    assert (tmp_path / "again.hdtreplay").exists()


def _damaged(tmp_path: Path) -> dict[str, Path]:
    """Return files that have no game to open, by what's wrong with each."""
    whole = hsreplay(tmp_path / "whole.xml", WIN).read_bytes()
    packed = hdtreplay(tmp_path / "whole.hdtreplay", WIN).read_bytes()
    with zipfile.ZipFile(tmp_path / "photos.zip", "w") as photos:
        photos.writestr("photo.txt", "not a log")
    files = {
        "text": b"not a replay",
        "no game": b"<HSReplay version='1.7'></HSReplay>",
        "an empty game": b"<HSReplay version='1.7'><Game/></HSReplay>",
        "half the XML": whole[: len(whole) // 2],
        "half the ZIP": packed[: len(packed) // 2],
        "another ZIP": (tmp_path / "photos.zip").read_bytes(),
    }
    paths = {}
    for name, data in files.items():
        paths[name] = tmp_path / f"{name}.hsreplay"
        paths[name].write_bytes(data)
    paths["an empty log"] = hdtreplay(tmp_path / "empty.hdtreplay", "")
    paths["two games"] = hdtreplay(tmp_path / "two.hdtreplay", REWIND + WIN)
    return paths


@pytest.mark.parametrize(
    "problem",
    [
        "text",
        "no game",
        "an empty game",
        "half the XML",
        "half the ZIP",
        "another ZIP",
        "an empty log",
        "two games",
    ],
)
def test_a_file_without_one_whole_game_adds_nothing(
    tmp_path: Path, problem: str
) -> None:
    with pytest.raises(ValueError, match="it isn't a replay, or it's damaged"):
        Replays(tmp_path / "home").open(_damaged(tmp_path)[problem], CARDS)

    assert kept(tmp_path / "home") == []


def test_the_old_apps_games_come_along_and_its_files_stay(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    saved = hsreplay(home / "saved.hsreplay", WIN)
    with sqlite3.connect(home / "stonereader.db") as database:
        database.execute("CREATE TABLE replays (file_path TEXT)")
        gone = home / "gone.hsreplay"
        database.executemany(
            "INSERT INTO replays VALUES (?)", [(str(saved),), (str(gone),)]
        )
    database.close()
    before = saved.read_bytes()

    [game] = Replays(home).load(CARDS)
    assert game.title == TITLE
    assert game.file
    Replays(home).remove(game.file)

    assert kept(home) == []
    assert saved.read_bytes() == before
