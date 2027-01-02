"""Decks as Hearthstone lists them, and looking up cards."""

from __future__ import annotations

import gzip
import json
import sqlite3
from base64 import b64encode
from datetime import datetime
from pathlib import Path
from time import process_time
from typing import Any

import pytest
from hearthstone.deckstrings import write_deckstring
from hearthstone.enums import FormatType

from stonereader.prototype.cards import Cards
from stonereader.prototype.decks import copied_page, load_decks, load_kept
from stonereader.prototype.games import Result, save_logs
from stonereader.prototype.kept import Kept, find_deck
from stonereader.prototype.logs import Deck
from stonereader.prototype.pages import Page, Row
from stonereader.prototype.records import Records, record
from stonereader.prototype.replays import Replays
from tests.test_prototype import short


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
    """Return the page for all decks, then one for each."""
    records = Records(logs / "saved", cards, Replays(logs))
    return [records.all_decks(), *load_decks(logs / "saved", cards, records)]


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
    assert [[c.name for c in row.cards] for row in page.rows] == [
        [],
        ["Frostbolt"],
        [],
        ["Band Manager", "Ice Block"],
        ["Fireball"],
        [],
        [],
    ]
    assert page.rows[3].details == (
        "Band Manager\n4 mana\n4 4\nMinion\n1 copy\nCore\n\n"
        "Ice Block\n3 mana\nPrevent fatal damage.\nSpell\nCore"
    )


def test_a_deck_with_no_cards_yet_says_so(tmp_path: Path) -> None:
    log_in(tmp_path, 1, deck("New", 7, {}))

    [_all, page] = load(tmp_path)

    assert page.title == "New, Wild Mage, no games yet"
    assert [row.text for row in page.rows] == ["This deck has no cards yet"]


def ending(mine: str, theirs: str) -> str:
    return WIN.replace("=WON", "=YOU").replace("=LOST", theirs).replace("=YOU", mine)


def behind(row: Row) -> list[str]:
    """Return who won each game a record counts, against whom, and when."""
    assert row.games
    titles = [page.title.split(", ") for page in row.games()]
    return [f"{title[0]}, {title[-2]}" for title in titles]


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

    assert everything.title == "All decks, 3 wins, 1 loss, 75 percent"
    assert [row.text for row in everything.rows] == [
        "3 wins, 1 loss, 75 percent",
        "Against Death Knight, 2 wins, 1 loss, 67 percent",
        "Against Rogue, 1 win, 0 losses, 100 percent",
    ]
    assert tempo.title == (
        "Tempo 2, Wild Mage, 2 wins, 1 loss, 67 percent, last played January 8"
    )
    assert [(row.text, row.heading) for row in tempo.rows[2:]] == [
        ("2 wins, 1 loss, 67 percent", True),
        ("Against Death Knight, 1 win, 1 loss, 50 percent", False),
        ("Against Rogue, 1 win, 0 losses, 100 percent", False),
    ]
    # Each opens exactly the games it counts. All but one began after midnight.
    lost, rogue = "Lost against Death Knight, January 4", "Won against Rogue, January 4"
    first, deleted = (f"Won against Death Knight, January {day}" for day in (2, 3))
    assert [row.games for row in tempo.rows[:2]] == [None, None]
    assert [behind(row) for row in tempo.rows[2:]] == [
        [rogue, lost, first],
        [lost, first],
        [rogue],
    ]
    assert [behind(row) for row in everything.rows] == [
        [rogue, lost, deleted, first],
        [lost, deleted, first],
        [rogue],
    ]


def test_more_than_20_games_also_say_how_the_last_20_went(tmp_path: Path) -> None:
    tempo = QUEUED + deck("Tempo", 7, {2: 2})
    won, lost = short(WIN), short(ending("=LOST", "=WON"))
    known = Cards(DATA + json.loads((FIXTURES / "cards.json").read_text("utf-8")))
    for day in range(1, 21):
        log_in(tmp_path, day, tempo, game=lost if day < 9 else won)

    whole = "12 wins, 8 losses, 60 percent"
    against = f"Against Death Knight, {whole}"
    everything, page = load(tmp_path, known)
    assert [row.text for row in everything.rows] == [whole, against]
    assert [row.text for row in page.rows[2:]] == [whole, against]

    log_in(tmp_path, 21, tempo, game=won)

    everything, page = load(tmp_path, known)
    rows = [
        "13 wins, 8 losses, 62 percent",
        "Last 20 games, 13 wins, 7 losses, 65 percent",
        "Against Death Knight, 13 wins, 8 losses, 62 percent",
    ]
    assert [row.text for row in everything.rows] == rows
    assert [row.text for row in page.rows[2:]] == rows
    assert [behind(row)[-1] for row in everything.rows] == [
        "Lost against Death Knight, January 2",
        "Lost against Death Knight, January 3",
        "Lost against Death Knight, January 2",
    ]


