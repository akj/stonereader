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
from dataclasses import asdict
from functools import partial
from pathlib import Path

from hearthstone.deckstrings import write_deckstring
from hearthstone.enums import FormatType

from stonereader.prototype.cards import Cards
from stonereader.prototype.replays import Replays
from stonereader.prototype.settings import Settings
from tests.fake_sounds import write_hearthstone
from tests.hidden_desktop import (
    App,
    CTRL,
    DELETE,
    DOWN,
    ENTER,
    ESCAPE,
    F5,
    PAGE_DOWN,
    SHIFT,
    TAB,
    UP,
    drive,
)
from tests.test_prototype import CARDS
from tests.test_prototype_log_config import NEW

FIXTURES = Path(__file__).parent / "fixtures" / "prototype"
SOUNDS, YOURS = ord("L"), ord("Y")
_SESSION = "Hearthstone_2026_01_02_21_00_00"

# The app with nothing to hear it by. What would play is written down.
_SILENT = """
import sys
from pathlib import Path
from stonereader.prototype import __main__
from tests import fake_sounds

fake_sounds.use(Path(sys.argv[1]))
__main__.main()
"""

# A hidden desktop doesn't keep everything from you, so every test starts with this.
# Windows plays a sound with its own message box. These have the same buttons, and give
# the focus back before they return as it does. Hotkeys and the clipboard are shared by
# every desktop, and the app holds one of them from the start. Hearthstone reads a file
# in your real AppData, so the app doesn't start if it would use that. And nothing is
# ever fetched from the internet, or installed.
_QUIETLY = """
import ctypes
import os
import subprocess
import urllib.request
import wx
from stonereader.prototype import keys, window
from tests import fake_hotkeys

# Windows says whose computer this is, whatever the environment does.
yours, size = ctypes.create_unicode_buffer(260), ctypes.c_ulong(260)
whose = ctypes.c_void_p(-4), yours, ctypes.byref(size)
assert ctypes.windll.userenv.GetUserProfileDirectoryW(*whose)
for name, folder in (("APPDATA", "Roaming"), ("LOCALAPPDATA", "Local")):
    real = os.path.join(yours.value, "AppData", folder)
    assert os.path.normcase(os.environ[name]) != os.path.normcase(real)

def ask(text, title, style=wx.OK, parent=None):
    before = wx.Window.FindFocus()
    box = wx.GenericMessageDialog(parent, text, title, style)
    answer = box.ShowModal()
    box.Destroy()
    if before:
        before.SetFocus()
    return wx.YES if answer == wx.ID_YES else wx.NO

class Windows(fake_hotkeys.Windows):
    real = keys._user32
    def __getattr__(self, name):
        return getattr(self.real, name)

def refuse(*_, **__):
    raise AssertionError("that's your own clipboard, or a program")

def offline(*_, **__):
    raise OSError("there's no internet in a test")

wx.MessageBox = ask
keys._user32 = Windows()
window._copied = window._copy = subprocess.Popen = refuse
urllib.request.urlopen = offline
"""

_AS_USUAL = """
import runpy

runpy.run_module("stonereader.prototype", run_name="__main__")
"""


# The app as if Hearthstone were in front, which only your own desktop can have. What
# it asks Windows to bring forward is written down.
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


# The clipboard is a file here.
_WITH_A_CLIPBOARD = """
import sys
from pathlib import Path
from stonereader.prototype import __main__, window

clipboard = Path(sys.argv[1])
window._copied = lambda: clipboard.read_text()
window._copy = lambda text: clipboard.write_text(text) > 0
ask = wx.MessageBox

def note(text, *how, **more):
    with open(clipboard.with_name("asked.txt"), "a") as asked:
        print(text, file=asked)
    return ask(text, *how, **more)

wx.MessageBox = note
__main__.main()
"""


def run(
    tmp_path: Path,
    script: Callable[[Path, App], None],
    args: tuple[str, ...] = ("-c", _AS_USUAL),
    until: bytes | None = None,
    program_files: str = "",
) -> None:
    """Start the app with one game played, and one deck to play it with.

    Hearthstone is in Program Files, unless that's another folder.
    """
    session = tmp_path / "Hearthstone" / "Logs" / _SESSION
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
    (home / ".stonereader").mkdir(parents=True, exist_ok=True)
    (home / ".stonereader" / "cards.json").write_text(json.dumps(cards))
    start(tmp_path, partial(script, session), args, program_files)


def start(
    tmp_path: Path,
    script: Callable[[App], None],
    args: tuple[str, ...] = ("-c", _AS_USUAL),
    program_files: str = "",
) -> None:
    """Start the app on what's there already, with message boxes that are silent.

    Hearthstone's logs are on, unless there's something in the place of log.config.
    """
    folder, home = str(tmp_path / program_files), tmp_path / "home"
    places = {"PROGRAMFILES": folder, "PROGRAMFILES(X86)": folder}
    places |= {"USERPROFILE": str(home), "APPDATA": str(home / "AppData" / "Roaming")}
    places["LOCALAPPDATA"] = str(home / "AppData" / "Local")
    env = os.environ | places
    config = _log_config(tmp_path)
    config.parent.mkdir(parents=True, exist_ok=True)
    if not config.exists():
        config.write_bytes(NEW)
    run_code, code, *others = args
    drive([run_code, _QUIETLY + code, *others], env, script)


def _log_config(tmp_path: Path) -> Path:
    local = tmp_path / "home" / "AppData" / "Local"
    return local / "Blizzard" / "Hearthstone" / "log.config"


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
    # Removed from the button, you're on the deck that's read out.
    app.press(TAB)
    app.wait_for("&Open")
    app.press(DELETE)
    app.wait_for("&No")
    app.press_alt("y")
    app.wait_for("Odyn, Wild Warrior")
    app.press(TAB)
    app.wait_for("&Open")
    app.press(TAB, SHIFT)
    app.wait_for("Odyn, Wild Warrior")
    app.press(ord("C"), CTRL)
    _wait_until(lambda: clipboard.read_text() == f"### Odyn\n{odyn}")
    # Hearthstone's own deck stays. The message has one button.
    app.press(DELETE)
    app.wait_for("OK")
    app.press(ENTER)
    app.wait_for("Odyn, Wild Warrior")
    # Kept as well, it isn't the only copy.
    app.press(ord("V"), CTRL)
    app.wait_for("Odyn, Wild Warrior, kept in StoneReader")
    app.press(DELETE)
    app.wait_for("&No")
    app.press_alt("y")
    app.wait_for("Odyn, Wild Warrior, 1 win")


