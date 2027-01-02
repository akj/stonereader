"""The prototype, read through two real Ranked games with the names taken out."""

from __future__ import annotations

import gzip
import http.client
import io
import json
import re
import shutil
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event, current_thread, main_thread

import pytest
import wx

from stonereader.prototype.cards import Cards, load_cards
from stonereader.prototype.games import load_games, load_results, save_logs
from stonereader.prototype.pages import Page, Row
from stonereader.prototype.window import PageFrame

FIXTURES = Path(__file__).parent / "fixtures" / "prototype"
WIN, REWIND = (
    gzip.decompress((FIXTURES / f"ranked_{name}.log.gz").read_bytes()).decode()
    for name in ("win", "rewind")
)
WATCHING, STOPPED = (
    f"D 21:20:00.0000000 ================== {what} ==================\n"
    for what in ("Begin Spectating 1st player", "End Spectator Mode")
)
# While you watch one player, you can start to watch the other as well.
WATCHING_BOTH = WATCHING.replace("1st", "2nd")


def short(log: str) -> str:
    """Cut a game down to how it starts and ends, which is all a record goes by."""
    start = log.index("\n", log.index("tag=STEP value=MAIN_READY")) + 1
    over = re.search(r".* tag=PLAYSTATE value=(WON|LOST)", log)
    assert over
    return log[:start] + log[over.start() :]


CARDS = Cards(json.loads((FIXTURES / "cards.json").read_text(encoding="utf-8")))
DECKS = """\
I 21:26:00.0000000 Finding Game With Deck:
I 21:26:00.0000000 ### Giants Druid
I 21:26:00.0000000 # Deck ID: 1
I 21:26:00.0000000 AAEB
I 02:26:58.8213425 Finding Game With Deck:
I 02:26:58.8213425 ### Odyn Warrior
I 02:26:58.8213425 # Deck ID: 2
I 02:26:58.8213425 AAEC
"""


def play(
    logs: Path, log: str, decks: str = DECKS, session: str = "2026_01_02_21_00_00"
) -> list[Page]:
    folder = logs / f"Hearthstone_{session}"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "Power.log").write_text(log, encoding="utf-8")
    (folder / "Decks.log").write_text(decks, encoding="utf-8")
    assert save_logs(logs, logs / "saved") == []
    return list(load_games(logs / "saved", CARDS))


def test_games_are_listed_newest_first_with_their_decks(tmp_path: Path) -> None:
    # The session began before midnight, and the second game after it.
    assert [game.title for game in play(tmp_path, REWIND + WIN)] == [
        "Won against Death Knight, Odyn Warrior, 9 turns, Ranked Wild, "
        "January 3, 2:27 AM",
        "Won against Rogue, Giants Druid, 7 turns, Ranked Wild, January 2, 9:26 PM",
    ]


