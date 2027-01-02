"""What StoneReader changes in Hearthstone's log.config, and what it leaves alone."""

from __future__ import annotations

from pathlib import Path
from stat import S_IREAD, S_IWRITE

import pytest

from stonereader.prototype.log_config import turn_on

NEW = b"""[Power]\r
FilePrinting = True\r
Verbose = True\r
\r
[Decks]\r
FilePrinting = True\r
"""
# As other trackers write it, with what they don't need left off.
THEIRS = b"""[Power]\r
LogLevel = 1\r
FilePrinting = true\r
ConsolePrinting = false\r
ScreenPrinting = false\r
Verbose = true\r
\r
[Decks]\r
LogLevel = 1\r
FilePrinting = true\r
Verbose = false\r
\r
[Arena]\r
FilePrinting = false\r
"""


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "Blizzard" / "Hearthstone" / "log.config"


def _write(path: Path, config: bytes) -> None:
    path.parent.mkdir(parents=True)
    path.write_bytes(config)


def test_without_a_file_only_the_logs_it_reads_are_turned_on(path: Path) -> None:
    assert turn_on(path)
    assert path.read_bytes() == NEW


@pytest.mark.parametrize(
    "right",
    [
        NEW,
        THEIRS,
        b'[Decks]\nfileprinting=1\n[Power]\nFILEPRINTING = ON\nverbose = "True"',
        # Hearthstone goes by the last of these.
        b"[Power]\nFilePrinting=0\nVerbose=1\n[Decks]\nX=1\n[Power]\nFilePrinting=1\n"
        b"[Decks]\nFilePrinting=1",
        NEW.decode().encode("utf-16"),
        # Every space Hearthstone passes over ends Power here.
        '[Power]\nFilePrinting=1\nVerbose=\u2009"\xa01"\xa0\n\xa0[Zone]\u3000\nFilePrinting=0\n'
        "\x85[Decks]\n\u2028FilePrinting\u1680=1".encode(),
    ],
)
def test_a_file_that_is_right_is_not_touched(path: Path, right: bytes) -> None:
    _write(path, right)
    path.chmod(S_IREAD)  # So that writing even the same again would fail.
    try:
        assert not turn_on(path)
    finally:
        path.chmod(S_IWRITE)
    assert path.read_bytes() == right


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(b"", NEW, id="empty"),
        pytest.param(
            b"; mine\n[Power]\n ScreenPrinting = TRUE ; why\n"
            b" fileprinting = false\nVerbose=0\n\n[Zone]\nFilePrinting = false",
            b"; mine\n[Power]\n ScreenPrinting = TRUE ; why\n"
            b" fileprinting = True\nVerbose= True\n\n[Zone]\nFilePrinting = false\n"
            b"\n[Decks]\nFilePrinting = True\n",
            id="other values",
        ),
        pytest.param(
            b"[Decks]\r\nLogLevel = 1\r\n\r\n[Power]",
            b"[Decks]\r\nFilePrinting = True\r\nLogLevel = 1\r\n\r\n"
            b"[Power]\r\nFilePrinting = True\r\nVerbose = True\r\n",
            id="missing keys",
        ),
        pytest.param(
            b"[Power]\nFilePrinting=1\nVerbose=1\nFilePrinting=0\n"
            b"[Decks]\nFilePrinting=1\n",
            b"[Power]\nFilePrinting=1\nVerbose=1\nFilePrinting= True\n"
            b"[Decks]\nFilePrinting=1\n",
            id="a second value",
        ),
        pytest.param(
            # Hearthstone takes off one pair.
            b'[Power]\nFilePrinting="true\nVerbose=""true""\n[Decks]\nFilePrinting=1"\n',
            b"[Power]\nFilePrinting= True\nVerbose= True\n[Decks]\nFilePrinting= True\n",
            id="odd quotes",
        ),
        pytest.param(
            # Hearthstone takes these for other sections, and that one for a comment.
            b"[power]\nFilePrinting=0\n[ Decks ]\n;[Power]\n",
            b"[power]\nFilePrinting=0\n[ Decks ]\n;[Power]\n\n"
            b"[Power]\nFilePrinting = True\nVerbose = True\n\n"
            b"[Decks]\nFilePrinting = True\n",
            id="almost the same name",
        ),
        pytest.param(
            b"\0\0\xff[Power\r\nFilePr",
            b"\0\0\xff[Power\r\nFilePr\r\n\r\n" + NEW,
            id="damaged",
        ),
        pytest.param(
            b"\xef\xbb\xbf[Decks]\r\nFilePrinting=1\r\n",
            b"\xef\xbb\xbf[Decks]\r\nFilePrinting=1\r\n\r\n"
            b"[Power]\r\nFilePrinting = True\r\nVerbose = True\r\n",
            id="marked as UTF-8",
        ),
        # Hearthstone reads these too.
        *(
            pytest.param(
                "\ufeff[Zone]\r\n".encode(code),
                f"\ufeff[Zone]\r\n\r\n{NEW.decode()}".encode(code),
                id=code,
            )
            for code in ("utf-16-le", "utf-16-be", "utf-32-le", "utf-32-be")
        ),
        # These aren't spaces to it, so the last line is about Power.
        *(
            pytest.param(
                f"{NEW.decode()}[Power]\r\n{mark}[Zone]\r\nVerbose=0\r\n".encode(),
                f"{NEW.decode()}[Power]\r\n{mark}[Zone]\r\nVerbose= True\r\n".encode(),
                id=f"no space {ord(mark):x}",
            )
            for mark in "\x1c\u200b\ufeff"
        ),
    ],
)
def test_everything_that_is_not_about_these_logs_stays(
    path: Path, before: bytes, after: bytes
) -> None:
    _write(path, before)

    assert turn_on(path)

    assert path.read_bytes() == after
    assert not turn_on(path)


def test_damaged_utf_16_is_an_error_and_stays_as_it_is(path: Path) -> None:
    damaged = "[Zone]".encode("utf-16")[:-1]
    _write(path, damaged)

    with pytest.raises(UnicodeDecodeError):
        turn_on(path)

    assert path.read_bytes() == damaged


def test_a_file_it_cannot_change_stays_whole(path: Path) -> None:
    _write(path, b"[Zone]\n")
    path.chmod(S_IREAD)
    try:
        with pytest.raises(PermissionError):
            turn_on(path)
    finally:
        path.chmod(S_IWRITE)
    assert path.read_bytes() == b"[Zone]\n"
    assert [each.name for each in path.parent.iterdir()] == ["log.config"]


def test_a_file_it_cannot_read_is_not_taken_for_an_empty_one(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(path, b"[Zone]\n")

    def refuse(_path: Path) -> bytes:
        raise PermissionError("another program has it")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", refuse)
        with pytest.raises(PermissionError, match="another program has it"):
            turn_on(path)
    assert path.read_bytes() == b"[Zone]\n"
