"""Decks as Hearthstone lists them, and looking up cards."""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

from hearthstone.deckstrings import write_deckstring
from hearthstone.enums import FormatType

from stonereader.prototype.cards import Cards
from stonereader.prototype.decks import load_decks
from stonereader.prototype.games import load_results, save_logs
from stonereader.prototype.pages import Page


FIXTURES = Path(__file__).parent / "fixtures" / "prototype"
WIN, REWIND, BATTLEGROUNDS = (
    gzip.decompress((FIXTURES / f"{name}.log.gz").read_bytes()).decode()
    for name in ("ranked_win", "ranked_rewind", "battlegrounds")
)


def card(number: int, name: str, cost: int | None, **more: Any) -> dict[str, Any]:
    costs = {} if cost is None else {"cost": cost}
    kind = {"collectible": True, "type": "SPELL", "cardClass": "MAGE", "set": "CORE"}
    return {"dbfId": number, "id": f"C{number}", "name": name, **kind, **costs, **more}


DATA = [
    card(1, "Jaina", None, type="HERO"),
    card(
        2,
        "Fireball",
        4,
        text="Deal 6 damage.",
        rarity="COMMON",
        flavor="<i>Hot.</i>",
    ),
    card(3, "Frostbolt", 2, text="Deal 3 damage. Freeze it."),
    card(4, "Band Manager", 4, type="MINION", attack=4, health=4),
    card(5, "Ice Block", 3, text="Prevent fatal damage."),
    card(6, "Fireball", 4, text="Deal 6 damage.", set="LEGACY", rarity="FREE"),
    card(7, "Archmage", 7, text="Add a 'Fireball' to your hand."),
    card(8, "Fire Fly", None, collectible=False),
    card(9, "N'Zoth", 3, text="Deal 1 damage.", classes=["ROGUE", "DRUID"]),
    card(10, "Frostbolt", 3, text="Deal 3 damage.", set="CORE_HIDDEN"),
    card(13, "Coin", 0, text="Gain 1 Mana.", classes=["ROGUE", "MAGE", "DRUID"]),
    card(12, "Anti-Décor, E.T.C.", 1),
    card(11, "Dragon", 6, set="BATTLEGROUNDS", isBattlegroundsPoolMinion=True),
    card(14, "Titan", 10, type="HERO", cardClass="NEUTRAL"),
    card(15, "Expanse", 100, cardClass="NEUTRAL"),
    card(16, "Herald", 9, text="Summon a Titan.", cardClass="NEUTRAL"),
    card(17, "Zilliax", 0, hideCost=True, cardClass="NEUTRAL"),
]
CARDS = Cards(DATA)


def deck(name: str, number: int, cards: dict[int, int], owner: int = 0) -> str:
    held = [(5, 1, owner)] if owner else []
    code = write_deckstring([*cards.items()], [1], FormatType.FT_WILD, held)
    lines = f"### {name}", f"# Deck ID: {number}", code
    return "".join(f"I 21:26:00.0000000 {line}\n" for line in lines)


def log_in(logs: Path, day: int, *decks: str, game: str = "") -> None:
    """Log in, maybe play a game, and save what Hearthstone wrote."""
    session = logs / f"Hearthstone_2026_01_{day:02}_21_00_00"
    session.mkdir(parents=True)
    (session / "Decks.log").write_text("".join(decks), encoding="utf-8")
    # Each day's game is another one.
    game = game.replace("GAME_SEED value=", f"GAME_SEED value={day}")
    (session / "Power.log").write_text(game, encoding="utf-8")
    assert save_logs(logs, logs / "saved") == []


def load(logs: Path, cards: Cards = CARDS) -> list[Page]:
    return load_decks(logs / "saved", cards, load_results(logs / "saved", cards))


QUEUED = "I 21:26:00.0000000 Finding Game With Deck:\n"


def test_decks_are_the_latest_ones_with_the_last_played_first(tmp_path: Path) -> None:
    old = deck("Tempo", 7, {2: 2})
    log_in(tmp_path, 1, old, QUEUED + deck("Deleted since", 9, {2: 2}), QUEUED + old)
    log_in(tmp_path, 2, deck("Aggro", 8, {3: 2}), old, deck("Tempo", 7, {3: 1}))

    _all, *decks = load(tmp_path)

    assert [deck.title for deck in decks] == [
        "Tempo, Wild Mage, 0 wins, 0 losses, last played January 1",
        "Aggro, Wild Mage, no games yet",
    ]
    # The deck was edited after that game.
    assert [row.text for row in decks[0].rows] == ["2 mana, 1 card", "Frostbolt"]


def test_a_deck_reads_by_mana_cost(tmp_path: Path) -> None:
    log_in(tmp_path, 1, deck("Tempo", 7, {99: 1, 4: 1, 2: 2, 3: 2}, owner=4))

    [_all, page] = load(tmp_path)

    assert [(row.text, row.heading) for row in page.rows] == [
        ("2 mana, 2 cards", True),
        ("Frostbolt, 2 copies", False),
        ("4 mana, 3 cards", True),
        ("Band Manager, with Ice Block", False),
        ("Fireball, 2 copies", False),
        ("Unknown cost, 1 card", True),
        ("unknown card", False),
    ]
    assert page.rows[3].details == (
        "Band Manager, 4 mana, 4/4, minion.\n"
        "Ice Block, 3 mana, spell. Prevent fatal damage."
    )


