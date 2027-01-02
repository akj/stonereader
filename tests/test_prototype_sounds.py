"""Which sounds a card has, and what they're called. Nothing here plays any."""

from __future__ import annotations

import json
import struct
import wave
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any

import pytest
import wx

from stonereader.prototype import settings, sounds, window
from stonereader.prototype.cards import Cards
from stonereader.prototype.settings import Settings
from stonereader.services._hs_install import detect_install
from tests.fake_sounds import Clip, read_bundles, write_hearthstone

CARDS = Cards(
    [
        {"id": "AT_041", "name": "Wild Knight", "type": "MINION", "collectible": True},
        {"id": "AT_041t", "name": "Wild Knight", "type": "MINION"},
        {"id": "A_BOSS", "name": "Wild Knight", "type": "MINION"},
        {"id": "TB_KNIGHT", "name": "Wild Knight", "type": "MINION"},
        {
            "id": "CORE_AT_041",
            "name": "Wild Knight",
            "type": "MINION",
            "collectible": True,
        },
        {"id": "BG_KNIGHT", "name": "Wild Knight", "type": "MINION", "dbfId": 7},
        {
            "id": "BG_KNIGHT_G",
            "name": "Wild Knight",
            "type": "MINION",
            "battlegroundsNormalDbfId": 7,
        },
        {"id": "EDR_001", "name": "Hopeful Dryad", "type": "MINION"},
        {"id": "CORE_EDR_001", "name": "Babbling Bookcase", "type": "MINION"},
        {"id": "OG_042", "name": "Y'Shaarj", "type": "MINION"},
        {"id": "OG_133", "name": "N'Zoth", "type": "MINION"},
        {"id": "HERO_11", "name": "The Lich King", "type": "HERO"},
        {"id": "HERO_01a", "name": "Magni Bronzebeard", "type": "HERO"},
        {"id": "HERO_08", "name": "Jaina", "type": "HERO"},
        *(
            {"id": card_id, "name": name, "type": "HERO", "artist": artist, **more}
            for name, artist, more, *ids in (
                (
                    "Kerrigan",
                    "Wayne Wu",
                    {"collectible": True},
                    "HERO_10aw",
                    "HERO_05az",
                ),
                ("Lady Vashj", "James Ryman", {"collectible": True}, "HERO_02e"),
                ("Lady Vashj", "James Ryman", {}, "BTA_BOSS_24h", "BG23_HERO_304"),
                ("Deathwing", "James Ryman", {"collectible": True}, "HERO_01c"),
                ("Deathwing", "Mooncolony", {"collectible": True}, "HERO_01bn"),
                ("Nobody's", None, {"collectible": True}, "HERO_98", "HERO_99"),
            )
            for card_id in ids
        ),
        {"id": "CS2_029", "name": "Fireball", "type": "SPELL"},
    ]
)


@pytest.fixture
def program_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path))
    monkeypatch.setattr(settings, "PATH", tmp_path / "preferences.json")
    monkeypatch.setattr(sounds, "INDEX_DIR", tmp_path / "index")
    monkeypatch.setattr(sounds, "_unity", read_bundles)
    return tmp_path


def find(*card_ids: str) -> list[str]:
    found = sounds.find(CARDS.about(*card_ids), Event())
    return [sound.text for sound in found]


def test_sounds_are_called_what_happens_with_the_usual_first(
    program_files: Path,
) -> None:
    write_hearthstone(
        program_files,
        "VO_HERO_08_Female_Night Elf_Well_Played_06",
        "VO_HERO_08_Female_Human_ERROR_NEED_MANA_01",
        "VO_HERO_08_HAPPY_NEW_YEAR_14",
        "HERO_08_JainaProudmore_Stinger",
        "VO_HERO_08_Jaina_Human_Emote_Greetings_01",
        "VO_HERO_08_Thinking2_16",
        "VO_HERO_08_Thinking1_15",
        "VO_HERO_08_X_Elemental_Trigger-Khadgar_01",
        "Jaina_HERO_08_Death_Sound",
        "WoW_HERO_08_Jaina_Proudmoore_EnterPlay1",
        "VO_Hero_08_ATTACK_02",
        "HERO_08",
    )

    assert find("HERO_08") == [
        "Play",
        "Attack",
        "Death",
        "Error Need Mana",
        "Greetings",
        "Happy New Year",
        "Music",
        "Sound",
        "Thinking",
        "Thinking 2",
        "Trigger Khadgar",
        "Well Played",
    ]


