"""
Every ability of the catalogue, played for real. The engine is pure Python, so this runs without Django or
a database: `python battle_tests/test_abilities.py .`

Dodge and the luck of a hit are switched off in the settings below, so a figure is the same on every run.
The sections that are about luck (a chance, a dodge, a gamble) pin `random` themselves.
"""

import random
import sys
from dataclasses import dataclass
from pathlib import Path

# the board is told in emoji, and a Windows console or a redirected file is not always UTF-8
sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
sys.path.insert(0, str(Path(sys.argv[1]) / "extra/battle/battle_app/battle_ext"))
import engine  # noqa: E402

abilities = engine.abilities
CAPACITY = engine.BattleAction.CAPACITY
ATTACK = engine.BattleAction.ATTACK
HEAL = engine.BattleAction.HEAL


@dataclass
class Settings:
    attack_variance_min: float = 1.0  # no variance: a plain hit is the attack stat
    attack_variance_max: float = 1.0
    crit_chance: float = 0.0
    crit_multiplier: float = 2.0
    crit_fail_multiplier: float = 0.5
    dodge_chance: float = 0.0
    heal_percent_min: float = 30.0
    heal_percent_max: float = 30.0
    heal_uses_per_battle: int = 2
    capacity_uses_per_battle: int = 1
    default_capacity_multiplier: float = 1.5
    tier_same_multiplier: float = 1.0
    tier_enemy_1_higher_multiplier: float = 1.0
    tier_enemy_2plus_higher_multiplier: float = 1.0
    tier_enemy_1_lower_multiplier: float = 1.0
    tier_enemy_2plus_lower_multiplier: float = 1.0
    tier_enemy_2plus_lower_bonus_crit_chance: float = 0.0


settings = Settings()
failures: list[str] = []


def check(label, got, want=True):
    ok = got == want
    print(f"  {'PASS' if ok else 'FAIL'}  {label}: {got!r}" + ("" if ok else f"  (wanted {want!r})"))
    if not ok:
        failures.append(label)


def card(effect="", value=0.0, *, name="Tester", pk=1, attack=100, health=1000, turns=0, chance=100.0, message=""):
    return engine.BattleBall(
        instance_id=pk,
        ball_id=pk,
        name=name,
        owner_id=pk,
        health=health,
        max_health=health,
        attack=attack,
        rarity=50.0,
        capacity_name="Trick",
        capacity_effect=effect,
        capacity_value=value,
        capacity_turns=turns,
        capacity_chance=chance,
        capacity_message=message,
    )


def foe(**kwargs):
    return card(name="Foe", pk=2, **kwargs)


def use(attacker, defender, action=CAPACITY, **kwargs):
    return engine.resolve_action(action, attacker, defender, settings, **kwargs)


def turns(ball, key):
    return ball.effects.get(key, {}).get("turns")


print("=== the catalogue ===")
keys = [ability.key for ability in abilities.CATALOGUE]
check("thirty abilities", len(keys), 30)
check("no key twice", len(set(keys)), 30)
check("every key fits the column of the panel (24)", max(len(key) for key in keys) <= 24)
check(
    "each one tells what it does with its numbers",
    [key for key in keys if "{" in abilities.describe(key, 12, 2, 50)],
    [],
)
check("a chance under 100 is told", "50%" in abilities.describe("seal", 1, 2, 50))
check("and a certainty is not", "chance" in abilities.describe("seal", 1, 2, 100), False)
check("the usual length when the row says 0", "2 turns" in abilities.describe("seal", 1, 0))
check("an ability with no power is the plain attack", abilities.describe("burn", 0), abilities.describe("", 0))
check("an unknown ability is the plain attack too", abilities.get("from_the_future").key, "")

print("=== nothing changed for a fight without statuses ===")
a, d = card(), foe()
result = use(a, d, ATTACK)
check("a plain hit is the attack stat", (result.damage, d.health), (100, 900))
a, d = card("damage_multiplier", 2), foe()
check("a strong attack multiplies it", use(a, d).damage, 200)
a, d = card(), foe()
check("a Capacity with no ability hits at the default multiplier", use(a, d).damage, 150)
check("an old card reads back with no status", engine.BattleBall.from_dict({**a.to_dict(), "effects": {}}).effects, {})
stored = a.to_dict()
for key in ("effects", "capacity_turns", "capacity_chance", "capacity_message", "dodge_bonus", "own_capacity"):
    stored.pop(key)