def test_a_deck_can_be_copied_pasted_and_removed(tmp_path: Path) -> None:
    clipboard = tmp_path / "clipboard.txt"
    code = write_deckstring([(2, 1)], [1], FormatType.FT_WILD)
    clipboard.write_text(f"### Shared\n# Class: Warrior\n{code}\n")

    run(tmp_path, _copy_and_paste_decks, ("-c", _WITH_A_CLIPBOARD, str(clipboard)))

    assert (tmp_path / "asked.txt").read_text().splitlines() == [
        "Remove Shared? StoneReader has no other copy.",
        "You can remove decks you kept and games you opened from a file.",
        "Remove Odyn?",
    ]


def _open_what_a_record_counts(_session: Path, app: App) -> None:
    app.wait_for("Won against Death Knight")
    app.press(TAB, CTRL)
    app.wait_for("All decks, 1 win, 0 losses, 100 percent")
    app.press(DOWN)
    app.wait_for("Odyn, Wild Warrior, 1 win, 0 losses, 100 percent")
    app.press(ENTER)
    app.wait_for("2 mana, 2 cards")
    # Only a record opens anything.
    app.press(ENTER)
    app.stays_quiet()
    app.press(DOWN)
    app.wait_for("Shield Block, 2 copies")
    app.press(DOWN)
    app.wait_for("1 win, 0 losses, 100 percent")
    app.press(DOWN)
    app.wait_for("Against Death Knight, 1 win")
    app.press(TAB)
    app.wait_for("")
    app.press(ENTER)
    app.stays_quiet()
    app.press(TAB, SHIFT)
    app.wait_for("Against Death Knight, 1 win")
    app.press(ENTER)
    app.wait_for("Won against Death Knight, Odyn, 9 turns")
    app.press(ENTER)
    app.wait_for("Warrior against Death Knight. You went first.")
    app.press(ESCAPE)
    app.wait_for("Won against Death Knight, Odyn, 9 turns")
    app.press(TAB)
    app.wait_for("&Open")
    app.press_alt("m")
    app.wait_for("Won against Death Knight, Odyn, 9 turns")
    app.press(ESCAPE)
    app.wait_for("Against Death Knight, 1 win")
    app.press(ESCAPE)
    app.wait_for("Odyn, Wild Warrior")


def test_enter_on_a_record_lists_its_games_and_escape_goes_back(
    tmp_path: Path,
) -> None:
    run(tmp_path, _open_what_a_record_counts)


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


def _pack(file: Path, day: int) -> None:
    """Write a game as Hearthstone Deck Tracker does, on a day in January."""
    log = gzip.decompress((FIXTURES / "ranked_rewind.log.gz").read_bytes())
    with zipfile.ZipFile(file, "w") as packed:
        ended = zipfile.ZipInfo("output_log.txt", (2026, 1, day, 21, 50, 0))
        packed.writestr(ended, log)


def test_replay_files_open_stay_and_can_be_removed(tmp_path: Path) -> None:
    files = [tmp_path / "newer.hdtreplay", tmp_path / "older.hdtreplay"]
    for file, day in zip(files, (3, 1), strict=True):
        _pack(file, day)

    opened = [*files, files[1], files[0]]
    run(tmp_path, _open_replays, ("-c", _WITH_FILES, *map(str, opened)))

    assert all(file.exists() for file in files)
    kept = (tmp_path / "home" / ".stonereader" / "files").iterdir()
    assert sum(len(file.name) == 32 for file in kept) == 1


def _count_a_replay(_session: Path, app: App) -> None:
    app.wait_for("Won against Death Knight")
    app.press(ord("O"), CTRL)
    app.wait_for("Druid against Rogue. Opponent went")
    app.press(ESCAPE)
    app.wait_for("From a file, Won against Rogue")
    app.press(YOURS, CTRL)
    app.wait_for("From a file, counted, Won against Rogue")
    # "Count as yours", in the Edit menu, which only means something in this tab.
    assert app.is_checked(1, 3)
    app.press(TAB, CTRL)
    app.wait_for("All decks, 2 wins, 0 losses")
    assert not app.is_checked(1, 3)
    _back_to_games(app, "From a file, counted, Won against Rogue")
    app.press(YOURS, CTRL)
    app.wait_for("From a file, Won against Rogue")
    app.press(YOURS, CTRL)
    app.wait_for("From a file, counted, Won against Rogue")
    # The other was played later, so it goes in above your own, which came first.
    _refresh(app, rows=2)
    # Your own can't be taken back. The message has one button.
    app.press(YOURS, CTRL)
    app.wait_for("OK")
    app.press(ENTER)
    app.wait_for("Won against Death Knight")
    app.press(UP)
    app.wait_for("From a file, counted, Won against Rogue")
    app.press(DELETE)
    app.wait_for("&No")
    app.press_alt("y")
    app.wait_for("Won against Death Knight")
    app.press(TAB, CTRL)
    app.wait_for("All decks, 1 win, 0 losses")


def test_a_replay_counts_as_yours_until_you_take_it_back_or_remove_it(
    tmp_path: Path,
) -> None:
    file = tmp_path / "friend.hdtreplay"
    _pack(file, day=3)

    run(tmp_path, _count_a_replay, ("-c", _WITH_FILES, str(file)))

    for folder in ("files", "counted"):
        kept = (tmp_path / "home" / ".stonereader" / folder).iterdir()
        assert [each.name for each in kept if len(each.name) == 32] == []


def _open_without_decks(app: App) -> None:
    app.wait_for("Hearthstone has no logs")
    app.press(ord("O"), CTRL)
    app.wait_for("Druid against Rogue. Opponent went")
    app.press(ESCAPE)
    app.wait_for("From a file, Won against Rogue")
    app.press(TAB, CTRL)
    app.wait_for("No decks found")
    _back_to_games(app, "From a file, Won against Rogue")
    app.press(DELETE)
    app.wait_for("&No")
    app.press_alt("y")
    app.wait_for("Hearthstone has no logs")
    app.press(TAB, CTRL)
    app.wait_for("No decks found")


