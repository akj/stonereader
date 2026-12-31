"""Entry point for ``python -m stonereader.prototype``."""

import sys
from itertools import chain
from pathlib import Path

import wx

from stonereader.prototype.cards import load_cards
from stonereader.prototype.decks import load_decks
from stonereader.prototype.games import load_games, save_logs
from stonereader.prototype.pages import notice
from stonereader.prototype.window import Library, MainFrame, show_running
from stonereader.services._hs_install import detect_install
from stonereader.services._logging_config import configure_logging

SAVED_DIR = Path.home() / ".stonereader" / "games"


def _load() -> Library:
    install = detect_install()
    if install is None or not (install / "Logs").is_dir():
        text = (
            "Hearthstone has no logs in Program Files, so there's nothing new to save"
        )
        problems = [notice(text)]
    else:
        problems = save_logs(install / "Logs", SAVED_DIR)
    cards = load_cards()
    return Library(
        decks=load_decks(SAVED_DIR, cards),
        cards=cards,
        games=chain(problems, load_games(SAVED_DIR, cards)),
    )


def main() -> None:
    # Games are read while you arrow through them, so that thread has to give
    # way much sooner than Python would have it.
    sys.setswitchinterval(0.0002)
    configure_logging()
    app = wx.App()
    # Two at once could save over each other. A folder has one number, however
    # many ways there are to write its name.
    SAVED_DIR.mkdir(parents=True, exist_ok=True)
    folder = SAVED_DIR.stat()
    only = wx.SingleInstanceChecker(f"StoneReader {folder.st_dev} {folder.st_ino}")
    if only.IsAnotherRunning():
        show_running()
        return
    MainFrame(_load).Show()
    app.MainLoop()


if __name__ == "__main__":
    main()
