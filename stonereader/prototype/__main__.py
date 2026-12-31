"""Entry point for ``python -m stonereader.prototype``."""

import sys
from collections.abc import Iterator
from pathlib import Path

import wx

from stonereader.prototype.cards import load_cards
from stonereader.prototype.games import Game, load_games, save_games
from stonereader.prototype.story import Row
from stonereader.prototype.window import GamesFrame, show_running
from stonereader.services._hs_install import detect_install
from stonereader.services._logging_config import configure_logging

SAVED_DIR = Path.home() / ".stonereader" / "games"


def _load() -> Iterator[Game]:
    install = detect_install()
    if install is None or not (install / "Logs").is_dir():
        text = (
            "Hearthstone has no logs in Program Files, so there's nothing new to save"
        )
        yield Game(text, [Row(text, text)])
    else:
        yield from save_games(install / "Logs", SAVED_DIR)
    yield from load_games(SAVED_DIR, load_cards())


def main() -> None:
    # Games are read while you arrow through them, so that thread has to give
    # way much sooner than Python would have it.
    sys.setswitchinterval(0.0002)
    configure_logging()
    app = wx.App()
    # Two at once could save over each other. Each user's folder gets one,
    # however Windows spells it.
    only = wx.SingleInstanceChecker(SAVED_DIR.resolve().as_posix().lower())
    if only.IsAnotherRunning():
        show_running()
        return
    GamesFrame(_load).Show()
    app.MainLoop()


if __name__ == "__main__":
    main()
