"""
Pure combat-resolution helpers for the Battle feature.

Kept independent of Discord/Django so the turn math can be read and adjusted in one place — the
cog owns the actual turn loop, persistence (serializing/deserializing BattleBall to/from
BattleSession.state) and Discord plumbing. Each function here takes plain values (already resolved
by the cog from the Matchup table, BattleSettings, etc.) and returns a small, renderable result.
"""

import random
from bisect import bisect_left
from dataclasses import asdict, dataclass, field, fields
from enum import Enum
from typing import TYPE_CHECKING, NamedTuple

try:
    from .. import abilities
    from . import loadout
except ImportError:
    # read on its own, outside its package, as the pure tests do: the catalogue is the file one folder up,
    # and the rules of equipping the file next to this one
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import abilities  # type: ignore[no-redef]
    import loadout  # type: ignore[no-redef]

if TYPE_CHECKING:
    from battle_app.models import BattleSettings

# a season's extra dodge never makes a fighter untouchable on its own: only an Evade status can go past this
MAX_PASSIVE_DODGE = 0.9
# what a Reckless strike costs its user, as a share of the damage dealt
RECOIL_SHARE = 0.25
# each hit of a Flurry, against a plain attack
FLURRY_STRENGTH = 0.5


class BattleAction(str, Enum):
    ATTACK = "attack"
    CRIT = "crit"
    HEAL = "heal"
    CAPACITY = "capacity"


@dataclass
class BattleBall:
    """One card's live state within a battle. JSON-serializable via `to_dict`/`from_dict`."""

    instance_id: int
    ball_id: int
    name: str
    owner_id: int
    health: int
    max_health: int
    attack: int
    rarity: float = 1.0
    emoji: str = ""
    capacity_name: str = ""
    # what the Capacity action does, from the treasure's Buff row. Empty means the plain special attack
    capacity_effect: str = ""
    capacity_value: float = 0.0
    # the fighter's own attack and health, before anything it wears: what `attack` and `max_health` are
    # rebuilt from whenever its equipment changes while the deck is being put together
    base_attack: int = 0
    base_health: int = 0
    # what it wears, at most one entry per slot ("weapon", "fruit"). Each entry is a plain dict so the whole
    # card stays JSON: slot, instance_id, ball_id, name, emoji, attack, health, percent, group_ids. See
    # `loadout.py` for what they mean and how they add up.
    equipment: list = field(default_factory=list)
    # the special the card wears, kept so that a season's bonus for it can be settled when the fight begins
    special_id: int | None = None
    # what the season gave this fighter, already inside `base_attack` and `base_health`: the flat figure,
    # and what it became on the health side once multiplied. Kept apart so it can be taken back exactly
    # should the season have changed between the deck and the fight (see `seasons.enter`)
    season_bonus: int = 0
    season_health: int = 0
    dead: bool = False
    heal_uses: int = 0
    capacity_uses: int = 0
    # the two other numbers of its ability (see `abilities.py`): how long what it leaves lasts, 0 for the
    # ability's own default, and the chance in percent that it takes hold
    capacity_turns: int = 0
    capacity_chance: float = 100.0
    # what a Suppress shuts off on the opponent, one of `abilities.SUPPRESS_SLOTS`. Read by that ability alone
    capacity_slots: str = abilities.SUPPRESS_BOTH
    # said when the Capacity is used, before what it did. "{user}" and "{target}" are the two fighters
    capacity_message: str = ""
    # added to the dodge chance of the settings for this fighter, from the season the fight began in
    dodge_bonus: float = 0.0
    # what a season's synergy added to `base_attack` and `base_health`, kept apart like the season bonus
    # so that it can be taken back exactly
    synergy_attack: int = 0
    synergy_health: int = 0
    # its own ability while a season's stands in for it: name, effect, value, turns, chance, message.
    # and, since Suppress, slots. Empty the rest of the time (see `seasons._settle_ability`)
    own_capacity: list = field(default_factory=list)
    # the statuses on this fighter: key -> {"turns": left, "value": strength, "fresh": just put on}.
    # The keys are the ones of `abilities.NEGATIVE` and `abilities.POSITIVE`. "suppressed" carries more:
    # the slots that are shut off, and what shutting them off took from the fighter (see `suppress`)
    effects: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "BattleBall":
        """
        Read a card back out of a battle's stored state, ignoring anything it does not recognise.

        A battle lives in `BattleSession.state` as JSON across restarts, so a card written by an older
        version of this file has to be readable by a newer one. Dropping unknown keys and letting the
        missing ones fall back to their defaults is what keeps a deploy from stranding a battle that is
        halfway through, with a wager already escrowed.
        """
        known = {f.name for f in fields(cls)}
        return cls(**{name: value for name, value in data.items() if name in known})


class ActionResult(NamedTuple):
    text: str
    damage: int = 0
    healed: int = 0
    crit: bool = False
    dodged: bool = False
    # an ability meant to leave something on the opponent left nothing: dodged, out of luck, nothing to act on
    missed: bool = False


# the upper bound of every rarity tier but the last, used when the settings hold none. Cut on how the
# treasures are actually spread, so that each tier holds a fair share of them
DEFAULT_TIER_BOUNDS = (15, 35, 85, 140, 180)