def test_a_file_that_does_not_count_leaves_an_empty_decks_tab_alone(
    tmp_path: Path,
) -> None:
    file = tmp_path / "friend.hdtreplay"
    _pack(file, day=3)
    home = tmp_path / "home" / ".stonereader"
    home.mkdir(parents=True)
    shutil.copy(FIXTURES / "cards.json", home)

    start(tmp_path, _open_without_decks, ("-c", _WITH_FILES, str(file)))


def _open_a_corrected_record(_session: Path, app: App) -> None:
    app.wait_for("")
    _wait_until(lambda: app.rows() == 2)
    app.press(TAB, CTRL)
    app.wait_for("All decks, 2 wins, 0 losses")
    app.press(ENTER)
    app.wait_for("2 wins, 0 losses")
    app.press(DOWN)
    app.wait_for("Against Rogue, 1 win")


def test_a_record_is_right_once_loading_has_corrected_a_game(tmp_path: Path) -> None:
    file = tmp_path / "friend.hdtreplay"
    _pack(file, day=3)
    _keep(tmp_path, file, is_counted=True, cards=Cards([]))

    run(tmp_path, _open_a_corrected_record)


def _keep(tmp_path: Path, file: Path, is_counted: bool, cards: Cards = CARDS) -> Path:
    """Open a game before the app does, and return StoneReader's copy of it."""
    replays = Replays(tmp_path / "home" / ".stonereader")
    page = replays.open(file, cards)
    assert page.file
    if is_counted:
        replays.count(page.file, page.result)
    return page.file


def _back_to_games(app: App, row: str) -> None:
    """Go from the Decks tab past the Cards tab."""
    app.press(TAB, CTRL)
    app.wait_for("")
    app.press(TAB, CTRL)
    app.wait_for(row)


def _lose_a_copy(copy: Path, _session: Path, app: App) -> None:
    app.wait_for("Won against Death Knight")
    # Someone deleted it, but you never took back that it's yours.
    app.press(ord("O"), CTRL)
    app.wait_for("Druid against Rogue. Opponent went")
    app.press(ESCAPE)
    app.wait_for("From a file, counted, Won against Rogue")
    app.press(TAB, CTRL)
    app.wait_for("All decks, 2 wins, 0 losses")
    _back_to_games(app, "From a file, counted, Won against Rogue")
    # Damaged, it still counts, and you can still take it back.
    copy.write_bytes(b"damaged")
    _refresh(app, rows=2)
    app.press(UP)
    app.wait_for("From a file, counted, Unreadable game")
    app.press(TAB, CTRL)
    app.wait_for("All decks, 2 wins, 0 losses")
    _back_to_games(app, "From a file, counted, Unreadable game")
    app.press(YOURS, CTRL)
    app.wait_for("From a file, Unreadable game")
    app.press(TAB, CTRL)
    app.wait_for("All decks, 1 win, 0 losses")


def test_a_counted_game_adds_up_after_its_copy_is_lost_or_damaged(
    tmp_path: Path,
) -> None:
    file = tmp_path / "friend.hdtreplay"
    _pack(file, day=3)
    copy = _keep(tmp_path, file, is_counted=True)
    copy.unlink()

    script = partial(_lose_a_copy, copy)
    run(tmp_path, script, ("-c", _WITH_FILES, str(file)))


# The app, where you pick every file at once. It has read the last one, but that isn't
# over until the file "go" is there. Then "shown" is, once they're all in the list.
_WITH_A_SLOW_FILE = """
import sys
import time
from pathlib import Path
from stonereader.prototype import __main__, window
from stonereader.prototype.replays import Replays

folder, *files = map(Path, sys.argv[1:])
window._choose_files = lambda _parent: files
read, show = Replays.open, window.MainFrame._show_opened

def slowly(self, path, cards):
    page = read(self, path, cards)
    if path == files[-1]:
        (folder / "read").touch()
        while not (folder / "go").exists():
            time.sleep(0.05)
    return page

def tell(self, *opened):
    show(self, *opened)
    (folder / "shown").touch()

Replays.open = slowly
window.MainFrame._show_opened = tell
__main__.main()
"""


def _count_while_others_open(session: Path, app: App) -> None:
    folder = session.parents[2]
    app.wait_for("")
    _wait_until(lambda: app.rows() == 2)
    # Both may have come before the focus did. Now your own comes first for sure.
    _refresh(app, rows=2)
    app.press(UP)
    app.wait_for("From a file, Won against Rogue")
    app.press(ord("O"), CTRL)
    _wait_until((folder / "read").exists)
    app.press(YOURS, CTRL)
    app.wait_for("From a file, counted, Won against Rogue")
    (folder / "go").touch()
    _wait_until((folder / "shown").exists)
    app.press(TAB, CTRL)
    app.wait_for("All decks, 2 wins, 0 losses")
    _back_to_games(app, "From a file, counted, Won against Rogue")


def test_a_game_you_count_while_others_open_stays_counted(tmp_path: Path) -> None:
    files = [tmp_path / "newer.hdtreplay", tmp_path / "older.hdtreplay"]
    for file, day in zip(files, (3, 1), strict=True):
        _pack(file, day)
    _keep(tmp_path, files[0], is_counted=False)

    args = tuple(map(str, [tmp_path, *files]))
    run(tmp_path, _count_while_others_open, ("-c", _WITH_A_SLOW_FILE, *args))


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
        "CORE_EX1_606_Play, 100%, 7",
        "stop",
        "CORE_EX1_606_Attack, 100%, 7",
        "stop",
        "CORE_EX1_606_Death, 100%, 7",
        "stop",  # Its list closed.
        "stop",
        "CORE_EX1_606_Play, 100%, 7",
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
    played = "stop\nGAME_005_Play, 100%, 7\nstop\n"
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


