"""What you chose in the settings window, kept between runs.

Whoever needs a setting reads the file again, so a change counts everywhere at once.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from string import ascii_uppercase, digits
from typing import Any

from stonereader.prototype.files import write
from stonereader.services._hs_install import detect_install

logger = logging.getLogger(__name__)

# The old app has a settings.json of its own here.
PATH = Path.home() / ".stonereader" / "preferences.json"

# The keys you can hold, by Windows' numbers for them. One alone could take a key
# from Hearthstone Access, such as Control+F.
HOLD = {
    "Control+Shift": 0x2 | 0x4,
    "Control+Alt": 0x2 | 0x1,
    "Alt+Shift": 0x1 | 0x4,
    "Control+Alt+Shift": 0x2 | 0x1 | 0x4,
}
# The keys you can press with them. Windows keeps F12 for debuggers.
PRESS = {key: ord(key) for key in ascii_uppercase + digits}
PRESS |= {f"F{number}": 0x6F + number for number in range(1, 12)}
HOTKEYS = {
    f"{hold}+{press}": (how, key)
    for hold, how in HOLD.items()
    for press, key in PRESS.items()
}


def _usual_hotkeys() -> dict[str, str]:
    return {
        "deck": "Control+Shift+L",
        "hand": "Control+Shift+P",
        # Held in every program, so it's one that few others use.
        "look up": "Control+Alt+Shift+H",
    }


@dataclass(frozen=True)
class Settings:
    """Everything you can choose, and what it is until you do."""

    hotkeys: dict[str, str] = field(default_factory=_usual_hotkeys)
    # Where you said Hearthstone is, or "" to have StoneReader find it.
    folder: str = ""
    volume: int = 100

    @property
    def place(self) -> str:
        """Say where Hearthstone should be."""
        return self.folder or "Program Files"

    def install(self) -> Path | None:
        """Return Hearthstone's folder. One you chose may be gone by now."""
        return Path(self.folder) if self.folder else detect_install()


def read() -> Settings:
    """Return the settings. Without a file, or with a damaged one, all are as usual.

    While another program keeps the file to itself, this raises OSError, which says so.
    """
    try:
        return _checked(json.loads(PATH.read_bytes()))
    except FileNotFoundError:  # You haven't changed any yet.
        pass
    except OSError as exc:
        why = f"StoneReader can't read your settings right now: {exc}"
        raise OSError(why) from exc
    except (AttributeError, LookupError, RecursionError, TypeError, ValueError) as exc:
        logger.warning("the settings are damaged: %r", exc)
    return Settings()


def save(settings: Settings) -> None:
    write(PATH, json.dumps(asdict(settings), indent=1).encode())


def _checked(saved: Any) -> Settings:
    """Return the saved settings, or raise an error if one isn't what it should be."""
    usual = _usual_hotkeys()
    # An older or a newer StoneReader may know of other hotkeys.
    hotkeys = {name: each for name, each in saved["hotkeys"].items() if name in usual}
    folder, volume = saved["folder"], saved["volume"]
    if not (
        all(hotkey in HOTKEYS for hotkey in hotkeys.values())
        # Each tells you something else, so no two are the same.
        and len(set(hotkeys.values())) == len(hotkeys)
        and isinstance(folder, str)
        and type(volume) is int
        and 0 <= volume <= 100
    ):
        raise ValueError(f"these aren't settings: {saved}")
    for name in usual:
        if name not in hotkeys:
            # You may have chosen its usual keys for another. The last ones here are
            # those that other programs use least.
            keys = usual[name], *reversed(HOTKEYS)
            hotkeys[name] = next(key for key in keys if key not in hotkeys.values())
    return Settings(hotkeys, folder, volume)