def tier_of(rarity: float, bounds) -> int:
    """
    The tier a rarity falls in, 0 being the rarest. With bounds of 15 and 35, T1 to T15 is tier 0, T16 to T35
    tier 1, and everything past the last bound shares the final tier.
    """
    return bisect_left(sorted(bounds), rarity)


def tier_scaling(attacker_rarity: float, defender_rarity: float, settings: "BattleSettings") -> tuple[float, float]:
    """
    Damage multiplier and bonus crit chance from the tier gap between attacker and defender.

    A tier is a band of rarities, not a rarity: rarity runs from 1 to over 200, so comparing the raw numbers
    made a T20 and a T22 "two tiers apart", and nearly every fight in the game fell on one of the two extreme
    multipliers. A LOWER rarity number is a rarer card, so a positive `tier_diff` means the defender is more
    common (an easier matchup) than the attacker.
    """
    bounds = getattr(settings, "tier_bounds", None) or DEFAULT_TIER_BOUNDS
    tier_diff = tier_of(defender_rarity, bounds) - tier_of(attacker_rarity, bounds)
    if tier_diff >= 2:
        return settings.tier_enemy_2plus_lower_multiplier, settings.tier_enemy_2plus_lower_bonus_crit_chance
    if tier_diff == 1:
        return settings.tier_enemy_1_lower_multiplier, 0.0
    if tier_diff == 0:
        return settings.tier_same_multiplier, 0.0
    if tier_diff == -1:
        return settings.tier_enemy_1_higher_multiplier, 0.0
    return settings.tier_enemy_2plus_higher_multiplier, 0.0


# -- statuses -----------------------------------------------------------------------------------------------


def has(ball: BattleBall, key: str) -> bool:
    return key in ball.effects


def add_status(ball: BattleBall, key: str, turns: int, value: float = 0.0, fresh: bool = False) -> None:
    """
    Put a status on a fighter, replacing the one of the same kind it may already have.

    A status loses a turn at the end of each turn of the fighter it sits on. `fresh` is for the ones that
    must not lose one at the end of the turn they were put on in: what a fighter casts on itself, which
    would otherwise be a turn shorter than written, and what only matters during the caster's turns.
    """
    entry: dict = {"turns": max(1, int(turns)), "value": value}
    if fresh:
        entry["fresh"] = True
    ball.effects[key] = entry


def _value(ball: BattleBall, key: str) -> float:
    entry = ball.effects.get(key)
    return float(entry.get("value", 0)) if entry else 0.0


def effective_attack(ball: BattleBall) -> float:
    """A fighter's attack with what raises and cuts it for now. Never under a tenth of its own."""
    change = _value(ball, "attack_up") - _value(ball, "attack_down")
    return ball.attack * max(0.1, 1 + change / 100) if change else ball.attack


def dodge_chance(defender: BattleBall, settings: "BattleSettings", pierce: bool = False) -> float:
    """The chance this fighter dodges a hit: the settings, what its season adds, and an Evade if it has one."""
    if pierce:
        return 0.0
    chance = settings.dodge_chance
    bonus = defender.dodge_bonus
    if bonus and has(defender, "suppressed"):
        # the lines of the season that need an item worn stop counting with that item (`seasons.enter`
        # wrote on each item the points that hang on it)
        bonus = max(0.0, bonus - sum(entry.get("dodge", 0) for entry in shut_off(defender)) / 100)
    if bonus:
        chance = min(MAX_PASSIVE_DODGE, chance + bonus)
    if has(defender, "evade"):
        chance = max(chance, _value(defender, "evade") / 100)
    return chance


def sealed(ball: BattleBall) -> bool:
    return has(ball, "sealed")


def shut_off(ball: BattleBall) -> list[dict]:
    """The items a fighter wears that a Suppress has shut off for now."""
    entry = ball.effects.get("suppressed")
    slots = entry.get("slots") or () if entry else ()
    return [item for item in ball.equipment if item.get("slot") in slots] if slots else []


def worn(ball: BattleBall) -> list[dict]:
    """
    What a fighter wears that counts right now: its equipment, less what a Suppress has shut off. Everything
    read off equipment in the middle of a fight goes through here, so that a suppressed item is one the
    fighter does not have.
    """
    quiet = shut_off(ball)
    return [item for item in ball.equipment if item not in quiet] if quiet else ball.equipment


def _listed(items: list[dict]) -> str:
    return " and ".join(f"**{item.get('name', '?')}**" for item in items)


def release(ball: BattleBall) -> list[dict]:
    """
    End a Suppress: the items count again, and the fighter has back, to the point, the attack and the
    health that went with them. Returns the items that came back, none when it was not suppressed.
    """
    entry = ball.effects.get("suppressed")
    if entry is None:
        return []
    back = shut_off(ball)
    del ball.effects["suppressed"]
    ball.attack += int(entry.get("attack", 0))
    ball.max_health += int(entry.get("max_health", 0))
    if not ball.dead:
        ball.health = min(ball.max_health, ball.health + int(entry.get("health", 0)))
    return back


