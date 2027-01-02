"""How the prototype says things: facts as phrases, and lists for the ear."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import replace
from datetime import datetime
from typing import Any

from hearthstone.enums import FormatType

from stonereader.prototype.table import HIDDEN, Fact

FORMATS: dict[int, str] = {
    FormatType.FT_WILD: "Wild",
    FormatType.FT_STANDARD: "Standard",
    FormatType.FT_CLASSIC: "Classic",
    FormatType.FT_TWIST: "Twist",
}


def day(at: datetime) -> str:
    return f"{at:%B} {at.day}"


def count(number: int, noun: str) -> str:
    return f"{number} {noun}{'s' * (number != 1)}"


def tidy(facts: list[Fact]) -> list[Fact]:
    """Tell a card you chose and then took once, by how you took it.

    A chosen card doesn't always reach your hand. Some only go on top of your
    deck, so those stay as "chose".
    """
    kept: list[Fact] = []
    for fact in facts:
        if fact.kind in ("drew", "got", "took") and fact.mine:
            chosen = [f for f in kept if f.kind == "chose" and f.name == fact.name]
            if chosen:
                at = kept.index(chosen[0])
                kept[at] = replace(fact, others=chosen[0].others)
                continue
        kept.append(fact)
    return kept


def hurt(facts: list[Fact], entity: int) -> int:
    """Return all the damage one card or hero took."""
    return sum(f.amount for f in facts if f.kind == "damage" and f.entity == entity)


def phrases(facts: list[Fact], damaged: set[int]) -> list[str]:
    """Say facts in the order they happened, with like ones said together."""
    # A secret goes away last, but it caused the rest.
    facts = sorted(facts, key=lambda fact: fact.kind != "triggered")
    said: dict[tuple[Any, ...], list[Fact]] = {}
    totals: dict[tuple[str, int], int] = Counter()
    for fact in facts:
        if fact.kind in ("damage", "healed", "armor"):
            totals[fact.kind, fact.entity] += fact.amount
    told: set[tuple[str, int]] = set()
    for fact in facts:
        key: tuple[Any, ...]
        if fact.kind in ("damage", "healed", "armor"):
            if (fact.kind, fact.entity) in told or not fact.amount:
                continue
            told.add((fact.kind, fact.entity))
            fact = replace(fact, amount=totals[fact.kind, fact.entity])
            # Armor is said as "you gained", so it can't share a phrase.
            key = (fact.kind, fact.amount, fact.kind == "armor" and fact.mine)
        elif fact.kind in ("chose", "transformed", "mana") or fact.others:
            key = (fact.kind, fact.entity)
        elif fact.kind in ("died", "destroyed", "returned", "shield", "triggered"):
            key = (fact.kind,)
        else:
            key = (fact.kind, fact.mine)
        said.setdefault(key, []).append(fact)
    return [phrase(group, damaged) for group in said.values()]


def phrase(group: list[Fact], damaged: set[int]) -> str:
    first, last = group[0], group[-1]
    you = "you" if first.mine else "opponent"
    names = listed(fact.name for fact in group)
    over = f" over {listed(first.others)}" if first.others else ""
    match first.kind:
        case "damage":
            return f"{first.amount} damage to {targets(group)}"
        case "healed":
            return f"{first.amount} healing to {targets(group)}"
        case "armor":
            return f"{you} gained {first.amount} armor"
        case "died":
            if len(group) > 1 and {fact.entity for fact in group} == damaged:
                return "both died" if len(group) == 2 else f"all {len(group)} died"
            return f"{targets(group)} died"
        case "triggered":
            return f"{targets(group)} triggered"
        case "destroyed":
            verb = "was" if len(group) == 1 else "were"
            return f"{targets(group)} {verb} destroyed"
        case "shield":
            return f"{targets(group)} lost divine shield"
        case "returned":
            return f"{targets(group)} returned to hand"
        case "transformed":
            return f"{whose(first)} became {last.others[0]}"
        case "mana":
            has = "have" if first.mine else "has"
            return f"{you} now {has} {last.amount} mana crystals"
        case "burned":
            return f"{names} burned from {'your' if first.mine else 'enemy'} full hand"
        case "took":
            deck = "your deck" if first.mine else "enemy deck"
            return f"{you} took {names}{over} from {deck}"
        case "put back":
            return f"{names} went into {'your' if first.mine else 'enemy'} deck"
        case "shuffled":
            return f"{names} shuffled into {'your' if first.mine else 'enemy'} deck"
        case "broke":
            return f"{side(first.mine).lower()} {names} broke"
        case "left":
            return f"{targets(group)} left the board"
        case "secret":
            return f"{you} put {names} into play"
        case "hero":
            return f"{you} became {names}"
        case "hero power":
            return f"{'your' if first.mine else 'enemy'} hero power is now {names}"
        case "handed over":
            cards = listed((f.name for f in group), "enemy " if first.mine else "your ")
            return f"{cards} went to {side(first.mine).lower()} hand"
        case "stole":
            return f"{you} took {names}"
        case _:
            return f"{you} {first.kind} {names}{over}"


def side(mine: bool) -> str:
    return "Your" if mine else "Opponent's"


def whose(fact: Fact) -> str:
    if fact.is_hero:
        return "you" if fact.mine else "opponent"
    return owned(fact.name, fact.mine)


def owned(name: str, mine: bool) -> str:
    if name == HIDDEN:
        return "one of your cards" if mine else "a hidden enemy card"
    return f"{'your' if mine else 'enemy'} {name}"


def targets(facts: list[Fact]) -> str:
    """List targets, saying whose each group is once."""
    said = [whose(fact) for fact in facts if fact.is_hero]
    for mine, side in ((False, "enemy"), (True, "your")):
        names = [f.name for f in facts if not f.is_hero and f.mine is mine]
        if names:
            said.append(listed(names, f"{side} "))
    return " and ".join(said)


def listed(names: Iterable[str], side: str = "") -> str:
    """Join names for speech, repeats last: "enemy Ice Block and 2 Wisp".

    ``side`` is said once, before the first name: "2 enemy Wisp".
    """
    counts = Counter(names)
    hidden = counts.pop(HIDDEN, 0)
    said = [name for name, n in counts.items() if n == 1]
    repeats = [(n, name) for name, n in counts.items() if n > 1]
    if said:
        said[0] = side + said[0]
        side = ""
    for n, name in repeats:
        said.append(f"{n} {side}{name}")
        side = ""
    if hidden:
        said.append(HIDDEN if hidden == 1 else f"{hidden} cards")
    if len(said) < 2:
        return "".join(said) or "nothing"
    return f"{', '.join(said[:-1])} and {said[-1]}"


def capital(text: str) -> str:
    return text[:1].upper() + text[1:]