@pytest.mark.parametrize(
    ("wins", "losses", "says"),
    [
        (199, 1, "199 wins, 1 loss, 99 percent"),
        (1, 299, "1 win, 299 losses, 1 percent"),
        (1, 7, "1 win, 7 losses, 13 percent"),
    ],
)
def test_only_all_or_none_is_100_or_0_percent(
    wins: int, losses: int, says: str
) -> None:
    results = [
        Result("", datetime(2026, 1, 1), "7", "Mage", won)
        for won in [True] * wins + [False] * losses
    ]

    assert record(results) == says


def found(words: str, *filters: str) -> list[str]:
    return [row.text.partition(",")[0] for row in CARDS.search(words, *filters)]


CODE = write_deckstring([(2, 2), (99, 1)], [1], FormatType.FT_WILD)
# What Hearthstone puts on the clipboard.
SHARED = f"""### Burn Mage
# Class: Mage
# Format: Wild
#
# 2x (4) Fireball
#
{CODE}
#
# To use this deck, copy it to your clipboard and create a new deck in Hearthstone
"""


def kept(folder: Path) -> list[str]:
    return [page.title for page in load_kept(Kept(folder), CARDS)]


def copied(text: str) -> Deck:
    deck = find_deck(text)
    assert deck
    return deck


def test_a_deck_you_keep_stays_until_you_remove_it(tmp_path: Path) -> None:
    deck = Kept(tmp_path).add(copied(SHARED))
    Kept(tmp_path).add(copied(f"Try this one: {CODE}!"))  # The same deck again.

    [page] = load_kept(Kept(tmp_path), CARDS)
    assert page.title == "Burn Mage, Wild Mage, kept in StoneReader"
    assert [row.text for row in page.rows] == [
        "4 mana, 2 cards",
        "Fireball, 2 copies",
        "Unknown cost, 1 card",
        "unknown card",
    ]

    Kept(tmp_path).remove(deck)
    assert kept(tmp_path) == []


def test_a_copied_deck_says_whether_its_kept_and_looking_keeps_nothing(
    tmp_path: Path,
) -> None:
    deck = copied(SHARED)

    page = copied_page(deck, Kept(tmp_path), CARDS)
    assert (page.title, page.is_kept) == ("Burn Mage, Wild Mage, not kept", False)
    assert [*tmp_path.iterdir()] == []

    # By the name you kept it under, whatever it's called where you copied it.
    Kept(tmp_path).add(deck)
    page = copied_page(copied(f"### Other\n{CODE}"), Kept(tmp_path), CARDS)
    title = "Burn Mage, Wild Mage, kept in StoneReader"
    assert (page.title, page.is_kept) == (title, True)

    # With the kept ones damaged, nobody knows, but you can look at this one.
    (tmp_path / "decks.json").write_text("damaged")
    page = copied_page(deck, Kept(tmp_path), CARDS)
    title = "Burn Mage, Wild Mage, couldn't check if it's kept"
    assert (page.title, page.is_kept) == (title, False)


def test_a_code_without_a_name_is_named_for_when_you_copied_it() -> None:
    name = copied(f"###\r\n  {CODE}\r\n").name
    assert name == f"Copied {datetime.now():%B} {datetime.now().day}"


def test_only_the_heading_just_above_a_code_names_the_deck() -> None:
    text = f"### My guide\r\n### Burn Mage \r\n# Class\r\n{CODE}\r\n### How to play"

    assert copied(text).name == "Burn Mage"
    assert copied(f"{CODE}\n### How to play").name.startswith("Copied ")