old = engine.BattleBall.from_dict(stored)
check("a card written before abilities falls back on the defaults", (old.effects, old.capacity_chance), ({}, 100.0))

print("=== seal ===")
a, d = card("seal", 1, turns=2), foe(effect="damage_multiplier", value=3)
result = use(a, d)
check("the hit lands at its multiplier", result.damage, 100)
check("and the opponent's Capacity is sealed for 2 turns", turns(d, "sealed"), 2)
result = use(d, a)
check("a sealed Capacity is an attack instead", (result.damage, "sealed" in result.text), (100, True))
check("and is not spent", d.capacity_uses, 0)
engine.end_of_turn(d)
check("the seal loses a turn at the end of each turn of its victim", turns(d, "sealed"), 1)
engine.end_of_turn(d)
check("and lifts", engine.sealed(d), False)
check("the Capacity then works", use(d, a).damage, 300)
random.seed(3)
a, d = card("seal", 1, chance=0.0001), foe()
use(a, d)
check("a chance that fails leaves the hit alone", (d.health, engine.sealed(d)), (900, False))

print("=== stun ===")
a, d = card("stun", 1.5), foe()
result = use(a, d)
check("hits at its multiplier and stuns for 1 turn", (result.damage, turns(d, "stun")), (150, 1))
check("the stunned fighter is to lose its turn", engine.skips_turn(d), True)
engine.end_of_turn(d)
check("the turn it lost is the one that ends the stun", engine.skips_turn(d), False)

print("=== burn ===")
a, d = card("burn", 5, turns=2), foe()
result = use(a, d)
check("a plain hit, and a burn of 2 turns", (result.damage, turns(d, "burn")), (100, 2))
lines = engine.end_of_turn(d)
check("5% of max health at the end of the victim's turn", (d.health, len(lines)), (850, 1))
engine.end_of_turn(d)
check("twice, then it is out", (d.health, engine.has(d, "burn")), (800, False))
d = foe(health=1000)
d.health = 10
engine.add_status(d, "burn", 2, 5)
lines = engine.end_of_turn(d)
check("a burn can defeat", (d.dead, "defeated" in lines[0]), (True, True))

print("=== weaken, armour break, drain ===")
a, d = card("attack_down", 30), foe()
use(a, d)
check("a weakened opponent hits 30% softer", use(d, a, ATTACK).damage, 70)
a, d = card("defense_break", 50, turns=2), foe()
use(a, d)
engine.end_of_turn(d)
check("a broken armour takes 50% more on the caster's next hit", use(a, d, ATTACK).damage, 150)
engine.end_of_turn(d)
check("and on the one after, as written", use(a, d, ATTACK).damage, 150)
engine.end_of_turn(d)
check("then no more", use(a, d, ATTACK).damage, 100)
a, d = card("drain", 20), foe()
use(a, d)
check("a drain takes from one", use(d, a, ATTACK).damage, 80)
engine.end_of_turn(a)
check("and gives to the other", use(a, d, ATTACK).damage, 120)

print("=== heal block ===")
a, d = card("heal_block", 1, turns=2), foe(effect="heal_percent", value=50)
use(a, d)
before = d.health
result = use(d, a, HEAL)
check("a blocked heal is an attack instead, and not spent", (d.health, d.heal_uses, result.damage), (before, 0, 100))
result = use(d, a)
check("a healing Capacity too", (d.health, d.capacity_uses), (before, 0))

print("=== dispel ===")
a, d = card("dispel", 1.2), foe()
engine.add_status(d, "guard", 3, 50)
engine.add_status(d, "attack_up", 3, 50)
engine.add_status(d, "burn", 3, 5)
result = use(a, d)
check("every boost goes", sorted(d.effects), ["burn"])
check("the hit itself still met the guard", result.damage, 60)

print("=== lifesteal, execute, desperation ===")
a, d = card("lifesteal", 50), foe()
a.health = 500
result = use(a, d)
check("half the damage dealt comes back", (result.damage, a.health), (100, 550))
a, d = card("execute", 3), foe()
check("a plain hit on a healthy opponent", use(a, d).damage, 100)
a, d = card("execute", 3), foe()
d.health = 500
check("the full multiplier at half health", use(a, d).damage, 300)
a, d = card("desperation", 3), foe()
check("no more than a plain hit at full health", use(a, d).damage, 100)
a, d = card("desperation", 3), foe()
a.health = 500
check("half way to the multiplier at half health", use(a, d).damage, 200)

