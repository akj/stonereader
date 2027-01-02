"""The whole prototype, running as its own process and driven by the keyboard."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import shutil
import time
import zipfile
from collections.abc import Callable
from functools import partial
from pathlib import Path

from hearthstone.deckstrings import write_deckstring
from hearthstone.enums import FormatType

from tests.fake_sounds import write_hearthstone
from tests.hidden_desktop import (
    App,
    CTRL,
    DELETE,
    DOWN,
    ENTER,
    ESCAPE,
    F5,
    SHIFT,
    TAB,
    UP,
    drive,
)

FIXTURES = Path(__file__).parent / "fixtures" / "prototype"
SOUNDS = ord("L")

# The app with nothing to hear it by. What would play is written down.
_SILENT = """
import sys
from pathlib import Path
from stonereader.prototype import __main__
from tests import fake_sounds

fake_sounds.use(Path(sys.argv[1]))
__main__.main()
"""

# Windows plays a sound with its own message box, and a hidden desktop may not stop it.
# These have the same buttons, and give the focus back before they return as it does.
_QUIETLY = """
import wx

def ask(text, title, style=wx.OK, parent=None):
    before = wx.Window.FindFocus()
    box = wx.GenericMessageDialog(parent, text, title, style)
    answer = box.ShowModal()
    box.Destroy()
    if before:
        before.SetFocus()
    return wx.YES if answer == wx.ID_YES else wx.NO

wx.MessageBox = ask
"""

_AS_USUAL = """
import runpy

runpy.run_module("stonereader.prototype", run_name="__main__")
"""


# The app as if Hearthstone were in front, which only your own desktop can have. What
# it asks Windows to bring forward is written down. A hotkey is taken from every
# desktop, so this only pretends to take yours.
_IN_GAME = """
import sys
from pathlib import Path
from stonereader.prototype import __main__, keys, window
from tests import fake_sounds

fake_sounds.use(Path(sys.argv[1]))
real = keys._user32

class Windows:
    def __getattr__(self, name):
        return getattr(real, name)
    def RegisterHotKey(self, *_how):
        return True
    def GetForegroundWindow(self):
        return 777
    def SetForegroundWindow(self, window):
        print("front", window, file=open(Path(sys.argv[1], "asked.txt"), "a"))
        return True

keys._user32 = window._user32 = Windows()
__main__.in_hearthstone = lambda: True
__main__.speaker = lambda: print
__main__.main()
"""


# Every desktop shares one clipboard, which is yours. This one is a file.
_WITH_A_CLIPBOARD = """
import sys
from pathlib import Path
from stonereader.prototype import __main__, window