def test_a_game_reads_as_plays_with_what_they_caused(tmp_path: Path) -> None:
    [game] = play(tmp_path, WIN)
    texts = [row.text for row in game.rows]

    assert texts[:3] == [
        "Warrior against Death Knight. You went first. Opening hand: Shield Block, "
        "For Glory! and Sanitize, after replacing For Glory! and Igneous Lavagorger",
        "Enemy Prince Renathal triggered. Opponent has 40 health",
        "Your Chainbreaker Hogger triggered: Odyn, Prime Designate, "
        "Nightmare Lord Xavius, The Ceaseless Expanse, Sir Finley, Sea Guide and "
        "Sphere of Sapience shuffled into your deck",
    ]
    turn = next(
        n for n, text in enumerate(texts) if text.startswith("Opponent's turn 5")
    )
    assert texts[turn : turn + 15] == [
        "Opponent's turn 5, 5 mana. You have 29 health, opponent has 40 health",
        "Opponent played Terror Run",
        "Opponent used Terror Run: opponent summoned 2 Nesting Raptor, enemy minions "
        "are now Scion of Insight 4/2, Chillfallen Baron 4/2 and "
        "Elise the Navigator 5/5",
        "Enemy Nesting Raptor attacked your Nightmare Lord Xavius: "
        "4 damage dealt, 4 taken, both died",
        "Enemy Scion of Insight hit you for 4. You have 25 health",
        "Enemy Chillfallen Baron hit you for 4. You have 21 health",
        "Enemy Elise the Navigator hit you for 5. You have 16 health",
        "Opponent hit you for 2. You have 14 health",
        "Enemy minions are now Scion of Insight 2/2, Chillfallen Baron 2/2, "
        "Elise the Navigator 3/5 and Nesting Raptor 2/1",
        "Your turn 6, 6 mana. You have 14 health, opponent has 40 health",
        "Your Sphere of Sapience triggered: "
        "you chose Quality Assurance over A New Fate",
        "You drew Quality Assurance",
        "You used Armor Up!: you gained 2 armor. You have 14 health and 2 armor",
        "You played Sanitize: you gained 3 armor, 5 damage to enemy "
        "Scion of Insight, Chillfallen Baron, Elise the Navigator and Nesting Raptor, "
        "all 4 died, opponent drew a card, opponent summoned Scion of Insight. "
        "You have 14 health and 5 armor",
        "Opponent's turn 6, 6 mana. You have 14 health and 5 armor, "
        "opponent has 40 health",
    ]
    assert texts[-2:] == [
        "You hit opponent for 100: your Sphere of Sapience broke. "
        "Opponent has no health left",
        "You won",
    ]


def test_each_play_is_about_the_card_that_acted(tmp_path: Path) -> None:
    [game] = play(tmp_path, WIN)
    texts = [row.text for row in game.rows]

    turn = next(
        n for n, text in enumerate(texts) if text.startswith("Opponent's turn 5")
    )
    assert [[c.name for c in row.cards] for row in game.rows[turn : turn + 14]] == [
        [],
        ["Terror Run"],
        ["Terror Run"],
        ["Nesting Raptor"],
        ["Scion of Insight"],
        ["Chillfallen Baron"],
        ["Elise the Navigator"],
        ["Thassarian Arthas"],  # Their hero.
        [],  # A buff ran out.
        [],
        ["Sphere of Sapience"],
        ["Quality Assurance"],  # The turn drew it.
        ["Armor Up!"],
        ["Sanitize"],
    ]


def test_the_coin_is_not_replaced_and_hidden_cards_keep_names(tmp_path: Path) -> None:
    [game] = play(tmp_path, REWIND)
    texts = [row.text for row in game.rows]

    assert texts[0] == (
        "Druid against Rogue. Opponent went first. Opening hand: Jungle Giants, "
        "Murozond, Unbounded, Cursed Disciple, Jerry Rig Carpenter and The Coin, "
        "after replacing Getaway Hogdriver, Mastermind Yogg-Saron and Loatheb"
    )
    # A trade shows the card, then hides it in the deck before the row is told.
    assert "Opponent traded SI:7 Extortion: opponent drew a card" in texts


def test_a_rewind_puts_the_table_back(tmp_path: Path) -> None:
    [game] = play(tmp_path, REWIND)
    texts = [row.text for row in game.rows]

    undone = texts.index("Opponent rewound Blessing of the Bronze, undoing it")
    assert texts[undone - 1] == texts[undone + 1]
    assert texts[undone + 1] == (
        "Opponent used Blessing of the Bronze: opponent got a card"
    )
    tables = [game.rows[row].details.split("\n\n") for row in (undone - 2, undone)]
    assert tables[0][1:3] == tables[1][1:3]


