"""Entry point for ``python -m stonereader.prototype``."""

from collections.abc import Iterator

import wx

from stonereader.prototype.cards import load_cards
from stonereader.prototype.games import Game, load_games
from stonereader.prototype.window import GamesFrame
from stonereader.services._hs_install import detect_install
from stonereader.services._logging_config import configure_logging


def _load() -> Iterator[Game]:
    install = detect_install()
    if install is None:
        raise FileNotFoundError("Hearthstone isn't in Program Files")
    yield from load_games(install / "Logs", load_cards())


def main() -> None:
    configure_logging()
    app = wx.App()
    GamesFrame(_load).Show()
    app.MainLoop()


if __name__ == "__main__":
    main()