# The app with a clipboard and a voice that are pretend. While the file "elsewhere" is
# there, the window in front is another program's, with the number in it. Each window
# that should come forward is written down, and one of StoneReader's does. So is what's
# said, and each message box with the window it's from.
_ANYWHERE = """
import sys
import time
from pathlib import Path
from stonereader.prototype import __main__, window
from tests import fake_sounds

folder = Path(sys.argv[1])
fake_sounds.use(folder)
other = folder / "elsewhere"
real, load = window._user32, __main__.load_cards

def note(what, text):
    with open(folder / what, "a") as file:
        print(text, file=file)

def slowly():
    while (folder / "wait").exists():
        time.sleep(0.05)
    return load()

def copied():
    note("read.txt", "the clipboard")
    text = (folder / "clipboard.txt").read_text(encoding="utf-8")
    if text == "with a dialog open":
        # What a message box is made of, without its sound, and shown without the focus.
        popup, unfocused = 0x80000000, 4
        box = real.CreateWindowExW(0, "#32770", "", popup, *[0] * 8)
        real.ShowWindow(box, unfocused)
    return None if text == "busy" else text

class Windows:
    def __getattr__(self, name):
        return getattr(real, name)
    def GetForegroundWindow(self):
        return int(other.read_text()) if other.exists() else real.GetActiveWindow()
    def SetForegroundWindow(self, window):
        if (folder / "refuse").exists():
            return 0
        note("asked.txt", window)
        if not real.IsWindow(window):
            return other.write_text(str(window))
        other.unlink(missing_ok=True)
        return real.SetActiveWindow(window)

ask = wx.MessageBox

def tell(text, *how, parent=None):
    note("said.txt", f"{parent and parent.GetTitle()}: {text}")
    return ask(text, *how, parent=parent)

wx.MessageBox = tell
window._user32 = Windows()
window._copied = copied
__main__.load_cards = slowly
__main__.in_hearthstone = lambda: False
__main__.speaker = lambda: lambda text: note("said.txt", text)
__main__.main()
"""
_BOX = "&Look up cards by name or text, then Enter: "


def _wait_to_go_back(folder: Path, *to: int) -> None:
    """Wait until these windows of other programs have come forward, in this order."""

    def went() -> list[int]:
        asked = map(int, (folder / "asked.txt").read_text().split())
        return [window for window in asked if window in (777, 888)]

    _wait_until(lambda: went() == [*to])


def _look_up_cards(session: Path, app: App) -> None:
    folder = session.parents[2]
    said, clipboard = folder / "said.txt", folder / "clipboard.txt"
    app.wait_for("Loading games")
    app.hotkey(3)
    _wait_until(said.exists)
    app.stays_quiet()
    (folder / "wait").unlink()
    app.wait_for("Won against Death Knight")
    clipboard.write_text("busy")
    app.hotkey(3)
    _wait_until(lambda: len(said.read_text().splitlines()) == 2)
    app.stays_quiet()

    clipboard.write_text(" SHIELD  block\n")
    app.hotkey(3)
    app.wait_for(f"{_BOX}Shield Block")
    app.press_alt("o")
    app.wait_for("Shield Block, 2 mana, spell.")
    app.press(ESCAPE)
    _wait_to_go_back(folder, 777)
    # What you type takes the place of the name.
    app.hotkey(3)
    app.wait_for(f"{_BOX}Shield Block")
    app.type("shatter")
    app.press(ENTER)
    app.wait_for("Shield Shatter")
    app.press(SOUNDS, CTRL)
    app.wait_for("No sounds found for Shield Shatter")
    # From there, something else takes its place, and still goes back to where you
    # were. An empty search has nothing in its list.
    clipboard.write_text("Shield Block is good")
    app.hotkey(3)
    app.wait_for(_BOX)
    assert app.heard[-1] == _BOX
    app.press_alt("o")
    app.wait_for("")
    app.press(TAB)
    assert app.wait_for("&Details: ") == "&Details: "
    app.press(ESCAPE)
    _wait_to_go_back(folder, 777, 777)
    # Left open, it goes back to where you last pressed the key.
    app.hotkey(3)
    app.wait_for(_BOX)
    (folder / "elsewhere").write_text("888")
    app.hotkey(3)
    app.wait_for(_BOX)
    app.press(ESCAPE)
    _wait_to_go_back(folder, 777, 777, 888)
    (folder / "refuse").touch()
    app.hotkey(3)
    _wait_until(lambda: len(said.read_text().splitlines()) == 3)
    (folder / "refuse").unlink()
    app.go_to_main_window()
    _open_settings(app)
    app.hotkey(3)
    app.wait_for(_BOX)
    # Nothing would hear Escape in front of one of Windows' own dialogs.
    clipboard.write_text("with a dialog open")
    app.hotkey(3)
    _wait_until(lambda: len(said.read_text().splitlines()) == 4)
    app.stays_quiet()


def test_a_copied_name_opens_the_search_from_any_program(tmp_path: Path) -> None:
    for file in ("wait", "find"):
        (tmp_path / file).touch()
    (tmp_path / "elsewhere").write_text("777")
    write_hearthstone(tmp_path, "CORE_EX1_606_Play")

    run(tmp_path, _look_up_cards, ("-c", _ANYWHERE, str(tmp_path)))

    assert (tmp_path / "said.txt").read_text().splitlines() == [
        "StoneReader isn't ready yet",
        "Another program is using the clipboard. Try again.",
        "Windows kept StoneReader in the background",
        "StoneReader has a message or a dialog open. Close that first",
    ]
    # Only when you pressed the key, and not before there was anything to look in.
    assert len((tmp_path / "read.txt").read_text().splitlines()) == 9