# It says that it has 12 million heroes, and then lists them.
ENDLESS = b64encode(b"\0\1\1\x80\xb6\xdc\5" + b"\1" * 12_000_000).decode()


@pytest.mark.parametrize(
    "text",
    [f"### a{' ' * 20_000}b\n{CODE}", "AAEB " * 1_000_000, ENDLESS],
    ids=["spaces in a name", "a million false codes", "an endless code"],
)
def test_a_deck_is_looked_for_in_no_time_whatever_you_copied(text: str) -> None:
    start = process_time()

    find_deck(text)

    assert process_time() - start < 0.5


def test_a_code_is_the_same_however_many_equals_signs_it_ends_in(
    tmp_path: Path,
) -> None:
    assert CODE.endswith("A=")
    # One was kept before this was known.
    saved = json.dumps([{"name": "Burn Mage", "code": f"{CODE}="}])
    (tmp_path / "decks.json").write_text(saved)

    for code in (CODE, CODE[:-1], f"{CODE}=="):
        assert Kept(tmp_path).add(copied(code)).name == "Burn Mage"

    assert len(kept(tmp_path)) == 1


def test_a_kept_deck_that_cant_be_read_says_its_kept(tmp_path: Path) -> None:
    (tmp_path / "decks.json").write_text('[{"name": "Odd", "code": "AAEB"}]')

    assert kept(tmp_path) == ["Odd, unreadable, kept in StoneReader"]


NO_CARDS = write_deckstring([], [1], FormatType.FT_WILD)


@pytest.mark.parametrize("text", ["AAEhello", CODE[:-8], SHARED[:20], NO_CARDS])
def test_a_text_without_a_whole_code_has_no_deck(text: str) -> None:
    assert find_deck(text) is None


def test_the_old_apps_decks_come_along_and_its_database_stays(tmp_path: Path) -> None:
    path = tmp_path / "stonereader.db"
    database = sqlite3.connect(path)
    database.execute("CREATE TABLE decks (id INTEGER, name TEXT, deckstring TEXT)")
    database.executemany(
        "INSERT INTO decks VALUES (?, ?, ?)", [(1, "Same", CODE), (2, "Same", CODE)]
    )
    database.commit()
    database.close()
    before = path.read_bytes()

    [old, _same] = Kept(tmp_path).decks()
    Kept(tmp_path).remove(old)

    assert kept(tmp_path) == ["Same, Wild Mage, kept in StoneReader"]
    assert path.read_bytes() == before


def test_an_old_database_without_decks_keeps_none_away(tmp_path: Path) -> None:
    sqlite3.connect(tmp_path / "stonereader.db").close()

    Kept(tmp_path).add(copied(SHARED))
    assert kept(tmp_path) == ["Burn Mage, Wild Mage, kept in StoneReader"]


@pytest.mark.parametrize("damaged", ["[{", "{}", '[{"name": null, "code": "A"}]'])
def test_a_damaged_list_of_kept_decks_says_so_and_is_left_alone(
    tmp_path: Path, damaged: str
) -> None:
    (tmp_path / "decks.json").write_text(damaged, encoding="utf-8")

    [title] = kept(tmp_path)
    with pytest.raises(ValueError):
        Kept(tmp_path).add(copied(CODE))

    assert title.startswith("StoneReader could not read the decks it keeps: ")
    assert (tmp_path / "decks.json").read_text(encoding="utf-8") == damaged


def test_search_finds_every_word_and_puts_the_named_card_first() -> None:
    assert found("Fireball") == ["Fireball", "Archmage"]
    # "3 mana" is a cost, not any 3, and "mage" isn't in "damage".
    assert found("3 mana") == ["Ice Block", "N'Zoth"]
    assert found("deal damage mage") == ["Fireball", "Frostbolt"]
    assert found("nzoth rogue druid") == ["N'Zoth"]
    assert found("legacy") == ["Fireball"]
    assert found("anti decor etc") == found("anti-décor e.t.c.") == ["Anti-Décor"]
    assert found("gain mana") == ["Coin"]
    assert CARDS.search("coin")[0].details.endswith("\nCore\nRogue, Mage and Druid")
    assert found("frost bolt") == found("Frost-Bolt") == ["Frostbolt"]
    assert found("etc") == found("antidécor") == ["Anti-Décor"]
    assert found("age") == []
    assert found("!!!") == found("-") == []
    assert [row.details for row in CARDS.search("battlegrounds")] == [
        "Dragon\n6 gold\nSpell\nBattlegrounds"
    ]


