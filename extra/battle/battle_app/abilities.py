"""
The catalogue of abilities: what a Capacity can do, and what the three numbers of one mean.

An ability is picked from this list and given to a character on its Buff, or for the length of a season. It
is never written for one character: Arlong sealing a Capacity and anybody else doing it are the same line of
the catalogue with different numbers. Three numbers tune it, and each ability says which of them it reads:

- `value`, its power: a percentage, a multiplier or a count, depending on the ability;
- `turns`, how long what it leaves behind lasts. 0 means the ability's own default;
- `chance`, in percent, that what it leaves behind takes hold. 100 means always.

One ability reads a fourth setting: Suppress, which says what it shuts off on the opponent (`SUPPRESS_SLOTS`).

What an ability leaves behind is a status, kept on the fighter it sits on (`BattleBall.effects`) with the
turns it has left. `engine.py` reads this catalogue and does the work; `info.py` reads it to say what an
ability does in the same words whatever the character. Plain values only, and no import from Django or
Discord, so it can be read and tested on its own.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Ability:
    key: str
    label: str
    # what it does, with {value}, {turns}, {chance} and, for Suppress, {slots} filled in for a player
    text: str
    # how long its status lasts when the row says 0. 0 here: the ability leaves no status behind
    turns: int = 0
    # whether the chance is read at all: an ability that only hits has nothing to roll for
    rolls: bool = False
    # what a sensible `value` looks like, for the panel
    hint: str = ""


def _a(key: str, label: str, text: str, turns: int = 0, rolls: bool = False, hint: str = "") -> Ability:
    return Ability(key, label, text, turns, rolls, hint)


# statuses, by which side of a fighter they are on: `cleanse` lifts the first set, `dispel` the second
NEGATIVE = ("sealed", "suppressed", "stun", "burn", "attack_down", "defense_break", "heal_block")
POSITIVE = ("evade", "shield", "guard", "attack_up", "reflect", "regen", "crit_up", "endure")
# shown next to a fighter on the board for as long as the status holds
ICONS = {
    "sealed": "🔒",
    "suppressed": "⛓️",
    "stun": "💫",
    "burn": "🔥",
    "attack_down": "📉",
    "defense_break": "💔",
    "heal_block": "🚫",
    "evade": "💨",
    "shield": "🛡️",
    "guard": "🧱",
    "attack_up": "📈",
    "reflect": "🪞",
    "regen": "💚",
    "crit_up": "🎯",
    "endure": "✊",
}

CATALOGUE: tuple[Ability, ...] = (
    # -- the four the game always had --
    _a("", "Plain special attack", "a special attack at **x{default}**"),
    _a("heal_percent", "Heal", "heals **{value}%** of its own max health", hint="a percentage, e.g. 40"),
    _a(
        "flat_damage",
        "Fixed damage",
        "deals **{value}** damage whatever its attack (rarity and matchups still count)",
        hint="an amount of damage, sized against health as the battle multiplies it",
    ),
    _a("damage_multiplier", "Strong attack", "an attack at **x{value}**", hint="a multiplier, e.g. 2"),
    # -- hits that leave something on the opponent --
    _a(
        "seal",
        "Seal",
        "an attack at **x{value}** that {chance}seals the opponent's Capacity for {turns}",
        turns=2,
        rolls=True,
        hint="the multiplier of the hit, e.g. 1",
    ),
    _a(
        "suppress",
        "Suppress",
        "an attack at **x{value}** that {chance}shuts off the opponent's {slots} for {turns}",
        turns=2,
        rolls=True,
        hint="the multiplier of the hit, e.g. 1",
    ),
    _a(
        "stun",
        "Stun",
        "an attack at **x{value}** that {chance}makes the opponent lose {turns}",
        turns=1,
        rolls=True,
        hint="the multiplier of the hit, e.g. 1",
    ),
    _a(
        "burn",
        "Burn",
        "a plain attack that {chance}burns the opponent: **{value}%** of its max health lost each turn for {turns}",
        turns=3,
        rolls=True,
        hint="a percentage of max health per turn, e.g. 5",
    ),
    _a(
        "attack_down",
        "Weaken",
        "a plain attack that {chance}cuts the opponent's attack by **{value}%** for {turns}",
        turns=2,
        rolls=True,
        hint="a percentage, e.g. 30",
    ),
    _a(
        "defense_break",
        "Armour break",
        "a plain attack that {chance}makes the opponent take **{value}%** more damage for {turns}",
        turns=2,
        rolls=True,
        hint="a percentage, e.g. 30",
    ),
    _a(
        "heal_block",
        "Heal block",
        "an attack at **x{value}** that {chance}stops the opponent from healing for {turns}",
        turns=3,
        rolls=True,
        hint="the multiplier of the hit, e.g. 1",
    ),
    _a(
        "dispel",
        "Dispel",
        "an attack at **x{value}** that strips the opponent of its shield, guard and every other boost",
        hint="the multiplier of the hit, e.g. 1.2",
    ),
    _a(
        "drain",
        "Drain",
        "a plain attack that {chance}steals **{value}%** of the opponent's attack for {turns}",
        turns=2,
        rolls=True,
        hint="a percentage, e.g. 20",
    ),
    # -- hits with a twist --
    _a("lifesteal", "Lifesteal", "a plain attack that heals it for **{value}%** of the damage dealt", hint="e.g. 50"),
    _a(
        "execute",
        "Execute",
        "an attack at **x{value}** against an opponent at half health or less, a plain attack otherwise",
        hint="a multiplier, e.g. 2.5",
    ),
    _a(
        "desperation",
        "Desperation",
        "an attack that grows as its own health drops, up to **x{value}** when it is about to fall",
        hint="the highest multiplier, e.g. 3",
    ),
    _a(
        "pierce",
        "Pierce",
        "an attack at **x{value}** that cannot be dodged and goes through shields and guards",
        hint="a multiplier, e.g. 1.3",
    ),
    _a(
        "multi_hit",
        "Flurry",
        "**{value}** hits at half strength, each one dodged or landed on its own",
        hint="how many hits, 2 to 10",
    ),
    _a(
        "recoil",
        "Reckless strike",
        "an attack at **x{value}** that costs it a quarter of the damage dealt",
        hint="a multiplier, e.g. 2.5",
    ),
    _a(
        "max_hp_damage",
        "Crush",
        "takes **{value}%** of the opponent's max health, whatever its own attack",
        hint="a percentage, e.g. 25",
    ),
    _a(
        "gamble",
        "Gamble",
        "an attack anywhere between **x0** and **x{value}**, decided by luck",
        hint="the highest multiplier, e.g. 4",
    ),
    # -- what a fighter does for itself or its crew --
    _a(
        "evade",
        "Evade",
        "dodges **{value}%** of what is thrown at it for {turns}",
        turns=1,
        hint="a percentage, 100 dodges everything",
    ),
    _a(
        "shield",
        "Shield",
        "raises a shield worth **{value}%** of its max health, for {turns}",
        turns=3,
        hint="a percentage of max health, e.g. 30",
    ),
    _a("guard", "Guard", "takes **{value}%** less damage for {turns}", turns=2, hint="a percentage, e.g. 50"),
    _a("attack_up", "Power up", "raises its attack by **{value}%** for {turns}", turns=3, hint="e.g. 50"),
    _a(
        "reflect",
        "Reflect",
        "sends **{value}%** of the damage it takes back at the attacker for {turns}",
        turns=2,
        hint="a percentage, e.g. 40",
    ),
    _a(
        "regen",
        "Regeneration",
        "heals **{value}%** of its max health at the end of each of its turns, for {turns}",
        turns=3,
        hint="a percentage per turn, e.g. 10",
    ),
    _a(
        "crit_up",
        "Focus",
        "adds **{value}%** to its chance of a critical hit for {turns}",
        turns=3,
        hint="a percentage, 100 makes every hit a critical one",
    ),
    _a(
        "endure",
        "Last stand",
        "survives a blow that would defeat it, left at **{value}%** of its max health, once within {turns}",
        turns=2,
        hint="a percentage of max health, e.g. 10",
    ),
    _a(
        "cleanse",
        "Cleanse",
        "shakes off every seal, burn and weakness on it and heals **{value}%** of its max health",
        hint="a percentage, e.g. 20",
    ),
    _a(
        "rally",
        "Rally",
        "raises its attack and the attack of every crewmate still standing by **{value}%** for {turns}, "
        "counted for each from the turns it fights itself",
        turns=2,
        hint="a percentage, e.g. 30",
    ),
)

# what a Suppress shuts off on the opponent: the setting as it is stored -> the slots of `loadout.py` it
# covers, and how it is told. The order is the one the panel offers
SUPPRESS_BOTH = "both"
SUPPRESS_SLOTS: dict[str, tuple[tuple[str, ...], str]] = {
    SUPPRESS_BOTH: (("fruit", "weapon"), "devil fruit and weapon"),
    "fruit": (("fruit",), "devil fruit"),
    "weapon": (("weapon",), "weapon"),
}
SLOT_CHOICES = [(key, told.capitalize()) for key, (_, told) in SUPPRESS_SLOTS.items()]

BY_KEY = {ability.key: ability for ability in CATALOGUE}
CHOICES = [(ability.key, ability.label) for ability in CATALOGUE]
# the abilities whose effect is a hit: a dodge spends them, and the "lore advantage" of a hit applies
MAX_HITS = 10


def get(key: str) -> Ability:
    """The ability of that key; an unknown one (a row older than the code reading it) is the plain attack."""
    return BY_KEY.get(key or "", BY_KEY[""])


def turns_of(key: str, turns: int) -> int:
    """How long the status of this ability lasts: what the row says, or the ability's own default."""
    return turns if turns and turns > 0 else get(key).turns


