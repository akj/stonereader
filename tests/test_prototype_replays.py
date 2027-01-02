"""Replay files from other programs, made here from a real game without its names."""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import stat
import zipfile
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path

import pytest
from hearthstone.enums import GameTag
from hslog import LogParser
from hsreplay.document import HSReplayDocument

from stonereader.prototype.cards import Cards
from stonereader.prototype.games import GamePage
from stonereader.prototype.logs import _read_line
from stonereader.prototype.pages import Page, Row
from stonereader.prototype.records import Records
from stonereader.prototype.replays import Replays
from tests.test_prototype import (
    CARDS,
    REWIND,
    STOPPED,
    WATCHING,
    WATCHING_BOTH,
    WIN,
    play,
    short,
)
from tests.test_prototype_decks import BATTLEGROUNDS

TITLE = (
    "From a file, Won against Death Knight, Warrior, 9 turns, Ranked Wild, "
    "January 3, 2:27 AM"
)


COUNTED = TITLE.replace("From a file, ", "From a file, counted, ")


def hsreplay(path: Path, *logs: str, mode: str = "7") -> Path:
    parser = LogParser()
    # Other programs know the date, which the log itself doesn't say.
    parser._current_date = datetime(2026, 1, 3, 2)
    for line in "".join(logs).splitlines():
        _read_line(parser, line)
    about = {"hs_game_type": mode, "format": "1"}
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


# From before Hearthstone numbered each player's own turns.
UNNUMBERED = re.sub(r".*Entity=(?!GameEntity).* tag=TURN .*\n", "", WIN)
assert UNNUMBERED != WIN


def test_an_old_file_without_a_mode_or_turn_numbers_reads_right(tmp_path: Path) -> None:
    [own] = play(tmp_path, WIN)
    file = hsreplay(tmp_path / "old.hsreplay", UNNUMBERED)
    _changed(file, r'(<Game\b[^>]*?) type="7"', r"\1")

    page = Replays(tmp_path).open(file, CARDS)

    assert page.title == (
        "From a file, Won against Death Knight, Warrior, 9 turns, Unknown mode, "
        "January 3, 2:27 AM"
    )
    assert page.rows == own.rows
    assert page.result is None  # It may not be a mode that counts.


@pytest.mark.parametrize(
    ("becomes", "said"),
    [
        (
            # It was yours the first time, and then your opponent's.
            lambda turn: {16: 9, 17: 10}.get(turn, turn),
            ["Your turn 8", "Opponent's turn 5", "Your turn 5"],
        ),
        (
            lambda turn: turn + 10,
            ["Your turn 13", "Opponent's turn 13", "Your turn 14"],
        ),
    ],
    ids=["the game goes back to an earlier turn", "the log starts on turn 11"],
)
def test_turns_without_numbers_are_counted_right_when(
    tmp_path: Path, becomes: Callable[[int], int], said: list[str]
) -> None:
    # This log leaves it out when it's the first turn.
    first = re.sub(
        r"(.*)tag=GAME_SEED .*\n", r"\g<0>\1tag=TURN value=1\n", UNNUMBERED, count=1
    )
    log = re.sub(
        r"(?<=tag=TURN value=)\d+", lambda found: str(becomes(int(found[0]))), first
    )

    page = Replays(tmp_path).open(hdtreplay(tmp_path / "old", log), CARDS)

    turns = [row.text.split(",")[0] for row in page.rows if row.heading]
    assert turns[-4:-1] == said
    assert f", {said[-1].split()[-1]} turns, " in page.title


def test_turns_that_were_taken_back_are_not_in_the_title(tmp_path: Path) -> None:
    # The game goes back on your opponent's turn, and the log stops there.
    end = UNNUMBERED.rindex("\n", 0, UNNUMBERED.index("tag=TURN value=17")) + 1
    log = UNNUMBERED[:end].replace("tag=TURN value=16", "tag=TURN value=10")

    page = Replays(tmp_path).open(hdtreplay(tmp_path / "old", log), CARDS)

    assert ", 5 turns, " in page.title


