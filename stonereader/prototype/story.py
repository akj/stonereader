"""Tells a constructed game as rows: one per play, with everything it caused."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import Any

from hearthstone.enums import (
    BlockType,
    CardType,
    ChoiceType,
    GameTag,
    Mulligan,
    PlayState,
    Step,
    Zone,
)
from hslog import packets

from stonereader.prototype.table import (
    HIDDEN,
    Entity,
    Fact,
    FactKind,
    Table,
    entity_id,
    leaves,
    walk,
)


@dataclass(frozen=True)
class Row:
    """One line of a game, and what its details box says.

    A heading starts a turn, or opens or closes the game.
    """

    text: str
    details: str
    heading: bool = False


@dataclass
class _Before:
    """What the table looked like before a moment, to say what it changed."""

    life: dict[bool, str]
    stats: dict[int, tuple[int, int]]
    drawn: dict[bool, int]


@dataclass
class _Moment:
    """A play or trigger still collecting what it caused.

    ``subject`` is a copy of the card that acted, as it was when revealed.
    """

    subject: Entity
    head: str
    before: _Before
    facts: list[Fact] = field(default_factory=list)
    attack: tuple[int, int] | None = None
    target: Entity | None = None
    option: Entity | None = None
    is_trigger: bool = False
    worth_saying: bool = True


def tell(trees: Iterable[Any], table: Table) -> list[Row]:
    """Return a game's rows. A reconnect adds a second packet tree."""
    story = _Story(table)
    for number, tree in enumerate(trees):
        if number:
            story.reconnected()
        for packet in tree.packets:
            story.read(packet)
    story.close()
    return story.rows


