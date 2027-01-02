"""Tells a Battlegrounds game as rows: each round's shop plays, then its fight.

The log names two players, you and a stand-in. The stand-in holds the tavern
while you shop, and the hero and board you face while you fight.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import Any

from hearthstone.enums import (
    BlockType,
    CardType,
    ChoiceType,
    GameTag,
    PlayState,
    Step,
    Zone,
)
from hslog import packets

from stonereader.prototype.pages import Card, Row
from stonereader.prototype.table import (
    Entity,
    Fact,
    FactKind,
    Table,
    entity_id,
    life,
    walk,
)
from stonereader.prototype.wording import (
    capital,
    count,
    hurt,
    listed,
    phrases,
    tidy,
    whose,
)

# The game holds this tag up for as long as minions are fighting. hslog has no
# name for it.
_FIGHTING = 3534
_BUY = ("TB_BaconShop_DragBuy", "TB_BaconShop_DragBuy_Spell")
_SELL = "TB_BaconShop_DragSell"
_REFRESH = "TB_BaconShop_8p_Reroll_Button"
_FREEZE = "TB_BaconShopLockAll_Button"
_UPGRADE = "TB_BaconShopTechUp"
# What can happen to your cards in the shop that is worth saying. Buffs are
# told from the boards, and the rest is the tavern moving its own furniture.
_NEWS: tuple[FactKind, ...] = (
    "armor",
    "chose",
    "damage",
    "died",
    "discarded",
    "drew",
    "got",
    "healed",
    "left",
    "returned",
    "summoned",
    "transformed",
)
_SIDES = (True, False)


@dataclass
class _Moment:
    """A shop play, or the start or end of a turn, collecting what it caused."""

    head: str
    stats: dict[bool, dict[int, tuple[int, int]]]
    gold: int
    health: str
    # The start and end of a turn get a row only when something happened.
    is_play: bool = True
    # What the cards say, as they were when it happened.
    cards: dict[str, str] = field(default_factory=dict)
    about: tuple[Card, ...] = ()
    own: set[int] = field(default_factory=set)
    facts: list[Fact] = field(default_factory=list)
    refreshed: bool = False
    sold: bool = False
    tripled: bool = False


@dataclass
class _Attack:
    """One attack, and every fact until the next."""

    attacker: Fact
    defender: Fact | None = None
    facts: list[Fact] = field(default_factory=list)


@dataclass
class _Fight:
    """A fight, from the opponent you met to the damage a hero took."""

    opponent: str
    was_out: bool
    opening: list[Fact] = field(default_factory=list)
    boards: list[str] = field(default_factory=list)
    cards: dict[str, str] = field(default_factory=dict)
    attacks: list[_Attack] = field(default_factory=list)
    standing: list[str] = field(default_factory=list)
    hit: Fact | None = None
    loser_has: str = ""
    over: bool = False


def tell(trees: Iterable[Any], table: Table) -> list[Row]:
    """Return a game's rows, the last saying how it ended, such as "4th place".

    A reconnect adds a second packet tree.
    """
    story = _Story(table)
    for number, tree in enumerate(trees):
        if number:
            story.reconnected()
        # Hearthstone leaves some blocks open, so later plays can sit inside
        # earlier ones. What a play caused is what follows it in the log, not
        # what its block holds.
        for top in tree.packets:
            for packet in walk(top):
                story.read(packet)
    story.finish()
    return story.rows


def rounds(table: Table) -> int:
    """Return the round being played. Its shop and its fight are a turn each."""
    return (table.game.tag(GameTag.TURN) + 1) // 2


class _Story:
    def __init__(self, table: Table) -> None:
        self.table = table
        self.rows: list[Row] = []
        self.moment: _Moment | None = None
        self.fight: _Fight | None = None
        self.choices: dict[int, packets.Choices] = {}
        self.round_starts = 0
        self.opponent_set = False
        self.triggered: set[int] = set()
        self.rivals = 0
        self.placed = False

    # Reading packets

    def reconnected(self) -> None:
        self.close()
        self.choices.clear()
        self.rows.append(Row("Reconnected", "Hearthstone reconnected here.", True))
        self.round_starts = len(self.rows)

    def read(self, packet: Any) -> None:
        if isinstance(packet, packets.Block):
            self._block(packet)
        elif isinstance(packet, packets.Choices):
            self.choices[packet.id] = packet
        elif isinstance(packet, packets.ChosenEntities):
            self._chose(packet)
        else:
            facts = self.table.apply(packet)
            if self.fight is not None:
                self._fought(self.fight, facts)
            elif self.moment is not None:
                self.moment.facts += facts
            if isinstance(packet, packets.TagChange):
                self._progress(packet)

    def _block(self, block: packets.Block) -> None:
        table = self.table
        if self.opponent_set:
            # Both boards arrive with the opponent, before anything happens.
            self.opponent_set = False
            hero = table.hero(False)
            # You fight a copy. The leaderboard has the hero that lives on.
            real = _heroes(table).get(hero.tag(GameTag.PLAYER_ID), hero)
            self.fight = _Fight(table.name(real), was_out=real.health <= 0)
            self.rivals = self._rivals()
        if block.type == BlockType.PLAY:
            self.close()
            self.moment = self._play(block)
        elif block.type == BlockType.ATTACK and self.fight is not None:
            self._line_up(self.fight)
            attacker = table.fact("damage", table.entity(block.entity))
            self.fight.attacks.append(_Attack(attacker))
        elif block.type == BlockType.TRIGGER:
            self.triggered.add(entity_id(block.entity))

    def _progress(self, packet: packets.TagChange) -> None:
        table, fight = self.table, self.fight
        shopping = table.game.tag(GameTag.TURN) % 2 == 1
        if packet.tag == GameTag.PLAYER_TRIPLES and self.moment is not None:
            self.moment.tripled |= table.entity(packet.entity) is table.hero(True)
        elif packet.tag == GameTag.TURN and entity_id(packet.entity) == table.game.id:
            if fight is not None:
                fight.over = True
            self.close()
            self.round_starts = len(self.rows)
            if shopping:
                self.moment = self._moment("Start of turn", is_play=False)
        elif packet.tag == GameTag.STEP and shopping:
            if packet.value == Step.MAIN_ACTION:
                self.close()
                self._round()
            elif packet.value == Step.MAIN_END:
                self.close()
                self.moment = self._moment("End of turn", is_play=False)
        elif packet.tag == GameTag.PLAYER_LEADERBOARD_PLACE:
            hero = table.hero(True)
            if table.entity(packet.entity) is hero and hero.health <= 0:
                self.placed = True
        elif packet.tag == GameTag.BACON_CURRENT_COMBAT_PLAYER_ID:
            self.opponent_set = packet.value != 0 and fight is None
        elif fight is None or fight.standing:
            return
        elif packet.tag == GameTag.PROPOSED_DEFENDER and packet.value and fight.attacks:
            defender = table.fact("damage", table.entity(packet.value))
            fight.attacks[-1].defender = defender
        elif packet.tag == _FIGHTING and not packet.value:
            self._line_up(fight)
            fight.standing = [self._board(mine) for mine in _SIDES]

    # Shopping

    def _moment(self, head: str, is_play: bool = True) -> _Moment:
        table = self.table
        gold, health = table.mana_left(True), table.life(True)
        return _Moment(head, self._stats(), gold, health, is_play)

    def _stats(self) -> dict[bool, dict[int, tuple[int, int]]]:
        """Return the attack and health on your board and in the tavern."""
        return {
            mine: {
                minion.id: (minion.tag(GameTag.ATK), minion.tag(GameTag.HEALTH))
                for minion in self.table.board(mine)
            }
            for mine in _SIDES
        }

    def _play(self, block: packets.Block) -> _Moment:
        table = self.table
        card = table.entity(block.entity)
        target = table.entity(block.target) if entity_id(block.target) else None
        moment = self._moment("")
        moment.own = {card.id}
        if target is not None and card.card_id in (*_BUY, _SELL):
            moment.sold = card.card_id == _SELL
            moment.head = f"{'Sold' if moment.sold else 'Bought'} {table.name(target)}"
            moment.own.add(target.id)
            moment.cards = self._cards([target], on_offer=not moment.sold)
            moment.about = self._about([target])
        elif card.card_id == _REFRESH:
            moment.refreshed = True
        elif card.card_id == _FREEZE:
            # The button stays down until you press it again or the turn ends.
            frozen = card.tag(GameTag.TAG_SCRIPT_DATA_NUM_1)
            moment.head = f"{'Unfroze' if frozen else 'Froze'} the tavern"
        elif card.card_id.startswith(_UPGRADE):
            moment.head = f"Upgraded to tavern tier {card.tag(GameTag.TECH_LEVEL)}"
        else:
            verb = "Used" if card.zone == Zone.PLAY else "Played"
            moment.head = f"{verb} {table.name(card)}"
            involved = [card]
            if target is not None:
                side = "your" if table.mine(target) else "tavern"
                moment.head += f" on {side} {table.name(target)}"
                involved.append(target)
            option = table.option(card, block.suboption)
            if option is not None and option.card_id:
                moment.head += f", choosing {table.name(option)}"
                involved.append(option)
            moment.cards = self._cards(involved)
            moment.about = self._about([card])
        return moment

    def _chose(self, packet: packets.ChosenEntities) -> None:
        table = self.table
        offered = self.choices.get(packet.id)
        if offered is None or entity_id(packet.entity) != table.players[True].id:
            return
        chosen = [table.entity(choice) for choice in packet.choices]
        cards = [table.entity(choice) for choice in offered.choices]
        passed = tuple(table.name(card) for card in cards if card not in chosen)
        if offered.type == ChoiceType.MULLIGAN:
            hero = listed(map(table.name, chosen))
            text = f"You picked {hero} over {listed(passed)}"
            about = table.cards.about(*(card.card_id for card in chosen))
            self.rows.append(Row(text, f"{text}.", heading=True, cards=about))
        elif self.moment is not None:
            self.moment.facts += [
                replace(table.fact("chose", card), others=passed) for card in chosen
            ]
            self.moment.cards |= self._cards(cards)

    def _round(self) -> None:
        table = self.table
        hero = table.hero(True)
        number = rounds(table)
        text = (
            f"Round {number}, {table.mana_left(True)} gold, "
            f"tavern tier {hero.tag(GameTag.PLAYER_TECH_LEVEL)}. "
            f"You have {table.life(True)}"
        )
        if number > 1:
            text += f", {_ordinal(hero.tag(GameTag.PLAYER_LEADERBOARD_PLACE))} place"
        details = [f"{text}.", *self._table(), "", *self._leaderboard()]
        # What happened as the turn started has rows already.
        self.rows.insert(self.round_starts, Row(text, "\n".join(details), True))
        offers = self._tavern()
        text = f"Tavern offers {listed(map(table.name, offers))}"
        cards = self._cards(offers, on_offer=True)
        lines = [f"{text}.", *(["\n\n".join(cards.values())] if cards else [])]
        self.rows.append(Row(text, "\n".join(lines), cards=self._about(offers)))

    def _tavern(self) -> list[Entity]:
        kinds = (CardType.MINION, CardType.BATTLEGROUND_SPELL)
        return self.table.in_zone(False, Zone.PLAY, *kinds)

    # Fighting

    def _line_up(self, fight: _Fight) -> None:
        """Note both boards once, as the first attack starts or none will."""
        if not fight.boards:
            fight.boards = [self._board(mine) for mine in _SIDES]
            boards = [card for mine in _SIDES for card in self.table.board(mine)]
            fight.cards = self._cards(boards)

    def _fought(self, fight: _Fight, facts: list[Fact]) -> None:
        facts = [
            replace(fact, kind="triggered") if fact.kind == "spent" else fact
            for fact in facts
            # Secrets are put away unused too.
            if fact.kind != "spent" or fact.entity in self.triggered
        ]
        last = fight.attacks[-1] if fight.attacks else None
        if last is not None and last.attacker.is_hero:
            # The winner's hero attacks the loser's once the minions are done.
            for fact in facts:
                if fact.kind == "damage" and fact.is_hero:
                    fight.hit = fact
                    fight.loser_has = self._life_after(fact)
        elif not fight.standing:
            told = fight.opening if last is None else last.facts
            told += facts

    def _life_after(self, hit: Fact) -> str:
        """Return a hero's health after damage the log hasn't taken off yet."""
        hero = self.table.entity(hit.entity)
        soaked = min(hit.amount, hero.tag(GameTag.ARMOR))
        after = {
            GameTag.ARMOR: hero.tag(GameTag.ARMOR) - soaked,
            GameTag.DAMAGE: hero.tag(GameTag.DAMAGE) + hit.amount - soaked,
        }
        return life(replace(hero, tags=hero.tags | after))

    # Writing rows

    def finish(self) -> None:
        self.close()
        text = self._result()
        lines = [f"{text}.", "", *self._leaderboard()]
        self.rows.append(Row(text, "\n".join(lines), heading=True))

    def _result(self) -> str:
        table = self.table
        hero, rivals = table.hero(True), self._rivals()
        place = hero.tag(GameTag.PLAYER_LEADERBOARD_PLACE)
        state = table.players[True].tag(GameTag.PLAYSTATE)
        ended = state in (PlayState.WON, PlayState.LOST, PlayState.TIED)
        out = hero.health <= 0
        # Others can go out in the same fight as you. Which of you did better
        # comes later, sometimes as the last line of the log, so without it a
        # place is only a standing.
        alone = rivals == self.rivals and place == rivals + 1
        won = place == 1 and (state == PlayState.WON or not rivals)
        if ended and (won or (out and (self.placed or alone))):
            return f"{_ordinal(place)} place"
        text = "Knocked out" if out else "Left early"
        if not ended:
            text = "Unfinished"
        elif state == PlayState.WON:
            text = "Won"
        return text + (f", last seen in {_ordinal(place)} place" if place else "")

    def _rivals(self) -> int:
        """Count the other heroes still in the game."""
        you = self.table.hero(True)
        heroes = _heroes(self.table).values()
        return sum(hero.health > 0 for hero in heroes if hero is not you)

    def close(self) -> None:
        """Turn what is being collected into a row."""
        self.opponent_set = False
        moment, self.moment = self.moment, None
        fight, self.fight = self.fight, None
        if moment is not None:
            self._close_moment(moment)
        if fight is not None:
            self._close_fight(fight)
        self.triggered.clear()

    def _close_moment(self, moment: _Moment) -> None:
        table = self.table
        health = table.life(True)
        facts = [
            # What comes to your hand from the tavern didn't return there.
            replace(fact, kind="got")
            if fact.kind == "returned" and fact.entity not in moment.stats[True]
            else fact
            for fact in tidy(moment.facts)
            if fact.mine
            and fact.kind in _NEWS
            and fact.entity not in moment.own
            # A triple takes its three copies away.
            and not (moment.tripled and fact.kind == "left")
            # Some cards rewind the damage you take.
            and not (fact.is_hero and health == moment.health)
        ]
        touched = [table.entity(fact.entity) for fact in facts]
        effects = ["made a triple"] if moment.tripled else []
        effects += phrases(facts, set())
        for fact in moment.facts:
            if fact.kind == "hero power" and fact.mine:
                # It may be your second one, so it doesn't replace the first.
                effects.append(f"you got the hero power {fact.name}")
            elif fact.kind == "transformed" and fact.entity in moment.stats[False]:
                effects.append(f"tavern {fact.name} became {fact.others[0]}")
            else:
                continue
            touched.append(table.entity(fact.entity))
        effects += self._buffs(moment)
        gained = table.mana_left(True) - moment.gold
        if moment.sold and gained != 1:
            moment.head += f" for {gained} gold"
        elif moment.is_play and not moment.sold and gained > 0:
            effects.append(f"you gained {gained} gold")
        if not effects and not moment.is_play:
            return
        said = ", ".join(effects)
        if moment.refreshed:
            offers = self._tavern()
            moment.cards = self._cards(offers, on_offer=True)
            moment.about = self._about(offers)
            text = f"Refreshed: {listed(map(table.name, offers))}"
            text += f". {capital(said)}" if said else ""
        else:
            text = moment.head + (f": {said}" if said else "")
        if health != moment.health:
            text += f". You have {health}"
        for key, line in self._cards(touched).items():
            moment.cards.setdefault(key, line)
        cards = ["\n\n".join(moment.cards.values())] if moment.cards else []
        lines = [f"{text}.", *cards, *self._table()]
        about = moment.about if moment.is_play else self._about(touched)
        self.rows.append(Row(text, "\n".join(lines), cards=about))

    def _buffs(self, moment: _Moment) -> list[str]:
        """Say which minions gained attack or health, like gains together."""
        table = self.table
        after = self._stats()
        said = []
        # The tavern packs up as the turn ends.
        for mine in _SIDES if moment.is_play else (True,):
            side = "your" if mine else "tavern"
            gains: dict[tuple[int, int], list[str]] = {}
            for number, (attack, health) in moment.stats[mine].items():
                now = after[mine].get(number, (attack, health))
                gain = now[0] - attack, now[1] - health
                if any(gain):
                    name = table.name(table.entity(number))
                    gains.setdefault(gain, []).append(name)
            for (attack, health), names in gains.items():
                who = f"{side} {listed(names)}"
                if len(names) > 3:
                    everyone = len(names) == len(after[mine])
                    share = "all" if everyone else f"{len(names)} of"
                    who = f"{share} {side} minions"
                how = "gained" if min(attack, health) >= 0 else "changed by"
                said.append(f"{who} {how} {attack:+}/{health:+}")
        return said

    def _close_fight(self, fight: _Fight) -> None:
        table = self.table
        self._line_up(fight)
        name = f"the ghost of {fight.opponent}" if fight.was_out else fight.opponent
        if fight.hit is not None:
            text = f"{'Lost to' if fight.hit.mine else 'Beat'} {name}"
            text += f" for {fight.hit.amount} damage"
            if fight.hit.mine or not fight.was_out:
                who = "You" if fight.hit.mine else "They"
                text += f". {who} have {fight.loser_has}"
        elif fight.over:
            text = f"Tied with {name}"
        else:
            text = f"Fought {name}, but the log doesn't say how it ended"
        facts = [*fight.opening, *(f for a in fight.attacks for f in a.facts)]
        got = [table.entity(f.entity) for f in facts if f.mine and f.kind == "got"]
        kept = [table.name(card) for card in got if card.zone == Zone.HAND]
        if kept and table.hero(True).health > 0:
            text += f". You got {listed(kept)}"
        lines = [f"{text}.", ""]
        if said := ", ".join(phrases(fight.opening, set())):
            lines += [f"Before the first attack: {said}", ""]
        lines += fight.boards
        strikes = [a for a in fight.attacks if not a.attacker.is_hero]
        fought = [f"{n}. {self._strike(a)}" for n, a in enumerate(strikes, 1)]
        for title, about in (
            ("The fight:", fought),
            ("Left standing:", fight.standing),
            ("Cards:", ["\n\n".join(fight.cards.values())] if fight.cards else []),
        ):
            if about:
                lines += ["", title, *about]
        self.rows.append(Row(text, "\n".join(lines), heading=True))

    def _strike(self, attack: _Attack) -> str:
        """Say an attack as damage dealt and taken, then what else it did."""
        text = f"{capital(whose(attack.attacker))} attacked"
        said, pair = [], {attack.attacker.entity}
        if attack.defender is not None:
            text += f" {whose(attack.defender)}"
            pair.add(attack.defender.entity)
            dealt = hurt(attack.facts, attack.defender.entity)
            said += [f"{dealt} damage dealt"] if dealt else []
        taken = hurt(attack.facts, attack.attacker.entity)
        said += [f"{taken} taken"] if taken else []
        others = [f for f in attack.facts if f.kind != "damage" or f.entity not in pair]
        said += phrases(others, pair)
        return text + (f": {', '.join(said)}" if said else "")

    # Writing details

    def _table(self) -> list[str]:
        table = self.table
        hand = table.in_zone(True, Zone.HAND)
        return [
            "",
            f"{table.mana_left(True)} gold left. You have {table.life(True)}.",
            self._board(True),
            f"{count(len(hand), 'card')} in hand.",
            *(f"{n}. {table.name(card)}" for n, card in enumerate(hand, 1)),
        ]

    def _board(self, mine: bool) -> str:
        board = self.table.board(mine)
        size = count(len(board), "card") if board else "empty"
        lines = [f"{'Your' if mine else 'Enemy'} board: {size}."]
        lines += [f"{n}. {self.table.describe(c)}" for n, c in enumerate(board, 1)]
        return "\n".join(lines)

    def _leaderboard(self) -> list[str]:
        table = self.table
        place = GameTag.PLAYER_LEADERBOARD_PLACE
        lines = ["Leaderboard:"]
        heroes = _heroes(table).values()
        for hero in sorted(heroes, key=lambda hero: hero.tag(place)):
            line = f"{hero.tag(place)}. {table.name(hero)}"
            line += ", you" if hero is table.hero(True) else ""
            line += f", {life(hero)}"
            # Someone still picking a hero has no tavern yet.
            tier = hero.tag(GameTag.PLAYER_TECH_LEVEL)
            lines.append(line + (f", tier {tier}" if tier else ""))
        return lines

    def _about(self, entities: Iterable[Entity]) -> tuple[Card, ...]:
        """Return the cards among these, which a hero isn't."""
        ids = [each.card_id for each in entities if each.type != CardType.HERO]
        return self.table.cards.about(*ids)

    def _cards(
        self, entities: Iterable[Entity], on_offer: bool = False
    ) -> dict[str, str]:
        """Describe each different card once, by its id.

        The tavern can offer a minion with more than its printed stats, so
        those are said too.
        """
        table = self.table
        cards: dict[str, str] = {}
        for entity in entities:
            if not entity.card_id or entity.type == CardType.HERO:
                continue
            key = entity.card_id
            lines = table.cards.details(entity.card_id, entity.tags).split("\n")
            stats = f"{entity.tag(GameTag.ATK)} {entity.tag(GameTag.HEALTH)}"
            if on_offer and entity.type == CardType.MINION and stats not in lines:
                key = f"On offer as {table.describe(entity)}"
                lines.append(key)
            cards.setdefault(key, "\n".join(lines))
        return cards


def _heroes(table: Table) -> dict[int, Entity]:
    """Return the heroes on the leaderboard by the player they belong to."""
    heroes: dict[int, Entity] = {}
    for entity in table.entities.values():
        player = entity.tag(GameTag.PLAYER_ID)
        if player and entity.tag(GameTag.PLAYER_LEADERBOARD_PLACE):
            # Fights copy heroes, places and all. The first is the real one.
            heroes.setdefault(player, entity)
    return heroes


def _ordinal(place: int) -> str:
    return f"{place}{({1: 'st', 2: 'nd', 3: 'rd'}).get(place, 'th')}"
