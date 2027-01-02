"""Keys that work while another program has the focus.

A short answer is spoken. This is the one place StoneReader speaks for itself,
because the screen reader only follows the focus. A longer one opens in a window.
"""

from __future__ import annotations

import ctypes
import logging
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass

import psutil
import wx
from accessible_output2.outputs.auto import Auto

from stonereader.prototype.cards import Search
from stonereader.prototype.pages import Page, Row
from stonereader.prototype.settings import HOTKEYS
from stonereader.prototype.wording import listed

logger = logging.getLogger(__name__)

_user32 = ctypes.WinDLL("user32")
# Answer only once, however long it's held.
_ONCE = 0x4000
# The keys count from 1, and this is the last number Windows allows.
_TRIAL = 0xBFFF
_CHECK_EVERY_MS = 250


@dataclass(frozen=True)
class Key:
    """What a hotkey is called in the settings, what it tells you, how and where.

    One that isn't for everywhere only works while you're in Hearthstone.
    """

    name: str
    tells: str
    answer: Callable[[], str | Page | Search]
    is_everywhere: bool


class Hotkeys:
    """Holds each key where it works, and leaves it to other programs elsewhere."""

    def __init__(
        self,
        frame: wx.Frame,
        keys: list[Key],
        hotkeys: dict[str, str],
        say: Callable[[str], None],
        show: Callable[[Page | Search], bool],
        in_game: Callable[[], bool],
    ) -> None:
        # wx has its own way to do this, but it drops the part about once.
        self._window = frame.GetHandle()
        self.keys = dict(enumerate(keys, 1))
        self._hotkeys = hotkeys
        self._say = say
        self._show = show
        self._in_game = in_game
        self._held: set[int] = set()
        self._taken: set[str] = set()
        frame.Bind(wx.EVT_HOTKEY, self._on_key)
        self._timer = wx.Timer(frame)
        frame.Bind(wx.EVT_TIMER, lambda _event: self.check(), self._timer)
        self._timer.Start(_CHECK_EVERY_MS)
        # Left running, it could reach for the window after it's gone.
        frame.Bind(wx.EVT_CLOSE, self._on_close)

    def check(self) -> None:
        """Take the keys that work where you are now, and let go of the others."""
        in_game = self._in_game()
        new = []
        for number, key in self.keys.items():
            hotkey = self._hotkeys[key.name]
            if not (key.is_everywhere or in_game):
                self._let_go(number)
            elif number in self._held:
                continue
            elif self._take(number, hotkey):
                self._held.add(number)
                self._taken.discard(hotkey)
            elif hotkey not in self._taken:
                self._taken.add(hotkey)
                new.append(hotkey)
        if new:
            self._say(f"Another program has {listed(new).replace('+', ' ')}")

    def is_free(self, hotkey: str) -> bool:
        """Return whether no other program has a hotkey, by taking it for a moment."""
        # It may be one of these. The next check takes them back.
        self._let_go(*self.keys)
        is_free = self._take(_TRIAL, hotkey)
        _user32.UnregisterHotKey(self._window, _TRIAL)
        return is_free

    def use(self, hotkeys: dict[str, str]) -> None:
        """Hold these instead, from the next check."""
        self._let_go(*self.keys)
        same = {each for name, each in hotkeys.items() if each == self._hotkeys[name]}
        self._taken &= same
        self._hotkeys = hotkeys

    def page(self) -> Page:
        """List the keys, and say if another program has one."""
        rows = []
        for key in self.keys.values():
            hotkey = self._hotkeys[key.name]
            text = f"{hotkey}: {key.tells}"
            if hotkey in self._taken:
                text += ". Another program has this key"
            where = "in every program" if key.is_everywhere else "in Hearthstone"
            rows.append(Row(text, f"{text}.\nIt works {where}."))
        return Page("Hotkeys", rows)

    def _take(self, number: int, hotkey: str) -> bool:
        how, key = HOTKEYS[hotkey]
        return bool(_user32.RegisterHotKey(self._window, number, how | _ONCE, key))

    def _let_go(self, *numbers: int) -> None:
        for number in self._held.intersection(numbers):
            _user32.UnregisterHotKey(self._window, number)
            self._held.remove(number)

    def _on_close(self, event: wx.CloseEvent) -> None:
        self._timer.Stop()
        event.Skip()

    def _on_key(self, event: wx.KeyEvent) -> None:
        key = self.keys.get(event.GetId())
        if key is None:
            return  # It was only being tried.
        try:
            answer = key.answer()
        except Exception:
            logger.exception("could not answer a key")
            answer = f"Something went wrong with {key.tells}"
        if not (key.is_everywhere or self._in_game()):
            return  # Leave be whatever you've gone to since you pressed it.
        if isinstance(answer, str):
            self._say(answer)
        elif not self._show(answer):
            self._say("Windows kept StoneReader in the background")


def speaker() -> Callable[[str], None]:
    """Return a way to say something through the running screen reader."""
    output = Auto()

    def say(text: str) -> None:
        output.speak(text, interrupt=True)
        output.braille(text)

    return say


def in_hearthstone() -> bool:
    """Return whether Hearthstone has the focus."""
    process = wintypes.DWORD()
    window = _user32.GetForegroundWindow()
    _user32.GetWindowThreadProcessId(window, ctypes.byref(process))
    try:
        return psutil.Process(process.value).name() == "Hearthstone.exe"
    except psutil.Error:  # Nothing has it for a moment, between windows.
        return False