clipboard = Path(sys.argv[1])
window._copied = lambda: clipboard.read_text()
window._copy = lambda text: clipboard.write_text(text) > 0
__main__.main()
"""


def run(
    tmp_path: Path,
    script: Callable[[Path, App], None],
    args: tuple[str, ...] = ("-c", _AS_USUAL),
    until: bytes | None = None,
) -> None:
    """Start the app with one game played, and one deck to play it with."""
    session = tmp_path / "Hearthstone" / "Logs" / "Hearthstone_2026_01_02_21_00_00"
    session.mkdir(parents=True)
    log = gzip.decompress((FIXTURES / "ranked_win.log.gz").read_bytes())
    (session / "Power.log").write_bytes(log[: log.index(until)] if until else log)
    cards = json.loads((FIXTURES / "cards.json").read_text(encoding="utf-8"))
    numbers = {}
    for number, card in enumerate(cards, 1):
        card["dbfId"] = number
        numbers.setdefault(card["name"], number)
    deck = [(numbers["Shield Block"], 2)]
    code = write_deckstring(deck, [numbers["Deathwing"]], FormatType.FT_WILD)
    (session / "Decks.log").write_text(
        f"I 21:00:00.0000000 Finding Game With Deck:\n"
        f"I 21:00:00.0000000 ### Odyn\n"
        f"I 21:00:00.0000000 # Deck ID: 1\n"
        f"I 21:00:00.0000000 {code}\n",
        encoding="utf-8",
    )
    # Written just now, so it counts as downloaded today.
    home = tmp_path / "home"
    (home / ".stonereader").mkdir(parents=True)
    (home / ".stonereader" / "cards.json").write_text(json.dumps(cards))
    env = os.environ | {"USERPROFILE": str(home), "PROGRAMFILES(X86)": str(tmp_path)}
    run_code, code, *others = args
    drive([run_code, _QUIETLY + code, *others], env, partial(script, session))


def _wait_until(done: Callable[[], bool]) -> None:
    until = time.monotonic() + 60
    while not done():
        assert time.monotonic() < until
        time.sleep(0.05)


def _look_back(session: Path, app: App) -> None:
    app.wait_for("Won against Death Knight")
    shutil.rmtree(session)
    app.press(F5)
    app.wait_for("Won against Death Knight")
    app.press(ENTER)
    app.wait_for("Warrior against Death Knight. You went first.")
    app.press(ESCAPE)
    app.wait_for("Won against Death Knight")


def test_saved_games_open_after_hearthstone_deletes_its_logs(tmp_path: Path) -> None:
    run(tmp_path, _look_back)


def _visit_each_tab(_session: Path, app: App) -> None:
    app.wait_for("Won against Death Knight")
    app.press(TAB, CTRL)
    app.wait_for("All decks, 1 win, 0 losses")
    app.press(DOWN)
    app.wait_for("Odyn, Wild Warrior")
    app.press(ENTER)
    app.wait_for("2 mana, 2 cards")
    app.press(ESCAPE)
    app.wait_for("Odyn, Wild Warrior")
    app.press(TAB, CTRL)
    app.wait_for("")
    app.type("shield")
    app.press(ENTER)
    app.wait_for("Shield Block, 2 mana, spell.")
    app.press(DOWN)
    app.wait_for("Shield Shatter")
    app.press(TAB, CTRL)
    app.wait_for("Won against Death Knight")


def test_each_tab_goes_straight_to_what_it_is_for(tmp_path: Path) -> None:
    run(tmp_path, _visit_each_tab)


# The app with cards that only load once a file is there.
_SLOW_CARDS = """
import sys
import time
from pathlib import Path
from stonereader.prototype import __main__

load = __main__.load_cards

def slowly():
    while not Path(sys.argv[1]).exists():
        time.sleep(0.05)
    return load()