def _look_at_decks(session: Path, app: App) -> None:
    folder = session.parents[2]
    kept = folder / "home" / ".stonereader" / "decks.json"
    app.wait_for("Won against Death Knight")
    app.press(TAB, CTRL)
    app.wait_for("All decks, 1 win, 0 losses")
    app.press(DOWN)
    app.wait_for("Odyn, Wild Warrior")
    # Closing it keeps nothing, and the main window is where you left it.
    app.hotkey(3)
    app.wait_for("Unknown cost, 1 card")
    app.press(ESCAPE)
    app.wait_for("Odyn, Wild Warrior")
    assert not kept.exists()

    (folder / "elsewhere").write_text("777")
    app.minimize_main_window()
    app.hotkey(3)
    app.wait_for("Unknown cost, 1 card")
    # Enter on a card is no answer to whether to keep it.
    app.press(ENTER)
    app.stays_quiet()
    app.press(TAB)
    app.wait_for("&Details: unknown card")
    app.press(TAB)
    app.wait_for("&Keep this deck")
    # When that can't be done, it says so and stays open.
    kept.write_text("damaged")
    app.press(ENTER)
    app.wait_for("OK")
    app.press(ENTER)
    app.wait_for("&Keep this deck")
    kept.unlink()
    app.press_alt("k")
    _wait_to_go_back(folder, 777)
    assert [deck["name"] for deck in json.loads(kept.read_bytes())] == ["Shared"]
    # Now there's nothing left to ask.
    app.hotkey(3)
    app.wait_for("Unknown cost, 1 card")
    app.press_alt("k")
    app.stays_quiet()
    app.press(ESCAPE)
    _wait_to_go_back(folder, 777, 777)
    assert app.main_window_is_minimized()

    (folder / "elsewhere").unlink()
    app.restore_main_window()
    app.wait_for("Odyn, Wild Warrior")
    app.press(DOWN)
    app.wait_for("Shared, Wild Warrior, kept in StoneReader")
    assert app.rows() == 3


def test_a_copied_deck_opens_from_any_program_and_is_kept_if_you_say_so(
    tmp_path: Path,
) -> None:
    code = write_deckstring([(9999, 1)], [1], FormatType.FT_WILD)
    (tmp_path / "clipboard.txt").write_text(f"### Shared\n{code}\n")

    run(tmp_path, _look_at_decks, ("-c", _ANYWHERE, str(tmp_path)))

    assert (tmp_path / "said.txt").read_text().splitlines() == [
        "Shared, Wild Warrior, not kept: StoneReader could not keep this deck: "
        "Expecting value: line 1 column 1 (char 0)"
    ]


# The app with keys, a voice, a folder picker and sounds that are all pretend. You're in
# Hearthstone while the file "playing" is there. What's said is written down, and so is
# each message box.
_TO_SET_UP = """
import sys
import time
from pathlib import Path
import wx
from stonereader.prototype import __main__, keys, settings_window
from tests import fake_hotkeys, fake_sounds

folder = Path(sys.argv[1])
fake_sounds.use(folder)
keys._user32 = fake_hotkeys.Windows(folder=folder)
settings_window._choose_folder = lambda _parent, _start: str(folder / "Hearthstone")
load, show = __main__.load_cards, wx.MessageBox

def slowly():
    while (folder / "wait").exists():
        time.sleep(0.05)
    return load()

def say(text):
    with open(folder / "said.txt", "a") as said:
        print(text, file=said)

def tell(text, *how, **more):
    say(text)
    return show(text, *how, **more)

wx.MessageBox = tell
__main__.load_cards = slowly
__main__.in_hearthstone = (folder / "playing").exists
__main__.speaker = lambda: say
__main__.main()
"""
_DECK, _HAND = "the cards left in your deck", "the cards your opponent holds"
_ALWAYS = "Control+Alt+Shift+H"


def _open_settings(app: App) -> None:
    app.press_alt("f")
    app.type("t")
    app.wait_for(f"Keys to hold for {_DECK}: ")


def _refused(folder: Path, app: App) -> str:
    """Press OK, and close the message that says why not."""
    app.press(ENTER)
    app.wait_for("OK")
    app.press(ENTER)
    return (folder / "said.txt").read_text().splitlines()[-1]


def _held_in_game(folder: Path) -> str:
    """Go to Hearthstone and back, and return the hotkeys held only there."""
    held = folder / "held.txt"
    (folder / "playing").touch()
    _wait_until(lambda: len(held.read_text().split()) == 3)
    hotkeys = held.read_text()
    (folder / "playing").unlink()
    _wait_until(lambda: held.read_text() == _ALWAYS)
    return "\n".join(each for each in hotkeys.split() if each != _ALWAYS)


def _choose_hotkeys(session: Path, app: App) -> None:
    folder = session.parents[2]
    file = folder / "home" / ".stonereader" / "preferences.json"
    damaged = file.read_text()
    app.wait_for("Won against Death Knight")
    _open_settings(app)
    app.press(DOWN)
    app.press(TAB, SHIFT)
    app.wait_for("Cancel")
    app.press(ENTER)
    app.wait_for("Won against Death Knight")
    _open_settings(app)
    app.press(ENTER)
    app.wait_for("Won against Death Knight")
    assert file.read_text() == damaged
    assert _held_in_game(folder) == "Control+Shift+L\nControl+Shift+P"

    _open_settings(app)
    app.press(TAB)
    app.wait_for(f"Key to press for {_DECK}: L")
    app.type("p")
    assert _refused(folder, app) == (
        f"Control+Shift+P is already for {_HAND}. "
        f"Choose another for {_DECK}, or Cancel to keep Control+Shift+L."
    )
    app.wait_for(f"Key to press for {_DECK}: P")
    app.type("d")
    app.press(TAB, SHIFT)
    app.wait_for(f"Keys to hold for {_DECK}: Control+Shift")
    app.press(DOWN)
    assert _refused(folder, app) == (
        "Another program has Control+Alt+D. "
        f"Choose another for {_DECK}, or Cancel to keep Control+Shift+L."
    )
    app.wait_for(f"Key to press for {_DECK}: D")
    assert file.read_text() == damaged
    app.type("p")
    app.press(TAB, SHIFT)
    app.wait_for(f"Keys to hold for {_DECK}: Control+Alt")
    app.press(UP)
    app.press(TAB)
    app.wait_for(f"Key to press for {_DECK}: P")
    app.press(TAB)
    app.wait_for(f"Keys to hold for {_HAND}: Control+Shift")
    app.press(DOWN)
    app.press(TAB)
    app.wait_for(f"Key to press for {_HAND}: P")
    app.type("e")
    app.press_alt("v")
    app.wait_for("&Volume of card sounds: 100")
    app.press(PAGE_DOWN)
    app.press(ENTER)
    app.wait_for("Won against Death Knight")
    # The games stay as they are, because the folder did.
    assert "Loading games" not in app.heard
    assert _held_in_game(folder) == "Control+Shift+P\nControl+Alt+E"
    app.press_alt("h")
    app.type("h")
    app.wait_for(f"Control+Shift+P: {_DECK}")
    app.press(DOWN)
    app.wait_for(f"Control+Alt+E: {_HAND}")
    app.press(DOWN)
    app.wait_for("Control+Alt+Shift+H: the card or deck you copied")