class _Story:
    def __init__(self, table: Table) -> None:
        self.table = table
        self.rows: list[Row] = []
        self.moment: _Moment | None = None
        self.choices: dict[int, packets.Choices] = {}
        self.triggered: set[int] = set()
        self.dealt: list[Any] = []
        self.opened = False
        self.conceded: bool | None = None
        self.finished = False

    # Reading packets

    def reconnected(self) -> None:
        self.close()
        self.choices.clear()
        self.rows.append(Row("Reconnected", "Hearthstone reconnected here.", True))

    def read(self, packet: Any) -> None:
        """Read one packet from the top of the log's cause-and-effect tree."""
        if not isinstance(packet, packets.Block):
            self._during(self._facts([packet]))
        elif packet.type in (BlockType.PLAY, BlockType.ATTACK, BlockType.DECK_ACTION):
            self.close()
            self.moment = self._play(packet)
        elif packet.type == BlockType.DEATHS:
            before = self._before()
            facts = self._facts(leaves(packet))
            if self.moment is None and facts:
                self.moment = _Moment(self.table.game, "", before)
            self._during(facts)
        elif packet.type == BlockType.GAME_RESET:
            self._rewound(packet)
        else:
            self._trigger(packet)
        self.triggered |= {
            entity_id(inside.entity)
            for inside in walk(packet)
            if isinstance(inside, packets.Block) and inside.type == BlockType.TRIGGER
        }

    def _before(self) -> _Before:
        table = self.table
        life = {mine: table.life(mine) for mine in _SIDES}
        return _Before(life, table.stats(), self._drawn())

    def _drawn(self) -> dict[bool, int]:
        """Return how many cards the game says each side drew this turn."""
        players = self.table.players
        tag = GameTag.NUM_CARDS_DRAWN_THIS_TURN
        return {mine: players[mine].tag(tag) for mine in _SIDES}

    def _during(self, facts: list[Fact]) -> None:
        """Credit facts from outside any play to the moment they followed."""
        if self.moment is not None:
            self.moment.facts += facts

    def _act(self, block: packets.Block) -> tuple[Entity, _Before, list[Fact]]:
        """Read a block a card acts in, and return that card as it was revealed.

        A card can name itself in its own block, then hide or change sides
        before the block ends.
        """
        table = self.table
        entity = table.entity(block.entity)
        card_id = entity.card_id or _revealed(block, entity)
        owner = entity.tag(GameTag.CONTROLLER)
        before = self._before()
        facts = self._facts(leaves(block))
        tags = {**entity.tags}
        tags[GameTag.CONTROLLER] = owner or entity.tag(GameTag.CONTROLLER)
        return replace(entity, card_id=card_id, tags=tags), before, facts

    def _play(self, block: packets.Block) -> _Moment:
        table = self.table
        came_from = table.entity(block.entity).zone
        armor = {m: table.hero(m).tag(GameTag.ARMOR) for m in _SIDES}
        subject, before, facts = self._act(block)
        name = table.name(subject)
        who = "You" if table.mine(subject) else "Opponent"
        target = table.entity(block.target) if entity_id(block.target) else None
        option = table.option(subject, block.suboption)
        moment = _Moment(subject, "", before, facts, target=target, option=option)
        if block.type == BlockType.ATTACK:
            moment.attack = (subject.id, entity_id(block.target))
        elif block.type == BlockType.DECK_ACTION:
            traded = subject.zone != Zone.HAND
            moment.head = f"{who} {'traded' if traded else 'forged'} {name}"
        elif subject.type == CardType.HERO_POWER or came_from == Zone.PLAY:
            moment.head = f"{who} used {name}"
        elif subject.zone == Zone.SECRET and table.is_secret(subject):
            secret = "a secret" if name == HIDDEN else f"a secret, {name}"
            moment.head = f"{who} played {secret}"
        else:
            moment.head = f"{who} played {name}"
        if option is not None and option.card_id:
            moment.head += f", choosing {table.name(option)}"
        # The card played isn't news about itself.
        own: tuple[FactKind, ...] = (
            "discarded",
            "equipped",
            "hero",
            "left",  # Magnetic minions join another one.
            "put back",
            "secret",
            "summoned",
        )
        became_hero = any(
            fact.entity == subject.id and fact.kind == "hero" for fact in facts
        )
        moment.facts = [
            fact
            for fact in moment.facts
            if not (fact.entity == subject.id and fact.kind in own)
        ]
        if became_hero:
            # A new hero takes over the old one's armor, which isn't a gain.
            carried = table.fact("armor", subject, armor[table.mine(subject)])
            if carried in moment.facts:
                moment.facts.remove(carried)
        return moment

    def _trigger(self, block: packets.Block) -> None:
        table = self.table
        in_action = table.game.tag(GameTag.STEP) == Step.MAIN_ACTION
        # A deathrattle belongs to whatever killed the minion.
        follows = in_action or block.trigger_keyword == GameTag.DEATHRATTLE
        if self.moment is not None and follows:
            self._during(self._facts(leaves(block)))
            return
        fades = table.entity(block.entity).type == CardType.ENCHANTMENT
        if self.moment and fades and self.moment.subject.type == CardType.ENCHANTMENT:
            # Buffs that run out together are one row.
            self._during(self._facts(leaves(block)))
            return
        self.close()
        subject, before, facts = self._act(block)
        name = table.name(subject)
        fatigue = any(
            isinstance(inside, packets.Block) and inside.type == BlockType.FATIGUE
            for inside in walk(block)
        )
        if subject.type == CardType.PLAYER:
            # Every turn draws a card. Only a card we can see is news. The
            # mulligan deals from here too, and has its own row.
            unseen = all(fact.kind == "drew" and fact.name == HIDDEN for fact in facts)
            if table.game.tag(GameTag.STEP) != Step.BEGIN_MULLIGAN and not unseen:
                head = "Fatigue" if fatigue else ""
                self.moment = _Moment(subject, head, before, facts)
        elif subject.id != table.game.id and self.opened:
            # Cards that act before the mulligan ends act again after it.
            card = _capital(_owned(name, table.mine(subject)))
            head = "" if fades and not facts else f"{card} triggered"
            shown = any(
                isinstance(packet, packets.MetaData)
                and subject.id in map(entity_id, packet.info)
                for packet in leaves(block)
            )
            known = name != HIDDEN and not fades
            self.moment = _Moment(
                subject,
                head,
                before,
                facts,
                is_trigger=True,
                worth_saying=shown and known,
            )

    def _rewound(self, block: packets.Block) -> None:
        """Tell a Rewind, which puts the table back as it was before a play."""
        self.close()
        subject, before, _ = self._act(block)
        who = "You" if self.table.mine(subject) else "Opponent"
        head = f"{who} rewound {self.table.name(subject)}, undoing it"
        self.moment = _Moment(subject, head, replace(before, stats={}))
        self.close()

    def _facts(self, inside: Iterable[Any]) -> list[Fact]:
        facts: list[Fact] = []
        for packet in inside:
            if isinstance(packet, packets.Choices):
                self.choices[packet.id] = packet
            elif isinstance(packet, packets.ChosenEntities):
                facts += self._chose(packet)
            else:
                facts += self.table.apply(packet)
                if isinstance(packet, packets.CreateGame):
                    self.opened = self.opened or self._mulligan_over()
                if isinstance(packet, packets.TagChange):
                    self._progress(packet)
        return facts

    def _chose(self, packet: packets.ChosenEntities) -> list[Fact]:
        table = self.table
        offered = self.choices.get(packet.id)
        if offered is None or entity_id(packet.entity) != table.players[True].id:
            return []
        if offered.type == ChoiceType.MULLIGAN:
            self.dealt = offered.choices
            return []
        chosen = {entity_id(choice) for choice in packet.choices}
        passed = tuple(
            table.name(table.entity(choice))
            for choice in offered.choices
            if entity_id(choice) not in chosen
        )
        return [
            replace(table.fact("chose", table.entity(choice)), others=passed)
            for choice in packet.choices
        ]

    def _progress(self, packet: packets.TagChange) -> None:
        """Start a turn or finish the game when the log says so."""
        table = self.table
        if packet.tag == GameTag.STEP:
            self.close()
            if packet.value == Step.MAIN_START_TRIGGERS:
                self._turn()
                self.opened = True  # Some modes have no mulligan.
        elif packet.tag == GameTag.MULLIGAN_STATE and not self.opened:
            if self._mulligan_over():
                self.opened = True
                self._opening()
        elif packet.tag == GameTag.PLAYSTATE:
            player = table.entity(packet.entity)
            if packet.value == PlayState.CONCEDED:
                self.conceded = player.id == table.players[True].id
            elif player.id == table.players[True].id:
                self._finish(packet.value)

    def _mulligan_over(self) -> bool:
        players = self.table.players.values()
        return all(p.tag(GameTag.MULLIGAN_STATE) == Mulligan.DONE for p in players)

    # Writing rows

    def _opening(self) -> None:
        table = self.table
        first = bool(table.players[True].tag(GameTag.FIRST_PLAYER))
        order = "You went first" if first else "Opponent went first"
        hand = _listed(map(table.name, table.in_zone(True, Zone.HAND)))
        text = (
            f"{table.classes[True]} against {table.classes[False]}. {order}. "
            f"Opening hand: {hand}"
        )
        # The Coin is dealt with these too, but it can't go back.
        dealt = map(table.entity, self.dealt)
        replaced = [table.name(card) for card in dealt if card.zone == Zone.DECK]
        if replaced:
            text += f", after replacing {_listed(replaced)}"
        self.rows.append(Row(text, self._details(text), heading=True))

    def _turn(self) -> None:
        table = self.table
        mine = bool(table.players[True].tag(GameTag.CURRENT_PLAYER))
        player = table.players[mine]
        text = (
            f"{'Your' if mine else "Opponent's"} turn {player.tag(GameTag.TURN)}, "
            f"{table.mana_left(mine)} mana. "
            f"You have {table.life(True)}, opponent has {table.life(False)}"
        )
        self.rows.append(Row(text, self._details(text), heading=True))

    def _finish(self, state: int) -> None:
        results = {
            PlayState.WON: "You won",
            PlayState.LOST: "You lost",
            PlayState.TIED: "The game was a tie",
        }
        if state not in results or self.finished:
            return
        self.finished = True
        self.close()
        text = results[PlayState(state)]
        if self.conceded is not None:
            text += ". You conceded" if self.conceded else ". Opponent conceded"
        self.rows.append(Row(text, self._details(text), heading=True))

    def close(self) -> None:
        """Turn the moment being collected into a row."""
        moment, self.moment = self.moment, None
        if moment is None:
            return
        table = self.table
        before = moment.before
        moment.facts = _tidy([self._settled(fact, before) for fact in moment.facts])
        self.triggered.clear()
        damaged = {
            fact.entity
            for fact in moment.facts
            if fact.kind == "damage" and not fact.is_hero
        }
        head, effects = moment.head, []
        if moment.is_trigger and moment.facts:
            moment.facts = [
                fact
                for fact in moment.facts
                if fact.kind != "triggered" or fact.entity != moment.subject.id
            ]
            # What a card did only to itself speaks for itself.
            if all(fact.entity == moment.subject.id for fact in moment.facts):
                head = "" if moment.facts else head
        if moment.attack:
            head, effects = self._attack(moment)
        elif head and moment.target is not None:
            target = table.fact("damage", moment.target)
            hit = {fact.entity for fact in moment.facts}
            if target.entity not in hit and target.name != HIDDEN:
                head += f" on {_whose(target)}"
        effects += _phrases(moment.facts, damaged) + self._buffs(moment)
        life = [
            f"{'You have' if mine else 'Opponent has'} {table.life(mine)}"
            for mine in _SIDES
            if table.life(mine) != moment.before.life[mine]
        ]
        if not effects and not life and not moment.worth_saying:
            return
        text = ": ".join(filter(None, [head, ", ".join(effects)]))
        text = ". ".join(filter(None, [_capital(text), *life]))
        self.rows.append(Row(text, self._details(text, moment)))

    def _settled(self, fact: Fact, before: _Before) -> Fact:
        """Add what the log only showed after the fact."""
        if fact.name == HIDDEN:
            fact = replace(fact, name=self.table.name(self._entity(fact)))
        if fact.kind == "spent":
            triggered = fact.entity in self.triggered
            name = "hidden secret" if fact.name == HIDDEN else fact.name
            kind = "triggered" if triggered else "destroyed"
            fact = replace(fact, kind=kind, name=name)
        if fact.kind == "drew" and self._drawn()[fact.mine] == before.drawn[fact.mine]:
            # Swapping a hand with a deck doesn't count as drawing.
            fact = replace(fact, kind="took")
        return fact

    def _attack(self, moment: _Moment) -> tuple[str, list[str]]:
        """Say an attack as damage dealt and taken, and drop those facts."""
        table = self.table
        assert moment.attack is not None
        attacker, defender = moment.attack
        dealt = sum(
            fact.amount
            for fact in moment.facts
            if fact.kind == "damage" and fact.entity == defender
        )
        taken = sum(
            fact.amount
            for fact in moment.facts
            if fact.kind == "damage" and fact.entity == attacker
        )
        target = table.fact("damage", table.entity(defender))
        who = _whose(table.fact("damage", moment.subject))
        # A hero never strikes back, so a trap did any damage to the attacker.
        said = (defender,) if target.is_hero else (attacker, defender)
        moment.facts = [
            fact
            for fact in moment.facts
            if fact.kind != "damage" or fact.entity not in said
        ]
        if target.is_hero:
            hit = f"hit {_whose(target)} for {dealt}"
            return f"{who} {hit if dealt else f'attacked {_whose(target)}'}", []
        blows = [f"{dealt} damage dealt"] if dealt else []
        blows += [f"{taken} taken"] if taken else []
        return f"{who} attacked {_whose(target)}", blows

    def _buffs(self, moment: _Moment) -> list[str]:
        """Say which minions already on the board changed attack or health."""
        table = self.table
        after = table.stats()
        changed = {
            number: stats
            for number, stats in moment.before.stats.items()
            if number in after and after[number] != stats
        }
        said = []
        for mine in _SIDES:
            side = "your" if mine else "enemy"
            names = [
                f"{table.name(table.entity(number))} "
                f"{after[number][0]}/{table.entity(number).health}"
                for number in changed
                if table.mine(table.entity(number)) is mine
            ]
            if len(names) == 1:
                stats = names[0].rpartition(" ")
                said.append(f"{side} {stats[0]} is now {stats[2]}")
            elif names:
                said.append(f"{side} minions are now {_listed(names)}")
        return said

    def _details(self, text: str, moment: _Moment | None = None) -> str:
        table = self.table
        lines = [f"{text}."]
        involved = []
        if moment is not None:
            # First the card played and the cards it gave you, then the table,
            # then the other cards it touched.
            subject, target = moment.subject, moment.target
            given = [f for f in moment.facts if f.kind in _GIVEN]
            others = [f for f in moment.facts if f.kind not in _GIVEN]
            others = [self._entity(fact) for fact in others if not fact.is_hero]
            if target is not None and target.type != CardType.HERO:
                others.insert(0, target)
            hero_attacks = moment.attack and subject.type == CardType.HERO
            acting = [] if hero_attacks else [subject]
            acting += [moment.option] if moment.option is not None else []
            lines += self._cards([*acting, *map(self._entity, given)])
            involved = self._cards(others)
            involved = [line for line in involved if line not in lines]
        for mine in _SIDES:
            player = table.players[mine]
            hand = table.in_zone(mine, Zone.HAND)
            deck = len(table.in_zone(mine, Zone.DECK))
            who = "You" if mine else "Opponent"
            verb = "have" if mine else "has"
            lines.append("")
            lines.append(f"{who} {verb} {table.life(mine)}.")
            if table.players[mine].tag(GameTag.CURRENT_PLAYER):
                full = player.tag(GameTag.RESOURCES)
                full += player.tag(GameTag.TEMP_RESOURCES)
                lines.append(f"{table.mana_left(mine)} of {full} mana left.")
            weapons = table.in_zone(mine, Zone.PLAY, CardType.WEAPON)
            for weapon in weapons:
                stats = f"{weapon.tag(GameTag.ATK)}/{weapon.health}"
                lines.append(f"Weapon: {table.name(weapon)}, {stats}.")
            secrets = table.in_zone(mine, Zone.SECRET)
            if secrets:
                names = [table.name(card) for card in secrets if card.card_id]
                hidden = len(secrets) - len(names)
                names += [_count(hidden, "hidden secret")] if hidden else []
                lines.append(f"Secrets and quests: {_listed(names)}.")
            board = table.board(mine)
            count = _count(len(board), "card") if board else "empty"
            lines.append(f"{_side(mine)} board: {count}.")
            lines += [f"{n}. {table.describe(card)}" for n, card in enumerate(board, 1)]
            known = [table.name(card) for card in hand if card.card_id]
            lines.append(f"{_count(len(hand), 'card')} in hand, {deck} in deck.")
            if known and not mine:
                lines.append("You know of:")
            lines += [f"{n}. {name}" for n, name in enumerate(known, 1)]
        if involved:
            lines += ["", "Other cards here:", *involved]
        return "\n".join(lines)

    def _entity(self, fact: Fact) -> Entity:
        return self.table.entity(fact.entity)

    def _cards(self, entities: list[Entity]) -> list[str]:
        """Describe each different card once."""
        cards = {
            entity.card_id: self.table.cards.describe(entity.card_id, entity.tags)
            for entity in entities
            if entity.card_id
        }
        return list(cards.values())