def released_line(ball: BattleBall, back: list[dict]) -> str:
    return f"⛓️ **{ball.name}**'s {_listed(back)} {'is' if len(back) == 1 else 'are'} back."


def suppress(ball: BattleBall, slots: tuple[str, ...], turns: int, full_set_percent: int = 0) -> list[dict]:
    """
    Shut off what a fighter wears in these slots for some turns, and return the items it was. None of them when it
    wears nothing there: the fighter is then left exactly as it was.

    A fighter's attack and max health are worked out once, while its deck is built, and every turn reads
    them as they are. So they are worked out again here without the items, by the same sum
    (`loadout.equipped_stats`), and what that takes away is written on the status: `release` gives it
    back to the point, with no setting to read and whatever happened in between. Health above the new
    maximum is set aside the same way and comes back with the items, so that being suppressed costs a
    fighter nothing it does not lose to a hit.

    An item that weakens its holder keeps doing so while it is shut off: a Suppress is never a favour done to
    whoever it lands on.

    Suppressed again while it already is, the slots add up and the turns start over at the new count:
    they are never added to the ones left, which is the rule of every other status.
    """
    if not any(item.get("slot") in slots for item in ball.equipment):
        return []
    before = ball.effects.get("suppressed") or {}
    release(ball)
    off = sorted(set(slots) | set(before.get("slots") or ()))
    kept = [item for item in ball.equipment if item.get("slot") not in off or item.get("percent", 0) < 0]
    with_all = loadout.equipped_stats(ball, ball.equipment, full_set_percent)
    without = loadout.equipped_stats(ball, kept, full_set_percent)
    attack = max(0, min(ball.attack, with_all[0] - without[0]))
    health = max(0, min(ball.max_health - 1, with_all[1] - without[1]))
    ball.attack -= attack
    ball.max_health -= health
    aside = max(0, ball.health - ball.max_health)
    ball.health -= aside
    ball.effects["suppressed"] = {
        "turns": max(1, int(turns)),
        "value": 0.0,
        "slots": off,
        "attack": attack,
        "max_health": health,
        "health": aside,
    }
    return shut_off(ball)


def passive_suppress(
    attacker: BattleBall, defender: BattleBall, rule: "loadout.PassiveRule", full_set_percent: int = 0
) -> str | None:
    """
    An item of the attacker may shut off what the defender wears, once a hit of its holder has landed.
    Returns what to say about it, None when nothing happened.

    No dice are thrown against a fighter that wears nothing of the kind or that is suppressed already: the
    turns would otherwise start over at each hit, and an unlucky player never have its item back.
    """
    slots = abilities.slots_of(rule.slots)
    if defender.dead or has(defender, "suppressed") or not any(e.get("slot") in slots for e in defender.equipment):
        return None
    if not _takes_hold(rule.percent):
        return None
    quiet = suppress(defender, slots, rule.turns, full_set_percent)
    source = next((entry["name"] for entry in attacker.equipment if entry["ball_id"] == rule.item_id), "Equipment")
    verb = "is" if len(quiet) == 1 else "are"
    return f"-# ⛓️ {source}: {defender.name}'s {_listed(quiet)} {verb} shut off for {abilities.span(rule.turns)}."


def passive_recover(defender: BattleBall, damage: int, rule: "loadout.PassiveRule") -> str | None:
    """
    An item of the defender gives back a share of the damage it just took. Whoever struck loses nothing,
    a fighter that fell stays down, and a Heal block stops this like any other healing.
    """
    healed = _heal(defender, round(damage * rule.percent / 100))
    if not healed:
        return None
    source = next((entry["name"] for entry in defender.equipment if entry["ball_id"] == rule.item_id), "Equipment")
    return f"-# 💙 {source}: {defender.name} recovers **{healed}** HP."


def skips_turn(ball: BattleBall) -> bool:
    return has(ball, "stun") and not ball.dead


def status_icons(effects: dict | None) -> str:
    """The statuses of a fighter as the board shows them, each with the turns it has left."""
    if not effects:
        return ""
    return " ".join(
        f"{abilities.ICONS[key]}{entry.get('turns', 1)}" for key, entry in effects.items() if key in abilities.ICONS
    )


def _takes_hold(chance: float) -> bool:
    """Whether a status takes hold. No dice are thrown for a certainty, which keeps seeded fights as they were."""
    return chance >= 100 or random.random() * 100 < chance


def _heal(ball: BattleBall, amount: int) -> int:
    """Give health back, up to the maximum. Nothing at all under a Heal block."""
    if has(ball, "heal_block") or ball.dead:
        return 0
    healed = max(0, min(ball.max_health - ball.health, amount))
    ball.health += healed
    return healed


