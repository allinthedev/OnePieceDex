"""
The rules of equipping, kept free of Discord and Django like `engine.py` so they can be read, tested and
tuned in one place.

Only characters fight. A weapon and a devil fruit are attached to one, and what the character gets out of
each is a share of the item's own stats: all of it and more when the item is canonically theirs, half when
they have no business holding it. Below zero, the item takes that share away from them. That share is looked
up in layers, the most precise one winning:

1. this character with this exact item           (Zoro with Wado Ichimonji)
2. this character with a kind of item            (Zoro with any katana)
3. a group of characters with this exact item
4. a group of characters with a kind of item     (the fishmen with any devil fruit)
5. anybody with this exact item                  (rarely useful, but it costs nothing to allow)
6. anybody with a kind of item                   (the default of a category)
7. the default set in the battle settings        (when nothing above says anything)

Equipment also changes what a fighter is hurt by. A resistance is a multiplier on the damage taken, tied to
what the defender wears and to what the attacker wears: Luffy shrugs off blunt weapons only while he holds
his Gomu Gomu. Who beats whom regardless of equipment stays in the `Matchup` table.
"""

from dataclasses import dataclass

ROLE_CHARACTER = "character"
SLOT_WEAPON = "weapon"
SLOT_FRUIT = "fruit"
SLOTS = (SLOT_WEAPON, SLOT_FRUIT)


@dataclass(frozen=True)
class AffinityRule:
    """One line of the affinity table. A side left at None means "any"."""

    percent: int
    character_id: int | None = None
    item_id: int | None = None
    group_id: int | None = None
    pk: int = 0
    # a rule of the season the battle is played in: between two rules as precise, it is the one that holds
    seasonal: bool = False
    # a group of characters, in place of a single one
    character_group_id: int | None = None


@dataclass(frozen=True)
class ResistanceRule:
    """One line of the resistance table. A side left at None means "any" (or "whatever they wear")."""

    multiplier: float
    character_id: int | None = None
    equipped_item_id: int | None = None
    against_item_id: int | None = None
    against_group_id: int | None = None
    pk: int = 0
    seasonal: bool = False
    # a kind of item the defender has to wear, in place of an exact one
    equipped_group_id: int | None = None
    # who the attacker is, in place of what they wear or on top of it: a group of characters, or one
    against_character_group_id: int | None = None
    against_character_id: int | None = None


@dataclass(frozen=True)
class PassiveRule:
    """What an item does by itself in a fight. `character_id` left at None means "whoever holds it"."""

    effect: str
    item_id: int
    percent: float
    character_id: int | None = None
    turns: int = 2
    slots: str = "fruit"
    pk: int = 0


def passive_of(rules: list[PassiveRule], effect: str, character_id: int, worn_ids: list[int]) -> PassiveRule | None:
    """
    The passive of this kind a fighter has from what it wears, None when it has none.

    For one item the line naming the character wins over the line about anybody, even when it gives less:
    that is how a passive is taken away from somebody. Between two items that both have one, the stronger
    counts alone: they are never added up.
    """
    best: PassiveRule | None = None
    for item_id in worn_ids:
        fitting = [
            rule
            for rule in rules
            if rule.effect == effect and rule.item_id == item_id and rule.character_id in (None, character_id)
        ]
        if not fitting:
            continue
        chosen = min(fitting, key=lambda rule: (rule.character_id is None, rule.pk))
        if chosen.percent > 0 and (best is None or chosen.percent > best.percent):
            best = chosen
    return best


def _narrowest(group_id: int | None, group_sizes: dict[int, int]) -> int:
    """Sort key putting the smallest group first: "katanas" says more about a blade than "weapons" does."""
    return group_sizes.get(group_id, 1_000_000) if group_id is not None else 0


def affinity_percent(
    rules: list[AffinityRule],
    character_id: int,
    item_id: int,
    item_group_ids: list[int],
    group_sizes: dict[int, int],
    default: int,
    character_group_ids: list[int] | None = None,
) -> int:
    """
    The share of an item's stats this character receives, in percent.

    The most precise rule wins outright, it is never blended with the others: a character's own sword at
    200% is not averaged with the 50% everybody else gets. Between two rules of the same precision naming
    different groups, the narrower group wins (the one of characters, then the one of items), and a remaining
    tie goes to the rule entered first.
    """
    groups = set(item_group_ids)
    holder_groups = set(character_group_ids or ())
    best: tuple[int, int, int, int, int] | None = None
    chosen = default
    for rule in rules:
        if rule.character_id is not None and rule.character_id != character_id:
            continue
        if rule.character_group_id is not None and rule.character_group_id not in holder_groups:
            continue
        if rule.item_id is not None:
            if rule.item_id != item_id:
                continue
        elif rule.group_id is None or rule.group_id not in groups:
            continue
        # lower is better on every axis: the character's own rule, then the one of a group it belongs to, then
        # an exact item, then a narrow group
        holder = 0 if rule.character_id is not None else 1 if rule.character_group_id is not None else 2
        rank = holder * 2 + (0 if rule.item_id is not None else 1)
        key = (
            rank,
            0 if rule.seasonal else 1,
            _narrowest(rule.character_group_id, group_sizes),
            _narrowest(rule.group_id, group_sizes),
            rule.pk,
        )
        if best is None or key < best:
            best, chosen = key, rule.percent
    return chosen


