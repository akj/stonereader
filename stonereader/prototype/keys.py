"""Keys that answer a question while Hearthstone keeps the focus.

This is the one place StoneReader speaks for itself, because the screen reader
only follows the focus.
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

logger = logging.getLogger(__name__)

_user32 = ctypes.WinDLL("user32")
# Control, Shift, and only once however long they're held.
_CHORD = 0x2 | 0x4 | 0x4000
_CHECK_EVERY_MS = 250


@dataclass(frozen=True)
class Key:
    """A letter to press with Control+Shift, what it tells you, and how."""

    letter: str
    tells: str
    answer: Callable[[], str]


class GameKeys:
    """Holds the keys only while you're in Hearthstone.

    Other programs keep them the rest of the time.
    """

    def __init__(
        self,
        frame: wx.Frame,
        keys: list[Key],
        say: Callable[[str], None],
        in_game: Callable[[], bool],
    ) -> None:
        # wx has its own way to do this, but it drops the part about once.
        self._window = frame.GetHandle()
        self._keys = dict(enumerate(keys, 1))
        self._say = say
        self._in_game = in_game
        self._held = False
        self._taken: set[Key] = set()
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
        self._held = in_game
        taken = set()
        for number, key in self._keys.items():
            if not in_game:
                _user32.UnregisterHotKey(self._window, number)
            elif not _user32.RegisterHotKey(
                self._window, number, _CHORD, ord(key.letter)
            ):
                taken.add(key)
        if new := taken - self._taken:
            letters = " and ".join(sorted(key.letter for key in new))
            self._say(f"Another program has Control Shift {letters}")
        if in_game:
            self._taken = taken

    def page(self) -> Page:
        """List the keys, and say if another program has one."""
        rows = []
        for key in self._keys.values():
            text = f"Control+Shift+{key.letter}: {key.tells}"
            if key in self._taken:
                text += ". Another program has this key"
            rows.append(Row(text, f"{text}.\nIt works while you're in Hearthstone."))
        return Page("Keys during a game", rows)

    def _on_close(self, event: wx.CloseEvent) -> None:
        self._timer.Stop()
        event.Skip()

    def _on_key(self, event: wx.KeyEvent) -> None:
        try:
            text = self._keys[event.GetId()].answer()
        except Exception:
            logger.exception("could not answer a key")
            text = "StoneReader couldn't read this game"
        # Don't talk over whatever you've gone to since you pressed it.
        if self._in_game():
            self._say(text)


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