def _reset(app: App) -> None:
    app.press_alt("p")
    app.wait_for("&No")
    app.press_alt("y")


def _put_back(folder: Path, app: App) -> None:
    file = folder / "home" / ".stonereader" / "preferences.json"
    chosen = {"deck": "Control+Shift+P", "hand": "Control+Alt+E", "look up": _ALWAYS}
    app.wait_for("Won against Death Knight")
    assert _held_in_game(folder) == "Control+Shift+P\nControl+Alt+E"
    # Another program has yours by now, which doesn't matter while you leave it alone.
    (folder / "taken.txt").write_text("Control+Alt+E")
    _open_settings(app)
    app.press(ENTER)
    app.wait_for("Won against Death Knight")
    # This time it's one of the usual ones, so neither can go back. That's only said
    # once the rest is saved, which a folder in the file's place prevents at first.
    (folder / "taken.txt").write_text("Control+Shift+L")
    said = folder / "said.txt"
    _open_settings(app)
    file.unlink()
    file.mkdir()
    _reset(app)
    app.wait_for("OK")
    assert "StoneReader could not save your settings: " in said.read_text()
    assert " stays for " not in said.read_text()
    app.press(ENTER)
    app.wait_for(f"Keys to hold for {_DECK}: ")
    file.rmdir()
    _reset(app)
    app.wait_for("OK")
    app.press(ENTER)
    app.wait_for("Won against Death Knight")
    assert said.read_text().splitlines()[-2:] == [
        f"Another program has Control+Shift+L. Control+Shift+P stays for {_DECK}.",
        f"Control+Shift+P is already for {_DECK}. Control+Alt+E stays for {_HAND}.",
    ]
    assert json.loads(file.read_bytes()) == asdict(Settings(hotkeys=chosen))

    (folder / "taken.txt").write_text("")
    _open_settings(app)
    _reset(app)
    app.wait_for("Won against Death Knight")
    assert _held_in_game(folder) == "Control+Shift+L\nControl+Shift+P"
    file.write_text("damaged")
    _open_settings(app)
    _reset(app)
    app.wait_for("Won against Death Knight")


def test_hotkeys_you_choose_work_at_once_and_after_a_restart(tmp_path: Path) -> None:
    home = tmp_path / "home" / ".stonereader"
    home.mkdir(parents=True)
    (home / "preferences.json").write_text('{"hotkeys": {"deck": "Con')
    (tmp_path / "taken.txt").write_text("Control+Alt+D")
    args = "-c", _TO_SET_UP, str(tmp_path)

    run(tmp_path, _choose_hotkeys, args)
    start(tmp_path, partial(_put_back, tmp_path), args)

    assert json.loads((home / "preferences.json").read_bytes()) == asdict(Settings())


def _choose_a_folder_and_volume(session: Path, app: App) -> None:
    folder = session.parents[2]
    said = folder / "said.txt"
    install = folder / "Hearthstone"
    # With the settings out of reach, it opens all the same, but not their window.
    unreadable = app.wait_for("StoneReader can't read your settings right now: ")
    app.hotkey(1)
    _wait_until(said.exists)
    app.press_alt("f")
    app.type("t")
    app.wait_for("OK")
    assert said.read_text().splitlines() == [unreadable, unreadable]
    app.press(ENTER)
    app.wait_for(unreadable)
    (folder / "home" / ".stonereader" / "preferences.json").rmdir()
    app.press(F5)
    app.wait_for("Hearthstone has no logs in Program Files, so there's nothing new")
    app.hotkey(1)
    _wait_until(lambda: "Program Files" in said.read_text())
    # Chosen while it's still loading without one, the folder counts all the same.
    (folder / "wait").touch()
    app.press(F5)
    app.wait_for("Loading games")
    _open_settings(app)
    app.press_alt("f")
    label = "Hearthstone's &folder, or empty to find it automatically"
    app.wait_for(f"{label}: ")
    app.type(f'"{session}"')
    _refused(folder, app)
    app.wait_for(f'{label}: "{session}"')
    app.press(TAB)
    app.wait_for("&Browse...")
    app.press(ENTER)
    app.press(TAB, SHIFT)
    app.wait_for(f"{label}: {install}")
    app.press_alt("v")
    app.wait_for("&Volume of card sounds: 100")
    app.press(PAGE_DOWN)
    app.press(DOWN)
    app.press(DOWN)
    app.press(UP)
    app.press(TAB)
    app.wait_for("&Put everything back to normal")
    app.press(TAB, SHIFT)
    app.wait_for("&Volume of card sounds: 89")
    app.press(ENTER)
    app.wait_for("Loading games")
    (folder / "wait").unlink()
    app.wait_for("Won against Death Knight")
    app.hotkey(1)
    _wait_until(lambda: "No game" in said.read_text())
    app.press(TAB, CTRL)
    app.press(TAB, CTRL)
    app.wait_for("&Look up cards")
    app.type("shield block")
    app.press(ENTER)
    app.wait_for("Shield Block, 2 mana, spell.")
    app.press(SOUNDS, CTRL)
    app.wait_for("Play")
    app.press(ENTER)
    _wait_until(lambda: "Play" in _heard(folder))
    (install / "Logs").rename(install / "No logs")
    app.hotkey(1)
    _wait_until(lambda: said.read_text().endswith(f"{install}\n"))


