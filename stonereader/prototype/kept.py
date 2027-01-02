"""The decks StoneReader keeps itself: the ones you paste, and the old app's.

Hearthstone only lists the decks it has now, so these may be the only copies.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from itertools import islice
from pathlib import Path
from typing import Any

from hearthstone import deckstrings

from stonereader.prototype.files import old_app, write
from stonereader.prototype.logs import Deck
from stonereader.prototype.wording import day

# Every deck code starts with the same three bytes, whatever the format.
_CODE = re.compile(r"\bAAE[A-Za-z0-9+/]+=*")
_NAME = re.compile(r"^[ \t]*###[ \t]*(\S.*)", re.MULTILINE)
# What you copied can be anything, of any size. No deck's code is near this long, and a
# text with this many that only look like one has none.
_LONGEST_CODE, _MOST_TRIES = 1000, 100


class Kept:
    """The kept decks, in the order they came."""

    def __init__(self, home: Path) -> None:
        self._home = home
        self._path = home / "decks.json"

    def decks(self) -> list[Deck]:
        try:
            saved = json.loads(self._path.read_bytes())
        except FileNotFoundError:  # You haven't pasted or removed one yet.
            found = old_app(
                self._home, "SELECT name, deckstring FROM decks ORDER BY id"
            )
            return [Deck(name, _padded(code), number="") for name, code in found]
        if not isinstance(saved, list):
            raise ValueError("decks.json isn't a list")
        return [_saved(each) for each in saved]

    def same(self, deck: Deck) -> Deck | None:
        """Return the kept deck that has this one's code, if there is one."""
        return _same(self.decks(), deck)

    def add(self, deck: Deck) -> Deck:
        """Keep a deck, and return it as it's kept. It may have been already."""
        kept = self.decks()
        if same := _same(kept, deck):
            return same
        self._save([*kept, deck])
        return deck

    def remove(self, deck: Deck) -> None:
        kept = self.decks()
        kept.remove(deck)
        self._save(kept)

    def _save(self, decks: list[Deck]) -> None:
        saved = [{"name": deck.name, "code": deck.code} for deck in decks]
        write(self._path, json.dumps(saved, indent=1).encode())


def _same(kept: list[Deck], deck: Deck) -> Deck | None:
    return next((each for each in kept if each.code == deck.code), None)


def _padded(code: str) -> str:
    """Return a code with as many "=" as it should end in, so it's only kept once."""
    code = code.rstrip("=")
    return code + "=" * (-len(code) % 4)


def _saved(each: Any) -> Deck:
    match each:
        case {"name": str(name), "code": str(code)}:
            return Deck(name, _padded(code), number="")
    raise ValueError("decks.json has something that isn't a deck")


def find_deck(text: str) -> Deck | None:
    """Find a deck's code in a text, and the name Hearthstone puts above it."""
    for found in islice(_CODE.finditer(text), _MOST_TRIES):
        if len(found[0]) > _LONGEST_CODE:
            continue
        code = _padded(found[0])
        try:
            parsed = deckstrings.Deck.from_deckstring(code)
        except Exception:  # It tells a code that's cut short in many ways.
            continue
        if parsed.heroes and parsed.cards:
            names = _NAME.findall(text[: found.start()])
            name = names[-1].rstrip() if names else f"Copied {day(datetime.now())}"
            return Deck(name, code, number="")
    return None
