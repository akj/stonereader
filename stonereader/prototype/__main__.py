"""Entry point for ``python -m stonereader.prototype``."""

from collections.abc import Iterator
from pathlib import Path

import wx

from stonereader.prototype.cards import load_cards
from stonereader.prototype.games import Game, load_games, save_games
from stonereader.prototype.window import GamesFrame
from stonereader.services._hs_install import detect_install
from stonereader.services._logging_config import configure_logging

SAVED_DIR = Path.home() / ".stonereader" / "games"


def _load() -> Iterator[Game]:
    install = detect_install()
    if install is not None:
        yield from save_games(install / "Logs", SAVED_DIR)
    yield from load_games(SAVED_DIR, load_cards())
    if install is None:  # The window says so when there are no games either.
        raise FileNotFoundError("Hearthstone isn't in Program Files")


def main() -> None:
    configure_logging()
    app = wx.App()
    GamesFrame(_load).Show()
    app.MainLoop()


if __name__ == "__main__":
    main()
