"""Answers what Hearthstone Access doesn't tell you during a game.

Each answer reads the current game's log again from its start. That takes a
moment, and nothing has to be kept in step with the game.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from hearthstone import deckstrings
from hearthstone.enums import BlockType, GameTag, State, Step, Zone
from hslog import packets

from stonereader.prototype.cards import Cards
from stonereader.prototype.games import BATTLEGROUNDS, me
from stonereader.prototype.logs import Deck, GameLog, current
from stonereader.prototype.pages import Page, Row
from stonereader.prototype.table import HIDDEN, Entity, Table, entity_id, walk
from stonereader.prototype.wording import capital, count

_NO_GAME = "No game is being played"
_COIN = "GAME_005"


@dataclass(frozen=True)
class Arrival:
    """How a card reached the opponent's hand, and in which turn of the game.

    With no turn to tell, ``how`` says it all.
    """

    how: str
    turn: int = 0


@dataclass
class LiveGame:
    """The table as it stands, and what the table forgets."""

    deck: Deck | None
    table: Table
    # Each card your deck started with, and its id once you've seen it.
    started: dict[int, str] = field(default_factory=dict)
    # What each of the opponent's cards was when they last showed it to you.
    shown: dict[int, str] = field(default_factory=dict)
    # How each card last reached the opponent's hand.
    arrived: dict[int, Arrival] = field(default_factory=dict)


def ask[T](question: Callable[[LiveGame], T], logs_dir: Path, cards: Cards) -> T | str:
    """Answer a question about the game being played, or say why not."""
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


def opponent_hand(game: LiveGame) -> Page | str:
    """List what's known about each card in the opponent's hand, oldest first."""
    table = game.table
    if table.game.tag(GameTag.STEP) <= Step.BEGIN_MULLIGAN:
        return "The mulligan isn't over yet"
    hand = table.in_zone(False, Zone.HAND)
    deck = len(table.in_zone(False, Zone.DECK))
    size = f"{count(len(hand), 'card')} in hand, {deck} in deck"
    rows = [Row(size, size)]
    # By name, because two printings of one card differ in their details.
    alike: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
    for card in hand:
        card_id = card.card_id or game.shown.get(card.id, "")
        name, how, details = _held(game, card, card_id)
        alike[name, how].append((details, card_id))
    for (name, how), held in alike.items():
        number, (details, card_id) = len(held), held[0]
        text = ", ".join(filter(None, (name, how)))
        if number > 1:
            text = f"{number} {text}" if name else f"{number} cards {text}"
        text = capital(text)
        rows.append(Row(text, details or text, cards=table.cards.about(card_id)))
    turn = _round(table.game.tag(GameTag.TURN))
    return Page(f"Opponent's hand, turn {turn}", rows)


def _held(game: LiveGame, card: Entity, card_id: str) -> tuple[str, str, str]:
    """Return a card's name if it's known, how it got there, and its details."""
    table = game.table
    arrival = game.arrived[card.id]
    how, maker, details = arrival.how, "", ""
    creator = table.entities.get(card.tag(GameTag.DISPLAYED_CREATOR))
    if how == "added" and creator is not None and creator.card_id:
        how = maker = f"created by {table.name(creator)}"
        details = table.cards.details(creator.card_id, creator.tags)
    if arrival.turn:
        ago = table.game.tag(GameTag.TURN) - arrival.turn
        if ago < 2:
            how += " last turn" if ago else " this turn"
        else:
            since = f"held since turn {_round(arrival.turn)}"
            how = f"{maker}, {since}" if maker else since
    if not card_id:
        return "", how, details
    return table.cards.name(card_id), how, table.cards.details(card_id, card.tags)


def _round(turn: int) -> int:
    """Number a turn as its player counts them. The log counts both players'."""
    return (turn + 1) // 2


def follow(log: GameLog, cards: Cards) -> LiveGame:
    game = LiveGame(log.deck, Table(cards, me(log)))
    table = game.table
    dealing = resending = True
    # What was known before each play, because a Rewind takes the play back.
    before: dict[int, tuple[dict[int, str], dict[int, Arrival]]] = {}
    for tree in log.trees:
        for top in tree.packets:
            # Your cards that changed hands just now, maybe before they moved.
            taken: set[int] = set()
            for packet in walk(top):
                number = entity_id(getattr(packet, "entity", None))
                if isinstance(packet, packets.Block):
                    dealing = resending = False
                    if packet.type == BlockType.PLAY:
                        before[number] = dict(game.shown), dict(game.arrived)
                    elif packet.type == BlockType.GAME_RESET:
                        game.shown, game.arrived = before.get(
                            number, ({}, game.arrived)
                        )
                    continue
                if isinstance(packet, (packets.CreateGame, packets.ResetGame)):
                    resending = True  # Every card again, where it already was.
                was = table.entities.get(number) or Entity(number)
                zone, was_mine = was.zone, table.mine(was)
                table.apply(packet)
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
                if was_mine and not table.mine(card):
                    taken.add(number)
                if table.mine(card) or card.zone != Zone.HAND:
                    game.arrived.pop(number, None)
                    continue
                if resending:
                    known = Arrival("held since you reconnected, or before")
                    game.arrived.setdefault(number, known)
                elif was_mine or zone != Zone.HAND:
                    _arrive(game, number, zone, number in taken)
    return game


def _arrive(game: LiveGame, number: int, zone: int, taken: bool) -> None:
    """Note how a card reached the opponent's hand, from where it was before."""
    step = game.table.game.tag(GameTag.STEP)
    if step > Step.BEGIN_MULLIGAN:
        hows: dict[int, str] = {Zone.DECK: "drawn", Zone.PLAY: "returned"}
        how = "taken from you" if taken else hows.get(zone, "added")
        arrival = Arrival(how, game.table.game.tag(GameTag.TURN))
    elif zone != Zone.DECK:
        # Only the Coin comes from anywhere else, and always hidden.
        game.shown[number] = _COIN
        arrival = Arrival("")
    elif step == Step.BEGIN_MULLIGAN:
        arrival = Arrival("held since the mulligan")
    else:
        arrival = Arrival("kept from their opening hand")
    game.arrived[number] = arrival


def _counted(names: Iterable[str]) -> str:
    """Say each name once with how many, in the order they come."""
    return ", ".join(
        f"{number} {'cards' if name == HIDDEN else name}" if number > 1 else name
        for name, number in Counter(names).items()
    )