def _inflict(attacker: BattleBall, defender: BattleBall, damage: int, pierce: bool = False) -> tuple[int, list[str]]:
    """
    Land a hit of `damage` on the defender through everything it has up, and return what really got
    through with what to say about it. With no status on either fighter, it is the plain subtraction it
    always was.
    """
    notes: list[str] = []
    effects = defender.effects
    if has(defender, "defense_break"):
        damage = round(damage * (1 + _value(defender, "defense_break") / 100))
    if not pierce:
        if has(defender, "guard"):
            damage = max(1, round(damage * (1 - min(100.0, _value(defender, "guard")) / 100)))
        if has(defender, "shield"):
            absorbed = min(int(_value(defender, "shield")), damage)
            effects["shield"]["value"] = _value(defender, "shield") - absorbed
            damage -= absorbed
            if effects["shield"]["value"] <= 0:
                del effects["shield"]
                notes.append(f"-# 🛡️ {defender.name}'s shield breaks, **{absorbed}** absorbed.")
            else:
                notes.append(f"-# 🛡️ {defender.name}'s shield absorbs **{absorbed}**.")
    if damage >= defender.health and damage > 0 and has(defender, "endure"):
        left = max(1, min(defender.max_health, round(defender.max_health * _value(defender, "endure") / 100)))
        damage = max(0, defender.health - left)
        defender.health = left
        del effects["endure"]
        notes.append(f"-# ✊ {defender.name} refuses to fall!")
    else:
        defender.health = max(0, defender.health - damage)
        if defender.health <= 0:
            defender.dead = True
    if damage > 0 and has(defender, "reflect") and not attacker.dead:
        # sent back, and never the blow that defeats: a fight is not lost on one's own hit
        returned = min(attacker.health - 1, round(damage * _value(defender, "reflect") / 100))
        if returned > 0:
            attacker.health -= returned
            notes.append(f"-# 🪞 {defender.name} sends **{returned}** back at {attacker.name}.")
    return damage, notes


def _with(text: str, notes: list[str]) -> str:
    return "\n".join([text, *notes]) if notes else text


def end_of_turn(ball: BattleBall) -> list[str]:
    """
    What happens to a fighter once its turn is over: it burns, it regenerates, and every status on it
    loses a turn. Returns what to add to the log. Called for a turn it lost to a stun as well.
    """
    lines: list[str] = []
    if ball.dead:
        return lines
    if has(ball, "burn"):
        damage = max(1, round(ball.max_health * _value(ball, "burn") / 100))
        ball.health = max(0, ball.health - damage)
        text = f"🔥 **{ball.name}** burns for **{damage}**"
        if ball.health <= 0:
            ball.dead = True
            text += f" — {ball.name} is defeated!"
        lines.append(text)
    if not ball.dead and has(ball, "regen") and not ball.effects["regen"].get("fresh"):
        healed = _heal(ball, round(ball.max_health * _value(ball, "regen") / 100))
        if healed:
            lines.append(f"💚 **{ball.name}** regenerates **{healed}** HP.")
    for key in list(ball.effects):
        entry = ball.effects[key]
        if entry.pop("fresh", False):
            continue
        entry["turns"] = entry.get("turns", 1) - 1
        if entry["turns"] <= 0:
            if key == "suppressed":
                lines.append(released_line(ball, release(ball)))
            else:
                del ball.effects[key]
    return lines


def lift(ball: BattleBall, keys: tuple[str, ...]) -> list[str]:
    """Take these statuses off a fighter; returns the ones it really had. A Suppress lifted gives back its items."""
    gone = [key for key in keys if key in ball.effects]
    for key in gone:
        if key == "suppressed":
            release(ball)
        else:
            del ball.effects[key]
    return gone


def use_item_status(attacker: BattleBall, defender: BattleBall, item_effect: tuple) -> str | None:
    """
    What an item of the shop puts on a fighter before the attack that using it plays. None for the items
    that only change the action itself.
    """
    effect = item_effect[0]
    if effect not in abilities.ITEM_STATUSES:
        return None
    value = item_effect[1]
    turns = item_effect[2] if len(item_effect) > 2 and item_effect[2] else abilities.ITEM_DEFAULT_TURNS.get(effect, 1)
    side, key = abilities.ITEM_STATUSES[effect]
    if effect == "cleanse":
        lift(attacker, abilities.NEGATIVE)
        return f"-# ✨ {attacker.name} shakes off everything that held it back."
    target = attacker if side == "self" else defender
    # not fresh on its user: the turn it is used in is the first of its turns, the attack that follows counts
    add_status(target, key, turns, value)
    told = abilities.describe_item(effect, value, turns).split(", then")[0]
    return f"-# {abilities.ICONS[key]} {target.name}: {told}."


