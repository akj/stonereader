"""Keys that answer a question while Hearthstone keeps the focus.

A short answer is spoken. This is the one place StoneReader speaks for itself,
because the screen reader only follows the focus. A longer one opens as a list.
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

from stonereader.prototype.pages import Page, Row
from stonereader.prototype.settings import HOTKEYS

logger = logging.getLogger(__name__)

_user32 = ctypes.WinDLL("user32")
# Answer only once, however long it's held.
_ONCE = 0x4000
# The keys count from 1, and this is the last number Windows allows.
_TRIAL = 0xBFFF
_CHECK_EVERY_MS = 250


@dataclass(frozen=True)
class Key:
    """What a hotkey is called in the settings, what it tells you, and how."""

    name: str
    tells: str
    answer: Callable[[], str | Page]


class GameKeys:
    """Holds the keys only while you're in Hearthstone.

    Other programs keep them the rest of the time.
    """

    def __init__(
        self,
        frame: wx.Frame,
        keys: list[Key],
        hotkeys: dict[str, str],
        say: Callable[[str], None],
        show: Callable[[Page], bool],
        in_game: Callable[[], bool],
    ) -> None:
        # wx has its own way to do this, but it drops the part about once.
        self._window = frame.GetHandle()
        self.keys = dict(enumerate(keys, 1))
        self._hotkeys = hotkeys
        self._say = say
        self._show = show
        self._in_game = in_game
        self._held = False
        self._taken: list[str] = []
        frame.Bind(wx.EVT_HOTKEY, self._on_key)
        self._timer = wx.Timer(frame)
        frame.Bind(wx.EVT_TIMER, lambda _event: self.check(), self._timer)
        self._timer.Start(_CHECK_EVERY_MS)
        # Left running, it could reach for the window after it's gone.
        frame.Bind(wx.EVT_CLOSE, self._on_close)

    def check(self) -> None:
        """Take the keys on the way into Hearthstone and let go on the way out."""
        in_game = self._in_game()
        if in_game == self._held:
            return
        if not in_game:
            self._let_go()
            return
        self._held = True
        taken = []
        for number, key in self.keys.items():
            hotkey = self._hotkeys[key.name]
            if not self._take(number, hotkey):
                taken.append(hotkey)
        if new := [hotkey for hotkey in taken if hotkey not in self._taken]:
            self._say(f"Another program has {' and '.join(new).replace('+', ' ')}")
        self._taken = taken

    def is_free(self, hotkey: str) -> bool:
        """Return whether no other program has a hotkey, by taking it for a moment."""
        self._let_go()  # You may have come from Hearthstone just now.
        is_free = self._take(_TRIAL, hotkey)
        _user32.UnregisterHotKey(self._window, _TRIAL)
        return is_free

    def use(self, hotkeys: dict[str, str]) -> None:
        """Hold these instead, from the next time you're in Hearthstone."""
        self._let_go()
        same = {each for name, each in hotkeys.items() if each == self._hotkeys[name]}
        self._taken = [hotkey for hotkey in self._taken if hotkey in same]
        self._hotkeys = hotkeys

    def page(self) -> Page:
        """List the keys, and say if another program has one."""
        rows = []
        for key in self.keys.values():
            hotkey = self._hotkeys[key.name]
            text = f"{hotkey}: {key.tells}"
            if hotkey in self._taken:
                text += ". Another program has this key"
            rows.append(Row(text, f"{text}.\nIt works while you're in Hearthstone."))
        return Page("Keys during a game", rows)

    def _take(self, number: int, hotkey: str) -> bool:
        how, key = HOTKEYS[hotkey]
        return bool(_user32.RegisterHotKey(self._window, number, how | _ONCE, key))

    def _let_go(self) -> None:
        for number in self.keys:
            _user32.UnregisterHotKey(self._window, number)
        self._held = False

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
            answer = "StoneReader couldn't read this game"
        if not self._in_game():
            return  # Leave be whatever you've gone to since you pressed it.
        if isinstance(answer, str):
            self._say(answer)
        elif not self._show(answer):
            self._say("Windows kept StoneReader's list in the background")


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
