"""The whole prototype, running as its own process and driven by the keyboard."""

from __future__ import annotations

import gzip
import json
import os
import shutil
from collections.abc import Callable
from functools import partial
from pathlib import Path

from hearthstone.deckstrings import write_deckstring
from hearthstone.enums import FormatType

from tests.hidden_desktop import CTRL, DOWN, ENTER, ESCAPE, F5, TAB, App, drive

FIXTURES = Path(__file__).parent / "fixtures" / "prototype"


def run(tmp_path: Path, script: Callable[[Path, App], None]) -> None:
    """Start the app with one game played, and one deck to play it with."""
    session = tmp_path / "Hearthstone" / "Logs" / "Hearthstone_2026_01_02_21_00_00"
    session.mkdir(parents=True)
    log = gzip.decompress((FIXTURES / "ranked_win.log.gz").read_bytes())
    (session / "Power.log").write_bytes(log)
    cards = json.loads((FIXTURES / "cards.json").read_text(encoding="utf-8"))
    numbers = {}
    for number, card in enumerate(cards, 1):
        card["dbfId"] = number
        numbers.setdefault(card["name"], number)
    deck = [(numbers["Shield Block"], 2)]
    code = write_deckstring(deck, [numbers["Deathwing"]], FormatType.FT_WILD)
    (session / "Decks.log").write_text(
        f"I 21:00:00.0000000 ### Odyn\n"
        f"I 21:00:00.0000000 # Deck ID: 1\n"
        f"I 21:00:00.0000000 {code}\n",
        encoding="utf-8",
    )
    # Written just now, so it counts as downloaded today.
    home = tmp_path / "home"
    (home / ".stonereader").mkdir(parents=True)
    (home / ".stonereader" / "cards.json").write_text(json.dumps(cards))
    env = os.environ | {"USERPROFILE": str(home), "PROGRAMFILES(X86)": str(tmp_path)}
    drive(["-m", "stonereader.prototype"], env, partial(script, session))


def _look_back(session: Path, app: App) -> None:
    app.wait_for("Won against Death Knight")
    shutil.rmtree(session)
    app.press(F5)
    app.wait_for("Won against Death Knight")
    app.press(ENTER)
    app.wait_for("Warrior against Death Knight. You went first.")
    app.press(ESCAPE)
    app.wait_for("Won against Death Knight")


def test_saved_games_open_after_hearthstone_deletes_its_logs(tmp_path: Path) -> None:
    run(tmp_path, _look_back)


def _visit_each_tab(_session: Path, app: App) -> None:
    app.wait_for("Won against Death Knight")
    app.press(TAB, CTRL)
    app.wait_for("Odyn, Wild Warrior")
    app.press(ENTER)
    app.wait_for("2 mana, 2 cards")
    app.press(ESCAPE)
    app.wait_for("Odyn, Wild Warrior")
    app.press(TAB, CTRL)
    app.wait_for("")
    app.type("shield")
    app.press(ENTER)
    app.wait_for("Shield Block, 2 mana, spell.")
    app.press(DOWN)
    app.wait_for("Shield Shatter")
    app.press(TAB, CTRL)
    app.wait_for("Won against Death Knight")


def test_each_tab_goes_straight_to_what_it_is_for(tmp_path: Path) -> None:
    run(tmp_path, _visit_each_tab)