def _damaging_action(
    action: BattleAction,
    attacker: BattleBall,
    defender: BattleBall,
    settings: "BattleSettings",
    matchup_multiplier: float,
    item_effect: tuple[str, float] | None,
    lore: bool | None = None,
) -> ActionResult:
    if random.random() < dodge_chance(defender, settings):
        return ActionResult(text=f"**{defender.name}** dodges {attacker.name}'s attack!", dodged=True)

    tier_multiplier, tier_bonus_crit = tier_scaling(attacker.rarity, defender.rarity, settings)
    # a Focus adds to whatever chance of a critical hit the action already had
    tier_bonus_crit += _value(attacker, "crit_up") / 100
    guaranteed_crit = item_effect is not None and item_effect[0] == "guaranteed_crit"

    if action is BattleAction.CRIT:
        crit = guaranteed_crit or (random.random() < settings.crit_chance + tier_bonus_crit)
        action_multiplier = settings.crit_multiplier if crit else settings.crit_fail_multiplier
    else:
        # A plain Attack has no baseline crit chance — only a favorable tier gap can trigger one.
        crit = guaranteed_crit or (tier_bonus_crit > 0 and random.random() < tier_bonus_crit)
        action_multiplier = settings.crit_multiplier if crit else 1.0

    if item_effect is not None and item_effect[0] == "attack_boost":
        action_multiplier *= item_effect[1]

    base = effective_attack(attacker) * random.uniform(settings.attack_variance_min, settings.attack_variance_max)
    damage = max(1, round(base * matchup_multiplier * tier_multiplier * action_multiplier))
    damage, notes = _inflict(attacker, defender, damage)

    verb = "lands a **CRITICAL HIT** on" if crit else "hits"
    # `lore` is whether who the two fighters are is in the attacker's favour. The multiplier also
    # carries what they wear, and a sword that bites is not a rivalry: the cog says which is which
    edge = " (lore advantage!)" if (matchup_multiplier > 1.0 if lore is None else lore) else ""
    text = f"**{attacker.name}** {verb} **{defender.name}** for **{damage}**{edge}"
    if defender.dead:
        text += f" — {defender.name} is defeated!"
    return ActionResult(text=_with(text, notes), damage=damage, crit=crit)


def _attack_instead(
    reason: str,
    attacker: BattleBall,
    defender: BattleBall,
    settings: "BattleSettings",
    matchup_multiplier: float,
    lore: bool | None = None,
) -> ActionResult:
    """
    The plain attack a fighter falls back on when what it was asked for is used up. It used to be announced
    and not thrown, which cost the turn. No item goes into it: one meant for the action that could not
    happen does not carry over to another one.
    """
    result = _damaging_action(BattleAction.ATTACK, attacker, defender, settings, matchup_multiplier, None, lore)
    return result._replace(text=f"{reason}\n{result.text}")


def _resolve_heal(
    attacker: BattleBall,
    defender: BattleBall,
    settings: "BattleSettings",
    matchup_multiplier: float,
    item_effect: tuple[str, float] | None,
    lore: bool | None = None,
) -> ActionResult:
    if attacker.heal_uses >= settings.heal_uses_per_battle:
        return _attack_instead(
            f"**{attacker.name}** has no more heals left this battle and attacks instead!",
            attacker,
            defender,
            settings,
            matchup_multiplier,
            lore,
        )

    if has(attacker, "heal_block"):
        # nothing is spent: the heal did not happen
        return _attack_instead(
            f"**{attacker.name}** cannot heal right now and attacks instead!",
            attacker,
            defender,
            settings,
            matchup_multiplier,
            lore,
        )

    percent = random.uniform(settings.heal_percent_min, settings.heal_percent_max)
    if item_effect is not None and item_effect[0] == "extra_heal":
        percent += item_effect[1]

    missing = attacker.max_health - attacker.health
    healed = min(missing, round(attacker.max_health * percent / 100))
    attacker.health += healed
    attacker.heal_uses += 1
    return ActionResult(text=f"**{attacker.name}** heals for **{healed}** HP!", healed=healed)


def _strike(
    attacker: BattleBall,
    defender: BattleBall,
    settings: "BattleSettings",
    matchup_multiplier: float,
    multiplier: float,
    label: str,
    *,
    pierce: bool = False,
    item_effect: tuple | None = None,
) -> ActionResult:
    """
    The hit of an ability: an attack at `multiplier`, dodged, scaled by rarity and made critical like the
    strong attack the game always had. What the ability leaves behind is for its caller to add, and only
    when `damage` or `dodged` says the hit landed.
    """
    if random.random() < dodge_chance(defender, settings, pierce):
        return ActionResult(text=f"**{defender.name}** dodges {attacker.name}'s **{label}**!", dodged=True)

    tier_multiplier, tier_bonus_crit = tier_scaling(attacker.rarity, defender.rarity, settings)
    tier_bonus_crit += _value(attacker, "crit_up") / 100
    if item_effect is not None and item_effect[0] == "attack_boost":
        multiplier *= item_effect[1]
    crit = tier_bonus_crit > 0 and random.random() < tier_bonus_crit
    if crit:
        multiplier *= settings.crit_multiplier

    base = effective_attack(attacker) * random.uniform(settings.attack_variance_min, settings.attack_variance_max)
    damage = max(1, round(base * matchup_multiplier * tier_multiplier * multiplier))
    damage, notes = _inflict(attacker, defender, damage, pierce)
    text = f"**{attacker.name}** unleashes **{label}** on **{defender.name}** for **{damage}**"
    text += f" — {defender.name} is defeated!" if defender.dead else "!"
    if crit:
        text += "\n💥 **CRITICAL HIT!**"
    return ActionResult(text=_with(text, notes), damage=damage, crit=crit)


