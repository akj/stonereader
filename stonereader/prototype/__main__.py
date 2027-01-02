"""Entry point for ``python -m stonereader.prototype``."""

import logging
import os
import sys
from collections.abc import Callable
from functools import cache, partial
from itertools import chain
from pathlib import Path

import wx

from stonereader.prototype import settings, updates
from stonereader.prototype.cards import load_cards
from stonereader.prototype.decks import load_decks, load_kept
from stonereader.prototype.games import load_games, save_logs
from stonereader.prototype.kept import Kept
from stonereader.prototype.keys import Hotkeys, Key, in_hearthstone, speaker
from stonereader.prototype.live import LiveGame, ask, deck_left, opponent_hand
from stonereader.prototype.log_config import turn_on
from stonereader.prototype.pages import Page, notice
from stonereader.prototype.records import Records
from stonereader.prototype.replays import Replays
from stonereader.prototype.settings import Settings
from stonereader.prototype.settings_window import open_settings
from stonereader.prototype.window import NOT_READY, Library, MainFrame, show_running
from stonereader.services._logging_config import configure_logging

logger = logging.getLogger(__name__)

HOME = Path.home() / ".stonereader"
SAVED_DIR = HOME / "games"
# Hearthstone's own, which other trackers change too.
_LOG_CONFIG = Path(os.environ["LOCALAPPDATA"], "Blizzard", "Hearthstone", "log.config")


def _logs_dir(chosen: Settings) -> Path | None:
    install = chosen.install()
    logs = install and install / "Logs"
    return logs if logs and logs.is_dir() else None


@cache
def _turn_on_logs() -> list[Page]:
    """Turn on Hearthstone's logs, and say so until you close StoneReader.

    An error isn't cached, so a refresh tries again.
    """
    if not turn_on(_LOG_CONFIG):
        return []
    text = (
        "StoneReader turned on Hearthstone's logs, which it reads your games from. If "
        "Hearthstone was open, close it and start it again, or your next games won't "
        "be here"
    )
    return [notice(text)]


def _logs_on() -> list[Page]:
    """Turn on Hearthstone's logs, or say why that can't be done."""
    try:
        return _turn_on_logs()
    except (OSError, ValueError) as exc:
        logger.exception("could not turn on Hearthstone's logs")
        return [notice(f"StoneReader couldn't turn on Hearthstone's logs: {exc}")]


def _save_new() -> list[Page]:
    """Save what Hearthstone has a log for, or say why that can't be done."""
    try:
        chosen = settings.read()
    except OSError as exc:
        return [notice(str(exc))]
    if logs := _logs_dir(chosen):
        return save_logs(logs, SAVED_DIR)
    text = (
        f"Hearthstone has no logs in {chosen.place}, so there's nothing new to "
        "save. If it's somewhere else, choose its folder in Settings"
    )
    return [notice(text)]


def _hotkeys() -> dict[str, str]:
    try:
        return settings.read().hotkeys
    except OSError:  # The games list says so. Better the usual ones than none.
        return Settings().hotkeys


def _load() -> Library:
    problems = [*_logs_on(), *_save_new()]
    cards = load_cards()
    kept = Kept(HOME)
    replays = Replays(HOME)
    records = Records(SAVED_DIR, cards, replays)
    decks = load_decks(SAVED_DIR, cards, records)
    return Library(
        records=records,
        decks=[*decks, *load_kept(kept, cards)],
        kept=kept,
        replays=replays,
        cards=cards,
        games=chain(problems, load_games(SAVED_DIR, cards), replays.load(cards)),
    )


def _ask(frame: MainFrame, question: Callable[[LiveGame], str | Page]) -> str | Page:
    if frame.library is None:
        return NOT_READY
    try:
        chosen = settings.read()
    except OSError as exc:
        return str(exc)
    logs = _logs_dir(chosen)
    if logs is None:
        return f"Hearthstone has no logs in {chosen.place}"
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
    frame = MainFrame(_load, lambda: open_settings(frame, held, frame.reload))
    left, hand = (partial(_ask, frame, each) for each in (deck_left, opponent_hand))
    keys = [
        Key("deck", "the cards left in your deck", left, is_everywhere=False),
        Key("hand", "the cards your opponent holds", hand, is_everywhere=False),
        Key(
            "look up", "the card or deck you copied", frame.look_up, is_everywhere=True
        ),
    ]
    held = Hotkeys(
        frame,
        keys,
        _hotkeys(),
        speaker(),
        frame.show_in_front,
        in_hearthstone,
    )
    frame.add_help("&Hotkeys", held.page)
    frame.Show()
    if updates.is_installed():
        frame.look_for_update()
    app.MainLoop()


if __name__ == "__main__":
    main()
