"""The cards on the table, replayed from a game's log packets.

``Table.apply`` takes one hslog packet, updates the table and returns what a
player would have noticed as facts. It knows nothing about turns or wording.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from hearthstone.enums import CardType, GameTag, MetaDataType, Step, Zone
from hslog import packets

from stonereader.prototype.cards import UNKNOWN_CLASS, Cards

FactKind = Literal[
    "armor",
    "broke",
    "burned",
    "chose",
    "damage",
    "destroyed",
    "died",
    "discarded",
    "drew",
    "equipped",
    "got",
    "handed over",
    "healed",
    "hero",
    "hero power",
    "left",
    "mana",
    "put back",
    "returned",
    "secret",
    "shield",
    "shuffled",
    "spent",
    "stole",
    "summoned",
    "took",
    "transformed",
    "triggered",
]


@dataclass(frozen=True)
class Fact:
    """One thing that happened to a card or a player.

    ``name`` is the card's name when it happened, because a card can be hidden
    or transformed later. ``mine`` says whose card it was then.
    """

    kind: FactKind
    mine: bool
    name: str
    entity: int
    is_hero: bool = False
    amount: int = 0
    others: tuple[str, ...] = ()


@dataclass
class Entity:
    """A card, hero, player or the game itself, with its current tags."""

    id: int
    card_id: str = ""
    tags: dict[int, int] = field(default_factory=dict)

    def tag(self, tag: GameTag) -> int:
        return self.tags.get(tag, 0)

    @property
    def zone(self) -> int:
        return self.tag(GameTag.ZONE)

    @property
    def type(self) -> int:
        return self.tag(GameTag.CARDTYPE)

    @property
    def health(self) -> int:
        return self.tag(GameTag.HEALTH) - self.tag(GameTag.DAMAGE)


# Keywords worth hearing when reviewing a minion on the board.
_KEYWORDS = (
    (GameTag.DORMANT, "dormant"),
    (GameTag.TAUNT, "taunt"),
    (GameTag.DIVINE_SHIELD, "divine shield"),
    (GameTag.STEALTH, "stealth"),
    (GameTag.FROZEN, "frozen"),
    (GameTag.POISONOUS, "poisonous"),
    (GameTag.VENOMOUS, "venomous"),
    (GameTag.LIFESTEAL, "lifesteal"),
    (GameTag.WINDFURY, "windfury"),
    (GameTag.REBORN, "reborn"),
    (GameTag.SILENCED, "silenced"),
)
HIDDEN = "a card"


def entity_id(entity: Any) -> int:
    """Return the number of an hslog entity, which may be a player reference."""
    if isinstance(entity, int):
        return entity
    return getattr(entity, "entity_id", None) or 0


def life(hero: Entity) -> str:
    """Return a hero's health, such as "14 health and 5 armor"."""
    if hero.health <= 0:
        return "no health left"
    armor = hero.tag(GameTag.ARMOR)
    return f"{hero.health} health" + (f" and {armor} armor" if armor else "")


def walk(packet: Any) -> Iterator[Any]:
    """Yield a packet and everything inside it, in order."""
    yield packet
    for child in getattr(packet, "packets", ()):
        yield from walk(child)


def leaves(packet: Any) -> Iterator[Any]:
    """Yield the packets inside a block in order, without the blocks."""
    return (inside for inside in walk(packet) if not hasattr(inside, "packets"))