def _afflict(
    result: ActionResult,
    attacker: BattleBall,
    defender: BattleBall,
    effect: str,
    value: float,
    turns: int,
    full_set_percent: int = 0,
) -> ActionResult:
    """Add to a hit that landed what its ability leaves on the opponent, the chance having been won."""
    lasting = abilities.span(turns)
    missed = False
    if effect == "seal":
        add_status(defender, "sealed", turns)
        note = f"-# 🔒 {defender.name}'s Capacity is sealed for {lasting}."
    elif effect == "suppress":
        quiet = suppress(defender, abilities.slots_of(attacker.capacity_slots), turns, full_set_percent)
        if quiet:
            verb = "is" if len(quiet) == 1 else "are"
            note = f"-# ⛓️ {defender.name}'s {_listed(quiet)} {verb} shut off for {lasting}."
        else:
            held = abilities.slots_text(attacker.capacity_slots).replace(" and ", " or ")
            note = f"-# ⛓️ {defender.name} holds no {held}: there was nothing to suppress."
            missed = True
    elif effect == "stun":
        add_status(defender, "stun", turns)
        note = f"-# 💫 {defender.name} loses {lasting}."
    elif effect == "burn":
        add_status(defender, "burn", turns, value)
        note = f"-# 🔥 {defender.name} is burning for {lasting}."
    elif effect == "attack_down":
        add_status(defender, "attack_down", turns, value)
        note = f"-# 📉 {defender.name}'s attack is cut by **{value:g}%** for {lasting}."
    elif effect == "defense_break":
        # it matters during the caster's turns: fresh, so that it holds for as many of them as written
        add_status(defender, "defense_break", turns, value, fresh=True)
        note = f"-# 💔 {defender.name} takes **{value:g}%** more damage for {lasting}."
    elif effect == "heal_block":
        add_status(defender, "heal_block", turns)
        note = f"-# 🚫 {defender.name} cannot heal for {lasting}."
    else:  # drain
        add_status(defender, "attack_down", turns, value)
        add_status(attacker, "attack_up", turns, value, fresh=True)
        note = f"-# 🩸 {attacker.name} steals **{value:g}%** of {defender.name}'s attack for {lasting}."
    return result._replace(text=f"{result.text}\n{note}", missed=missed)


# abilities that are a hit leaving a status: effect -> whether `value` is the multiplier of the hit (the
# strength of the status otherwise, the hit then being a plain one)
_AFFLICTING = {
    "seal": True,
    "suppress": True,
    "stun": True,
    "heal_block": True,
    "burn": False,
    "attack_down": False,
    "defense_break": False,
    "drain": False,
}
# abilities a fighter casts on itself: effect -> the status it gets
_SELF_STATUS = {
    "evade": "evade",
    "guard": "guard",
    "attack_up": "attack_up",
    "reflect": "reflect",
    "regen": "regen",
    "crit_up": "crit_up",
    "endure": "endure",
}