def test_a_chosen_card_says_where_it_went(tmp_path: Path) -> None:
    [game] = play(tmp_path, WIN)
    texts = [row.text for row in game.rows]

    assert (
        "You played Nightmare Lord Xavius: you drew Odyn, Prime Designate over "
        "Sir Finley, Sea Guide and Igneous Lavagorger"
    ) in texts
    # Dredging only puts the card on top of the deck.
    assert (
        "You played Igneous Lavagorger: you chose The Ceaseless Expanse over "
        "Sir Finley, Sea Guide and For Glory!, you gained 100 armor. "
        "You have 13 health and 100 armor"
    ) in texts


def test_a_trap_that_hurts_the_attacker_is_told(tmp_path: Path) -> None:
    hit = re.search(r"(D \S+ \S+ - +)META_DATA - Meta=DAMAGE Data=2 .*\n", WIN)
    assert hit is not None
    trap = f"{hit[1]}META_DATA - Meta=DAMAGE Data=1 InfoCount=1\n"
    trap += f"{hit[1]}            Info[0] = 38\n"

    [game] = play(tmp_path, WIN[: hit.start()] + trap + WIN[hit.start() :])

    assert (
        "Enemy Scion of Insight hit you for 2: 1 damage to enemy Scion of Insight. "
        "You have 30 health and 3 armor"
    ) in [row.text for row in game.rows]


def test_details_give_the_card_then_the_table_as_it_stood(tmp_path: Path) -> None:
    [game] = play(tmp_path, WIN)
    row = next(row for row in game.rows if row.text.startswith("You played Sanitize"))

    assert row.details.split("\n")[1:] == [
        "Sanitize",
        "4 mana",
        "Forged Gain 3 Armor, then deal damage equal to your Armor to all minions.",
        "Spell",
        "Common",
        "Titans",
        "",
        "You have 14 health and 5 armor.",
        "0 of 6 mana left.",
        "Weapon: Sphere of Sapience, 0/2.",
        "Your board: empty.",
        "8 cards in hand, 22 in deck.",
        "1. Chainbreaker Hogger",
        "2. Sphere of Sapience",
        "3. Igneous Lavagorger",
        "4. Forge of Souls",
        "5. Unleash the Crocolisks",
        "6. All You Can Eat",
        "7. Odyn, Prime Designate",
        "8. Quality Assurance",
        "",
        "Opponent has 40 health.",
        "Opponent's board: 2 cards.",
        "1. Scion of Insight, 2/1, damaged from 2",
        "2. Terror Run, location, 1 use left",
        "10 cards in hand, 29 in deck.",
        "",
        "Other cards here:",
        "Scion of Insight",
        "2 mana",
        "2 2",
        "Battlecry: Discover a Blood, Frost or Unholy card. Gain Lifesteal, Reborn "
        "or Rush based on your choice.",
        "Minion",
        "Rare",
        "Black Empire",
        "",
        "Chillfallen Baron",
        "3 mana",
        "2 2",
        "Battlecry and Deathrattle: Draw a card.",
        "Undead and Draenei",
        "Minion",
        "Common",
        "Core",
        "",
        "Elise the Navigator",
        "4 mana",
        "3 5",
        "Battlecry: If your deck started with 10 cards of different Costs, craft a "
        "custom location.",
        "Minion",
        "Legendary",
        "Lost City",
        "",
        "Nesting Raptor",
        "1 mana",
        "2 1",
        "Rush",
        "Beast",
        "Minion",
        "Lost City",
    ]


def test_keywords_newer_than_hslog_lose_nothing(tmp_path: Path) -> None:
    newer = re.sub(r"TriggerKeyword=\w+", "TriggerKeyword=NEXT_EXPANSION", WIN)

    [game] = play(tmp_path / "newer", newer)

    assert "Your Chainbreaker Hogger triggered" in game.rows[2].text
    assert game.rows == play(tmp_path / "known", WIN)[0].rows


def test_a_reconnect_continues_the_same_game(tmp_path: Path) -> None:
    opening = WIN[: WIN.index("BLOCK_START BlockType=PLAY")].rpartition("\n")[0]

    [game] = play(tmp_path, f"{opening}\n{WIN}")

    texts = [row.text for row in game.rows]
    assert game.title.startswith("Won against Death Knight")
    assert texts.count("Reconnected") == 1
    assert texts[-1] == "You won"


