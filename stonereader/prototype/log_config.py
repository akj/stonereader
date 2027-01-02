"""Has Hearthstone write the logs StoneReader reads.

Hearthstone's log.config says which logs it writes, a section for each. It goes by the
case of a section's name but not of a key's, and a key's last value counts. Other
trackers use the same file, so every line that isn't about these logs stays as it is.
"""

from __future__ import annotations

import codecs
from io import StringIO
from pathlib import Path

from stonereader.prototype.files import write

# The plays in Power.log only come with Verbose.
_KEYS = {"Power": ("FilePrinting", "Verbose"), "Decks": ("FilePrinting",)}
_ON = ("true", "1", "on")
_QUOTES = '"“”'
# What Hearthstone passes over around a name or a value. Python has four more.
_SPACES = "".join(
    x for x in map(chr, range(0x3001)) if x.isspace() and x not in "\x1c\x1d\x1e\x1f"
)
# How a file can start, and what it's written in then. UTF-32 starts like UTF-16.
_MARKS = (
    (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF32_LE, "utf-32-le"),
    (codecs.BOM_UTF32_BE, "utf-32-be"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
    (b"", "utf-8"),
)


def turn_on(path: Path) -> bool:
    """Turn on the logs StoneReader reads, and return whether any wasn't on yet."""
    try:
        old = path.read_bytes()
    except FileNotFoundError:
        old = b""
    mark, code = next(each for each in _MARKS if old.startswith(each[0]))
    # Whatever isn't text in UTF-8 goes back in as it was. In the others, it's an error.
    errors = "surrogateescape" if code == "utf-8" else "strict"
    text = old.removeprefix(mark).decode(code, errors)
    new = _turned_on(text)
    if new == text:
        return False
    write(path, mark + new.encode(code, errors))
    return True


def _turned_on(text: str) -> str:
    """Correct these logs' own lines, and add the ones that aren't there."""
    newline = "\n" if "\n" in text and "\r\n" not in text else "\r\n"
    lines: list[str] = []
    headers: dict[str, int] = {}
    last: dict[tuple[str, str], int] = {}
    section = ""
    for line in StringIO(text, newline=""):
        bare = line.strip(_SPACES)
        if bare.startswith("[") and bare.endswith("]"):
            section = bare[1:-1]
            headers[section] = len(lines)
        name, equals, _value = line.partition("=")
        for key in _KEYS.get(section, ()):
            if equals and name.strip(_SPACES).lower() == key.lower():
                last[section, key] = len(lines)
        lines.append(line)
    for at in last.values():
        name, _equals, value = lines[at].partition("=")
        if not _is_on(value):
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


def _is_on(value: str) -> bool:
    value = value.strip(_SPACES)
    if len(value) > 2 and value[0] in _QUOTES and value[-1] in _QUOTES:
        value = value[1:-1]  # One pair at most.
    return value.strip(_SPACES).lower() in _ON
