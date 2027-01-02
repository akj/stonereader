"""The decks StoneReader keeps itself: the ones you paste, and the old app's.

Hearthstone only lists the decks it has now, so these may be the only copies.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

from hearthstone import deckstrings

from stonereader.prototype.files import write
from stonereader.prototype.logs import Deck
from stonereader.prototype.wording import day

# Every deck code starts with the same three bytes, whatever the format.
_CODE = re.compile(r"\bAAE[A-Za-z0-9+/]+=*")
_NAME = re.compile(r"^[ \t]*###[ \t]*(\S.*?)\s*$", re.MULTILINE)


class Kept:
    """The kept decks, in the order they came."""

    def __init__(self, folder: Path) -> None:
        self._path = folder / "decks.json"
        self._old_app = folder / "stonereader.db"

    def decks(self) -> list[Deck]:
        try:
            saved = json.loads(self._path.read_bytes())
        except FileNotFoundError:  # You haven't pasted or removed one yet.
            return self._from_old_app()
        if not isinstance(saved, list):
            raise ValueError("decks.json isn't a list")
        return [_saved(each) for each in saved]

    def add(self, text: str) -> Deck | None:
        """Keep the deck in a text, if it has one. It may be kept already."""
        deck = _read(text)
        if deck is None:
            return None
        kept = self.decks()
        for each in kept:
            if each.code == deck.code:
                return each
        self._save([*kept, deck])
        return deck

    def remove(self, deck: Deck) -> None:
        kept = self.decks()
        kept.remove(deck)
        self._save(kept)

    def _save(self, decks: list[Deck]) -> None:
        saved = [{"name": deck.name, "code": deck.code} for deck in decks]
        write(self._path, json.dumps(saved, indent=1).encode())

    def _from_old_app(self) -> list[Deck]:
        if not self._old_app.exists():
            return []
        # Immutable, so that SQLite doesn't even leave a lock beside it.
        database = f"{self._old_app.as_uri()}?mode=ro&immutable=1"
        with closing(sqlite3.connect(database, uri=True)) as old:
            found = old.execute("SELECT name, deckstring FROM decks ORDER BY id")
            return [Deck(name, code, number="") for name, code in found]


def _saved(each: Any) -> Deck:
    match each:
        case {"name": str(name), "code": str(code)}:
            return Deck(name, code, number="")
    raise ValueError("decks.json has something that isn't a deck")


def _read(text: str) -> Deck | None:
    """Find a deck code, and the name Hearthstone puts above it."""
    for found in _CODE.finditer(text):
        try:
            parsed = deckstrings.Deck.from_deckstring(found[0])
        except Exception:  # It tells a code that's cut short in many ways.
            continue
        if parsed.heroes and parsed.cards:
            name = _NAME.search(text)
            fallback = f"Pasted {day(datetime.now())}"
            return Deck(name[1] if name else fallback, found[0], number="")
    return None