def test_a_deck_with_no_cards_yet_says_so(tmp_path: Path) -> None:
    log_in(tmp_path, 1, deck("New", 7, {}))

    [_all, page] = load(tmp_path)

    assert page.title == "New, Wild Mage, no games yet"
    assert [row.text for row in page.rows] == ["This deck has no cards yet"]


def ending(mine: str, theirs: str) -> str:
    return WIN.replace("=WON", "=YOU").replace("=LOST", theirs).replace("=YOU", mine)


def test_a_deck_keeps_its_record_when_edited(tmp_path: Path) -> None:
    old, new = deck("Tempo", 7, {2: 2}), deck("Tempo 2", 7, {3: 2})
    watching = "D 21:26:10.0000000 ================== Begin Spectating 1st player\n"
    log_in(tmp_path, 1, QUEUED + old, game=WIN)
    log_in(tmp_path, 2, QUEUED + deck("Deleted since", 9, {2: 2}), game=WIN)
    log_in(tmp_path, 3, QUEUED + new, game=ending("=LOST", "=WON"))
    log_in(tmp_path, 4, QUEUED + new, game=REWIND)
    log_in(tmp_path, 5, QUEUED + new, game=ending("=TIED", "=TIED"))
    log_in(tmp_path, 6, QUEUED + new, game=WIN[: len(WIN) // 2])
    log_in(tmp_path, 7, QUEUED + new, game=watching + WIN)
    log_in(tmp_path, 8, QUEUED + new, game=BATTLEGROUNDS)
    known = json.loads((FIXTURES / "cards.json").read_text(encoding="utf-8"))

    everything, tempo = load(tmp_path, Cards(DATA + known))

    assert everything.title == "All decks, 3 wins, 1 loss"
    assert [row.text for row in everything.rows] == [
        "Against Death Knight, 2 wins, 1 loss",
        "Against Rogue, 1 win, 0 losses",
    ]
    assert tempo.title == ("Tempo 2, Wild Mage, 2 wins, 1 loss, last played January 8")
    assert [(row.text, row.heading) for row in tempo.rows[2:]] == [
        ("2 wins, 1 loss", True),
        ("Against Death Knight, 1 win, 1 loss", False),
        ("Against Rogue, 1 win, 0 losses", False),
    ]


def found(words: str, *filters: str) -> list[str]:
    return [row.text.partition(",")[0] for row in CARDS.search(words, *filters)]


def test_search_finds_every_word_and_puts_the_named_card_first() -> None:
    assert found("Fireball") == ["Fireball", "Archmage"]
    # "3 mana" is a cost, not any 3, and "mage" isn't in "damage".
    assert found("3 mana") == ["Ice Block", "N'Zoth"]
    assert found("deal damage mage") == ["Fireball", "Frostbolt"]
    assert found("nzoth rogue druid") == ["N'Zoth"]
    assert found("legacy") == ["Fireball"]
    assert found("anti decor etc") == found("anti-décor e.t.c.") == ["Anti-Décor"]
    assert found("gain mana") == ["Coin"]
    assert CARDS.search("coin")[0].details.endswith("\nRogue, Mage and Druid, Core.")
    assert found("frost bolt") == found("Frost-Bolt") == ["Frostbolt"]
    assert found("etc") == found("antidécor") == ["Anti-Décor"]
    assert found("age") == []
    assert found("!!!") == found("-") == []
    assert [row.details for row in CARDS.search("battlegrounds")] == [
        "Dragon, 6 gold, spell.\nBattlegrounds."
    ]


def test_filters_list_the_cheapest_first_and_leave_battlegrounds_out() -> None:
    assert found("", "Mage") == [
        "Coin",
        "Anti-Décor",
        "Frostbolt",
        "Ice Block",
        "Band Manager",
        "Fireball",
        "Archmage",
    ]
    assert found("", "Rogue") == found("", "Druid") == ["Coin", "N'Zoth"]
    assert found("", "Druid", "3 mana") == ["N'Zoth"]
    assert found("", "10 or more mana") == ["Titan", "Expanse"]
    # Zilliax costs what its modules do.
    assert found("", "Neutral") == ["Herald", "Titan", "Expanse", "Zilliax"]
    assert found("", "0 mana") == ["Coin"]


def test_filters_keep_the_order_of_a_search_with_words() -> None:
    assert found("titan", "Neutral") == ["Titan", "Herald"]
    assert found("titan", "9 mana") == ["Herald"]
    assert found("titan", "Mage") == found("!!!", "Mage") == []


def test_a_card_found_has_its_text_first_and_the_rest_in_its_details() -> None:
    [row, _] = CARDS.search("fireball")

    assert row.text == "Fireball, 4 mana, spell. Deal 6 damage."
    assert row.details == (
        "Fireball, 4 mana, spell. Deal 6 damage.\nMage, Core and Legacy, Common and Free.\nHot."
    )