def _resolve_ability(
    effect: str,
    value: float,
    attacker: BattleBall,
    defender: BattleBall,
    settings: "BattleSettings",
    matchup_multiplier: float,
    item_effect: tuple | None,
    allies: list[BattleBall] | None,
) -> ActionResult:
    """Every ability of the catalogue past the four the game always had."""
    label = attacker.capacity_name or abilities.get(effect).label
    turns = abilities.turns_of(effect, attacker.capacity_turns)
    lasting = abilities.span(turns) if turns else ""
    name = attacker.name

    def strike(multiplier: float, pierce: bool = False) -> ActionResult:
        return _strike(
            attacker, defender, settings, matchup_multiplier, multiplier, label, pierce=pierce, item_effect=item_effect
        )

    # -- cast on itself: no hit, nothing to dodge --
    if effect in _SELF_STATUS:
        add_status(attacker, _SELF_STATUS[effect], turns, value, fresh=True)
        told = {
            "evade": f"dodges **{value:g}%** of what comes for {lasting}",
            "guard": f"takes **{value:g}%** less damage for {lasting}",
            "attack_up": f"raises its attack by **{value:g}%** for {lasting}",
            "reflect": f"sends **{value:g}%** of the damage it takes back for {lasting}",
            "regen": f"will heal **{value:g}%** of its max health each turn for {lasting}",
            "crit_up": f"adds **{value:g}%** to its critical chance for {lasting}",
            "endure": f"will not fall to the next blow that should defeat it, for {lasting}",
        }[effect]
        return ActionResult(text=f"**{name}** uses **{label}** and {told}!")
    if effect == "shield":
        add_status(attacker, "shield", turns, max(1, round(attacker.max_health * value / 100)), fresh=True)
        worth = int(_value(attacker, "shield"))
        return ActionResult(text=f"**{name}** uses **{label}** and raises a shield of **{worth}** for {lasting}!")
    if effect == "cleanse":
        gone = lift(attacker, abilities.NEGATIVE)
        healed = _heal(attacker, round(attacker.max_health * value / 100))
        shaken = f"shakes off {len(gone)} ailment{'s' if len(gone) != 1 else ''}" if gone else "steadies itself"
        return ActionResult(text=f"**{name}** uses **{label}**, {shaken} and heals for **{healed}** HP!", healed=healed)
    if effect == "rally":
        # a crewmate waiting behind plays no turn, so what it is given is whole when it steps in
        others = [ally for ally in allies or [] if not ally.dead and ally.instance_id != attacker.instance_id]
        add_status(attacker, "attack_up", turns, value, fresh=True)
        for ally in others:
            add_status(ally, "attack_up", turns, value)
        crew = "the whole crew" if others else "its own"
        return ActionResult(
            text=f"**{name}** uses **{label}**: the attack of {crew} goes up by **{value:g}%** for {lasting}!"
        )

    # -- hits --
    if effect in _AFFLICTING:
        result = strike(value if _AFFLICTING[effect] else 1.0)
        if result.dodged:
            return result._replace(missed=True)
        if defender.dead:
            return result
        if not _takes_hold(attacker.capacity_chance):
            note = f"-# ❌ The effect of **{label}** did not take hold on {defender.name}."
            return result._replace(text=f"{result.text}\n{note}", missed=True)
        full_set = getattr(settings, "full_set_bonus_percent", 0)
        return _afflict(result, attacker, defender, effect, value, turns, full_set)
    if effect == "dispel":
        result = strike(value)
        if not result.dodged and not defender.dead and lift(defender, abilities.POSITIVE):
            result = result._replace(text=f"{result.text}\n-# 🌀 {defender.name} is stripped of every boost.")
        return result
    if effect == "lifesteal":
        result = strike(1.0)
        healed = _heal(attacker, round(result.damage * value / 100)) if result.damage else 0
        if healed:
            result = result._replace(text=f"{result.text}\n-# 🩸 {name} heals for **{healed}** HP.", healed=healed)
        return result
    if effect == "execute":
        return strike(value if defender.health * 2 <= defender.max_health else 1.0)
    if effect == "desperation":
        missing = 1 - attacker.health / attacker.max_health if attacker.max_health else 0
        return strike(1 + max(0.0, value - 1) * missing)
    if effect == "pierce":
        return strike(value, pierce=True)
    if effect == "gamble":
        return strike(random.uniform(0, value))
    if effect == "recoil":
        result = strike(value)
        cost = min(attacker.health - 1, round(result.damage * RECOIL_SHARE))
        if cost > 0:
            attacker.health -= cost
            result = result._replace(text=f"{result.text}\n-# 💥 {name} takes **{cost}** from its own blow.")
        return result
    if effect == "max_hp_damage":
        if random.random() < dodge_chance(defender, settings):
            return ActionResult(text=f"**{defender.name}** dodges {name}'s **{label}**!", dodged=True)
        damage = max(1, round(defender.max_health * min(100.0, value) / 100))
        damage, notes = _inflict(attacker, defender, damage)
        text = f"**{name}** unleashes **{label}** on **{defender.name}** for **{damage}**"
        text += f" — {defender.name} is defeated!" if defender.dead else "!"
        return ActionResult(text=_with(text, notes), damage=damage)
    # multi_hit, the one left
    hits = max(2, min(abilities.MAX_HITS, round(value)))
    tier_multiplier, _ = tier_scaling(attacker.rarity, defender.rarity, settings)
    landed = total = 0
    notes: list[str] = []
    for _ in range(hits):
        if defender.dead:
            break
        if random.random() < dodge_chance(defender, settings):
            continue
        base = effective_attack(attacker) * random.uniform(settings.attack_variance_min, settings.attack_variance_max)
        damage, more = _inflict(
            attacker, defender, max(1, round(base * matchup_multiplier * tier_multiplier * FLURRY_STRENGTH))
        )
        landed += 1
        total += damage
        notes += more
    if not landed:
        return ActionResult(text=f"**{defender.name}** dodges every hit of {name}'s **{label}**!", dodged=True)
    text = f"**{name}** unleashes **{label}** on **{defender.name}**: {landed} of {hits} hits land for **{total}**"
    text += f" — {defender.name} is defeated!" if defender.dead else "!"
    return ActionResult(text=_with(text, notes[-2:]), damage=total)


def _resolve_capacity(
    attacker: BattleBall,
    defender: BattleBall,
    settings: "BattleSettings",
    matchup_multiplier: float,
    item_effect: tuple[str, float] | None,
    lore: bool | None = None,
    allies: list[BattleBall] | None = None,
) -> ActionResult:
    if attacker.capacity_uses >= settings.capacity_uses_per_battle:
        return _attack_instead(
            f"**{attacker.name}** has already used its Capacity this battle and attacks instead!",
            attacker,
            defender,
            settings,
            matchup_multiplier,
            lore,
        )
    if sealed(attacker):
        # not spent: it was never thrown, and it can be once the seal lifts
        return _attack_instead(
            f"🔒 **{attacker.name}**'s Capacity is sealed, it attacks instead!",
            attacker,
            defender,
            settings,
            matchup_multiplier,
            lore,
        )
    effect_type = attacker.capacity_effect
    value = attacker.capacity_value if attacker.capacity_value > 0 else None
    if effect_type == "heal_percent" and value is not None and has(attacker, "heal_block"):
        return _attack_instead(
            f"**{attacker.name}** cannot heal right now and attacks instead!",
            attacker,
            defender,
            settings,
            matchup_multiplier,
            lore,
        )

    attacker.capacity_uses += 1
    result = _capacity_effect(attacker, defender, settings, matchup_multiplier, item_effect, allies)
    # the message is written by the staff and often tells a success: not said of an effect that did not happen
    if attacker.capacity_message and not result.missed:
        said = attacker.capacity_message.replace("{user}", attacker.name).replace("{target}", defender.name)
        result = result._replace(text=f"*{said}*\n{result.text}")
    return result


