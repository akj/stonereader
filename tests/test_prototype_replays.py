"""Replay files from other programs, made here from a real game without its names."""

from __future__ import annotations

import shutil
import sqlite3
import stat
import zipfile
from collections.abc import Callable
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
    file = hsreplay(tmp_path / "friend.hsreplay", WIN)
    file.chmod(stat.S_IREAD)
    first = Replays(tmp_path).open(file, CARDS)
    # The same file again, with another name and ending.
    again = tmp_path / "again.xml"
    shutil.copyfile(file, again)
    assert Replays(tmp_path).open(again, CARDS) == first
    assert kept(tmp_path) == [TITLE]

    # A file you put there yourself isn't a copy.
    shutil.copyfile(file, tmp_path / "files" / "mine.xml")
    assert kept(tmp_path) == [TITLE]

    assert first.file
    Replays(tmp_path).remove(first.file)

    assert kept(tmp_path) == []
    assert file.exists()


def _half(whole: Path) -> Path:
    data = whole.read_bytes()
    whole.write_bytes(data[: len(data) // 2])
    return whole


def _xml(inside: str) -> Callable[[Path], Path]:
    def write(path: Path) -> Path:
        path.write_text(f"<HSReplay version='1.7'>{inside}</HSReplay>", "utf-8")
        return path

    return write


def _another_zip(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as photos:
        photos.writestr("photo.txt", "not a log")
    return path


TWO = REWIND + WIN
# It stops right where the first thing would happen.
START = WIN[: WIN.index("\n", WIN.index("BLOCK_START")) + 1]
DAMAGED: dict[str, Callable[[Path], Path]] = {
    "no game": _xml(""),
    "an empty game": _xml("<Game/>"),
    "half a file": lambda path: _half(hsreplay(path, WIN)),
    "another ZIP": _another_zip,
    "an empty log": lambda path: hdtreplay(path, ""),
    "only the start": lambda path: hdtreplay(path, START),
    "two games": lambda path: hdtreplay(path, TWO),
    "two games without seeds": lambda path: hdtreplay(
        path, TWO.replace("tag=GAME_SEED", "tag=TURN")
    ),
}


@pytest.mark.parametrize("problem", DAMAGED)
def test_a_file_without_one_whole_game_adds_nothing(
    tmp_path: Path, problem: str
) -> None:
    file = DAMAGED[problem](tmp_path / "file")
    with pytest.raises(ValueError, match="no game StoneReader can read"):
        Replays(tmp_path / "home").open(file, CARDS)

    assert kept(tmp_path / "home") == []


def test_a_game_removed_while_the_others_load_is_skipped(tmp_path: Path) -> None:
    for number in range(3):
        file = hdtreplay(tmp_path / f"{number}", f"{WIN}\n{number}")
        Replays(tmp_path).open(file, CARDS)

    loading = Replays(tmp_path).load(CARDS)
    first = next(loading)
    [next_one, _last] = [
        each.file for each in Replays(tmp_path).load(CARDS) if each != first
    ]
    assert next_one
    next_one.unlink()

    assert [page.title for page in loading] == [TITLE]


def test_a_log_just_younger_than_its_zip_is_from_the_same_day(tmp_path: Path) -> None:
    later = WIN.replace("D 02:27:5", "D 02:45:0")

    page = Replays(tmp_path).open(hdtreplay(tmp_path / "file", f"\ufeff{later}"), CARDS)

    assert page.title.endswith("January 3, 2:45 AM")


def test_the_old_apps_games_come_along_and_its_files_stay(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    saved = hsreplay(home / "saved.hsreplay", WIN)
    with sqlite3.connect(home / "stonereader.db") as database:
        database.execute("CREATE TABLE replays (file_path TEXT)")
        gone = home / "moved" / "gone.hsreplay"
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