print("=== pierce ===")
a, d = card("pierce", 1.3), foe()
engine.add_status(d, "evade", 1, 100)
engine.add_status(d, "guard", 2, 80)
engine.add_status(d, "shield", 2, 500)
result = use(a, d)
check("through an evade, a guard and a shield", (result.damage, result.dodged), (130, False))
check("the shield is left whole", engine._value(d, "shield"), 500)

print("=== flurry, reckless strike, crush, gamble ===")
a, d = card("multi_hit", 4), foe()
result = use(a, d)
check("four hits at half strength", (result.damage, "4 of 4" in result.text), (200, True))
a, d = card("multi_hit", 99), foe()
check("never more than ten", use(a, d).damage, 500)
a, d = card("recoil", 2), foe()
result = use(a, d)
check("a hard hit that costs a quarter of it", (result.damage, a.health), (200, 950))
a, d = card("recoil", 50), foe(health=100000)
a.health = 5
use(a, d)
check("and never defeats its user", (a.health, a.dead), (1, False))
a, d = card("max_hp_damage", 25, attack=1), foe(health=2000)
check("a quarter of the opponent's max health, whatever the attack", use(a, d).damage, 500)
random.seed(5)
a, d = card("gamble", 4), foe(health=100000)
result = use(a, d)
check("a gamble lands between nothing and its ceiling", 1 <= result.damage <= 400)

print("=== evade ===")
a, d = card("evade", 100, turns=1), foe()
result = use(a, d)
check("no hit, the opponent untouched", (result.damage, d.health), (0, 1000))
engine.end_of_turn(a)
check("it holds through the end of the turn it was cast in", turns(a, "evade"), 1)
check("and dodges what comes", use(d, a, ATTACK).dodged, True)
engine.end_of_turn(a)
check("gone after its user's next turn", engine.has(a, "evade"), False)

print("=== shield, guard, reflect, last stand ===")
a, d = card("shield", 30), foe()
use(a, d)
check("a shield of 30% of max health", engine._value(a, "shield"), 300)
result = use(d, a, ATTACK)
check("it takes the hit", (result.damage, a.health, engine._value(a, "shield")), (0, 1000, 200))
d.attack = 500
result = use(d, a, ATTACK)
check(
    "and breaks on a bigger one, the rest going through",
    (result.damage, a.health, engine.has(a, "shield")),
    (300, 700, False),
)
a, d = card("guard", 50), foe()
use(a, d)
check("a guard halves what comes", use(d, a, ATTACK).damage, 50)
a, d = card("reflect", 40), foe()
use(a, d)
use(d, a, ATTACK)
check("a reflect sends 40% back", (a.health, d.health), (900, 960))
a, d = card("reflect", 500), foe(health=50)
use(a, d)
use(d, a, ATTACK)
check("and never defeats the attacker", (d.health, d.dead), (1, False))
a, d = card("endure", 10), foe(attack=5000)
use(a, d)
use(d, a, ATTACK)
check("a last stand leaves it at 10% of max health", (a.health, a.dead), (100, False))
use(d, a, ATTACK)
check("once", a.dead, True)

print("=== power up, focus, regeneration ===")
a, d = card("attack_up", 50, turns=2), foe()
use(a, d)
engine.end_of_turn(a)
check("+50% on the next turn", use(a, d, ATTACK).damage, 150)
engine.end_of_turn(a)
check("and the one after", use(a, d, ATTACK).damage, 150)
engine.end_of_turn(a)
check("then back to its own", use(a, d, ATTACK).damage, 100)
a, d = card("crit_up", 100), foe()
use(a, d)
engine.end_of_turn(a)
result = use(a, d, ATTACK)
check("a focus of 100% makes the next hit a critical one", (result.crit, result.damage), (True, 200))
a, d = card("regen", 10, turns=2), foe()
a.health = 500
use(a, d)
check("nothing on the turn it was cast in", (engine.end_of_turn(a), a.health), ([], 500))
engine.end_of_turn(a)
engine.end_of_turn(a)
check("10% of max health on each of the next two", (a.health, engine.has(a, "regen")), (700, False))

