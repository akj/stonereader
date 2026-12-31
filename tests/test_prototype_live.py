"""What the keys say during a game, and when they work."""

from __future__ import annotations

import gzip
import json
import re
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
import wx
from hearthstone.deckstrings import write_deckstring
from hearthstone.enums import FormatType, GameTag, Zone

from stonereader.prototype.cards import Cards
from stonereader.prototype.keys import GameKeys, Key
from stonereader.prototype.live import LiveGame, ask, deck_left, opponent_played
from stonereader.prototype.logs import Deck
from stonereader.prototype.table import Table

FIXTURES = Path(__file__).parent / "fixtures" / "prototype"
WIN, REWIND, BATTLEGROUNDS = (
    gzip.decompress((FIXTURES / f"{name}.log.gz").read_bytes()).decode()
    for name in ("ranked_win", "ranked_rewind", "battlegrounds")
)
DATA = json.loads((FIXTURES / "cards.json").read_text(encoding="utf-8"))
DATA += [{"id": "X1", "name": "From the Depths", "cost": 3, "collectible": True}]
DATA += [{"id": "X2", "name": "Blacksmithing Hammer", "cost": 4, "collectible": True}]
for number, card in enumerate(DATA, 1):
    card["dbfId"] = number
CARDS = Cards(DATA)
PAIRS = """Forge of Souls, Shield Shatter, From the Depths, Igneous Lavagorger,
Shield Block, Sanitize, Aftershocks, All You Can Eat, Unleash the Crocolisks,
For Glory!, Crowd Control"""
SINGLES = """Sphere of Sapience; Blacksmithing Hammer; Sir Finley, Sea Guide;
Odyn, Prime Designate; Quality Assurance; The Ceaseless Expanse;
Nightmare Lord Xavius; Chainbreaker Hogger"""


def deck_code() -> str:
    # A token can share its card's name.
    numbers = {c["name"]: c["dbfId"] for c in DATA if c.get("collectible")}
    pairs = [(numbers[name.strip()], 2) for name in PAIRS.split(",")]
    singles = [(numbers[name.strip()], 1) for name in SINGLES.split(";")]
    return write_deckstring(pairs + singles, [numbers["Deathwing"]], FormatType.FT_WILD)


def during(tmp_path: Path, log: str, question: Callable[[LiveGame], str]) -> str:
    """Ask while Hearthstone has written this much of its log."""
    session = tmp_path / "Hearthstone_2026_01_02_21_00_00"
    session.mkdir()
    (session / "Power.log").write_text(log, encoding="utf-8")
    stamp = "I 02:27:00.0000000"
    (session / "Decks.log").write_text(
        f"{stamp} Finding Game With Deck:\n{stamp} ### Odyn\n"
        f"{stamp} # Deck ID: 1\n{stamp} {deck_code()}\n",
        encoding="utf-8",
    )
    return ask(question, tmp_path, CARDS)


def test_the_deck_counts_what_was_drawn_and_what_was_shuffled_in(
    tmp_path: Path,
) -> None:
    played = "BLOCK_START BlockType=PLAY Entity=[entityName=Sanitize"

    said = during(tmp_path, WIN[: WIN.index(played)], deck_left)

    # Five of these were shuffled in as the game began.
    assert said == (
        "22 cards left: 2 Sir Finley, Sea Guide, Forge of Souls, Shield Block, "
        "Unleash the Crocolisks, All You Can Eat, 2 From the Depths, 2 Aftershocks, "
        "Blacksmithing Hammer, Igneous Lavagorger, Nightmare Lord Xavius, Sanitize, "
        "2 Crowd Control, For Glory!, Odyn, Prime Designate, 2 Shield Shatter, "
        "2 The Ceaseless Expanse"
    )


@pytest.mark.parametrize(
    ("first", "second", "answer"),
    [
        (Zone.REMOVEDFROMGAME, Zone.REMOVEDFROMGAME, "1 card left"),
        (
            Zone.DECK,
            Zone.REMOVEDFROMGAME,
            "2 cards left, out of: 2 Shield Block, a card",
        ),
    ],
    ids=["all swapped", "one taken"],
)
def test_cards_that_left_without_being_seen_are_not_claimed(
    first: Zone, second: Zone, answer: str
) -> None:
    table = Table(CARDS, me=1)
    # Two Shield Blocks to begin with, then something the game never showed.
    for number, zone in ((1, first), (2, second), (3, Zone.DECK)):
        table.entity(number).tags = {GameTag.ZONE: zone, GameTag.CONTROLLER: 1}
    numbers = {c["name"]: c["dbfId"] for c in DATA if c.get("collectible")}
    pair, hero = [(numbers["Shield Block"], 2)], [numbers["Deathwing"]]
    deck = Deck("Two cards", write_deckstring(pair, hero, FormatType.FT_WILD))

    assert deck_left(LiveGame(deck, table, started={1: "", 2: ""})) == answer


def test_a_card_the_opponent_took_is_gone_once_they_show_it(tmp_path: Path) -> None:
    played = "BLOCK_START BlockType=PLAY Entity=[entityName=Sanitize"
    before = WIN[: WIN.index(played)].rpartition("\n")[0]
    [control] = [c["id"] for c in DATA if c["name"] == "Crowd Control"]
    stamp = "D 02:40:00.0000000 GameState.DebugPrintPower() -"
    taken = (
        f"\n{stamp} TAG_CHANGE Entity=4 tag=CONTROLLER value=2 "
        f"\n{stamp} TAG_CHANGE Entity=4 tag=ZONE value=HAND "
        f"\n{stamp} SHOW_ENTITY - Updating Entity=4 CardID={control}"
        f"\n{stamp}     tag=ZONE value=PLAY\n"
    )

    said = during(tmp_path, before + taken, deck_left)

    assert said.startswith("21 cards left: ")
    assert ", Crowd Control, " in said