def test_a_folder_and_volume_you_choose_are_used_at_once(tmp_path: Path) -> None:
    install = write_hearthstone(tmp_path, "CORE_EX1_606_Play")
    (install / "Hearthstone.exe").touch()
    (tmp_path / "find").touch()
    (tmp_path / "playing").touch()
    (tmp_path / "taken.txt").touch()
    # Windows lets nobody read a folder as a file, as if another program had it.
    (tmp_path / "home" / ".stonereader" / "preferences.json").mkdir(parents=True)

    args = "-c", _TO_SET_UP, str(tmp_path)
    run(tmp_path, _choose_a_folder_and_volume, args, program_files="empty")

    refused = (
        f"Hearthstone isn't in {install / 'Logs' / _SESSION}. There's no "
        "Hearthstone.exe there. Choose the folder that has it, or leave this empty."
    )

    assert (tmp_path / "said.txt").read_text().splitlines()[2:] == [
        "Hearthstone has no logs in Program Files",
        refused,
        "No game is being played",
        f"Hearthstone has no logs in {install}",
    ]
    assert _heard(tmp_path).splitlines()[1] == "CORE_EX1_606_Play, 89%, 7"


def _turn_on_logs(session: Path, app: App) -> None:
    config = _log_config(session.parents[2])
    app.wait_for("StoneReader couldn't turn on Hearthstone's logs: ")
    _wait_until(lambda: app.rows() == 2)
    app.press(DOWN)
    app.wait_for("Won against Death Knight")
    config.rmdir()
    # It stays for as long as you might not have started Hearthstone again.
    for _ in range(2):
        app.press(F5)
        app.wait_for("StoneReader turned on Hearthstone's logs")
        _wait_until(lambda: app.rows() == 2)
    app.press(DOWN)
    app.wait_for("Won against Death Knight")


def _find_logs_on(app: App) -> None:
    app.wait_for("Won against Death Knight")
    assert app.rows() == 1


def test_hearthstones_logs_are_turned_on_and_it_says_so(tmp_path: Path) -> None:
    config = _log_config(tmp_path)
    config.mkdir(parents=True)  # Nobody can read or write a folder as a file.

    run(tmp_path, _turn_on_logs)
    assert config.read_bytes() == NEW

    start(tmp_path, _find_logs_on)


# The app as if version 1.2.3 were installed, unless the file "source" is there. What
# GitHub has is in release.json and setup. It doesn't answer while the file "slow" is
# there. What was fetched, started and asked is written down, and "ended" is there once
# the app is over. While the file "late" is there, so is the first answer, which is
# late.json. While "dialog" is, one of Windows' own is open. With the file "again", it's started again, and writes down the title of
# the window that should come forward.
_INSTALLED = """
import atexit
import ctypes
import io
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace
import wx
from stonereader.prototype import __main__, updates, window

folder = Path(sys.argv[1])
if not (folder / "source").exists():
    # Only there, as other packages would look for what PyInstaller packed.
    updates.sys = SimpleNamespace(frozen=True)
updates.__version__ = window.__version__ = "1.2.3"
show, real = wx.MessageBox, window._user32

def note(what, text):
    with open(folder / what, "a") as file:
        print(text, file=file)

class Windows:
    def __getattr__(self, name):
        return getattr(real, name)
    def SetForegroundWindow(self, window):
        title = ctypes.create_unicode_buffer(100)
        real.GetWindowTextW(window, title, 100)
        note("front.txt", title.value)
        return True

def start_again():
    while not (folder / "again").exists():
        time.sleep(0.05)
    window.show_running()

def wait_without(file):
    while (folder / file).exists():
        time.sleep(0.05)

def open_dialog():
    # What a message box is made of, without its sound.
    popup_and_visible = 0x80000000 | 0x10000000
    dialog = real.CreateWindowExW(0, "#32770", "", popup_and_visible, *[0] * 8)
    note("dialog", "open")
    def close():
        wait_without("dialog")
        wx.CallAfter(real.DestroyWindow, dialog)
    threading.Thread(target=close, daemon=True).start()

class Answer(io.BytesIO):
    status = 200

def fetch(url, timeout):
    name = "release.json" if url.endswith("/akj/stonereader/releases/latest") else url
    is_late = (folder / "late").exists() and not (folder / "fetched.txt").exists()
    note("fetched.txt", name)
    if is_late:
        wait_without("late")
        name = "late.json"
    if name == "setup" and (folder / "dialog").exists():
        wx.CallAfter(open_dialog)
    wait_without("slow")
    return Answer((folder / name).read_bytes())

def tell(text, *how, **more):
    note("asked.txt", text)
    return show(text, *how, **more)

def begin(command):
    if (folder / "blocked").exists():
        raise OSError("a virus scanner says no")
    note("started.txt", command[0].read_text() + " " + command[1])

tempfile.tempdir = str(folder)
urllib.request.urlopen = fetch
subprocess.Popen = begin
wx.MessageBox = tell
window._user32 = Windows()
threading.Thread(target=start_again, daemon=True).start()
atexit.register((folder / "ended").touch)
__main__.main()
"""


def _release(folder: Path, version: str, file: str = "release.json") -> None:
    setup = {"name": "StoneReader-Setup.exe", "browser_download_url": "setup"}
    setup |= {"size": len("the new one")}
    release = {"tag_name": f"v{version}", "assets": [setup]}
    (folder / file).write_text(json.dumps(release))


def _fetched(folder: Path) -> list[str]:
    file = folder / "fetched.txt"
    return file.read_text().split() if file.exists() else []


def _check_for_updates(app: App) -> None:
    app.press_alt("h")
    app.type("u")