def _revealed(block: packets.Block, entity: Entity) -> str:
    """Return the card id a block reveals for a card, which it may hide again."""
    for packet in leaves(block):
        if isinstance(packet, (packets.FullEntity, packets.ShowEntity)):
            if entity_id(packet.entity) == entity.id and packet.card_id:
                return packet.card_id
    return ""


# Wording

_SIDES = (True, False)
# Facts that put a card in front of you.
_GIVEN: tuple[FactKind, ...] = (
    "burned",
    "chose",
    "discarded",
    "drew",
    "got",
    "took",
)


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'s' * (number != 1)}"


def _tidy(facts: list[Fact]) -> list[Fact]:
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


def _phrases(facts: list[Fact], damaged: set[int]) -> list[str]:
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
    return [_phrase(group, damaged) for group in said.values()]


def _phrase(group: list[Fact], damaged: set[int]) -> str:
    first, last = group[0], group[-1]
    you = "you" if first.mine else "opponent"
    names = _listed(fact.name for fact in group)
    match first.kind:
        case "damage":
            return f"{first.amount} damage to {_targets(group)}"
        case "healed":
            return f"{first.amount} healing to {_targets(group)}"
        case "armor":
            return f"{you} gained {first.amount} armor"
        case "died":
            if len(group) > 1 and {fact.entity for fact in group} == damaged:
                return "both died" if len(group) == 2 else f"all {len(group)} died"
            return f"{_targets(group)} died"
        case "triggered":
            return f"{_targets(group)} triggered"
        case "destroyed":
            verb = "was" if len(group) == 1 else "were"
            return f"{_targets(group)} {verb} destroyed"
        case "shield":
            return f"{_targets(group)} lost divine shield"
        case "returned":
            return f"{_targets(group)} returned to hand"
        case "transformed":
            return f"{_whose(first)} became {last.others[0]}"
        case "mana":
            has = "have" if first.mine else "has"
            return f"{you} now {has} {last.amount} mana crystals"
        case "burned":
            return f"{names} burned from {'your' if first.mine else 'enemy'} full hand"
        case "took":
            return f"{you} took {names} from {'your' if first.mine else 'enemy'} deck"
        case "put back":
            return f"{names} went into {'your' if first.mine else 'enemy'} deck"
        case "shuffled":
            return f"{names} shuffled into {'your' if first.mine else 'enemy'} deck"
        case "broke":
            return f"{_side(first.mine).lower()} {names} broke"
        case "left":
            return f"{_targets(group)} left the board"
        case "secret":
            return f"{you} put {names} into play"
        case "hero":
            return f"{you} became {names}"
        case "hero power":
            return f"{'your' if first.mine else 'enemy'} hero power is now {names}"
        case "handed over":
            cards = _listed((f.name for f in group), "enemy " if first.mine else "your ")
            return f"{cards} went to {_side(first.mine).lower()} hand"
        case "stole":
            return f"{you} took {names}"
        case _:
            over = f" over {_listed(first.others)}" if first.others else ""
            return f"{you} {first.kind} {names}{over}"


def _side(mine: bool) -> str:
    return "Your" if mine else "Opponent's"


def _whose(fact: Fact) -> str:
    if fact.is_hero:
        return "you" if fact.mine else "opponent"
    return _owned(fact.name, fact.mine)


def _owned(name: str, mine: bool) -> str:
    if name == HIDDEN:
        return "one of your cards" if mine else "a hidden enemy card"
    return f"{'your' if mine else 'enemy'} {name}"


def _targets(facts: list[Fact]) -> str:
    """List targets, saying whose each group is once."""
    said = [_whose(fact) for fact in facts if fact.is_hero]
    for mine, side in ((False, "enemy"), (True, "your")):
        names = [f.name for f in facts if not f.is_hero and f.mine is mine]
        if names:
            said.append(_listed(names, f"{side} "))
    return " and ".join(said)


def _listed(names: Iterable[str], side: str = "") -> str:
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


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]

