"""What the window shows: pages in a list, and the rows each one opens to."""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Card:
    """A card a row is about, and the ids it may have sounds under, best first.

    ``every_id`` has all the other cards' too. One card's id can be inside another's,
    so it takes them all to tell whose a sound is.
    """

    name: str
    ids: tuple[str, ...]
    every_id: Collection[str] = field(default=(), repr=False, compare=False)


@dataclass(frozen=True)
class Row:
    """One line to arrow to, what its details box says, and the cards it's about.

    A heading starts a part, such as a turn. Page Up and Page Down move by them.
    A record can read the games it counts, one at a time.
    """

    text: str
    details: str
    heading: bool = False
    cards: tuple[Card, ...] = ()
    games: Callable[[], Iterable[Page]] | None = None


@dataclass(frozen=True)
class Page:
    """Something to open from a list, such as a game or a deck."""

    title: str
    rows: list[Row]


def notice(text: str, title: str = "") -> Page:
    """Return a page for a list that has something to say instead."""
    return Page(title or text, [Row(text, text)])