def _update(session: Path, app: App) -> None:
    folder = session.parents[2]
    # GitHub hasn't answered yet, which holds nothing up.
    app.wait_for("Won against Death Knight")
    _wait_until(lambda: _fetched(folder) == ["release.json"])
    assert app.rows() == 1
    app.heard.clear()
    assert app.title() == "StoneReader"
    (folder / "slow").unlink()
    # A screen reader says this whenever you come to the window, and not before.
    title = "StoneReader, version 99.0.0 is available"
    _wait_until(lambda: app.title() == title)
    app.stays_quiet()
    assert app.rows() == 1
    # Starting StoneReader again still finds it.
    front = folder / "front.txt"
    (folder / "again").touch()
    _wait_until(front.exists)
    _wait_until(lambda: front.read_text() == f"{title}\n")

    def finish_with_settings() -> None:
        """Have GitHub answer while the settings are open, which nothing disturbs."""
        _open_settings(app)
        app.heard.clear()
        (folder / "slow").unlink()
        app.stays_quiet()
        # With Enter, its own OK would be heard too.
        app.press(TAB, SHIFT)
        app.wait_for("Cancel")
        app.press(ENTER)

    (folder / "slow").touch()
    _check_for_updates(app)
    finish_with_settings()
    # Enter alone is no.
    app.wait_for("&No")
    app.press(ENTER)
    app.wait_for("Won against Death Knight")
    # There's nothing to download at first, and then it can't be started.
    for problem in range(2):
        _check_for_updates(app)
        app.wait_for("&No")
        (folder / "slow").touch()
        app.press_alt("y")
        finish_with_settings()
        app.wait_for("OK")
        app.press(ENTER)
        app.wait_for("")
        assert _fetched(folder).count("setup") == problem + 1
        (folder / "setup").write_text("the new one")
    (folder / "blocked").unlink()
    _check_for_updates(app)
    app.wait_for("&No")
    # It waits for a message too, whichever window that's from.
    (folder / "dialog").touch()
    (folder / "setup").write_text("the 2nd one")
    app.press_alt("y")
    _wait_until(lambda: (folder / "dialog").read_text() == "open\n")
    setup = folder / "StoneReader update" / "StoneReader-Setup.exe"
    _wait_until(lambda: setup.read_text() == "the 2nd one")
    time.sleep(0.7)  # It looks again every 0.3 seconds.
    assert not (folder / "started.txt").exists()
    (folder / "dialog").unlink()
    _wait_until((folder / "ended").exists)


def test_an_update_is_in_the_title_and_installed_only_if_you_say_yes(
    tmp_path: Path,
) -> None:
    _release(tmp_path, "99.0.0")
    for file in ("slow", "blocked"):
        (tmp_path / file).touch()

    run(tmp_path, _update, ("-c", _INSTALLED, str(tmp_path)))

    assert (tmp_path / "started.txt").read_text() == "the 2nd one /SILENT\n"
    asked = (tmp_path / "asked.txt").read_text().splitlines()
    question = (
        "StoneReader 99.0.0 is available. You have 1.2.3. Download and install it? "
        "That can take a few minutes. StoneReader then closes, and opens again once "
        "the new version is installed."
    )
    assert asked[:2] == [question, question]
    assert asked[2].startswith("StoneReader couldn't update itself: [Errno 2]")
    assert asked[3:] == [
        question,
        "StoneReader couldn't update itself: a virus scanner says no",
        question,
    ]


def _ask_again(session: Path, app: App) -> None:
    folder = session.parents[2]
    release = folder / "release.json"

    def ask(button: str) -> str:
        _check_for_updates(app)
        app.wait_for(button)
        app.press(ENTER)
        app.wait_for("Won against Death Knight")
        return app.title()

    app.wait_for("Won against Death Knight")
    _wait_until(lambda: _fetched(folder) == ["release.json"])
    app.heard.clear()
    app.stays_quiet()
    assert ask("OK") == "StoneReader"
    for version in ("98.0.0", "99.0.0"):
        _release(folder, version)
        assert ask("&No") == f"StoneReader, version {version} is available"
    # Not knowing changes nothing.
    release.unlink()
    assert ask("OK") == "StoneReader, version 99.0.0 is available"
    _release(folder, "1.2.3")
    assert ask("OK") == "StoneReader"
    assert app.rows() == 1


def test_the_title_says_what_was_last_found_and_asking_always_answers(
    tmp_path: Path,
) -> None:
    run(tmp_path, _ask_again, ("-c", _INSTALLED, str(tmp_path)))

    asked = (tmp_path / "asked.txt").read_text().splitlines()
    assert len(asked) == 5
    for failed in (asked[0], asked[3]):
        assert failed.startswith("StoneReader couldn't check for updates: [Errno 2]")
    assert asked[4] == "You have the newest StoneReader, 1.2.3."


def _ask_before_the_first_answer(session: Path, app: App) -> None:
    folder = session.parents[2]
    app.wait_for("Won against Death Knight")
    _wait_until(lambda: _fetched(folder) == ["release.json"])
    _check_for_updates(app)
    app.wait_for("&No")
    app.press(ENTER)
    app.wait_for("Won against Death Knight")
    app.heard.clear()
    (folder / "late").unlink()
    app.stays_quiet()
    assert app.title() == "StoneReader, version 99.0.0 is available"


def test_a_slow_check_takes_back_nothing_found_since(tmp_path: Path) -> None:
    _release(tmp_path, "99.0.0")
    _release(tmp_path, "1.2.3", "late.json")
    (tmp_path / "late").touch()

    run(tmp_path, _ask_before_the_first_answer, ("-c", _INSTALLED, str(tmp_path)))


def _close_while_downloading(session: Path, app: App) -> None:
    folder = session.parents[2]
    app.wait_for("Won against Death Knight")
    _check_for_updates(app)
    app.wait_for("&No")
    (folder / "slow").touch()
    app.press_alt("y")
    _wait_until(lambda: "setup" in _fetched(folder))
    app.press_alt("f")
    app.type("x")
    _wait_until((folder / "ended").exists)
    (folder / "slow").unlink()


def test_closing_it_while_it_downloads_installs_nothing(tmp_path: Path) -> None:
    _release(tmp_path, "99.0.0")
    (tmp_path / "setup").write_text("the new one")

    run(tmp_path, _close_while_downloading, ("-c", _INSTALLED, str(tmp_path)))

    assert not (tmp_path / "started.txt").exists()


def _ask_from_source(session: Path, app: App) -> None:
    app.wait_for("Won against Death Knight")
    _check_for_updates(app)
    app.wait_for("OK")
    app.press(ENTER)
    app.wait_for("Won against Death Knight")


def test_from_its_source_it_never_looks_for_updates(tmp_path: Path) -> None:
    (tmp_path / "source").touch()

    run(tmp_path, _ask_from_source, ("-c", _INSTALLED, str(tmp_path)))

    assert (tmp_path / "asked.txt").read_text() == (
        "This StoneReader runs from its source code, so it can't update itself. Only "
        "an installed one can.\n"
    )
    assert _fetched(tmp_path) == []
