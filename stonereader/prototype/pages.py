"""What the window shows: pages in a list, and the rows each one opens to."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Row:
    """One line to arrow to, and what its details box says.

    A heading starts a part, such as a turn. Page Up and Page Down move by them.
    """

    text: str
    details: str
    heading: bool = False


@dataclass(frozen=True)
class Page:
    """Something to open from a list, such as a game or a deck."""

    title: str
    rows: list[Row]


def notice(text: str, title: str = "") -> Page:
    """Return a page for a list that has something to say instead."""
    return Page(title or text, [Row(text, text)])