def _capacity_effect(
    attacker: BattleBall,
    defender: BattleBall,
    settings: "BattleSettings",
    matchup_multiplier: float,
    item_effect: tuple[str, float] | None,
    allies: list[BattleBall] | None,
) -> ActionResult:
    label = attacker.capacity_name or "Capacity"
    effect_type = attacker.capacity_effect
    value = attacker.capacity_value if attacker.capacity_value > 0 else None

    if effect_type == "heal_percent" and isinstance(value, (int, float)):
        missing = attacker.max_health - attacker.health
        healed = min(missing, round(attacker.max_health * value / 100))
        attacker.health += healed
        return ActionResult(text=f"**{attacker.name}** uses **{label}** and heals for **{healed}** HP!", healed=healed)

    old = ("flat_damage", "damage_multiplier")
    if value is not None and effect_type in abilities.BY_KEY and effect_type not in old:
        return _resolve_ability(
            effect_type, value, attacker, defender, settings, matchup_multiplier, item_effect, allies
        )

    # a Capacity that hurts is a damaging action like the others, and the dodge chance is documented as
    # holding for any of them. A dodged Capacity is spent all the same: it was thrown
    if random.random() < dodge_chance(defender, settings):
        return ActionResult(text=f"**{defender.name}** dodges {attacker.name}'s **{label}**!", dodged=True)

    tier_multiplier, tier_bonus_crit = tier_scaling(attacker.rarity, defender.rarity, settings)
    tier_bonus_crit += _value(attacker, "crit_up") / 100

    if effect_type == "flat_damage" and isinstance(value, (int, float)):
        damage = max(1, round(value * matchup_multiplier * tier_multiplier))
        damage, notes = _inflict(attacker, defender, damage)
        text = f"**{attacker.name}** unleashes **{label}** on **{defender.name}** for **{damage}**"
        text += f" — {defender.name} is defeated!" if defender.dead else "!"
        return ActionResult(text=_with(text, notes), damage=damage)

    multiplier = value if effect_type == "damage_multiplier" and isinstance(value, (int, float)) else None
    multiplier = multiplier or settings.default_capacity_multiplier
    if item_effect is not None and item_effect[0] == "attack_boost":
        multiplier *= item_effect[1]
    crit = tier_bonus_crit > 0 and random.random() < tier_bonus_crit
    if crit:
        multiplier *= settings.crit_multiplier

    base = effective_attack(attacker) * random.uniform(settings.attack_variance_min, settings.attack_variance_max)
    damage = max(1, round(base * matchup_multiplier * tier_multiplier * multiplier))
    damage, notes = _inflict(attacker, defender, damage)
    text = f"**{attacker.name}** unleashes **{label}** on **{defender.name}** for **{damage}**"
    text += f" — {defender.name} is defeated!" if defender.dead else "!"
    if crit:
        text += "\n💥 **CRITICAL HIT!**"
    return ActionResult(text=_with(text, notes), damage=damage, crit=crit)


def resolve_action(
    action: BattleAction,
    attacker: BattleBall,
    defender: BattleBall,
    settings: "BattleSettings",
    matchup_multiplier: float = 1.0,
    item_effect: tuple | None = None,
    lore: bool | None = None,
    allies: list[BattleBall] | None = None,
) -> ActionResult:
    """
    Resolve one turn's action, mutating `attacker`/`defender` health in place.

    `matchup_multiplier` is everything the pairing does to the damage. `lore` says whether the part of
    it that comes from who the fighters are favours the attacker, which is all the "lore advantage"
    mention is about; left out, it is read off the multiplier as it always was. `allies` are the other
    fighters of the attacker's deck, for the abilities that reach them; they are changed in place too.

    `item_effect` is what the item used this turn does: its effect, its value and, for the ones that
    leave a status, how many turns it lasts.
    """
    note = use_item_status(attacker, defender, item_effect) if item_effect is not None else None
    if action is BattleAction.HEAL:
        result = _resolve_heal(attacker, defender, settings, matchup_multiplier, item_effect, lore)
    elif action is BattleAction.CAPACITY:
        result = _resolve_capacity(attacker, defender, settings, matchup_multiplier, item_effect, lore, allies)
    else:
        result = _damaging_action(action, attacker, defender, settings, matchup_multiplier, item_effect, lore)
    return result._replace(text=f"{note}\n{result.text}") if note else result


def hp_bar(current: int, maximum: int, length: int = 10) -> str:
    """A small unicode HP bar, e.g. '██████░░░░'."""
    if maximum <= 0:
        return "░" * length
    filled = round(length * max(0, current) / maximum)
    filled = min(length, max(0, filled))
    return "█" * filled + "░" * (length - filled)