def resistance_multiplier(
    rules: list[ResistanceRule],
    defender_id: int,
    defender_equipped_ids: list[int],
    attacker_items: list[tuple[int, list[int]]],
    group_sizes: dict[int, int],
    floor: float = 0.0,
    ceiling: float = float("inf"),
    attacker_group_ids: list[int] | None = None,
    defender_equipped_group_ids: list[int] | None = None,
    attacker_id: int | None = None,
) -> float:
    """
    What the defender's equipment does to the damage coming in, as one multiplier.

    A rule can also be about who the attacker is, one character or a group of characters, in place of what
    they wear: the attacker and each group they belong to are looked at on their own, the same way, and
    those hold with empty hands.

    A rule naming both who the attacker is and what they wear ("Kuina wielding the Wado Ichimonji") is a
    rule about that item, held to that attacker: it is weighed with the other rules about the item, and
    wins over the ones that do not say who wields it.

    Each item the attacker wears is looked at on its own: the most precise rule about it applies, and the
    results multiply. So a defender resisting the attacker's weapon and weak to their fruit takes both into
    account, while two rules about the same weapon never stack. An attacker wearing nothing triggers
    nothing, which is the point: these are rules about equipment, not about who the fighters are.

    The product is kept between `floor` and `ceiling`. Each rule is reasonable on its own, but an attacker
    wears two items and the two results multiply: a quarter of the damage against the fruit and half against
    the weapon would leave an eighth, which is an immunity nobody wrote down.

    Parameters
    ----------
    attacker_items: list[tuple[int, list[int]]]
        For each item the attacker wears, its treasure id and the ids of the groups it belongs to.
    attacker_group_ids: list[int] | None
        The groups of characters the attacker belongs to.
    defender_equipped_group_ids: list[int] | None
        The groups of the items the defender wears.
    """
    worn = set(defender_equipped_ids)
    worn_groups = set(defender_equipped_group_ids or ())

    def about_defender(rule: ResistanceRule) -> bool:
        if rule.character_id is not None and rule.character_id != defender_id:
            return False
        if rule.equipped_item_id is not None and rule.equipped_item_id not in worn:
            return False
        return rule.equipped_group_id is None or rule.equipped_group_id in worn_groups

    def worn_rank(rule: ResistanceRule) -> int:
        """An exact item worn says more than a kind of item, which says more than nothing."""
        if rule.equipped_item_id is not None:
            return 0
        return 1 if rule.equipped_group_id is not None else 2

    attacker_groups = set(attacker_group_ids or ())

    def who_rank(rule: ResistanceRule) -> int | None:
        """How precisely the rule names the attacker: one character, a group, nobody. None when it is another."""
        if rule.against_character_id is not None:
            return 0 if rule.against_character_id == attacker_id else None
        if rule.against_character_group_id is not None:
            return 1 if rule.against_character_group_id in attacker_groups else None
        return 2

    def about_no_item(rule: ResistanceRule) -> bool:
        return rule.against_item_id is None and rule.against_group_id is None

    total = 1.0
    for item_id, item_group_ids in attacker_items:
        groups = set(item_group_ids)
        best: tuple[int, int, int, int, int, int] | None = None
        chosen = 1.0
        for rule in rules:
            if about_no_item(rule) or not about_defender(rule):
                continue
            wielder = who_rank(rule)
            if wielder is None:
                continue
            if rule.against_item_id is not None:
                if rule.against_item_id != item_id:
                    continue
            elif rule.against_group_id not in groups:
                continue
            rank = (0 if rule.character_id is not None else 4) + (0 if rule.against_item_id is not None else 2)
            key = (
                rank,
                wielder,
                worn_rank(rule),
                0 if rule.seasonal else 1,
                _narrowest(rule.against_group_id, group_sizes),
                rule.pk,
            )
            if best is None or key < best:
                best, chosen = key, rule.multiplier
        total *= chosen
    # who the attacker is, whatever they wear: the attacker by name, then each group they belong to
    named_as: list[tuple[str, int]] = [("group", group_id) for group_id in attacker_groups]
    if attacker_id is not None:
        named_as.append(("character", attacker_id))
    for kind, wanted in named_as:
        best_named: tuple[int, int, int, int] | None = None
        chosen = 1.0
        for rule in rules:
            if not about_no_item(rule) or not about_defender(rule):
                continue
            named_id = rule.against_character_id if kind == "character" else rule.against_character_group_id
            if named_id != wanted:
                continue
            named = (0 if rule.character_id is not None else 1, worn_rank(rule), 0 if rule.seasonal else 1, rule.pk)
            if best_named is None or named < best_named:
                best_named, chosen = named, rule.multiplier
        total *= chosen
    return max(floor, min(ceiling, total))