__main__.load_cards = slowly
__main__.main()
"""


def _filter_cards(session: Path, app: App) -> None:
    app.wait_for("Loading games")
    app.press(TAB, CTRL)
    app.wait_for("Loading decks")
    app.press(TAB, CTRL)
    app.wait_for("")
    app.press(TAB)
    app.wait_for("&Class: Any class")
    app.press(DOWN)
    # The cards below change, but the focus stays, and nothing says otherwise.
    app.stays_quiet()
    app.press(TAB)
    app.wait_for("&Mana cost: Any cost")
    app.press(TAB)
    app.wait_for("Loading cards")
    # Words you haven't pressed Enter on don't count once the cards are here.
    app.press_alt("l")
    app.wait_for("")
    app.type("z")
    app.press_alt("o")
    app.wait_for("Loading cards")
    (session.parents[2] / "ready").touch()
    app.wait_for("Blackwing Experiment, 2 mana")
    app.press_alt("l")
    app.wait_for("")
    app.type("\b")
    app.press_alt("m")
    app.wait_for("&Mana cost: Any cost")
    app.type("3")
    app.press(TAB)
    app.wait_for("Chillfallen Baron, 3 mana")
    # It starts at the first, so Down goes to the second.
    app.press(DOWN)
    app.wait_for("Glacial Advance, 3 mana")
    app.press(TAB, SHIFT)
    app.wait_for("&Mana cost: 3 mana")
    app.type("0")
    app.press(TAB, SHIFT)
    app.wait_for("&Class: Death Knight")
    app.press(TAB, SHIFT)
    app.wait_for("")
    app.press(ENTER)
    app.wait_for("No Death Knight cards that cost 0 mana")
    app.press_alt("c")
    app.wait_for("&Class: Death Knight")
    app.press(TAB, SHIFT)
    app.wait_for("")
    app.type("shield")
    app.press(ENTER)
    app.wait_for("No Death Knight cards that cost 0 mana match shield")


def test_filters_wait_for_cards_and_leave_the_focus_alone(tmp_path: Path) -> None:
    run(tmp_path, _filter_cards, ("-c", _SLOW_CARDS, str(tmp_path / "ready")))


def _copy_and_paste_decks(session: Path, app: App) -> None:
    clipboard = session.parents[2] / "clipboard.txt"
    shared = clipboard.read_text().split()[-1]
    odyn = (session / "Decks.log").read_text(encoding="utf-8").split()[-1]
    app.wait_for("Won against Death Knight")
    # From any tab, Paste goes to the deck it kept.
    app.press(ord("V"), CTRL)
    app.wait_for("Shared, Wild Warrior, kept in StoneReader")
    assert not any(heard.startswith("All decks") for heard in app.heard)
    app.press(ord("C"), CTRL)
    _wait_until(lambda: clipboard.read_text() == f"### Shared\n{shared}")
    app.press(DELETE)
    app.wait_for("&No")
    app.press_alt("y")
    app.wait_for("Odyn, Wild Warrior")
    app.press(ord("C"), CTRL)
    _wait_until(lambda: clipboard.read_text() == f"### Odyn\n{odyn}")
    # Hearthstone's own deck stays. The message has one button.
    app.press(DELETE)
    app.wait_for("OK")
    app.press(ENTER)
    app.wait_for("Odyn, Wild Warrior")


def test_a_deck_can_be_copied_pasted_and_removed(tmp_path: Path) -> None:
    clipboard = tmp_path / "clipboard.txt"
    code = write_deckstring([(2, 1)], [1], FormatType.FT_WILD)
    clipboard.write_text(f"### Shared\n# Class: Warrior\n{code}\n")

    run(tmp_path, _copy_and_paste_decks, ("-c", _WITH_A_CLIPBOARD, str(clipboard)))


# The app, where each window that asks which file to open is given the next one.
_WITH_FILES = """
import sys
from pathlib import Path
from stonereader.prototype import __main__, window