def test_battlegrounds_is_known_by_its_players_when_a_file_does_not_say(
    tmp_path: Path,
) -> None:
    file = hsreplay(tmp_path / "old.hsreplay", BATTLEGROUNDS)
    _changed(file, r'(<Game\b[^>]*?) type="7"', r"\1")
    alone = Replays(tmp_path).open(file, CARDS)
    team = f'<Tag tag="{int(GameTag.BACON_DUO_TEAM_ID)}" value="1"/>'
    _changed(file, r"(<Player\b[^>]*>)", rf"\1{team}")
    with_a_partner = Replays(tmp_path).open(file, CARDS)

    assert alone.title.startswith("From a file, 2nd place, ")
    assert with_a_partner.title.startswith("From a file, Battlegrounds Duos, ")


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


def _changed(file: Path, old: str, new: str) -> Path:
    text, found = re.subn(old, new, file.read_text("utf-8"), count=1)
    assert found
    file.write_text(text, "utf-8")
    return file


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
# It stops right where the first card would be played.
START = WIN[: WIN.rindex("\n", 0, WIN.index("BLOCK_START BlockType=PLAY")) + 1]
# And here two lines later, before the card is out of your hand.
FIRST_PLAY = "".join(WIN.splitlines(keepends=True)[: START.count("\n") + 2])
DAMAGED: dict[str, Callable[[Path], Path]] = {
    "no game": _xml(""),
    "half a file": lambda path: _half(hsreplay(path, WIN)),
    "another ZIP": _another_zip,
    "an empty log": lambda path: hdtreplay(path, ""),
    "only the start of a play": lambda path: hdtreplay(path, FIRST_PLAY),
    "only the start of a play, in XML": lambda path: hsreplay(
        path, FIRST_PLAY[: FIRST_PLAY.rindex("\n", 0, -1) + 1]
    ),
    "two games": lambda path: hdtreplay(path, TWO),
    "two games without seeds": lambda path: hdtreplay(
        path, TWO.replace("tag=GAME_SEED", "tag=TURN")
    ),
}


# The start of the game says each of these twice, apart from who else is there.
WHO_IS_WHO = {
    "the game's place": ('<GameEntity id="1"', '<GameEntity id="257"'),
    "what the game is": ('tag="202" value="1"', 'tag="202" value="3"'),
    "a player's place": ('<Player id="2"', '<Player id="258"'),
    "a player's number": ('playerID="2"', 'playerID="5"'),
    "what a player is": ('tag="202" value="2"', 'tag="202" value="3"'),
    "a player's hero": ('tag="27" value="82"', 'tag="27" value="83"'),
    "whose hero it is": ('tag="27" value="82"', 'tag="27" value="84"'),
    "a card's place": ('<FullEntity id="4"', '<FullEntity id="5"'),
    "a third player": ('(<Player id="3".*?</Player>)', r"\1\1"),
    "another game in it": ("(<GameEntity.*?</GameEntity>)(.*?)<F", r"\1\2\1<F"),
    "one player twice": ('<Player id="2".*?(<Player id="3".*?</Player>)', r"\1\1"),
}


@pytest.mark.parametrize("wrong", WHO_IS_WHO)
def test_a_game_with_one_wrong_number_about_who_is_who_adds_nothing(
    tmp_path: Path, wrong: str
) -> None:
    file = _changed(hsreplay(tmp_path / "file", WIN), *WHO_IS_WHO[wrong])

    with pytest.raises(ValueError, match="no game StoneReader can read"):
        Replays(tmp_path / "home").open(file, CARDS)


def test_a_copy_changed_since_is_unreadable_and_not_another_game(
    tmp_path: Path,
) -> None:
    copy = Replays(tmp_path).open(hsreplay(tmp_path / "file", WIN), CARDS).file
    assert copy
    # Whoever won, lost, in a file that still reads like any other.
    _changed(copy, r'tag="17" value="4"', 'tag="17" value="5"')
    os.utime(copy, (0, 40_000_000_000))

    assert kept(tmp_path) == ["From a file, Unreadable game"]


def test_the_same_undated_game_from_two_days_is_one_game(tmp_path: Path) -> None:
    files = [tmp_path / "first.hsreplay", tmp_path / "second.hsreplay"]
    for day, file in enumerate(files, 1):
        _changed(hsreplay(file, WIN), r'(<Game\b[^>]*?) ts="[^"]*"', r"\1")
        os.utime(file, (day * 1_000_000_000, day * 1_000_000_000))

    first, second = (Replays(tmp_path).open(file, CARDS) for file in files)

    assert first == second
    assert kept(tmp_path) == [first.title]


