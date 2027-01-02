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
        "",
        json.dumps(CHOSEN)[:-9],
        "[]",
        json.dumps({"hotkeys": CHOSEN["hotkeys"], "volume": 40}),
        *(
            json.dumps(CHOSEN | wrong)
            for wrong in (
                {"volume": 101},
                {"volume": -1},
                {"volume": "40"},
                {"volume": 40.0},
                {"volume": True},
                {"folder": None},
                {"hotkeys": []},
                {"hotkeys": {"deck": "Control+F"}},
                {"hotkeys": {"deck": ["Control+Alt+F5"]}},
                {"hotkeys": {"deck": "Alt+Shift+7", "hand": "Alt+Shift+7"}},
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
