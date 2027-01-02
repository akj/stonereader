"""Writes the files StoneReader has to keep."""

import os
from pathlib import Path


def write(path: Path, data: bytes) -> None:
    """Replace a file whole, so that not even a power cut leaves half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.partial")
    with partial.open("wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    partial.replace(path)