print("=== cleanse and rally ===")
a, d = card("cleanse", 20), foe()
a.health = 500
for key in ("sealed", "burn", "attack_down"):
    engine.add_status(a, key, 3, 10)
engine.add_status(a, "guard", 3, 10)
a.effects.pop("sealed")  # a sealed Capacity could not be used at all
result = use(a, d)
check("the ailments go, the boosts stay, health comes back", (sorted(a.effects), a.health), (["guard"], 700))
a, d = card("rally", 30, turns=2), foe()
mate, fallen = card(name="Mate", pk=3), card(name="Fallen", pk=4)
fallen.health, fallen.dead = 0, True
result = use(a, d, allies=[mate, fallen])
check("a rally hits nobody", (result.damage, d.health), (0, 1000))
check(
    "it raises the caster and the crewmate standing, not the fallen one",
    (turns(a, "attack_up"), turns(mate, "attack_up"), fallen.effects),
    (2, 2, {}),
)
engine.end_of_turn(a)
engine.end_of_turn(d)
check("the caster hits 30% harder on its next turn", use(a, d, ATTACK).damage, 130)
engine.end_of_turn(a)
engine.end_of_turn(a)
check("for its two turns", engine.has(a, "attack_up"), False)
check("the crewmate behind played none: its two turns are whole when it steps in", turns(mate, "attack_up"), 2)
check("and it hits 30% harder then", use(mate, d, ATTACK).damage, 130)
check("alone, a rally is its own", "its own" in use(card("rally", 30), foe()).text)

print("=== the message, and what a dodge costs ===")
a, d = card("stun", 1, message="{user} used confusion on {target}!"), foe()
result = use(a, d)
check("the message comes first, with both names", result.text.split("\n")[0], "*Tester used confusion on Foe!*")
settings.dodge_chance = 1.0
a, d = card("seal", 1), foe()
result = use(a, d)
check("a dodged ability leaves nothing behind", (result.dodged, d.effects), (True, {}))
check("and is spent all the same", a.capacity_uses, 1)
a, d = card("guard", 50), foe()
check("what a fighter casts on itself cannot be dodged", (use(a, d).dodged, engine.has(a, "guard")), (False, True))
settings.dodge_chance = 0.0

print("=== dodge of a season ===")
d = foe()
d.dodge_bonus = 0.2
settings.dodge_chance = 0.15
check("added to the chance of the settings", round(engine.dodge_chance(d, settings), 2), 0.35)
d.dodge_bonus = 5.0
check("never past 90% that way", engine.dodge_chance(d, settings), 0.9)
settings.dodge_chance = 0.0

print("=== items of the shop that leave a status ===")
a, d = card(), foe()
result = use(a, d, ATTACK, item_effect=("attack_up", 50, 3))
check("pills raise the attack of the very hit they are taken with", result.damage, 150)
engine.end_of_turn(a)
check("that turn was the first of the three", turns(a, "attack_up"), 2)
a, d = card(), foe(effect="damage_multiplier", value=2)
use(a, d, ATTACK, item_effect=("seal", 0, 0))
check("an item can seal, for its usual 2 turns", turns(d, "sealed"), 2)
a, d = card(), foe()
engine.add_status(a, "burn", 3, 5)
use(a, d, ATTACK, item_effect=("cleanse", 0, 0))
check("or lift what ails its user", a.effects, {})
a, d = card(), foe()
check("the old items are as they were", use(a, d, ATTACK, item_effect=("attack_boost", 2.0)).damage, 200)
check("each item says what it does", [e for e in abilities.ITEM_STATUSES if not abilities.describe_item(e, 10, 2)], [])

print("=== what the board shows ===")
d = foe()
engine.add_status(d, "burn", 3, 5)
engine.add_status(d, "sealed", 2)
check("each status with the turns it has left", engine.status_icons(d.effects), "🔥3 🔒2")
check("nothing for a fighter with none", engine.status_icons({}), "")
check("a round trip keeps the statuses", engine.BattleBall.from_dict(d.to_dict()).effects, d.effects)

print()
print(f"{'ALL PASS' if not failures else str(len(failures)) + ' FAILURE(S): ' + ', '.join(failures)}")
sys.exit(1 if failures else 0)
