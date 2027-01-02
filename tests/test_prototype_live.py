"""What the keys say during a game, and when they work."""

from __future__ import annotations

import gzip
import json
import tracemalloc
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path

import pytest
import wx
from hearthstone.deckstrings import write_deckstring
from hearthstone.enums import FormatType, GameTag, Zone

from stonereader.prototype.cards import Cards
from stonereader.prototype.keys import Hotkeys, Key
from stonereader.prototype.live import LiveGame, ask, deck_left, opponent_hand
from stonereader.prototype.logs import Deck
from stonereader.prototype.pages import Card, Page, notice
from stonereader.prototype.table import Table
from tests.fake_hotkeys import Windows

FIXTURES = Path(__file__).parent / "fixtures" / "prototype"
WIN, REWIND, BATTLEGROUNDS = (
    gzip.decompress((FIXTURES / f"{name}.log.gz").read_bytes()).decode()
    for name in ("ranked_win", "ranked_rewind", "battlegrounds")
)
HALF = WIN[: WIN.rindex("\n", 0, len(WIN) // 2) + 1]
EARLIER = WIN.replace("D 02:", "D 01:").replace(
    "GAME_SEED value=17", "GAME_SEED value=18"
)
DATA = json.loads((FIXTURES / "cards.json").read_text(encoding="utf-8"))
DATA += [{"id": "X1", "name": "From the Depths", "cost": 3, "collectible": True}]
DATA += [{"id": "X2", "name": "Blacksmithing Hammer", "cost": 4, "collectible": True}]
DATA += [{"id": "GAME_005", "name": "The Coin", "cost": 0}]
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


def during[T](
    tmp_path: Path,
    log: str,
    question: Callable[[LiveGame], T],
    began: str = f"{datetime.now():%Y_%m_%d}_00_00_00",
    queued: tuple[str, ...] = ("I 02:27:00.0000000",),
) -> T | str:
    """Ask while Hearthstone has written this much of its log."""
    session = tmp_path / f"Hearthstone_{began}"
    session.mkdir()
    (session / "Power.log").write_text(log, encoding="utf-8")
    decks = [
        f"{stamp} Finding Game With Deck:\n{stamp} ### Odyn\n"
        f"{stamp} # Deck ID: 1\n{stamp} {deck_code()}\n"
        for stamp in queued
    ]
    (session / "Decks.log").write_text("".join(decks), encoding="utf-8")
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
    deck = Deck("Two cards", write_deckstring(pair, hero, FormatType.FT_WILD), "1")

    assert deck_left(LiveGame(deck, table, started={1: "", 2: ""})) == answer


def test_a_card_the_opponent_took_is_gone_once_they_show_it(tmp_path: Path) -> None:
    played = "BLOCK_START BlockType=PLAY Entity=[entityName=Sanitize"
    before = WIN[: WIN.index(played)].rpartition("\n")[0]
    [control] = [c["id"] for c in DATA if c["name"] == "Crowd Control"]
    stamp = "D 02:40:00.0000000 GameState.DebugPrintPower() -"
    # One goes to their hand, and one to their deck, which they draw it from later.
    taken = (
        f"\n{stamp} BLOCK_START BlockType=POWER Entity=3 EffectCardId= "
        "EffectIndex=0 Target=0 SubOption=-1 "
        f"\n{stamp}     TAG_CHANGE Entity=4 tag=CONTROLLER value=2 "
        f"\n{stamp}     TAG_CHANGE Entity=4 tag=ZONE value=HAND "
        f"\n{stamp}     TAG_CHANGE Entity=5 tag=CONTROLLER value=2 "
        f"\n{stamp} BLOCK_END"
        f"\n{stamp} TAG_CHANGE Entity=5 tag=ZONE value=HAND "
    )
    shown = (
        f"\n{stamp} SHOW_ENTITY - Updating Entity=4 CardID={control}"
        f"\n{stamp}     tag=ZONE value=PLAY\n"
    )
    for folder in ("taken", "shown"):
        (tmp_path / folder).mkdir()

    hand = _hand(tmp_path / "taken", before + taken)
    said = during(tmp_path / "shown", before + taken + shown, deck_left)

    texts = [row.text for row in hand.rows]
    assert "Taken from you this turn" in texts
    assert "Drawn this turn" in texts
    assert said.startswith("20 cards left")
    assert ", Crowd Control, " in said


def _hand(tmp_path: Path, log: str) -> Page:
    page = during(tmp_path, log, opponent_hand)
    assert isinstance(page, Page)
    return page


def test_the_hand_tells_how_long_each_card_was_held(tmp_path: Path) -> None:
    turn = WIN.index("Entity=GameEntity tag=TURN value=10")

    page = _hand(tmp_path, WIN[: WIN.index("BLOCK_START BlockType=PLAY", turn)])

    assert page.title == "Opponent's hand, turn 5"
    assert [row.text for row in page.rows] == [
        "10 cards in hand, 30 in deck",
        "2 cards held since the mulligan",
        "The Coin",
        "Held since turn 2",
        "Created by Scion of Insight, held since turn 2",
        "2 cards held since turn 3",
        "Held since turn 4",
        "Created by Elise the Navigator, held since turn 4",
        "Drawn this turn",
    ]
    assert page.rows[4].details.startswith("Scion of Insight\n2 mana\n")
    # Only the card itself counts, not the one that made it.
    assert [n for n, row in enumerate(page.rows) if row.cards] == [2]
    assert page.rows[2].cards == (Card("The Coin", ("GAME_005",)),)


def test_a_card_they_showed_and_still_hold_is_named(tmp_path: Path) -> None:
    # Sketchy Information drew it, and the log hid it again.
    played = "BLOCK_START BlockType=PLAY Entity=[entityName=Scourge Illusionist"

    page = _hand(tmp_path, REWIND[: REWIND.index(played)])

    assert "Scourge Illusionist, held since turn 4" in [row.text for row in page.rows]


def test_a_rewind_takes_back_what_the_play_did_to_their_hand(tmp_path: Path) -> None:
    undo = REWIND.rindex("\n", 0, REWIND.index("BlockType=GAME_RESET")) + 1
    play = REWIND.rindex("BLOCK_START BlockType=PLAY", 0, undo)
    # The next block starts once the whole table has been sent again.
    sent = REWIND.index("BLOCK_START", REWIND.index("RESET_GAME"))
    # Have the play take one of their cards out of their hand and back, and show it.
    stamp = "D 21:33:26.2002528 GameState.DebugPrintPower() -"
    shown = (
        f"{stamp}     TAG_CHANGE Entity=63 tag=ZONE value=PLAY \n"
        f"{stamp}     SHOW_ENTITY - Updating Entity=63 CardID=X1\n"
        f"{stamp}         tag=ZONE value=HAND\n"
    )
    for folder in ("before", "played", "undone"):
        (tmp_path / folder).mkdir()

    before = _hand(tmp_path / "before", REWIND[:play])
    played = _hand(tmp_path / "played", REWIND[:undo] + shown)
    undone = _hand(tmp_path / "undone", REWIND[:undo] + shown + REWIND[undo:sent])

    assert "From the Depths, returned this turn" in [row.text for row in played.rows]
    assert undone == before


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
    login = tmp_path / f"Hearthstone_{datetime.now():%Y_%m_%d}_09_00_00"
    login.mkdir()
    (login / "Decks.log").write_text("", encoding="utf-8")

    assert ask(deck_left, tmp_path, CARDS) == "No game is being played"

    # Unless Hearthstone had to restart, and the same game carries on.
    later = WIN[: len(WIN) // 2].replace("D 02:", "D 09:")
    (login / "Power.log").write_text(later, encoding="utf-8")

    assert " cards left: " in ask(deck_left, tmp_path, CARDS)


def _filler(megabytes: int) -> str:
    line = "D 02:31:30.0000000 PowerTaskList.DebugPrintPower() - \n"
    return line * (megabytes * 1_000_000 // len(line))


@pytest.mark.parametrize("restarted", [False, True])
def test_a_long_evening_is_not_read_again_for_each_answer(
    tmp_path: Path, restarted: bool
) -> None:
    answer = during(tmp_path, _filler(64) + EARLIER + HALF, deck_left)
    if restarted:
        login = tmp_path / f"Hearthstone_{datetime.now():%Y_%m_%d}_03_00_00"
        login.mkdir()
        (login / "Power.log").write_text(HALF.replace("D 02:", "D 03:"))
    tracemalloc.start()

    assert ask(deck_left, tmp_path, CARDS) == answer

    most_held = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert " cards left: " in answer
    assert most_held < 32_000_000


def test_every_reconnect_is_followed_back_to_the_start(tmp_path: Path) -> None:
    # A reconnect only lists where everything is by now.
    again = WIN[: WIN.index("D 02:27:59.0277891 GameState.DebugPrintPower() - TAG_")]
    again = again.replace("D 02:", "D 03:")
    line = "\nD 03:27:59.0277891 GameState.DebugPrintPower() -         tag="
    now = f"{line}TURN value=10{line}STEP value=MAIN_ACTION"
    again = again.replace("GAME_SEED value=17", f"GAME_SEED value=17{now}")
    # They drew the first before it. The second went back in the mulligan.
    for card in ("ID=36 ", "ID=58 "):
        before, after = again.split(card)
        again = before + card + after.replace("value=DECK", "value=HAND", 1)

    page = _hand(tmp_path, EARLIER + HALF + _filler(5) + again + again)

    assert [row.text for row in page.rows[1:]] == [
        "Held since turn 2",
        "Held since you reconnected, or before",
    ]


def test_the_deck_is_known_after_hearthstone_was_open_for_a_day(tmp_path: Path) -> None:
    yesterday = EARLIER.replace("D 01:", "D 23:")
    log = yesterday + _filler(5) + EARLIER + HALF
    queued = ("I 22:59:00.0000000", "I 02:27:00.0000000")

    answer = during(tmp_path, log, deck_left, "2026_01_02_00_00_00", queued)

    assert " cards left: " in answer


def press(windows: Windows, frame: wx.Frame, hotkey: str) -> None:
    for number, held in windows.held.items():
        if held == hotkey:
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


def test_each_key_is_held_only_where_it_works(
    app: wx.App, monkeypatch: pytest.MonkeyPatch
) -> None:
    windows, frame, said, where = Windows(), wx.Frame(None), [], ["Hearthstone"]
    monkeypatch.setattr("stonereader.prototype.keys._user32", windows)
    keys = [
        Key("deck", "deck", lambda: "3 cards left", is_everywhere=False),
        Key("hand", "hand", lambda: notice("2 cards"), is_everywhere=False),
        Key("broken", "your hero", _broken, is_everywhere=False),
        Key("look up", "look up", lambda: "a card", is_everywhere=True),
    ]
    hotkeys = {"deck": "Control+Shift+L", "hand": "Control+Alt+F11"}
    hotkeys |= {"broken": "Alt+Shift+7", "look up": "Control+Alt+Shift+H"}
    held = Hotkeys(
        frame,
        keys,
        hotkeys,
        said.append,
        lambda _page: False,  # As if Windows refused.
        lambda: where[0] == "Hearthstone",
    )

    held.check()
    press(windows, frame, "Control+Shift+L")
    press(windows, frame, "Control+Alt+F11")
    press(windows, frame, "Alt+Shift+7")
    for number in (0, 0xBFFF):  # No key has these.
        windows.held[number] = "stray"
    press(windows, frame, "stray")
    del windows.held[0], windows.held[0xBFFF]
    where[0] = "Notepad"
    press(windows, frame, "Control+Shift+L")
    held.check()
    press(windows, frame, "Control+Shift+L")
    press(windows, frame, "Control+Alt+Shift+H")

    assert said == [
        "3 cards left",
        "Windows kept StoneReader in the background",
        "Something went wrong with your hero",
        "a card",
    ]
    assert windows.held == {4: "Control+Alt+Shift+H"}
    assert [row.details.splitlines()[1] for row in held.page().rows] == [
        *["It works in Hearthstone."] * 3,
        "It works in every program.",
    ]
    frame.Destroy()


def test_a_key_another_program_has_is_told_once_and_listed(
    app: wx.App, monkeypatch: pytest.MonkeyPatch
) -> None:
    windows = Windows("Control+Shift+L", "Control+Alt+F5", "Alt+Shift+7")
    frame, said, in_game = wx.Frame(None), [], [True]
    monkeypatch.setattr("stonereader.prototype.keys._user32", windows)
    keys = [Key(name, name, str, False) for name in ("deck", "hand", "turn", "hero")]
    chosen = {"deck": "Control+Shift+L", "hand": "Control+Shift+P"}
    chosen |= {"turn": "Control+Alt+F5", "hero": "Alt+Shift+7"}
    show, is_in_game = lambda _page: True, lambda: in_game[0]
    held = Hotkeys(frame, keys, chosen, said.append, show, is_in_game)

    for now in (True, False, True):
        in_game[0] = now
        held.check()
    held.use(chosen | {"hand": "Control+Shift+H"})
    held.check()

    assert said == [
        "Another program has Control Shift L, Control Alt F5 and Alt Shift 7"
    ]
    assert [row.text for row in held.page().rows] == [
        "Control+Shift+L: deck. Another program has this key",
        "Control+Shift+H: hand",
        "Control+Alt+F5: turn. Another program has this key",
        "Alt+Shift+7: hero. Another program has this key",
    ]
    assert windows.held == {2: "Control+Shift+H"}
    # To give it to another, you tried it, and it was free by then.
    held.use(chosen | {"deck": "Control+Shift+H", "hand": "Control+Shift+L"})
    assert [row.text for row in held.page().rows] == [
        "Control+Shift+H: deck",
        "Control+Shift+L: hand",
        "Control+Alt+F5: turn. Another program has this key",
        "Alt+Shift+7: hero. Another program has this key",
    ]
    frame.Destroy()


def test_a_key_for_everywhere_is_taken_once_the_other_program_is_gone(
    app: wx.App, monkeypatch: pytest.MonkeyPatch
) -> None:
    windows, frame, said = Windows("Control+Alt+Shift+H"), wx.Frame(None), []
    monkeypatch.setattr("stonereader.prototype.keys._user32", windows)
    keys = [Key("look up", "look up", str, is_everywhere=True)]
    chosen, show = {"look up": "Control+Alt+Shift+H"}, lambda _page: True
    held = Hotkeys(frame, keys, chosen, said.append, show, lambda: False)

    held.check()
    held.check()
    assert said == ["Another program has Control Alt Shift H"]
    windows.taken = ()
    held.check()

    assert windows.held == {1: "Control+Alt+Shift+H"}
    assert [row.text for row in held.page().rows] == ["Control+Alt+Shift+H: look up"]
    assert len(said) == 1
    frame.Destroy()


def test_a_hotkey_is_tried_without_keeping_it_from_anyone(
    app: wx.App, monkeypatch: pytest.MonkeyPatch
) -> None:
    windows, frame = Windows("Control+Alt+D"), wx.Frame(None)
    monkeypatch.setattr("stonereader.prototype.keys._user32", windows)
    keys = [Key("deck", "deck", str, is_everywhere=False)]
    chosen = {"deck": "Control+Shift+L"}
    held = Hotkeys(frame, keys, chosen, print, lambda _page: True, lambda: True)
    # You left Hearthstone just now, so its keys are still held.
    held.check()

    hotkeys = ("Control+Alt+D", "Control+Alt+E", "Control+Shift+L")
    assert [held.is_free(hotkey) for hotkey in hotkeys] == [False, True, True]

    assert windows.held == {}
    held.use({"deck": "Control+Alt+E"})
    held.check()
    assert windows.held == {1: "Control+Alt+E"}
    frame.Destroy()