def test_a_reconnect_after_a_restart_continues_the_same_game(tmp_path: Path) -> None:
    opening = WIN[: WIN.index("BLOCK_START BlockType=PLAY")].rpartition("\n")[0]

    play(tmp_path, opening)
    later = WIN.replace("D 02:", "D 03:")
    [game] = play(tmp_path, later, decks="", session="2026_01_03_03_27_30")

    assert game.title == (
        "Won against Death Knight, Odyn Warrior, 9 turns, Ranked Wild, "
        "January 3, 2:27 AM"
    )


def test_a_game_you_only_watched_is_marked(tmp_path: Path) -> None:
    played, watched = play(tmp_path, f"{WATCHING}{REWIND}{STOPPED}{WIN}")

    assert played.title.startswith("Won against Death Knight, Odyn Warrior, ")
    # The deck you queued with before isn't the one you watched.
    assert watched.title == (
        "Watched, Won against Rogue, Druid, 7 turns, Ranked Wild, January 2, 9:26 PM"
    )


def test_a_watched_game_is_marked_even_if_it_was_saved_without_that(
    tmp_path: Path,
) -> None:
    # StoneReader used to save the same lines, but not the ones about watching.
    [_, before] = play(tmp_path, REWIND + WIN)

    [_, now] = play(tmp_path, f"{WATCHING}{REWIND}{STOPPED}{WIN}")

    assert before.title.startswith("Won against Rogue, Giants Druid")
    assert now.title.startswith("Watched, Won against Rogue, Druid")
    assert now.rows == before.rows


def test_a_game_known_to_be_watched_only_after_a_restart_is_marked(
    tmp_path: Path,
) -> None:
    opening = WIN[: WIN.index("BLOCK_START BlockType=PLAY")].rpartition("\n")[0]

    play(tmp_path, opening)
    later = WATCHING + WIN.replace("D 02:", "D 03:")
    [game] = play(tmp_path, later, decks="", session="2026_01_03_03_27_30")

    assert game.title.startswith("Watched, Won against Death Knight, Warrior, ")
    results, _watched = load_results(tmp_path / "saved", CARDS)
    assert results == []


def test_a_game_outlives_hearthstones_log_of_it(tmp_path: Path) -> None:
    games = play(tmp_path, REWIND + WIN)
    shutil.rmtree(tmp_path / "Hearthstone_2026_01_02_21_00_00")

    assert save_logs(tmp_path, tmp_path / "saved") == []
    assert list(load_games(tmp_path / "saved", CARDS)) == games