@pytest.mark.parametrize("problem", DAMAGED)
def test_a_file_without_one_whole_game_adds_nothing(
    tmp_path: Path, problem: str
) -> None:
    file = DAMAGED[problem](tmp_path / "file")
    with pytest.raises(ValueError, match="no game StoneReader can read"):
        Replays(tmp_path / "home").open(file, CARDS)

    assert [*(tmp_path / "home" / "files").iterdir()] == []


def test_a_game_removed_while_the_others_load_is_skipped(tmp_path: Path) -> None:
    for number in range(3):
        file = hdtreplay(tmp_path / f"{number}", f"{WIN}\n{number}")
        Replays(tmp_path).open(file, CARDS)

    loading = Replays(tmp_path).load(CARDS)
    first = next(loading)
    [next_one, _last] = [
        each for each in Replays(tmp_path).load(CARDS) if each != first
    ]
    assert isinstance(next_one, GamePage)
    assert next_one.file
    next_one.file.unlink()

    assert [page.title for page in loading] == [TITLE]


def test_a_log_just_younger_than_its_zip_is_from_the_same_day(tmp_path: Path) -> None:
    later = WIN.replace("D 02:27:5", "D 02:45:0")

    page = Replays(tmp_path).open(hdtreplay(tmp_path / "file", f"\ufeff{later}"), CARDS)

    assert page.title.endswith("January 3, 2:45 AM")


