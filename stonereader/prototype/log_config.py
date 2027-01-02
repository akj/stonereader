"""Has Hearthstone write the logs StoneReader reads.

Hearthstone's log.config says which logs it writes, a section for each. It goes by the
case of a section's name but not of a key's, and a key's last value counts. Other
trackers use the same file, so every line that isn't about these logs stays as it is.
"""

from __future__ import annotations

import re
from codecs import BOM_UTF16_BE, BOM_UTF16_LE
from io import StringIO
from pathlib import Path

from stonereader.prototype.files import write

# The plays in Power.log only come with Verbose.
_KEYS = {"Power": ("FilePrinting", "Verbose"), "Decks": ("FilePrinting",)}
# Hearthstone takes off one pair of quotes, straight or curly.
_ON = re.compile(r'(["“”])?\s*(true|1|on)\s*(?(1)["“”])', re.IGNORECASE)


def turn_on(path: Path) -> bool:
    """Turn on the logs StoneReader reads, and return whether any wasn't on yet."""
    try:
        old = path.read_bytes()
    except FileNotFoundError:
        old = b""
    # Hearthstone reads both. Whatever isn't text goes back in as it was.
    is_wide = old.startswith((BOM_UTF16_LE, BOM_UTF16_BE))
    how = ("utf-16", "strict") if is_wide else ("utf-8", "surrogateescape")
    text = old.decode(*how)
    new = _turned_on(text)
    if new == text:
        return False
    write(path, new.encode(*how))
    return True


def _turned_on(text: str) -> str:
    """Correct these logs' own lines, and add the ones that aren't there."""
    newline = "\n" if "\n" in text and "\r\n" not in text else "\r\n"
    lines: list[str] = []
    headers: dict[str, int] = {}
    last: dict[tuple[str, str], int] = {}
    section = ""
    for line in StringIO(text, newline=""):
        bare = line.strip("\ufeff \t\r\n")
        if bare.startswith("[") and bare.endswith("]"):
            section = bare[1:-1]
            headers[section] = len(lines)
        name, equals, _value = line.partition("=")
        for key in _KEYS.get(section, ()):
            if equals and name.strip().lower() == key.lower():
                last[section, key] = len(lines)
        lines.append(line)
    for at in last.values():
        name, _equals, value = lines[at].partition("=")
        if not _ON.fullmatch(value.strip()):
            lines[at] = f"{name}= True{newline}"
    for section, keys in _KEYS.items():
        missing = [
            f"{key} = True{newline}" for key in keys if (section, key) not in last
        ]
        if missing and section in headers:
            header = lines[headers[section]].rstrip("\r\n")
            lines[headers[section]] = "".join([header, newline, *missing])
        elif missing:
            if lines:
                lines[-1] = lines[-1].rstrip("\r\n") + newline
                lines.append(newline)
            lines += [f"[{section}]{newline}", *missing]
    return "".join(lines)