def test_a_clip_is_only_for_the_longest_card_id_in_its_name(
    program_files: Path,
) -> None:
    write_hearthstone(
        program_files,
        "VO_EDR_001_Female_Dryad_Attack_01",
        "HeroSkin_HopefulDryad_EDR_001 _Death_Sound",
        "VO_CORE_EDR_001_Male_Bookcase_Play_01",
        "CORE_EDR_001 BabblingBookcase_ Attack",
        "VO_EDR_001a_Female_Dryad_Trigger_01",
        # A skin that's newer than the card data.
        "VO_EDR_001_SKIN_A_Female_Dryad_Trigger_01",
    )

    assert find("EDR_001") == ["Attack", "Death"]
    assert find("CORE_EDR_001") == ["Play", "Attack"]


def test_a_clip_named_after_the_wrong_card_goes_to_the_right_one(
    program_files: Path,
) -> None:
    write_hearthstone(
        program_files,
        "VO_OG_042_Male_OldGod_Play_01",
        "VO_OG_133_Male_OldGod_Attack_01",
        "VO_HERO_11_Male_Human_Greetings_01",
        "VO_HERO_11_Threaten_08",
    )

    assert (find("OG_042"), find("OG_133")) == (["Attack"], ["Play"])
    # Only the lines that don't say who speaks are Magni's.
    assert (find("HERO_11"), find("HERO_01a")) == (["Greetings"], ["Threaten"])


def test_a_card_without_its_own_sounds_has_those_of_the_one_it_copies(
    program_files: Path,
) -> None:
    write_hearthstone(
        program_files,
        "A_BOSS_Taunt",
        "AT_041t_Trigger",
        "AT_041_Play",
        "AT_041_Death",
        "BG_KNIGHT_Attack",
    )

    assert find("CORE_AT_041") == find("TB_KNIGHT") == ["Play", "Death"]
    assert find("AT_041t") == ["Trigger"]
    # A golden minion says which one it copies, and it isn't the one you can collect.
    assert find("BG_KNIGHT_G") == ["Attack"]


def test_a_card_has_no_sounds_from_another_that_only_shares_its_name(
    program_files: Path,
) -> None:
    write_hearthstone(
        program_files,
        "AT_041t_Play",
        "VO_HERO_10aw_Attack",
        "VO_BTA_BOSS_24h_Attack",
        "VO_HERO_01bn_Attack",
        "VO_HERO_98_Attack",
    )

    # Kerrigan has a skin for each of several classes.
    assert find("HERO_05az") == ["Attack"]
    # The others are a boss, a tavern hero, two skins that may not match and a token.
    assert find("HERO_02e") == ["No sounds found for Lady Vashj"]
    assert find("BG23_HERO_304") == ["No sounds found for Lady Vashj"]
    assert find("HERO_01c") == ["No sounds found for Deathwing"]
    assert find("HERO_99") == ["No sounds found for Nobody's"]
    assert find("AT_041") == ["No sounds found for Wild Knight"]


def test_each_of_a_rows_cards_says_what_it_has(program_files: Path) -> None:
    write_hearthstone(program_files, "AT_041_Play", "AT_041_Attack")

    # The last is another printing of the first.
    assert find("AT_041", "CS2_029", "CORE_AT_041") == [
        "Wild Knight: Play",
        "Wild Knight: Attack",
        "No sounds found for Fireball",
    ]


