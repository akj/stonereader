"""Battlegrounds games, read through a real one with the names taken out."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from stonereader.prototype.cards import Cards
from stonereader.prototype.games import load_games, save_logs
from stonereader.prototype.pages import Page

FIXTURES = Path(__file__).parent / "fixtures" / "prototype"
LOG = gzip.decompress((FIXTURES / "battlegrounds.log.gz").read_bytes()).decode()
CARDS = Cards(
    json.loads((FIXTURES / "battlegrounds_cards.json").read_text(encoding="utf-8"))
)


def play(tmp_path: Path, log: str = LOG) -> Page:
    session = tmp_path / "Hearthstone_2026_01_02_00_30_00"
    session.mkdir()
    (session / "Power.log").write_text(log, encoding="utf-8")
    saved = tmp_path / "saved"
    assert save_logs(tmp_path, saved) == []
    [game] = load_games(saved, CARDS)
    return game


def test_a_game_reads_as_shop_plays_and_the_fight_after_them(tmp_path: Path) -> None:
    game = play(tmp_path)

    assert game.title == (
        "2nd place, Trapper Maiev, 13 rounds, Battlegrounds, January 2, 1:42 AM"
    )
    texts = [row.text for row in game.rows]
    # Hearthstone leaves the blocks of this round's first eight plays open.
    start = next(n for n, text in enumerate(texts) if text.startswith("Round 11"))
    assert texts[start : start + 12] == [
        "Round 11, 11 gold, tavern tier 6. You have 11 health, 3rd place",
        "Tavern offers Sewer Rat, Banana Slamma, Dauntless Adventurer, "
        "Graveyard Skulker, Eonar's Favor, Tichondrius and Ashen Corruptor",
        "Sold Imp-erial",
        "Bought Ashen Corruptor",
        "Bought Tichondrius",
        # A demon hits its own hero, and another rewinds the damage.
        "Played Tichondrius: 5 of your minions gained +2/+2, "
        "your Wrath Weaver gained +4/+4, all tavern minions gained +1/+1",
        "Refreshed: Prickly Piper, Methodical Madness, Wrath Weaver, "
        "Ashen Corruptor, Temple Keeper, Maw Caster and Laboratory Assistant. "
        "5 of your minions gained +2/+2, your Wrath Weaver gained +16/+16, "
        "your Tichondrius gained +30/+30",
        "Bought Ashen Corruptor: made a triple, you got Golden Ashen Corruptor",
        "Played Golden Ashen Corruptor: you got Triple Reward, "
        "5 of your minions gained +2/+2, your Wrath Weaver gained +4/+4, "
        "all tavern minions gained +2/+2",
        "Played Triple Reward: you got Forsaken Weaver over "
        "The Shadow of Doubt and Earthsong Shaman",
        "Bought Laboratory Assistant",
        "Refreshed: Patron Gatherer, Redtusk Thornraiser, Loti, Devilsaur Form, "
        "Methodical Madness, Soul Rewinder, Shadowdancer and Void Pup Trainer. "
        "6 of your minions gained +2/+2, your Tichondrius gained +20/+20",
    ]
    assert [[c.name for c in row.cards] for row in game.rows[start : start + 7]] == [
        [],
        [
            "Sewer Rat",
            "Banana Slamma",
            "Dauntless Adventurer",
            "Graveyard Skulker",
            "Eonar's Favor",
            "Tichondrius",
            "Ashen Corruptor",
        ],
        ["Imp-erial"],
        ["Ashen Corruptor"],
        ["Tichondrius"],
        ["Tichondrius"],
        [
            "Prickly Piper",
            "Methodical Madness",
            "Wrath Weaver",
            "Ashen Corruptor",
            "Temple Keeper",
            "Maw Caster",
            "Laboratory Assistant",
        ],
    ]
    assert [c.name for c in game.rows[0].cards] == ["Trapper Maiev"]
    assert [
        row.text for row in game.rows if row.heading and "Round" not in row.text
    ] == [
        "You picked Trapper Maiev over Trade Prince Gallywix, Savior Kael'thas "
        "and Tin-o-Mechano",
        "Beat Tickatus for 2 damage. They have 30 health and 15 armor",
        "Tied with Rock Master Voone",
        "Lost to Tras'tath, Soul Parasite for 3 damage. "
        "You have 30 health and 15 armor",
        "Tied with Zephrys, the Great",
        "Lost to Spriggan Snake Eyes for 10 damage. You have 30 health and 5 armor",
        "Lost to Rock Master Voone for 8 damage. You have 27 health",
        "Lost to Morchie for 7 damage. You have 20 health",
        "Beat Zephrys, the Great for 8 damage. They have 19 health. "
        "You got Golden Hardy Felhound",
        "Lost to Tras'tath, Soul Parasite for 9 damage. You have 11 health",
        "Tied with Rock Master Voone. You got Golden Malchezaar, Prince of Dance",
        "Beat Morchie for 15 damage. They have 1 health",
        "Beat Tras'tath, Soul Parasite for 13 damage. They have no health left",
        "Lost to Spriggan Snake Eyes for 36 damage. You have no health left",
        "2nd place",
    ]


def test_details_hold_the_fight_and_then_the_standings(tmp_path: Path) -> None:
    game = play(tmp_path)
    fight = next(n for n, row in enumerate(game.rows) if row.text.startswith("Beat"))

    assert game.rows[fight].details.split("\n")[1:] == [
        "",
        "Your board: 1 card.",
        "1. Harmless Bonehead, 1/1",
        "Enemy board: 1 card.",
        "1. Risen Rider, 2/1, taunt, reborn",
        "",
        "The fight:",
        "1. Enemy Risen Rider attacked your Harmless Bonehead: 2 damage dealt, "
        "1 taken, both died, you summoned 2 Skeleton, opponent summoned Risen Rider",
        "2. Your Skeleton attacked enemy Risen Rider: 1 damage dealt, 2 taken, "
        "both died",
        "",
        "Left standing:",
        "Your board: 1 card.",
        "1. Skeleton, 1/1",
        "Enemy board: empty.",
        "",
        "Cards:",
        "Harmless Bonehead",
        "Tier 1",
        "1 1",
        "Deathrattle: Summon two 1/1 Skeletons.",
        "Undead",
        "Minion",
        "",
        "Risen Rider",
        "Tier 1",
        "2 1",
        "Taunt Reborn",
        "Undead",
        "Minion",
    ]
    assert game.rows[fight + 1].details.split("\n") == [
        "Round 2, 4 gold, tavern tier 1. You have 30 health and 18 armor, 1st place.",
        "",
        "4 gold left. You have 30 health and 18 armor.",
        "Your board: 1 card.",
        "1. Harmless Bonehead, 1/1",
        "0 cards in hand.",
        "",
        "Leaderboard:",
        "1. Trapper Maiev, you, 30 health and 18 armor, tier 1",
        "2. Zephrys, the Great, 30 health and 17 armor, tier 1",
        "3. Death's Head Blackthorn, 30 health and 16 armor, tier 1",
        "4. Tras'tath, Soul Parasite, 30 health and 15 armor, tier 1",
        "5. Tickatus, 30 health and 15 armor, tier 1",
        "6. Rock Master Voone, 30 health and 13 armor, tier 1",
        "7. Morchie, 30 health and 7 armor, tier 1",
        "8. Spriggan Snake Eyes, 30 health and 6 armor, tier 1",
    ]


@pytest.mark.parametrize(
    ("ending", "result"),
    [
        ("", "Unfinished"),
        (
            "D 01:43:39.0000000 GameState.DebugPrintPower() - "
            "TAG_CHANGE Entity=23 tag=PLAYSTATE value=LOST\n",
            "Left early",
        ),
    ],
)
def test_a_log_that_stops_early_claims_no_outcome(
    ending: str, result: str, tmp_path: Path
) -> None:
    # The minions are done, but the winner's hero hasn't hit the loser yet.
    done = "TAG_CHANGE Entity=GameEntity tag=3534 value=0\n"

    game = play(tmp_path, LOG[: LOG.index(done) + len(done)] + ending)

    assert game.title == (
        f"{result}, last seen in 2nd place, Trapper Maiev, 1 round, "
        "Battlegrounds, January 2, 1:42 AM"
    )
    assert [row.text for row in game.rows[-2:]] == [
        "Fought Tickatus, but the log doesn't say how it ended",
        f"{result}, last seen in 2nd place",
    ]