class Table:
    """Every entity in one game, seen from the player whose id is ``me``."""

    def __init__(self, cards: Cards, me: int) -> None:
        self.cards = cards
        self.me = me
        self.entities: dict[int, Entity] = {}
        self.game = Entity(0)
        self.players: dict[bool, Entity] = {True: Entity(0), False: Entity(0)}
        # Whether each of the game's turns until now was yours.
        self.turns: dict[int, bool] = {}
        # The classes each side began as. Playing a hero card can change it.
        self.classes = {True: UNKNOWN_CLASS, False: UNKNOWN_CLASS}

    # Reading the table

    def turn(self, mine: bool) -> int:
        """Return how many turns a player has had, with the one they're in."""
        if own := self.players[mine].tag(GameTag.TURN):
            return own
        # Hearthstone didn't always number those. A card or a puzzle can take the game
        # back to an earlier turn, and then the later ones don't count.
        now = self.game.tag(GameTag.TURN)
        return sum(turn <= now and side == mine for turn, side in self.turns.items())

    def entity(self, entity: Any) -> Entity:
        number = entity_id(entity)
        return self.entities.setdefault(number, Entity(number))

    def mine(self, entity: Entity) -> bool:
        return entity.tag(GameTag.CONTROLLER) == self.me

    def name(self, entity: Entity) -> str:
        return self.cards.name(entity.card_id) if entity.card_id else HIDDEN

    def hero(self, mine: bool) -> Entity:
        return self.entity(self.players[mine].tag(GameTag.HERO_ENTITY))

    def in_zone(self, mine: bool, zone: Zone, *types: CardType) -> list[Entity]:
        """Return one side's cards in a zone, left to right."""
        found = [
            entity
            for entity in self.entities.values()
            if entity.zone == zone
            and self.mine(entity) is mine
            and (not types or entity.type in types)
        ]
        return sorted(found, key=lambda entity: entity.tag(GameTag.ZONE_POSITION))

    def board(self, mine: bool) -> list[Entity]:
        return self.in_zone(mine, Zone.PLAY, CardType.MINION, CardType.LOCATION)

    def is_secret(self, entity: Entity) -> bool:
        """Return whether a card is a secret. Quests share their zone."""
        return not entity.card_id or bool(entity.tag(GameTag.SECRET))

    def mana_left(self, mine: bool) -> int:
        player = self.players[mine]
        spent = player.tag(GameTag.RESOURCES_USED) + player.tag(GameTag.OVERLOAD_LOCKED)
        full = player.tag(GameTag.RESOURCES) + player.tag(GameTag.TEMP_RESOURCES)
        return max(0, full - spent)

    def option(self, card: Entity, number: int | None) -> Entity | None:
        """Return the ability or Choose One option a play picked, if it had any."""
        options = [
            entity
            for entity in self.entities.values()
            if entity.tag(GameTag.PARENT_CARD) == card.id
        ]
        options.sort(key=lambda entity: entity.id)
        if number is None or not 0 <= number < len(options):
            return None
        return options[number]

    def life(self, mine: bool) -> str:
        """Return a side's health, such as "14 health and 5 armor"."""
        return life(self.hero(mine))

    def stats(self) -> dict[int, tuple[int, int]]:
        """Return every minion's attack and full health, to spot buffs."""
        return {
            entity.id: (entity.tag(GameTag.ATK), entity.tag(GameTag.HEALTH))
            for entity in self.entities.values()
            if entity.zone == Zone.PLAY and entity.type == CardType.MINION
        }

    def describe(self, entity: Entity) -> str:
        """Return a card on the board as it stands now."""
        if entity.type == CardType.LOCATION:
            uses = f"{entity.health} use{'s' * (entity.health != 1)} left"
            return f"{self.name(entity)}, location, {uses}"
        full = entity.tag(GameTag.HEALTH)
        parts = [self.name(entity), f"{entity.tag(GameTag.ATK)}/{entity.health}"]
        if entity.health < full:
            parts.append(f"damaged from {full}")
        parts += [word for tag, word in _KEYWORDS if entity.tag(tag)]
        return ", ".join(parts)

    # Replaying the log

    def start_turn(self, mine: bool) -> None:
        now = self.game.tag(GameTag.TURN)
        if not self.turns:
            # A log can start late. Before that, the two of you took turns.
            self.turns = {
                turn: mine == ((now - turn) % 2 == 0) for turn in range(1, now)
            }
        self.turns[now] = mine

    def apply(self, packet: Any) -> list[Fact]:
        """Update the table from one packet that isn't a block."""
        if isinstance(packet, packets.CreateGame):
            self._create(packet)
        elif isinstance(packet, packets.ResetGame):
            self._rewind()
        elif isinstance(packet, packets.TagChange):
            return self._change(self.entity(packet.entity), {packet.tag: packet.value})
        elif isinstance(packet, packets.ChangeEntity):
            return self._transform(packet)
        elif isinstance(packet, (packets.FullEntity, packets.ShowEntity)):
            entity = self.entity(packet.entity)
            entity.card_id = packet.card_id or entity.card_id
            return self._change(entity, dict(packet.tags))
        elif isinstance(packet, packets.HideEntity):
            entity = self.entity(packet.entity)
            facts = self._change(entity, {GameTag.ZONE: packet.zone})
            if not self.mine(entity):
                entity.card_id = ""  # The opponent's hidden cards stay hidden.
            return facts
        elif isinstance(packet, packets.MetaData):
            return self._meta(packet)
        return []

    def fact(self, kind: FactKind, entity: Entity, amount: int = 0) -> Fact:
        is_hero = entity.type in (CardType.HERO, CardType.PLAYER)
        return Fact(
            kind, self.mine(entity), self.name(entity), entity.id, is_hero, amount
        )

    def _create(self, packet: packets.CreateGame) -> None:
        # A reconnect sends the whole table again.
        self.entities.clear()
        self.game = self.entity(packet.entity)
        self.game.tags.update(packet.tags)
        for player in packet.players:
            entity = self.entity(player.entity)
            entity.tags.update(player.tags)
            self.players[player.player_id == self.me] = entity

    def _rewind(self) -> None:
        """Clear the table for the older one that follows in the same block."""
        for player in self.players.values():
            player.tags.clear()
        kept = [self.game, *self.players.values()]
        self.entities = {entity.id: entity for entity in kept}

    def _transform(self, packet: packets.ChangeEntity) -> list[Fact]:
        entity = self.entity(packet.entity)
        before = self.name(entity)
        entity.card_id = packet.card_id
        facts = self._change(entity, dict(packet.tags))
        on_board = entity.zone == Zone.PLAY and entity.type == CardType.MINION
        in_hand = entity.zone == Zone.HAND and before != HIDDEN
        if (on_board or in_hand) and self.name(entity) != before:
            became = self.fact("transformed", entity)
            facts.append(replace(became, name=before, others=(became.name,)))
        return facts

    def _meta(self, packet: packets.MetaData) -> list[Fact]:
        kinds: dict[int, FactKind] = {
            MetaDataType.DAMAGE: "damage",
            MetaDataType.HEALING: "healed",
            MetaDataType.BURNED_CARD: "burned",
        }
        kind = kinds.get(packet.meta)
        if kind is None:
            return []
        amount = int(packet.data)
        targets = [self.entity(target) for target in packet.info]
        return [
            self.fact(kind, target, amount)
            for target in targets
            # Damage to a weapon is the durability an attack costs.
            if kind == "burned" or target.type in (CardType.MINION, CardType.HERO)
        ]

    def _change(self, entity: Entity, tags: dict[int, int]) -> list[Fact]:
        was = replace(entity, tags=dict(entity.tags))
        entity.tags.update(tags)
        facts: list[Fact] = []
        if was.zone != entity.zone:
            kind = _move(was.zone, entity.zone, entity.type)
            if kind is not None:
                facts.append(self.fact(kind, entity))
            if kind == "hero" and self.classes[self.mine(entity)] == UNKNOWN_CLASS:
                name = self.cards.class_name(entity.card_id)
                self.classes[self.mine(entity)] = name
        moved = was.zone != entity.zone
        changed_sides = was.tag(GameTag.CONTROLLER) != entity.tag(GameTag.CONTROLLER)
        if entity.zone == Zone.HAND and changed_sides and not moved:
            facts.append(self.fact("handed over", entity))
        if entity.zone != Zone.PLAY or moved:
            return facts
        gained = entity.tag(GameTag.ARMOR) - was.tag(GameTag.ARMOR)
        if entity.type == CardType.HERO and gained > 0:
            facts.append(self.fact("armor", entity, gained))
        if entity.type == CardType.MINION:
            if was.tag(GameTag.DIVINE_SHIELD) and not entity.tag(GameTag.DIVINE_SHIELD):
                facts.append(self.fact("shield", entity))
            if changed_sides:
                facts.append(self.fact("stole", entity))
        # Each turn starts by refilling mana. Only a change mid-turn is news.
        if (
            entity.type == CardType.PLAYER
            and self.game.tag(GameTag.STEP) == Step.MAIN_ACTION
            and was.tag(GameTag.RESOURCES) != entity.tag(GameTag.RESOURCES)
        ):
            facts.append(self.fact("mana", entity, entity.tag(GameTag.RESOURCES)))
        return facts