def test_a_row_without_a_card_and_a_computer_without_hearthstone_say_so(
    program_files: Path,
) -> None:
    missing = ["Sounds come from Hearthstone, which isn't in Program Files"]

    assert find() == ["Select a card first"]
    assert find("AT_041") == missing
    # Hearthstone can leave its logs behind when it's removed.
    (program_files / "Hearthstone" / "Logs").mkdir(parents=True)
    assert find("AT_041") == missing


def test_sounds_come_from_the_folder_you_chose_and_no_other(
    program_files: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sounds, "_wav", lambda clip: clip)
    usual = write_hearthstone(program_files, "AT_041_Play")
    assert find("AT_041") == ["Play"]

    # It's the same version, but only half installed.
    install = write_hearthstone(program_files / "Games", "AT_041_Death")
    settings.save(Settings(folder=str(install)))
    found = sounds.find(CARDS.about("AT_041"), Event())
    assert [sound.text for sound in found] == ["Death"]
    assert sounds.decode(found[0]) == b"AT_041_Death"

    settings.save(Settings(folder=str(usual).upper()))
    assert find("AT_041") == ["Play"]
    assert len([*(program_files / "index").iterdir()]) == 2
    settings.save(Settings(folder=str(install)))

    (install / "Hearthstone_Data" / "globalgamemanagers").unlink()

    gone = f"Sounds come from Hearthstone, which isn't in {install}"
    assert find("AT_041") == [gone]
    with pytest.raises(FileNotFoundError, match="^Sounds come from Hearthstone, "):
        sounds.decode(found[0])


