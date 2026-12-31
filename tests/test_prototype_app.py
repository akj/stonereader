"""The whole prototype, running as its own process and driven by the keyboard."""

from __future__ import annotations

import gzip
import os
import shutil
from functools import partial
from pathlib import Path

from tests.hidden_desktop import ENTER, ESCAPE, F5, App, drive

FIXTURES = Path(__file__).parent / "fixtures" / "prototype"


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
    session = tmp_path / "Hearthstone" / "Logs" / "Hearthstone_2026_01_02_21_00_00"
    session.mkdir(parents=True)
    log = gzip.decompress((FIXTURES / "ranked_win.log.gz").read_bytes())
    (session / "Power.log").write_bytes(log)
    home = tmp_path / "home"
    (home / ".stonereader").mkdir(parents=True)
    # A new copy counts as downloaded just now.
    shutil.copyfile(FIXTURES / "cards.json", home / ".stonereader" / "cards.json")
    env = os.environ | {"USERPROFILE": str(home), "PROGRAMFILES(X86)": str(tmp_path)}
    drive(["-m", "stonereader.prototype"], env, partial(_look_back, session))
