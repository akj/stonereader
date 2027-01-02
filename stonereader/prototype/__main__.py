"""Entry point for ``python -m stonereader.prototype``."""

import sys
from collections.abc import Callable
from functools import partial
from itertools import chain
from pathlib import Path

import wx

from stonereader.prototype.cards import load_cards
from stonereader.prototype.decks import load_decks, load_kept
from stonereader.prototype.games import load_games, load_results, save_logs
from stonereader.prototype.kept import Kept
from stonereader.prototype.keys import GameKeys, Key, in_hearthstone, speaker
from stonereader.prototype.live import LiveGame, ask, deck_left, opponent_hand
from stonereader.prototype.pages import Page, notice
from stonereader.prototype.replays import Replays
from stonereader.prototype.window import Library, MainFrame, show_running
from stonereader.services._hs_install import detect_install
from stonereader.services._logging_config import configure_logging

HOME = Path.home() / ".stonereader"
SAVED_DIR = HOME / "games"


def _logs_dir() -> Path | None:
    install = detect_install()
    logs = install and install / "Logs"
    return logs if logs and logs.is_dir() else None


def _load() -> Library:
    logs = _logs_dir()
    if logs is None:
        text = (
            "Hearthstone has no logs in Program Files, so there's nothing new to save"
        )
        problems = [notice(text)]
    else:
        problems = save_logs(logs, SAVED_DIR)
    cards = load_cards()
    decks = load_decks(SAVED_DIR, cards, load_results(SAVED_DIR, cards))
    kept = Kept(HOME)
    replays = Replays(HOME)
    return Library(
        decks=[*decks, *load_kept(kept, cards)],
        kept=kept,
        replays=replays,
        cards=cards,
        games=chain(problems, load_games(SAVED_DIR, cards), replays.load(cards)),
    )


def _ask(frame: MainFrame, question: Callable[[LiveGame], str | Page]) -> str | Page:
    if frame.library is None:
        return "StoneReader isn't ready yet"
    logs = _logs_dir()
    if logs is None:
        return "Hearthstone has no logs in Program Files"
    return ask(question, logs, frame.library.cards)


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
    frame = MainFrame(_load)
    keys = [
        Key("L", "the cards left in your deck", partial(_ask, frame, deck_left)),
        Key("P", "the cards your opponent holds", partial(_ask, frame, opponent_hand)),
    ]
    held = GameKeys(frame, keys, speaker(), frame.show_over_game, in_hearthstone)
    frame.add_help("&Keys during a game", held.page)
    frame.Show()
    app.MainLoop()


if __name__ == "__main__":
    main()