def test_a_text_names_a_card_only_as_a_whole_however_its_spelled() -> None:
    assert CARDS.named("\u201cFIREBALL\u201d\r\n") == "Fireball"
    assert CARDS.named(" n\u2019zoth ") == "N'Zoth"
    assert CARDS.named("anti decor etc") == "Anti-D\u00e9cor, E.T.C."
    assert CARDS.named("- Fire - Ball") == "Fireball"
    # Part of a name, a text with a name in it, a token, nothing at all, and what's too
    # long to be a name.
    for text in (
        "Fire",
        "Cast Fireball",
        "Fire Fly",
        "",
        "!!!",
        f"Fireball{'-' * 500}",
    ):
        assert CARDS.named(text) == ""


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


# Each kind of card, as a player hears it in Hearthstone Access. Nobody has
# published the order, so this is the only record of it.
HEARD = [
    (
        card(21, "Grimewalker", 3, type="MINION", attack=2, health=4, text="Give it.")
        | {"races": ["MECHANICAL"], "rarity": "COMMON", "set": "TITANS"}
        | {"runeCost": {"blood": 0, "frost": 0, "unholy": 1}},
        "Grimewalker|3 mana|1 Unholy|2 4|Give it.|Mech|Minion|Common|2 copies|Titans",
    ),
    (
        card(22, "Soulcage", 4, text="Spend 5.", spellSchool="SHADOW", rarity="RARE")
        | {"runeCost": {"blood": 0, "frost": 0, "unholy": 1}, "set": "TITANS"},
        "Soulcage|4 mana|1 Unholy|Spend 5.|Shadow|Spell|Rare|2 copies|Titans",
    ),
    (
        card(23, "Sphere", 1, type="WEAPON", attack=0, durability=4, text="Look.")
        | {"rarity": "LEGENDARY", "set": "SCHOLOMANCE"},
        "Sphere|1 mana|0 4|Look.|Weapon|Legendary|2 copies|Scholomance",
    ),
    (
        card(24, "Hold", 1, type="LOCATION", health=2, text="Your next.")
        | {"rarity": "EPIC", "set": "WONDERS"},
        "Hold|1 mana|2 durability|Your next.|Location|Epic|2 copies|Caverns",
    ),
    (
        card(25, "Reno", 8, type="HERO", health=30, armor=5, text="Battlecry.")
        | {"rarity": "LEGENDARY", "set": "WILD_WEST", "heroPowerDbfId": 26},
        "Reno|8 mana|Hero|5 armor|Battlecry.|Hero Power. Handcannon|2 mana|Shoot!|"
        "Legendary|2 copies|Badlands",
    ),
]
# A Battlegrounds minion can have a rarity from its other game.
HEARD += [
    (
        card(27, "Warleader", 3, type="MINION", attack=3, health=3, text="Your other.")
        | {"races": ["MURLOC"], "rarity": "EPIC", "set": "BATTLEGROUNDS"}
        | {"techLevel": 2},
        "Warleader|Tier 2|3 3|Your other.|Murloc|Minion",
    )
]
HANDCANNON = card(26, "Handcannon", 2, type="HERO_POWER", text="Shoot!")


@pytest.mark.parametrize(("known", "heard"), HEARD)
def test_a_card_reads_line_by_line_as_in_hearthstone_access(
    known: dict[str, Any], heard: str
) -> None:
    cards = Cards([known, HANDCANNON])

    copies = 2 if "copies" in heard else 0
    assert cards.details(known["id"], {}, copies).split("\n") == heard.split("|")


def test_a_card_found_has_its_text_first_and_the_rest_in_its_details() -> None:
    [row, _] = CARDS.search("fireball")

    assert row.text == "Fireball, 4 mana, spell. Deal 6 damage."
    assert row.details == (
        "Fireball\n4 mana\nDeal 6 damage.\nSpell\n"
        "Common and Free\nCore and Legacy\nMage\nHot."
    )
