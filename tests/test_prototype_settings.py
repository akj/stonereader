"""What the settings file keeps, and what happens when it's damaged."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from stonereader.prototype import settings
from stonereader.prototype.settings import Settings

CHOSEN: dict[str, Any] = {
    "hotkeys": {"deck": "Control+Alt+F5", "hand": "Alt+Shift+7"},
    "folder": "D:\\Games\\Hearthstone",
    "volume": 40,
}


@pytest.fixture
def path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / ".stonereader" / "preferences.json"
    monkeypatch.setattr(settings, "PATH", path)
    return path


def test_settings_come_back_as_you_left_them(path: Path) -> None:
    usual = Settings({"deck": "Control+Shift+L", "hand": "Control+Shift+P"}, "", 100)
    assert settings.read() == usual

    settings.save(Settings(**CHOSEN))

    assert settings.read() == Settings(**CHOSEN)
    assert json.loads(path.read_bytes()) == CHOSEN


@pytest.mark.parametrize(
    "damaged",
    [
        json.dumps(CHOSEN)[:-9],
        pytest.param("[" * 100_000, id="very deep"),
        "[]",
        json.dumps({"hotkeys": CHOSEN["hotkeys"], "volume": 40}),
        *(
            json.dumps(CHOSEN | wrong)
            for wrong in (
                {"volume": 101},
                {"volume": -1},
                {"volume": 40.0},
                {"volume": True},
                {"folder": None},
                {"hotkeys": []},
                {"hotkeys": {"deck": "Control+F"}},
                {"hotkeys": {"deck": ["Control+Alt+F5"]}},
                # A name that's unknown doesn't make up for it.
                {"hotkeys": dict.fromkeys(("deck", "hand"), "Alt+Shift+7") | {"x": ""}},
            )
        ),
    ],
)
def test_a_damaged_file_means_the_usual_settings_and_is_left_alone(
    path: Path, damaged: str
) -> None:
    path.parent.mkdir()
    path.write_text(damaged, encoding="utf-8")

    assert settings.read() == Settings()
    assert path.read_text(encoding="utf-8") == damaged


def test_hotkeys_of_an_older_or_newer_version_do_no_harm(path: Path) -> None:
    path.parent.mkdir()
    hotkeys = {"deck": "Control+Shift+P", "unknown": "Control+Shift+P"}
    path.write_text(json.dumps(CHOSEN | {"hotkeys": hotkeys}), encoding="utf-8")

    # The one that's missing would be Control+Shift+P, but you use that.
    hotkeys = {"deck": "Control+Shift+P", "hand": "Control+Shift+A"}
    assert settings.read() == Settings(hotkeys, CHOSEN["folder"], CHOSEN["volume"])