def _move(old: int, new: int, card_type: int) -> FactKind | None:
    """Name a card's move between zones, or None when nobody would notice."""
    on_board = card_type in (CardType.MINION, CardType.LOCATION)
    if new == Zone.HAND:
        if old == Zone.DECK:
            return "drew"
        return "returned" if old == Zone.PLAY else "got"
    if new == Zone.DECK and card_type != CardType.ENCHANTMENT:
        return "put back" if old == Zone.HAND else "shuffled"
    if new == Zone.SECRET and card_type != CardType.ENCHANTMENT:
        return "secret"
    if old == Zone.SECRET and new == Zone.GRAVEYARD:
        return "spent" if card_type != CardType.ENCHANTMENT else None
    if new == Zone.PLAY:
        if on_board:
            return "summoned"
        kinds: dict[int, FactKind] = {
            CardType.WEAPON: "equipped",
            CardType.HERO: "hero",
            CardType.HERO_POWER: "hero power",
        }
        return kinds.get(card_type)
    if new == Zone.GRAVEYARD and old == Zone.HAND:
        return "discarded"
    if old == Zone.PLAY and new == Zone.GRAVEYARD:
        spent: dict[int, FactKind] = {
            CardType.MINION: "died",
            CardType.LOCATION: "broke",
            CardType.WEAPON: "broke",
        }
        return spent.get(card_type)
    if old == Zone.PLAY and on_board:
        return "left"
    return None