def test_a_game_can_be_saved_while_another_thread_reads_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    play(tmp_path, WIN[: len(WIN) // 2])
    [session] = tmp_path.glob("Hearthstone_*")
    (session / "Power.log").write_text(WIN, encoding="utf-8")
    reading, games = Event(), []
    read, compress = Path.read_bytes, gzip.compress

    def slowly(path: Path) -> bytes:
        if current_thread() is main_thread():
            return read(path)
        with path.open("rb") as file:
            reading.set()
            time.sleep(0.3)
            return file.read()

    def start_reading(log: bytes, compresslevel: int) -> bytes:
        # Saving has read the copy by now, and is about to replace it.
        games.append(another.submit(list, load_games(tmp_path / "saved", CARDS)))
        reading.wait(10)
        return compress(log, compresslevel)

    monkeypatch.setattr(Path, "read_bytes", slowly)
    monkeypatch.setattr(gzip, "compress", start_reading)
    with ThreadPoolExecutor(1) as another:
        assert save_logs(tmp_path, tmp_path / "saved") == []
        assert [len(each.result()) for each in games] == [1]


def test_a_game_saved_too_early_is_saved_again(tmp_path: Path) -> None:
    [playing] = play(tmp_path, WIN[: len(WIN) // 2])
    [played] = play(tmp_path, WIN)

    assert playing.title.startswith("Unfinished against Death Knight")
    assert played.title.startswith("Won against Death Knight")


def test_a_log_that_lost_games_leaves_the_saved_ones_and_says_so(
    tmp_path: Path,
) -> None:
    games = play(tmp_path, REWIND + WIN)
    log = tmp_path / "Hearthstone_2026_01_02_21_00_00" / "Power.log"
    # It has grown past the copy since.
    log.write_text(WIN + WIN + WIN, encoding="utf-8")

    [problem] = save_logs(tmp_path, tmp_path / "saved")

    assert problem.title == (
        "StoneReader could not save Hearthstone_2026_01_02_21_00_00: "
        "Hearthstone's Power.log no longer has all that was saved"
    )
    assert list(load_games(tmp_path / "saved", CARDS)) == games


def test_a_damaged_copy_is_mended_while_hearthstone_has_the_log(
    tmp_path: Path,
) -> None:
    games = play(tmp_path, WIN)
    session = "Hearthstone_2026_01_02_21_00_00"
    copy = tmp_path / "saved" / session / "Power.log.gz"
    damaged = copy.read_bytes()[:1000]
    copy.write_bytes(damaged)
    [broken] = load_games(tmp_path / "saved", CARDS)

    assert broken.title == "Unreadable game, January 2, 9:00 PM"
    assert play(tmp_path, WIN) == games
    # Some of it might still be rescued, if the log had less.
    assert [p.read_bytes() for p in copy.parent.glob("*.damaged")] == [damaged]


def test_logs_that_cannot_be_opened_say_so(tmp_path: Path) -> None:
    in_the_way = tmp_path / "Logs"
    in_the_way.write_text("not a folder", encoding="utf-8")

    [problem] = save_logs(in_the_way, tmp_path / "saved")

    assert problem.title.startswith("StoneReader could not look for new games: ")


def test_a_damaged_game_does_not_hide_older_ones(tmp_path: Path) -> None:
    # Cut off as the mulligan is dealt, with both names and one of its cards gone.
    dealt = WIN[: WIN.index("  Entities[3]=")].rpartition("\n")[0]
    damaged = re.sub(r".*(PlayerName=|FULL_ENTITY .*ID=58 ).*\n", "", dealt)

    games = play(tmp_path, f"{REWIND}{damaged}\n")

    assert len(games) == 2
    assert games[1].title.startswith("Won against Rogue, Giants Druid")


def test_a_game_that_lost_whose_cards_are_whose_is_unreadable(tmp_path: Path) -> None:
    # Its first face-up card has lost the line that says whose it is.
    shown = WIN.index("SHOW_ENTITY - Updating Entity=")
    owner = re.compile(r".* tag=CONTROLLER .*\n")
    lost = WIN[:shown].replace("GAME_SEED value=17", "GAME_SEED value=18")
    damaged = owner.sub("", lost) + owner.sub("", WIN[shown:], count=1)

    titles = [game.title for game in play(tmp_path, REWIND + damaged)]
    results, _watched = load_results(tmp_path / "saved", CARDS)

    assert titles[0] == "Unreadable game, January 3, 2:27 AM"
    assert titles[1].startswith("Won against Rogue")
    assert [result.against for result in results] == ["Rogue"]


def test_a_game_cut_short_stays_apart_from_the_next(tmp_path: Path) -> None:
    start = WIN.partition("\n")[0].replace("D 02:27:", "D 02:20:")

    [won, _cut_short] = play(tmp_path, f"{start}\n{WIN}")

    assert won.title.endswith("January 3, 2:27 AM")


class _Response(io.BytesIO):
    headers: dict[str, str] = {}


@pytest.mark.parametrize(
    "answer", [http.client.IncompleteRead(b""), _Response(b'[{"id": "cut o')]
)
def test_old_card_names_survive_a_failed_download(
    answer: Exception | _Response, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "cards.json"
    cache.write_text('[{"id": "A", "name": "Wisp"}]', encoding="utf-8")
    monkeypatch.setattr(time, "time", lambda: cache.stat().st_mtime + 1_000_000)

    def urlopen(*_args: object, **_kwargs: object) -> _Response:
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)

    assert load_cards(cache).name("A") == "Wisp"


def test_a_card_file_in_use_is_not_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "cards.json"
    cache.write_text('[{"id": "A", "name": "Wisp"}]', encoding="utf-8")
    monkeypatch.setattr(time, "time", lambda: cache.stat().st_mtime + 1_000_000)
    monkeypatch.setattr(
        urllib.request, "urlopen", lambda *_args, **_kwargs: _Response(b"[]")
    )

    def in_use(_path: Path) -> bytes:
        raise PermissionError

    with monkeypatch.context() as context:
        context.setattr(Path, "read_bytes", in_use)
        load_cards(cache)

    assert load_cards(cache).name("A") == "Wisp"


def test_cards_dropped_from_the_data_keep_their_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "cards.json"
    cache.write_text(
        '[{"id": "A", "name": "Wisp"}, {"id": "B", "name": "Before"},'
        ' {"id": "C", "name": "Dropped"}]',
        encoding="utf-8",
    )
    monkeypatch.setattr(time, "time", lambda: cache.stat().st_mtime + 1_000_000)
    # A damaged card isn't worth losing the one you have for.
    new = b'[{"id": "B", "name": "After"}, {"id": "A"}]'
    answer = _Response(new)
    monkeypatch.setattr(urllib.request, "urlopen", lambda *_args, **_kwargs: answer)

    cards = load_cards(cache)

    assert [cards.name(card_id) for card_id in "ABC"] == ["Wisp", "After", "Dropped"]


def test_a_damaged_card_is_only_one_unknown_card(tmp_path: Path) -> None:
    path = tmp_path / "cards.json"
    whole = {"id": "A", "name": "Fireball", "cost": 4, "set": "CORE"}
    damaged = [
        {**whole, "id": "B", "text": None, "collectible": True},
        {**whole, "id": "C", "cost": "4", "collectible": True},
        {**whole, "id": "D", "cost": -12, "collectible": True},
        {**whole, "id": "E", "races": [None], "collectible": True},
        {**whole, "id": "F", "classes": [{}], "collectible": True},
        {**whole, "id": "G", "dbfId": []},
        {**whole, "id": "I", "armor": True},
        {**whole, "id": "J", "runeCost": {"frost": None}},
        {**whole, "id": "", "collectible": True},
        {"name": "H"},
        "H",
    ]
    path.write_text(json.dumps([whole, *damaged]), encoding="utf-8")

    cards = load_cards(path)

    assert cards.name("A") == "Fireball"
    assert {cards.name(card_id) for card_id in "BCDEFGHIJ"} == {"unknown card"}


def test_page_keys_move_by_turn_and_details_follow() -> None:
    app = wx.App()
    rows = [
        Row("Your turn 1", "turn one", heading=True),
        Row("You played Wisp", "a wisp"),
        Row("Opponent's turn 1", "turn two", heading=True),
    ]
    frame = PageFrame(None, Page("A game", rows), "&Plays")

    def press(key: int) -> str:
        event = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
        event.SetKeyCode(key)
        frame.rows.list.GetEventHandler().ProcessEvent(event)
        return frame.rows.details.GetValue()

    try:
        assert frame.rows.details.GetValue() == "turn one"
        assert press(wx.WXK_PAGEDOWN) == "turn two"
        assert press(wx.WXK_PAGEDOWN) == "turn two"
        assert press(wx.WXK_PAGEUP) == "turn one"
    finally:
        frame.Destroy()
        app.Destroy()
