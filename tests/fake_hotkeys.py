"""Stands in for Windows' hotkeys, which are shared by the whole computer.

No test may take one of yours, not even from a hidden desktop.
"""

from __future__ import annotations

from pathlib import Path


class Windows:
    """Knows which hotkeys are held, by what's on the keys Windows was told."""

    def __init__(self, *taken: str, held: Path | None = None) -> None:
        self._taken = taken
        self._file = held
        self.held: dict[int, str] = {}
        self._write()

    def RegisterHotKey(self, _window: int, number: int, how: int, key: int) -> bool:
        # Held down, a key without 0x4000 answers again and again.
        assert how & 0x4000
        hold = [name for name, bit in _HOLD.items() if how & bit]
        hotkey = "+".join([*hold, chr(key) if key < 0x70 else f"F{key - 0x6F}"])
        if hotkey in self._taken or hotkey in self.held.values():
            return False
        self.held[number] = hotkey
        self._write()
        return True

    def UnregisterHotKey(self, _window: int, number: int) -> bool:
        was_held = self.held.pop(number, None) is not None
        self._write()
        return was_held

    def _write(self) -> None:
        if self._file:
            self._file.write_text("\n".join(self.held.values()))


_HOLD = {"Control": 0x2, "Alt": 0x1, "Shift": 0x4}
