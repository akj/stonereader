"""Answers what Hearthstone Access doesn't tell you during a game.

Each answer reads the current game's log again from its start. That takes a
moment, and nothing has to be kept in step with the game.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from hearthstone import deckstrings
from hearthstone.enums import BlockType, GameTag, State, Zone
from hslog import packets

from stonereader.prototype.cards import Cards
from stonereader.prototype.games import BATTLEGROUNDS, me
from stonereader.prototype.logs import Deck, GameLog, current
from stonereader.prototype.story import revealed
from stonereader.prototype.table import HIDDEN, Table, entity_id, walk
from stonereader.prototype.wording import count

_NO_GAME = "No game is being played"
_SECRET = "hidden secret"
_PLURALS = {HIDDEN: "cards", _SECRET: "hidden secrets"}


@dataclass
class LiveGame:
    """The table as it stands, and what the table forgets."""

    deck: Deck | None
    table: Table
    # Each card your deck started with, and its id once you've seen it.
    started: dict[int, str] = field(default_factory=dict)
    # What each of the opponent's cards was when they last showed it to you.
    shown: dict[int, str] = field(default_factory=dict)
    # Each card the opponent played from hand, and its id if it was shown.
    played: list[tuple[int, str]] = field(default_factory=list)


def ask(question: Callable[[LiveGame], str], logs_dir: Path, cards: Cards) -> str:
    """Answer a question about the game being played."""
    log = current(logs_dir)
    if log is None:
        return _NO_GAME
    if not log.trees:
        return "Hearthstone's log can't be read right now"
    game = follow(log, cards)
    if game.table.game.tag(GameTag.STATE) == State.COMPLETE:
        return _NO_GAME
    if log.game_type in BATTLEGROUNDS:
        return "This key isn't for Battlegrounds"
    return question(game)


def deck_left(game: LiveGame) -> str:
    """Say which cards are left in your deck, cheapest first."""
    cards = game.table.cards
    inside = game.table.in_zone(True, Zone.DECK)
    size = f"{count(len(inside), 'card')} left"
    if game.deck is None or not inside:
        why = ". Hearthstone didn't say which deck this is" if inside else ""
        return f"{size}{why}"
    code = deckstrings.Deck.from_deckstring(game.deck.code)
    # Counted by name, because Zilliax has an id for each of its looks.
    left: Counter[str] = Counter()
    costs: dict[str, int | None] = {}
    for number, copies in code.cards:
        card = cards.id(number)
        left[cards.name(card)] += copies
        costs[cards.name(card)] = cards.cost(card)
    # A card that came back as another one counts as shuffled in.
    still = {
        card.id
        for card in inside
        if card.id in game.started and card.card_id in ("", game.started[card.id])
    }
    for number, card in game.started.items():
        if card and number not in still:
            left[cards.name(card)] -= 1
    left = +left
    # Something may have swapped your deck, or taken cards without showing them.
    here = len(still)
    if not here:
        left.clear()
    # A card shuffled in later is only known if you saw it.
    added = [card for card in inside if card.id not in still]
    unknown = max(0, here - left.total())
    is_certain = left.total() <= here
    for card in added:
        if card.card_id:
            left[cards.name(card.card_id)] += 1
            costs[cards.name(card.card_id)] = cards.cost(card.card_id)
        else:
            unknown += 1
    known = sorted(left, key=lambda name: (costs[name] is None, costs[name] or 0, name))
    names = [name for name in known for _ in range(left[name])] + [HIDDEN] * unknown
    if not known:
        return size
    return f"{size}{':' if is_certain else ', out of:'} {_counted(names)}"


def opponent_played(game: LiveGame) -> str:
    """Say which cards your opponent has played, the latest first."""
    table = game.table
    names = [
        table.cards.name(card) if card else table.name(table.entity(number))
        for number, card in reversed(game.played)
    ]
    # Only a secret is played face down.
    names = [_SECRET if name == HIDDEN else name for name in names]
    text = f"Opponent has played {count(len(names), 'card')}"
    if names:
        text += f", latest first: {_counted(names)}"
    held = [
        card.card_id or game.shown.get(card.id, "")
        for card in table.in_zone(False, Zone.HAND)
    ]
    if any(held):
        text += f". You know they hold {_counted(map(table.cards.name, filter(None, held)))}"
    return text


def follow(log: GameLog, cards: Cards) -> LiveGame:
    game = LiveGame(log.deck, Table(cards, me(log)))
    table = game.table
    dealing = True
    for tree in log.trees:
        for top in tree.packets:
            for packet in walk(top):
                if isinstance(packet, packets.Block):
                    dealing = False
                    _block(game, packet)
                    continue
                table.apply(packet)
                number = entity_id(getattr(packet, "entity", None))
                card = table.entities.get(number)
                if card is None:
                    continue
                if table.mine(card) or card.zone == Zone.DECK:
                    game.shown.pop(number, None)  # Nobody knows where it is now.
                elif card.card_id:
                    game.shown[number] = card.card_id
                if dealing and table.mine(card) and card.zone == Zone.DECK:
                    game.started[number] = card.card_id
                elif not game.started.get(number, "seen"):
                    # Even if it's the opponent who shows it, having taken it.
                    game.started[number] = card.card_id
    return game


def _block(game: LiveGame, block: packets.Block) -> None:
    table = game.table
    card = table.entity(block.entity)
    if block.type == BlockType.GAME_RESET:
        # A Rewind takes its card back, and it's then played again or not.
        for number, (entity, _) in reversed([*enumerate(game.played)]):
            if entity == card.id:
                del game.played[number]
                break
    elif (
        block.type == BlockType.PLAY
        and card.zone == Zone.HAND
        and card.tag(GameTag.CONTROLLER) not in (0, table.me)
    ):
        game.played.append((card.id, card.card_id or revealed(block, card)))


def _counted(names: Iterable[str]) -> str:
    """Say each name once with how many, in the order they come."""
    return ", ".join(
        f"{number} {_PLURALS.get(name, name)}" if number > 1 else name
        for name, number in Counter(names).items()
    )
