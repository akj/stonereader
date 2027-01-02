"""Writes the files StoneReader has to keep, and reads what the old app kept."""

import logging
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any


logger = logging.getLogger(__name__)


def write(path: Path, data: bytes) -> None:
    """Replace a file whole, so that not even a power cut leaves half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.partial")
    try:
        with partial.open("wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        partial.replace(path)
    except OSError:
        partial.unlink(missing_ok=True)
        raise


def old_app(home: Path, query: str) -> list[Any]:
    """Ask the old app's database, if there is one. It's never changed."""
    path = home / "stonereader.db"
    if not path.exists():
        return []
    # Immutable, so that SQLite doesn't even leave a lock beside it.
    database = f"{path.as_uri()}?mode=ro&immutable=1"
    with closing(sqlite3.connect(database, uri=True)) as old:
        try:
            return old.execute(query).fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc):
                raise
            logger.warning("the old app kept nothing of this kind: %s", exc)
            return []