def test_a_card_they_showed_and_still_hold_is_told(tmp_path: Path) -> None:
    # Sketchy Information drew it, and the log hid it again.
    played = "BLOCK_START BlockType=PLAY Entity=[entityName=Scourge Illusionist"

    said = during(tmp_path, REWIND[: REWIND.index(played)], opponent_played)

    assert said.endswith(". You know they hold Scourge Illusionist")


def test_what_the_opponent_played_comes_latest_first(tmp_path: Path) -> None:
    said = during(tmp_path, WIN[: WIN.rindex("value=COMPLETE")], opponent_played)

    assert said == (
        "Opponent has played 11 cards, latest first: Blackwing Experiment, "
        "2 Gruesome Nightmare, 2 Scion of Insight, Dreadhound Handler, "
        "Glacial Advance, Spinel Spellstone, Terror Run, Elise the Navigator, "
        "Chillfallen Baron"
    )


def test_a_rewound_card_counts_once(tmp_path: Path) -> None:
    # The one that was rewound was on the board. Have it played from hand.
    from_hand = re.sub(
        r"(FULL_ENTITY.* CardID=END_000p\n(?:.*tag=(?!ZONE ).*\n)*.*tag=ZONE value=)PLAY",
        r"\1HAND",
        REWIND[: REWIND.rindex("BlockType=GAME_RESET") + 200_000],
    )

    said = during(tmp_path, from_hand, opponent_played)

    assert said == (
        "Opponent has played 13 cards, latest first: 3 Masked Reveler, "
        "Blessing of the Bronze, Eventuality, Serrated Bone Spike, Preparation, "
        "Scourge Illusionist, Sketchy Information, 2 Gone Fishin', Ghostly Strike, "
        "Stick Up. You know they hold Blessing of the Bronze"
    )


def test_keys_say_when_they_have_nothing_to_tell(tmp_path: Path) -> None:
    fight = BATTLEGROUNDS[: len(BATTLEGROUNDS) // 3]
    for folder in ("over", "tavern"):
        (tmp_path / folder).mkdir()

    assert during(tmp_path / "over", WIN, deck_left) == "No game is being played"
    assert during(tmp_path / "tavern", fight, deck_left) == (
        "This key isn't for Battlegrounds"
    )


def test_a_game_cut_off_before_the_last_login_is_over(tmp_path: Path) -> None:
    during(tmp_path, WIN[: len(WIN) // 2], deck_left)
    login = tmp_path / "Hearthstone_2026_01_03_09_00_00"
    login.mkdir()
    (login / "Decks.log").write_text("", encoding="utf-8")

    assert ask(deck_left, tmp_path, CARDS) == "No game is being played"

    # Unless Hearthstone had to restart, and the same game carries on.
    later = WIN[: len(WIN) // 2].replace("D 02:", "D 09:")
    (login / "Power.log").write_text(later, encoding="utf-8")

    assert " cards left: " in ask(deck_left, tmp_path, CARDS)


class _Windows:
    """Windows' hotkeys, so that the test never takes any of yours."""

    def __init__(self, taken: str = "") -> None:
        self.taken = taken
        self.held: dict[int, str] = {}

    def RegisterHotKey(self, window: int, number: int, how: int, key: int) -> bool:
        # Held down, a key without 0x4000 answers again and again.
        assert how == 0x4006
        if chr(key) in self.taken:
            return False
        self.held[number] = chr(key)
        return True

    def UnregisterHotKey(self, window: int, number: int) -> bool:
        return self.held.pop(number, None) is not None

    def press(self, frame: wx.Frame, letter: str) -> None:
        for number, held in self.held.items():
            if held == letter:
                event = wx.KeyEvent(wx.wxEVT_HOTKEY)
                event.SetId(number)
                frame.ProcessEvent(event)


@pytest.fixture
def app() -> Iterator[wx.App]:
    app = wx.App()
    yield app
    app.Destroy()


def _broken() -> str:
    raise ValueError


def test_keys_are_held_only_in_hearthstone(
    app: wx.App, monkeypatch: pytest.MonkeyPatch
) -> None:
    windows, frame, said, where = _Windows(), wx.Frame(None), [], ["Hearthstone"]
    monkeypatch.setattr("stonereader.prototype.keys._user32", windows)
    keys = [Key("L", "deck", lambda: "3 cards left"), Key("P", "played", _broken)]
    held = GameKeys(frame, keys, said.append, lambda: where[0] == "Hearthstone")

    held.check()
    windows.press(frame, "L")
    windows.press(frame, "P")
    where[0] = "Notepad"
    windows.press(frame, "L")
    held.check()
    windows.press(frame, "L")

    assert said == ["3 cards left", "StoneReader couldn't read this game"]
    assert windows.held == {}
    frame.Destroy()


def test_a_key_another_program_has_is_told_once_and_listed(
    app: wx.App, monkeypatch: pytest.MonkeyPatch
) -> None:
    frame, said, in_game = wx.Frame(None), [], [True]
    monkeypatch.setattr("stonereader.prototype.keys._user32", _Windows(taken="L"))
    keys = [Key("L", "the deck", str), Key("P", "the plays", str)]
    held = GameKeys(frame, keys, said.append, lambda: in_game[0])

    for now in (True, False, True):
        in_game[0] = now
        held.check()

    assert said == ["Another program has Control Shift L"]
    assert [row.text for row in held.page().rows] == [
        "Control+Shift+L: the deck. Another program has this key",
        "Control+Shift+P: the plays",
    ]
    frame.Destroy()