window._choose_files = lambda _parent: [Path(sys.argv.pop(1))]
__main__.main()
"""


def _refresh(app: App, rows: int) -> None:
    """Load everything again, and wait for the last game.

    Until then, another can go in above the first before its text is read here.
    """
    app.press(F5)
    app.wait_for("")
    _wait_until(lambda: app.rows() == rows)
    app.wait_for("")


def _open_replays(session: Path, app: App) -> None:
    app.wait_for("Won against Death Knight")
    for played in ("January 3, 9:26 PM", "January 1, 9:26 PM"):
        app.press(ord("O"), CTRL)
        app.wait_for("Druid against Rogue. Opponent went")
        app.press(ESCAPE)
        app.wait_for(f"{FROM_A_FILE}{played}")
    # Opening one that's there already goes straight to its row.
    app.press(ord("O"), CTRL)
    app.wait_for("Druid against Rogue. Opponent went")
    assert not any("January 3" in heard for heard in app.heard)
    app.press(ESCAPE)
    app.wait_for(f"{FROM_A_FILE}January 1, 9:26 PM")
    # A copy that was damaged since is mended by opening its file again, and takes
    # the place of the one that couldn't be read.
    whole = (session.parents[2] / "newer.hdtreplay").read_bytes()
    name = hashlib.sha256(whole).hexdigest()[:32]
    copy = session.parents[2] / "home" / ".stonereader" / "files" / name
    copy.write_bytes(b"damaged")
    _refresh(app, rows=3)
    app.press(ord("O"), CTRL)
    app.wait_for("Druid against Rogue. Opponent went")
    app.press(ESCAPE)
    app.wait_for(f"{FROM_A_FILE}January 3, 9:26 PM")
    assert app.rows() == 3
    assert copy.read_bytes() == whole
    _refresh(app, rows=3)
    # Your own game came first, then one above it and one below. You're still on yours
    # when you come back to the list, and Control by itself says nothing.
    app.press(CTRL)
    app.stays_quiet()
    app.press(ENTER)
    app.wait_for("Warrior against Death Knight")
    app.press(ESCAPE)
    app.wait_for("Won against Death Knight")
    assert not any(heard.startswith("From a file") for heard in app.heard)
    _refresh(app, rows=3)
    # Down goes to the next one even so.
    app.press(DOWN)
    app.wait_for(f"{FROM_A_FILE}January 1, 9:26 PM")
    app.press(DELETE)
    app.wait_for("&No")
    app.press_alt("y")
    app.wait_for("Won against Death Knight")
    app.press(UP)
    app.wait_for(f"{FROM_A_FILE}January 3, 9:26 PM")
    app.press(TAB, CTRL)
    app.wait_for("All decks, 1 win, 0 losses")


FROM_A_FILE = "From a file, Won against Rogue, Druid, 7 turns, Ranked Wild, "


def test_replay_files_open_stay_and_can_be_removed(tmp_path: Path) -> None:
    log = gzip.decompress((FIXTURES / "ranked_rewind.log.gz").read_bytes())
    files = [tmp_path / "newer.hdtreplay", tmp_path / "older.hdtreplay"]
    for file, day in zip(files, (3, 1), strict=True):
        with zipfile.ZipFile(file, "w") as packed:
            ended = zipfile.ZipInfo("output_log.txt", (2026, 1, day, 21, 50, 0))
            packed.writestr(ended, log)

    opened = [*files, files[1], files[0]]
    run(tmp_path, _open_replays, ("-c", _WITH_FILES, *map(str, opened)))

    assert all(file.exists() for file in files)
    kept = (tmp_path / "home" / ".stonereader" / "files").iterdir()
    assert sum(len(file.name) == 32 for file in kept) == 1


def _heard(folder: Path) -> str:
    """Return what would have played so far."""
    file = folder / "heard.txt"
    return file.read_text() if file.exists() else ""


def _listen(session: Path, app: App) -> None:
    folder = session.parents[2]
    app.wait_for("Won against Death Knight")
    app.press(SOUNDS, CTRL)
    app.wait_for("Select a card first")
    app.press(ESCAPE)
    app.wait_for("Won against Death Knight")
    app.press(TAB, CTRL)
    app.wait_for("All decks, 1 win, 0 losses")
    app.press(DOWN)
    app.wait_for("Odyn, Wild Warrior")
    app.press(TAB, CTRL)
    app.wait_for("")
    app.type("shield block")
    app.press(TAB)
    app.wait_for("&Class: Any class")
    app.press(TAB)
    app.wait_for("&Mana cost: Any cost")
    app.type("2")
    # From here it's the first card found. Its sounds aren't until the file "find" is
    # there, but the window still answers.
    app.press(SOUNDS, CTRL)
    app.wait_for("Finding the sounds")
    app.press(ESCAPE)
    app.wait_for("&Mana cost: 2 mana")
    app.press(TAB)
    app.wait_for("Shield Block, 2 mana, spell.")
    app.press(SOUNDS, CTRL)
    app.wait_for("Finding the sounds")
    # Away from the list, nothing says that they came.
    app.press(TAB)
    app.wait_for("&Play")
    app.heard.clear()
    (folder / "find").touch()
    home = folder / "home" / ".stonereader"
    _wait_until(lambda: any(home.glob("audio_index_*.json")))
    app.stays_quiet()
    # Nor has anything played. With nothing selected yet, Enter plays the first.
    assert _heard(folder) == ""
    app.press(ENTER)
    _wait_until(lambda: "Play" in _heard(folder))
    app.press(TAB, SHIFT)
    app.wait_for("Play")
    app.press(DOWN)
    app.wait_for("Attack")
    app.press(ENTER)
    _wait_until(lambda: "Attack" in _heard(folder))
    app.press(DOWN)
    app.wait_for("Death")
    # Windows won't play this one.
    app.press(ENTER)
    app.wait_for("OK")
    app.press(ENTER)
    app.wait_for("Death")
    app.press(ESCAPE)
    app.wait_for("Shield Block, 2 mana, spell.")
    # From a deck.
    app.press(TAB, CTRL)
    app.wait_for("Won against Death Knight")
    app.press(TAB, CTRL)
    app.wait_for("Odyn, Wild Warrior")
    app.press(ENTER)
    app.wait_for("2 mana, 2 cards")
    app.press(DOWN)
    app.wait_for("Shield Block, 2 copies")
    app.press(SOUNDS, CTRL)
    app.wait_for("Play")
    app.press(ESCAPE)
    app.wait_for("Shield Block, 2 copies")
    app.press(SOUNDS, CTRL)
    app.wait_for("Play")
    app.press(ENTER)
    _wait_until(lambda: _heard(folder).count("Play") == 2)
    # Closing another window's list leaves this one's sound alone.
    app.go_to_main_window()
    app.wait_for("Odyn, Wild Warrior")
    app.press(SOUNDS, CTRL)
    app.wait_for("Select a card first")
    app.press(ESCAPE)
    app.wait_for("Odyn, Wild Warrior")


def test_a_cards_sounds_play_only_on_enter_and_stop_with_their_list(
    tmp_path: Path,
) -> None:
    write_hearthstone(
        tmp_path, "CORE_EX1_606_Play", "CORE_EX1_606_Attack", "CORE_EX1_606_Death"
    )

    run(tmp_path, _listen, ("-c", _SILENT, str(tmp_path)))

    # 7 is to carry on meanwhile, from memory, without a beep if it can't.
    assert _heard(tmp_path).splitlines() == [
        "stop",
        "CORE_EX1_606_Play, 7",
        "stop",
        "CORE_EX1_606_Attack, 7",
        "stop",
        "CORE_EX1_606_Death, 7",
        "stop",  # Its list closed.
        "stop",
        "CORE_EX1_606_Play, 7",
        "stop",  # Everything closed.
    ]


def _look_at_their_hand(session: Path, app: App) -> None:
    app.wait_for("Unfinished against Death Knight")
    app.hotkey(2)
    app.wait_for("9 cards in hand, 30 in deck")
    app.press(DOWN)
    app.wait_for("2 cards held since the mulligan")
    app.press(DOWN)
    app.wait_for("Unknown card")
    app.press(SOUNDS, CTRL)
    app.wait_for("Play")
    app.press(ENTER)
    _wait_until(lambda: "Play" in _heard(session.parents[2]))
    # Pressed again later, it replaces the list from before, sound and all.
    app.hotkey(2)
    app.wait_for("9 cards in hand, 30 in deck")
    app.press(ESCAPE)
    # The test ends by closing every window, which mustn't count as Escape.
    asked = session.parents[2] / "asked.txt"
    _wait_until(lambda: "front 777" in asked.read_text())
    played = "stop\nGAME_005_Play, 7\nstop\n"
    _wait_until(lambda: _heard(session.parents[2]) == played)


def test_their_hand_opens_over_the_game_and_closing_goes_back(tmp_path: Path) -> None:
    asked = tmp_path / "asked.txt"
    asked.touch()
    (tmp_path / "find").touch()
    write_hearthstone(tmp_path, "GAME_005_Play")

    run(
        tmp_path,
        _look_at_their_hand,
        ("-c", _IN_GAME, str(tmp_path)),
        until=b"BLOCK_START BlockType=PLAY Entity=[entityName=Terror Run",
    )

    first, second, back = asked.read_text().split("\n")[:3]
    assert first.startswith("front ")
    assert second.startswith("front ")
    assert back == "front 777"