def relation_multiplier(
    pair: float | None,
    group_rules: list[tuple[int, float]],
    attacker_group_ids: list[int],
    defender_group_ids: list[int],
    group_sizes: dict[int, int],
) -> float:
    """
    What who the two fighters are does to a hit, whatever they wear.

    A line about this exact pair wins outright ("Akainu against Ace"). Failing that, a bond between the
    members of a group applies when BOTH fighters belong to it ("the Whitebeard Pirates hold back against
    each other"), the narrowest such group winning. No line at all leaves the hit as it is.

    Parameters
    ----------
    pair: float | None
        The multiplier of the line naming this attacker against this defender, None when there is none.
    group_rules: list[tuple[int, float]]
        The bonds, as (group id, multiplier).
    """
    if pair is not None:
        return pair
    shared = set(attacker_group_ids) & set(defender_group_ids)
    best: tuple[int, int] | None = None
    chosen = 1.0
    for group_id, multiplier in group_rules:
        if group_id not in shared:
            continue
        key = (_narrowest(group_id, group_sizes), group_id)
        if best is None or key < best:
            best, chosen = key, multiplier
    return chosen


def contribution(stat: int, percent: int) -> int:
    """What an item adds to one stat of its bearer, or takes away from it when the percent is below zero."""
    return round(max(0, stat) * percent / 100)


def special_share(bonus: int, percent: int) -> int:
    """What an item gets of the flat bonus of the special it wears, `percent` being the one of the settings."""
    return round(bonus * percent / 100)


def has_full_set(equipment: list[dict]) -> bool:
    """A character holding both a weapon and a devil fruit, neither of which weakens it."""
    return {entry.get("slot") for entry in equipment if entry.get("percent", 0) >= 0} >= set(SLOTS)


def equipped_stats(ball, equipment: list[dict], full_set_percent: int) -> tuple[int, int]:
    """
    The attack and the health a fighter has with these items on, from its own stats: each item's share,
    then the full set bonus when both slots are filled. `equipment` is given apart from the fighter so
    that the same sum can be made without an item that is shut off for a while (see `engine.suppress`).

    Items that weaken a fighter never bring either figure under 1: it can always strike, and always falls.
    """
    attack = ball.base_attack + sum(contribution(entry["attack"], entry["percent"]) for entry in equipment)
    health = ball.base_health + sum(contribution(entry["health"], entry["percent"]) for entry in equipment)
    if full_set_percent and has_full_set(equipment):
        attack = round(attack * (1 + full_set_percent / 100))
        health = round(health * (1 + full_set_percent / 100))
    return max(min(1, ball.base_attack), attack), max(min(1, ball.base_health), health)


def apply_equipment(ball, full_set_percent: int) -> None:
    """
    Recompute a fighter's attack and health from its own stats and what it wears, in place.

    Only meant for the deck-building phase, where a fighter is always at full health: the health bar is
    reset to the new maximum. `ball` is a `BattleBall`; it is not imported here so that this module depends
    on nothing.
    """
    if not ball.base_attack and not ball.base_health:
        # a fighter written before equipment existed: what it has now is what it brought
        ball.base_attack, ball.base_health = ball.attack, ball.max_health
    attack, health = equipped_stats(ball, ball.equipment, full_set_percent)
    ball.attack = attack
    ball.max_health = health
    ball.health = health


def equipment_line(equipment: list[dict], shut_off: list[dict] | None = None) -> str:
    """
    What a fighter wears, on one short line for the deck display. Empty when it wears nothing. The items
    of `shut_off`, the ones a Suppress has closed for now, are struck through, and one that weakens whoever
    holds it is marked.
    """
    parts = []
    for slot in SLOTS:
        for entry in equipment:
            if entry.get("slot") == slot:
                emoji = f"{entry['emoji']} " if entry.get("emoji") else ""
                text = f"{emoji}{entry['name']} ({entry['percent']}%)" + (" ⚠️" if entry["percent"] < 0 else "")
                parts.append(f"~~{text}~~ ⛓️" if shut_off and entry in shut_off else text)
    return " · ".join(parts)
