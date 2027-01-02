"""Finds a newer StoneReader among its releases on GitHub, and installs it.

Every StoneReader that was ever installed asks this way, so a release's tag stays like
v1.2.3, and its installer's name keeps ending in -Setup.exe.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError, URLError

from stonereader import __version__
from stonereader.prototype.files import write

_LATEST = "https://api.github.com/repos/akj/stonereader/releases/latest"


@dataclass(frozen=True)
class Update:
    """A newer version, such as 1.2.3, and where its installer is."""

    version: str
    installer: str


def is_installed() -> bool:
    """Return whether this is the installed app, not its source code run by Python."""
    return getattr(sys, "frozen", False)


def find() -> Update | None:
    """Return the newest release, or None if that's what you have.

    Anything that keeps this from knowing raises an error, which says what.
    """
    try:
        with urllib.request.urlopen(_LATEST, timeout=10) as response:
            release = json.load(response)
    except HTTPError as exc:
        if exc.code == 404:
            raise LookupError("GitHub has no releases of it") from exc
        raise
    except URLError as exc:
        raise OSError(f"GitHub can't be reached ({exc.reason})") from exc
    version = release["tag_name"].removeprefix("v")
    if _numbers(version) <= _numbers(str(__version__)):
        return None
    for asset in release["assets"]:
        if asset["name"].endswith("-Setup.exe"):
            return Update(version, asset["browser_download_url"])
    raise LookupError(f"version {version} has no installer yet")


def download(update: Update) -> Path:
    """Download the installer. One that breaks off is an error, and isn't kept."""
    with urllib.request.urlopen(update.installer, timeout=30) as response:
        installer = response.read()
    # It's in the same place each time, so that old ones don't pile up.
    path = Path(tempfile.gettempdir(), "StoneReader update", "StoneReader-Setup.exe")
    write(path, installer)
    return path


def install(installer: Path) -> None:
    """Start the installer, which needs StoneReader closed, and starts the new one."""
    subprocess.Popen([installer, "/SILENT"])


def _numbers(version: str) -> tuple[int, ...]:
    return tuple(map(int, version.split(".")))