def slots_of(setting: str) -> tuple[str, ...]:
    """The slots a Suppress with this setting shuts off; both for one the code does not know."""
    return SUPPRESS_SLOTS.get(setting or SUPPRESS_BOTH, SUPPRESS_SLOTS[SUPPRESS_BOTH])[0]


def slots_text(setting: str) -> str:
    return SUPPRESS_SLOTS.get(setting or SUPPRESS_BOTH, SUPPRESS_SLOTS[SUPPRESS_BOTH])[1]


def number(value: float) -> str:
    return f"{value:g}"


def span(turns: int) -> str:
    return "**1 turn**" if turns == 1 else f"**{turns} turns**"


def describe(
    key: str,
    value: float,
    turns: int = 0,
    chance: float = 100,
    default_multiplier: float = 1.5,
    slots: str = SUPPRESS_BOTH,
) -> str:
    """What an ability does with these numbers, in words that follow "Its Capacity:"."""
    ability = get(key)
    if ability.key and value <= 0:
        ability = BY_KEY[""]
    odds = "" if not ability.rolls or chance >= 100 else f"has a **{number(chance)}%** chance and then "
    return ability.text.format(
        value=number(value),
        turns=span(turns_of(ability.key, turns)),
        chance=odds,
        default=number(default_multiplier),
        slots=slots_text(slots),
    )