def test_an_old_game_on_a_drive_that_is_not_there_comes_along_later(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    away = hsreplay(tmp_path / "away.hsreplay", WIN)
    _old_app(tmp_path, away, hsreplay(tmp_path / "free.hsreplay", REWIND))
    copy = shutil.copyfile

    def refuse(path: Path, to: Path) -> None:
        if path == away:
            raise FileNotFoundError
        copy(path, to)

    with monkeypatch.context() as patched:
        patched.setattr(shutil, "copyfile", refuse)
        [free] = Replays(tmp_path).load(CARDS)
    assert isinstance(free, GamePage)
    assert free.file
    Replays(tmp_path).remove(free.file)

    # The one you removed doesn't come along again.
    assert kept(tmp_path) == [TITLE]


def test_a_damaged_old_database_says_so_and_files_still_open(tmp_path: Path) -> None:
    (tmp_path / "stonereader.db").write_bytes(b"not a database, whatever its name" * 9)
    file = hdtreplay(tmp_path / "file", WIN)

    Replays(tmp_path).open(file, CARDS)

    [problem, game] = kept(tmp_path)
    assert problem.startswith("StoneReader could not bring over your old games: ")
    assert game == TITLE


def _old_app(home: Path, *saved: Path) -> None:
    with sqlite3.connect(home / "stonereader.db") as database:
        database.execute("CREATE TABLE replays (file_path TEXT)")
        database.executemany(
            "INSERT INTO replays VALUES (?)", [(str(path),) for path in saved]
        )
    database.close()


def test_the_old_apps_games_come_along_and_its_files_stay(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    saved = hsreplay(home / "saved.hsreplay", WIN)
    _old_app(home, saved, home / "moved" / "gone.hsreplay")
    before = saved.read_bytes()

    [game] = Replays(home).load(CARDS)
    assert game.title == TITLE
    assert isinstance(game, GamePage)
    assert game.file
    Replays(home).remove(game.file)

    assert kept(home) == []
    assert saved.read_bytes() == before


def listed(home: Path) -> list[str]:
    """Return the games from files as the Games tab has them after a restart."""
    records = Records(home / "saved", CARDS, Replays(home))
    pages = [page for page in Replays(home).load(CARDS) if isinstance(page, GamePage)]
    return in_order([records.check(page) for page in pages])


def in_order(pages: Iterable[Page]) -> list[str]:
    """Return the titles of some games the way a window lists them."""
    games = [page for page in pages if isinstance(page, GamePage)]
    newest_first = sorted(games, key=lambda page: page.started, reverse=True)
    return [page.title for page in newest_first]


def all_decks(home: Path) -> list[Row]:
    """Return your record as it is after a restart."""
    return Records(home / "saved", CARDS, Replays(home)).all_decks().rows


def count(home: Path, file: Path, cards: Cards = CARDS) -> Path:
    """Open a file and count it as yours. Return the copy of it."""
    page = Replays(home).open(file, cards)
    assert page.file
    Replays(home).count(page.file, page.result)
    return page.file


def test_a_file_counts_once_you_say_so_until_you_take_it_back(tmp_path: Path) -> None:
    file = hdtreplay(tmp_path / "friend.hdtreplay", WIN)
    Replays(tmp_path).open(file, CARDS)
    assert [row.text for row in all_decks(tmp_path)] == ["No games won or lost yet"]

    copy = count(tmp_path, file)

    assert listed(tmp_path) == [COUNTED]
    rows = all_decks(tmp_path)
    assert [row.text for row in rows] == [
        "1 win, 0 losses, 100 percent",
        "Against Death Knight, 1 win, 0 losses, 100 percent",
    ]
    assert rows[1].games
    # It doesn't say "counted", as you may take it back with this list still open.
    assert [page.title for page in rows[1].games()] == [TITLE]

    Replays(tmp_path).count(copy, None)

    assert listed(tmp_path) == [TITLE]
    assert [row.text for row in all_decks(tmp_path)] == ["No games won or lost yet"]


def test_a_counted_game_you_remove_no_longer_counts(tmp_path: Path) -> None:
    file = hdtreplay(tmp_path / "friend.hdtreplay", WIN)
    Replays(tmp_path).remove(count(tmp_path, file))

    assert [row.text for row in all_decks(tmp_path)] == ["No games won or lost yet"]
    Replays(tmp_path).open(file, CARDS)
    assert listed(tmp_path) == [TITLE]


def test_a_counted_game_is_removed_with_its_note_or_not_at_all(tmp_path: Path) -> None:
    copy = count(tmp_path, hdtreplay(tmp_path / "friend.hdtreplay", WIN))
    for file in (copy, tmp_path / "counted" / copy.name):
        # Windows won't delete a file that's open.
        with file.open("rb"), pytest.raises(PermissionError):
            Replays(tmp_path).remove(copy)

        assert listed(tmp_path) == [COUNTED]

    # Someone else may have deleted it.
    copy.unlink()
    Replays(tmp_path).remove(copy)
    assert [*(tmp_path / "counted").iterdir()] == []


def test_a_game_counts_once_however_many_files_have_it(tmp_path: Path) -> None:
    for file in (
        hsreplay(tmp_path / "friend.hsreplay", WIN),
        hdtreplay(tmp_path / "friend.hdtreplay", WIN),
        hdtreplay(tmp_path / "older.hdtreplay", REWIND),
    ):
        count(tmp_path, file)
    assert all_decks(tmp_path)[0].text == "2 wins, 0 losses, 100 percent"

    play(tmp_path, WIN)  # Your own, with the deck you queued.

    whole, *_against = all_decks(tmp_path)
    assert whole.text == "2 wins, 0 losses, 100 percent"
    assert whole.games
    assert [page.title.split(", ")[:3] for page in whole.games()] == [
        ["Won against Death Knight", "Odyn Warrior", "9 turns"],
        ["From a file", "Won against Rogue", "Druid"],
    ]


def test_a_record_opens_only_the_time_it_counted(tmp_path: Path) -> None:
    # You left a game, played another and came back to the first.
    play(tmp_path, WIN + REWIND + WIN)

    whole, _against = all_decks(tmp_path)

    assert whole.text == "1 win, 0 losses, 100 percent"
    assert whole.games
    [game] = whole.games()
    assert game.title.startswith("Won against Death Knight, Odyn Warrior, 9 turns")


def test_a_record_reads_no_further_than_its_games(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    count(tmp_path, hdtreplay(tmp_path / "friend.hdtreplay", REWIND))
    play(tmp_path, WIN)
    another = WIN.replace("GAME_SEED value=", "GAME_SEED value=9")
    play(tmp_path, another, decks="", session="2026_01_01_21_00_00")
    oldest = tmp_path / "saved" / "Hearthstone_2025_12_01_21_00_00"
    oldest.mkdir()
    (oldest / "Power.log.gz").write_bytes(b"damaged")
    for row in all_decks(tmp_path):
        caplog.clear()
        assert row.games
        assert [*row.games()]
        # It would say so if it got to the damaged one.
        assert not [each for each in caplog.records if each.name.endswith(".logs")]


GAME, OPENING = short(WIN), short(WIN)[: short(WIN).index("BLOCK_START")]
OPENING = OPENING[: OPENING.rindex("\n") + 1]
# Where the lines about watching can be. A file may be cut from where the game starts.
WATCHED = {
    "from the start": WATCHING + GAME + STOPPED,
    "only the end left": GAME + STOPPED,
    "both sides, from the start": WATCHING + GAME + WATCHING_BOTH + GAME + STOPPED,
    "only the other side left": OPENING + WATCHING_BOTH + GAME + STOPPED,
    "after a reconnect": OPENING + WATCHING + GAME + STOPPED,
    "before a reconnect": WATCHING + OPENING + STOPPED + GAME,
    "left and watched again": WATCHING + OPENING + STOPPED + WATCHING + GAME,
}
PLAYED = {
    "after you stopped watching": STOPPED + GAME,
    "after watching for a moment": WATCHING + STOPPED + GAME,
    "after a reconnect of your own": WATCHING + STOPPED + OPENING + GAME,
}


def nothing(home: Path) -> bool:
    """Return whether no record has a game, with a deck or with all of them."""
    records = Records(home / "saved", CARDS, Replays(home))
    for page in Replays(home).load(CARDS):
        assert isinstance(page, GamePage)
        assert not records.check(page).is_counted
    row, *others = records.all_decks().rows
    is_none = row.text == "No games won or lost yet" and not others
    return is_none and records.with_deck({"1", "2"}) == []


@pytest.mark.parametrize("order", WATCHED)
def test_a_game_you_watched_is_in_no_record(tmp_path: Path, order: str) -> None:
    log = WATCHED[order]
    bare = hdtreplay(tmp_path / "bare", GAME)
    result = Replays(tmp_path / "before").open(bare, CARDS).result
    own, from_file, both = (tmp_path / name for name in ("own", "file", "both"))
    if order != "only the end left":  # Hearthstone always says when it begins.
        play(own, log)
        count(both, bare)
        play(both, log)
    page = Replays(from_file).open(hdtreplay(tmp_path / "file it is", log), CARDS)
    assert page.file
    assert page.result is None
    # StoneReader didn't always look for that.
    Replays(from_file).count(page.file, result)

    assert [nothing(home) for home in (own, from_file, both)] == [True] * 3


@pytest.mark.parametrize("order", PLAYED)
def test_a_game_you_played_after_watching_counts(tmp_path: Path, order: str) -> None:
    log = PLAYED[order]
    play(tmp_path / "own", log)
    count(tmp_path / "file", hdtreplay(tmp_path / "file it is", log))

    for home in (tmp_path / "own", tmp_path / "file"):
        assert all_decks(home)[0].text == "1 win, 0 losses, 100 percent"


def test_a_game_you_played_and_then_watched_counts_nowhere(tmp_path: Path) -> None:
    play(tmp_path, WIN + REWIND + WATCHING + WIN)

    assert nothing(tmp_path)


def test_a_watched_game_is_out_even_while_its_note_is_locked(tmp_path: Path) -> None:
    bare = Replays(tmp_path / "before").open(hdtreplay(tmp_path / "bare", GAME), CARDS)
    watched = hdtreplay(tmp_path / "watched", WATCHING + GAME)
    copy = Replays(tmp_path).open(watched, CARDS).file
    assert copy
    Replays(tmp_path).count(copy, bare.result)

    with (tmp_path / "counted" / copy.name).open("rb"):
        assert nothing(tmp_path)


def test_a_game_your_own_log_says_you_watched_never_counts(tmp_path: Path) -> None:
    file = hdtreplay(tmp_path / "friend.hdtreplay", WIN)
    count(tmp_path, file)  # Before StoneReader had saved that log.
    play(tmp_path, WATCHING + WIN, decks="")

    assert [row.text for row in all_decks(tmp_path)] == ["No games won or lost yet"]
    assert listed(tmp_path) == [TITLE]
    records = Records(tmp_path / "saved", CARDS, Replays(tmp_path))
    assert records.check(Replays(tmp_path).open(file, CARDS)).result is None


def test_only_ranked_and_casual_games_that_ended_can_count(tmp_path: Path) -> None:
    tied = WIN.replace("=WON", "=TIED").replace("=LOST", "=TIED")
    for file, can_count in (
        (hsreplay(tmp_path / "casual.xml", WIN, mode="8"), True),
        (hsreplay(tmp_path / "arena.xml", WIN, mode="3"), False),
        (hdtreplay(tmp_path / "tied.hdtreplay", tied), False),
        (hdtreplay(tmp_path / "unfinished.hdtreplay", WIN[: len(WIN) // 2]), False),
    ):
        page = Replays(tmp_path).open(file, CARDS)
        assert (page.result is not None) == can_count, file.name


def test_a_game_counted_without_card_data_learns_its_class(tmp_path: Path) -> None:
    file = hdtreplay(tmp_path / "friend.hdtreplay", WIN)
    copy = count(tmp_path, file, Cards([]))
    # Only reading it changes nothing, as you may have taken it back meanwhile.
    assert kept(tmp_path) == [TITLE]
    assert all_decks(tmp_path)[1].text.startswith("Against unknown class, 1 win")

    # A note that can't be changed right now doesn't keep the game out of the list.
    with (tmp_path / "counted" / copy.name).open("rb"):
        assert listed(tmp_path) == [COUNTED]
    assert listed(tmp_path) == [COUNTED]

    assert all_decks(tmp_path)[1].text.startswith("Against Death Knight, 1 win")

    # Without card data once more, it keeps the class it had.
    [page] = Replays(tmp_path).read([copy], Cards([]))
    Records(tmp_path / "saved", Cards([]), Replays(tmp_path)).check(page)
    assert all_decks(tmp_path)[1].text.startswith("Against Death Knight, 1 win")


def test_a_damaged_counted_game_keeps_its_place(tmp_path: Path) -> None:
    older = count(tmp_path, hdtreplay(tmp_path / "older.hdtreplay", REWIND))
    count(tmp_path, hdtreplay(tmp_path / "newer.hdtreplay", WIN))
    older.write_bytes(b"damaged")

    assert listed(tmp_path) == [COUNTED, "From a file, counted, Unreadable game"]
    whole = all_decks(tmp_path)[0]
    assert whole.games
    assert in_order(whole.games()) == [TITLE, "From a file, Unreadable game"]


def test_a_record_lists_the_file_it_can_read(tmp_path: Path) -> None:
    copies = [
        count(tmp_path, hsreplay(tmp_path / "friend.hsreplay", WIN)),
        count(tmp_path, hdtreplay(tmp_path / "friend.hdtreplay", WIN)),
    ]
    for copy in copies:
        whole = copy.read_bytes()
        copy.write_bytes(b"damaged")
        records = Records(tmp_path / "saved", CARDS, Replays(tmp_path))
        for page in Replays(tmp_path).read(copies, CARDS):
            records.check(page)

        row = records.all_decks().rows[0]

        assert row.games
        assert [page.title for page in row.games()] == [TITLE]
        copy.write_bytes(whole)


@pytest.mark.parametrize("wrong", [{"won": 2}, {"won": "yes"}, {"against": None}, {}])
def test_a_damaged_note_of_what_counts_leaves_that_game_out(
    tmp_path: Path, wrong: dict[str, object]
) -> None:
    count(tmp_path, hdtreplay(tmp_path / "older.hdtreplay", REWIND))
    copy = count(tmp_path, hdtreplay(tmp_path / "friend.hdtreplay", WIN))
    note = tmp_path / "counted" / copy.name
    facts = json.loads(note.read_bytes())
    note.write_text(json.dumps(facts | wrong) if wrong else "{")

    assert all_decks(tmp_path)[0].text == "1 win, 0 losses, 100 percent"
    assert TITLE in listed(tmp_path)