def test_the_volume_makes_every_sample_quieter_by_its_square(
    program_files: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_hearthstone(program_files, "AT_041_Play")
    recorded = BytesIO()
    with wave.open(recorded, "wb") as sound:
        sound.setparams((2, 2, 44_100, 0, "NONE", ""))
        sound.writeframes(struct.pack("<4h", 32_767, -32_768, 400, -3))
    monkeypatch.setattr(sounds, "_wav", lambda _clip: recorded.getvalue())
    [play] = sounds.find(CARDS.about("AT_041"), Event())
    assert sounds.decode(play) == recorded.getvalue()

    for volume, samples in ((50, (8191, -8192, 100, 0)), (0, (0, 0, 0, 0))):
        settings.save(Settings(volume=volume))
        with wave.open(BytesIO(sounds.decode(play))) as sound:
            assert sound.getparams()[:4] == (2, 2, 44_100, 2)
            assert struct.unpack("<4h", sound.readframes(2)) == samples


def test_bundles_are_read_once_for_each_version_of_hearthstone(
    program_files: Path,
) -> None:
    install = write_hearthstone(program_files, "AT_041_Play")
    assert find("AT_041") == ["Play"]
    write_hearthstone(program_files, "AT_041_Attack")
    assert find("AT_041") == ["Play"]

    # The app before this one wrote these too, so neither has to wait for the other.
    [index] = (program_files / "index").iterdir()
    assert index.name == "audio_index_b19f8edae2ee6c22.json"
    bundle = "Data/Win/playsound_base_enus-0.unity3d"
    assert json.loads(index.read_bytes()) == {
        "schema": 1,
        "build": "b19f8edae2ee6c22",
        "clips": [{"bundle": bundle, "name": "AT_041_Play"}],
    }

    index.write_bytes(index.read_bytes()[:-9])
    assert find("AT_041") == ["Attack"]

    write_hearthstone(program_files, "AT_041_Death")
    (install / "Hearthstone_Data" / "globalgamemanagers").write_text("version 2")
    assert find("AT_041") == ["Death"]


def test_no_sounds_at_all_are_looked_for_again(program_files: Path) -> None:
    write_hearthstone(program_files)
    index = program_files / "index" / "audio_index_b19f8edae2ee6c22.json"

    assert find("AT_041") == ["No sounds found for Wild Knight"]
    assert not index.exists()

    # The app before this one saved that too.
    index.parent.mkdir()
    index.write_text('{"schema": 1, "build": "b19f8edae2ee6c22", "clips": []}')
    write_hearthstone(program_files, "AT_041_Play")
    assert find("AT_041") == ["Play"]


def test_sounds_are_found_even_if_they_cannot_be_saved(
    program_files: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_hearthstone(program_files, "AT_041_Play")
    in_the_way = program_files / "file"
    in_the_way.touch()
    monkeypatch.setattr(sounds, "INDEX_DIR", in_the_way)

    assert find("AT_041") == ["Play"]


def test_finding_that_was_stopped_is_not_taken_for_everything(
    program_files: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_hearthstone(program_files, "AT_041_Play", "AT_041_Attack")
    closed = Event()

    def close_partway(install: Path) -> Any:
        def load(bundle: str) -> list[Clip]:
            closed.set()
            return read_bundles(install)(bundle)

        return load

    with monkeypatch.context() as patch:
        patch.setattr(sounds, "_unity", close_partway)
        sounds.find(CARDS.about("AT_041"), closed)

    assert not (program_files / "index").exists()
    assert find("AT_041") == ["Play", "Attack"]


class _AtOnce:
    """A thread that's done as soon as it starts."""

    def __init__(self, target: Callable[..., None], args: Any, daemon: bool) -> None:
        self.start = lambda: target(*args)


@pytest.mark.parametrize("decoded", [b"a sound", OSError("it's gone")])
def test_a_sound_that_is_ready_just_after_its_list_closed_stays_silent(
    decoded: bytes | OSError, monkeypatch: pytest.MonkeyPatch
) -> None:
    happened: list[object] = []

    def decode(_sound: sounds.Sound) -> bytes:
        if isinstance(decoded, OSError):
            raise decoded
        return decoded

    for name, stand_in in {
        "find": lambda *_args: [sounds.Sound("Play", "bundle", "clip")],
        "warm_up": lambda: None,
        "decode": decode,
        "play": happened.append,
        "stop": lambda: happened.append("stop"),
    }.items():
        monkeypatch.setattr(sounds, name, stand_in)
    threads = SimpleNamespace(Thread=_AtOnce, Event=Event)
    monkeypatch.setattr(window, "threading", threads)
    monkeypatch.setattr(wx, "MessageBox", lambda text, *_, **__: happened.append(text))
    app = wx.App()
    # It's never shown, and its window hasn't gone until the app is idle.
    frame = window._SoundsFrame(wx.Frame(None), ())
    app.ProcessPendingEvents()
    play = frame.GetDefaultItem()
    play.GetEventHandler().ProcessEvent(wx.CommandEvent(wx.wxEVT_BUTTON, play.GetId()))

    frame.Close()
    app.ProcessPendingEvents()

    assert happened == ["stop", "stop"]
    app.Destroy()


@pytest.mark.slow_audio
def test_the_real_hearthstone_has_sounds_to_decode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if detect_install() is None:
        pytest.skip("Hearthstone isn't installed here")
    monkeypatch.setattr(settings, "PATH", tmp_path / "preferences.json")
    monkeypatch.setattr(sounds, "INDEX_DIR", tmp_path)
    leeroy = {"id": "EX1_116", "name": "Leeroy Jenkins", "type": "MINION"}

    found = sounds.find(Cards([leeroy]).about("EX1_116"), Event())

    assert [sound.text for sound in found] == ["Play", "Attack", "Death"]
    wav = sounds.decode(found[0])
    assert wav[:4] + wav[8:16] == b"RIFFWAVEfmt "
    # More than a second of 16-bit sound, and some of it loud.
    samples = struct.unpack(f"<{(len(wav) - 44) // 2}h", wav[44:])
    assert len(samples) > 48_000
    assert max(samples) > 3_000