# -- what an item of the battle shop can do ---------------------------------------------------------------

# effect of the item -> the status it puts on its user ("self") or on the opponent, before the attack that
# using it plays. `cleanse` leaves no status: it lifts the negative ones
ITEM_STATUSES = {
    "attack_up": ("self", "attack_up"),
    "guard": ("self", "guard"),
    "evade": ("self", "evade"),
    "regen": ("self", "regen"),
    "seal": ("opponent", "sealed"),
    "cleanse": ("self", ""),
}
ITEM_DEFAULT_TURNS = {"attack_up": 3, "guard": 2, "evade": 1, "regen": 3, "seal": 2}


def describe_item(effect: str, value: float, turns: int = 0) -> str:
    """What an item of the shop does, for the shop's own list."""
    lasting = span(turns if turns > 0 else ITEM_DEFAULT_TURNS.get(effect, 1))
    amount = number(value)
    return {
        "extra_heal": f"heals, with **{amount}%** more health given back",
        "attack_boost": f"attacks at **x{amount}**",
        "guaranteed_crit": "a Crit Gamble that always lands",
        "attack_up": f"**+{amount}%** attack for {lasting}, then attacks",
        "guard": f"**{amount}%** less damage taken for {lasting}, then attacks",
        "evade": f"dodges **{amount}%** of what comes for {lasting}, then attacks",
        "regen": f"heals **{amount}%** of max health each turn for {lasting}, then attacks",
        "seal": f"seals the opponent's Capacity for {lasting}, then attacks",
        "cleanse": "shakes off every seal, burn and weakness, then attacks",
    }.get(effect, "")
