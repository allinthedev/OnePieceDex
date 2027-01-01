"""Exercise the equip rules for real: both modules are pure Python."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(sys.argv[1]) / "extra/battle/battle_app/battle_ext"))
import engine  # noqa: E402
import loadout  # noqa: E402
from loadout import AffinityRule as A  # noqa: E402
from loadout import ResistanceRule as R  # noqa: E402

failures = []


def check(label, got, want):
    ok = got == want
    print(f"  {'PASS' if ok else 'FAIL'}  {label}: {got!r}" + ("" if ok else f"  (wanted {want!r})"))
    if not ok:
        failures.append(label)


# treasure ids
LUFFY, ZORO, KAIDO, BENN, NAMI = 1, 2, 3, 4, 5
GOMU, MERA, MAGU, GORO = 10, 11, 12, 13
WADO, YORU, HASSAIKAI, RIFLE = 20, 21, 22, 23
# group ids, with their sizes: the narrower one must win
WEAPONS, SWORDS, KATANAS, BLUNT, FIREARMS = 100, 101, 102, 103, 104
FRUITS, PARAMECIA, LOGIA = 110, 111, 112
SIZES = {WEAPONS: 31, SWORDS: 20, KATANAS: 9, BLUNT: 2, FIREARMS: 1, FRUITS: 165, PARAMECIA: 97, LOGIA: 13}

rules = [
    A(50, group_id=WEAPONS, pk=1),  # layer 1: anybody, any weapon
    A(50, group_id=FRUITS, pk=2),
    A(200, character_id=LUFFY, item_id=GOMU, pk=3),  # layer 2: the canonical item
    A(200, character_id=ZORO, item_id=WADO, pk=4),
    A(200, character_id=KAIDO, item_id=HASSAIKAI, pk=5),
    A(150, character_id=ZORO, group_id=SWORDS, pk=6),  # layer 3: mastery of a kind
    A(170, character_id=ZORO, group_id=KATANAS, pk=7),
    A(25, character_id=LUFFY, group_id=SWORDS, pk=8),  # he cannot use one
    A(110, character_id=BENN, group_id=FIREARMS, pk=9),
]

print("=== affinity: the most precise layer wins ===")
check("Luffy + his Gomu Gomu", loadout.affinity_percent(rules, LUFFY, GOMU, [FRUITS, PARAMECIA], SIZES, 50), 200)
check(
    "Zoro + Wado (own beats mastery)",
    loadout.affinity_percent(rules, ZORO, WADO, [WEAPONS, SWORDS, KATANAS], SIZES, 50),
    200,
)
check(
    "Zoro + another katana (narrowest group)",
    loadout.affinity_percent(rules, ZORO, YORU, [WEAPONS, SWORDS, KATANAS], SIZES, 50),
    170,
)
check("Zoro + a plain sword", loadout.affinity_percent(rules, ZORO, 29, [WEAPONS, SWORDS], SIZES, 50), 150)
check(
    "Luffy + a sword (cannot use it)",
    loadout.affinity_percent(rules, LUFFY, WADO, [WEAPONS, SWORDS, KATANAS], SIZES, 50),
    25,
)
check("Kaido + Hassaikai", loadout.affinity_percent(rules, KAIDO, HASSAIKAI, [WEAPONS, BLUNT], SIZES, 50), 200)
check("Benn + a firearm (mastery)", loadout.affinity_percent(rules, BENN, RIFLE, [WEAPONS, FIREARMS], SIZES, 50), 110)
check(
    "Benn + a sword (category default)",
    loadout.affinity_percent(rules, BENN, WADO, [WEAPONS, SWORDS, KATANAS], SIZES, 50),
    50,
)
check("Nami + somebody's fruit", loadout.affinity_percent(rules, NAMI, MERA, [FRUITS, LOGIA], SIZES, 50), 50)
check("nothing matches at all: the setting", loadout.affinity_percent([], NAMI, MERA, [FRUITS], SIZES, 40), 40)
check(
    "order of the rules does not matter",
    loadout.affinity_percent(list(reversed(rules)), ZORO, YORU, [WEAPONS, SWORDS, KATANAS], SIZES, 50),
    170,
)

print("=== equipment adds up into the fighter ===")


def fighter(attack=100, health=100):
    return engine.BattleBall(
        instance_id=1,
        ball_id=LUFFY,
        name="Luffy",
        owner_id=1,
        health=health,
        max_health=health,
        attack=attack,
        base_attack=attack,
        base_health=health,
    )


def item(slot, ball_id, attack, health, percent):
    return {
        "slot": slot,
        "instance_id": ball_id,
        "ball_id": ball_id,
        "name": f"item{ball_id}",
        "emoji": "",
        "attack": attack,
        "health": health,
        "percent": percent,
        "group_ids": [],
    }


luffy = fighter()
loadout.apply_equipment(luffy, 10)
check("bare fighter is unchanged", (luffy.attack, luffy.max_health), (100, 100))

luffy.equipment = [item("fruit", GOMU, 600, 500, 200)]
loadout.apply_equipment(luffy, 10)
check("own fruit at 200%", (luffy.attack, luffy.max_health, luffy.health), (1300, 1100, 1100))

luffy.equipment = [item("weapon", WADO, 230, 230, 25)]
loadout.apply_equipment(luffy, 10)
check("a sword he cannot use, 25%", (luffy.attack, luffy.max_health), (158, 158))

luffy.equipment = [item("fruit", GOMU, 600, 500, 200), item("weapon", WADO, 230, 230, 25)]
loadout.apply_equipment(luffy, 10)
# (100 + 1200 + 58) * 1.10 = 1493.8 ; (100 + 1000 + 58) * 1.10 = 1273.8
check("full set adds 10% on the total", (luffy.attack, luffy.max_health), (1494, 1274))
loadout.apply_equipment(luffy, 0)
check("full set bonus can be turned off", (luffy.attack, luffy.max_health), (1358, 1158))

luffy.equipment = []
loadout.apply_equipment(luffy, 10)
check("unequipping everything restores the base", (luffy.attack, luffy.max_health), (100, 100))

legacy = engine.BattleBall(instance_id=1, ball_id=1, name="Old", owner_id=1, health=80, max_health=80, attack=70)
loadout.apply_equipment(legacy, 10)
check(
    "a card with no base recorded keeps its stats", (legacy.attack, legacy.max_health, legacy.base_attack), (70, 80, 70)
)

print("=== the card survives its JSON round trip with equipment ===")
luffy.equipment = [item("fruit", GOMU, 600, 500, 200)]
loadout.apply_equipment(luffy, 10)
check("round trip", engine.BattleBall.from_dict(luffy.to_dict()) == luffy, True)
check("display line", loadout.equipment_line(luffy.equipment), f"item{GOMU} (200%)")
check(
    "full set detection",
    (
        loadout.has_full_set(luffy.equipment),
        loadout.has_full_set([item("fruit", 1, 1, 1, 1), item("weapon", 2, 1, 1, 1)]),
    ),
    (False, True),
)

print("=== an item that weakens its holder ===")
FISHMEN, SAWSHARKS, ARLONG, JACK = 120, 121, 30, 31
wet = {**SIZES, FISHMEN: 20, SAWSHARKS: 2}
sea = [
    *rules,
    A(50, group_id=LOGIA, pk=20),
    A(-50, character_group_id=FISHMEN, group_id=FRUITS, pk=21),
    A(200, character_id=JACK, item_id=MERA, pk=22),
]


def fish(who, what, of, holders):
    return loadout.affinity_percent(sea, who, what, of, wet, 50, holders)


check("a fishman with a Logia: his group's line beats everybody's", fish(ARLONG, MERA, [FRUITS, LOGIA], [FISHMEN]), -50)
check("a fishman with a fruit of his own keeps it", fish(JACK, MERA, [FRUITS, LOGIA], [FISHMEN]), 200)
check("somebody else gets the usual share", fish(NAMI, MERA, [FRUITS, LOGIA], [999]), 50)
check("a fishman with a weapon is not concerned", fish(ARLONG, YORU, [WEAPONS], [FISHMEN]), 50)
sea.append(A(-100, character_group_id=SAWSHARKS, group_id=FRUITS, pk=23))
check("the narrower of two groups he is in wins", fish(ARLONG, MERA, [FRUITS], [FISHMEN, SAWSHARKS]), -100)
check("what it takes away", loadout.contribution(400, -50), -200)

arlong = engine.BattleBall(
    instance_id=9, ball_id=ARLONG, name="Arlong", owner_id=1, health=1500, max_health=1500, attack=500
)
arlong.equipment = [item("fruit", MERA, 400, 1200, -50), item("weapon", YORU, 200, 200, 50)]
loadout.apply_equipment(arlong, 10)
check("the fruit takes away, the weapon adds, no full set bonus", (arlong.attack, arlong.max_health), (400, 1000))
engine.suppress(arlong, ("fruit",), 2, 10)
check("shutting the fruit off is no favour", (arlong.attack, arlong.max_health, arlong.health), (400, 1000, 1000))
engine.release(arlong)
engine.suppress(arlong, ("fruit", "weapon"), 2, 10)
check("shutting both off takes the weapon's share alone", (arlong.attack, arlong.max_health), (300, 900))
engine.release(arlong)
check("and everything is back after it", (arlong.attack, arlong.max_health, arlong.health), (400, 1000, 1000))
arlong.equipment = [item("fruit", MERA, 4000, 12000, -50)]
loadout.apply_equipment(arlong, 10)
check("never under 1", (arlong.attack, arlong.max_health, arlong.health), (1, 1, 1))

print("=== resistances: conditional on what both sides wear ===")
res = [
    R(0.5, character_id=LUFFY, equipped_item_id=GOMU, against_group_id=BLUNT, pk=1),  # rubber vs blunt
    R(0.25, character_id=LUFFY, equipped_item_id=GOMU, against_item_id=GORO, pk=2),  # rubber vs lightning
    R(1.5, equipped_item_id=MERA, against_item_id=MAGU, pk=3),  # anybody: fire loses to magma
    R(1.2, against_group_id=WEAPONS, pk=4),  # a generic rule, to check precision
    R(0.8, character_id=LUFFY, against_group_id=WEAPONS, pk=5),
]
blunt = (HASSAIKAI, [WEAPONS, BLUNT])
check("Luffy with Gomu vs a blunt weapon", loadout.resistance_multiplier(res, LUFFY, [GOMU], [blunt], SIZES), 0.5)
check(
    "Luffy WITHOUT Gomu: the conditional rule is off",
    loadout.resistance_multiplier(res, LUFFY, [], [blunt], SIZES),
    0.8,
)
check(
    "Luffy with Gomu vs Goro Goro",
    loadout.resistance_multiplier(res, LUFFY, [GOMU], [(GORO, [FRUITS, LOGIA])], SIZES),
    0.25,
)
check(
    "anybody wearing Mera vs Magu",
    loadout.resistance_multiplier(res, NAMI, [MERA], [(MAGU, [FRUITS, LOGIA])], SIZES),
    1.5,
)
check("Mera not worn: no weakness", loadout.resistance_multiplier(res, NAMI, [], [(MAGU, [FRUITS, LOGIA])], SIZES), 1.0)
check("attacker wears nothing: nothing triggers", loadout.resistance_multiplier(res, LUFFY, [GOMU], [], SIZES), 1.0)
both = loadout.resistance_multiplier(res, LUFFY, [GOMU], [blunt, (GORO, [FRUITS, LOGIA])], SIZES)
check("weapon and fruit each count once, multiplied", round(both, 4), 0.125)
check("somebody else vs a weapon: the generic rule", loadout.resistance_multiplier(res, NAMI, [], [blunt], SIZES), 1.2)

print("=== resistances: who the attacker is, and a kind of item worn ===")
SWORDSMEN, FISHMEN = 901, 902
named = [
    R(0.05, character_id=LUFFY, equipped_item_id=GOMU, against_character_group_id=SWORDSMEN, pk=11),
    R(1.2, equipped_group_id=FRUITS, against_character_group_id=FISHMEN, pk=12),
    R(0.9, against_character_group_id=SWORDSMEN, pk=13),
    R(0.5, character_id=LUFFY, equipped_item_id=GOMU, against_group_id=BLUNT, pk=14),
]


def named_hit(defender, worn, worn_groups, items, attacker_groups, **more):
    return loadout.resistance_multiplier(
        named,
        defender,
        worn,
        items,
        SIZES,
        attacker_group_ids=attacker_groups,
        defender_equipped_group_ids=worn_groups,
        **more,
    )


check("a swordsman with empty hands vs Luffy with Gomu", named_hit(LUFFY, [GOMU], [FRUITS], [], [SWORDSMEN]), 0.05)
check("Luffy without Gomu: only the rule about anybody", named_hit(LUFFY, [], [], [], [SWORDSMEN]), 0.9)
check("somebody else wearing Gomu: the rule named Luffy", named_hit(NAMI, [GOMU], [FRUITS], [], [SWORDSMEN]), 0.9)
check("an attacker of no group: nothing", named_hit(LUFFY, [GOMU], [FRUITS], [], []), 1.0)
check("a fishman vs anybody wearing a fruit", named_hit(NAMI, [MERA], [FRUITS, LOGIA], [], [FISHMEN]), 1.2)
check("a fishman vs somebody wearing no fruit", named_hit(NAMI, [HASSAIKAI], [WEAPONS, BLUNT], [], [FISHMEN]), 1.0)
check(
    "a swordsman holding a blunt weapon: who they are and what they wear both count",
    round(named_hit(LUFFY, [GOMU], [FRUITS], [blunt], [SWORDSMEN]), 4),
    0.025,
)
check(
    "a fishman who is also a swordsman: one rule a group, multiplied",
    round(named_hit(LUFFY, [GOMU], [FRUITS], [], [SWORDSMEN, FISHMEN]), 4),
    0.06,
)
floored = named_hit(LUFFY, [GOMU], [FRUITS], [blunt], [SWORDSMEN], floor=0.05)
check("the floor of the settings still holds", floored, 0.05)
as_before = loadout.resistance_multiplier(named, LUFFY, [GOMU], [blunt], SIZES)
check("the old call, with no group given, is unchanged", as_before, 0.5)
kinds = [
    R(0.5, equipped_group_id=FRUITS, against_group_id=BLUNT, pk=21),
    R(0.25, equipped_item_id=GOMU, against_group_id=BLUNT, pk=22),
]
check(
    "an exact item worn wins over a kind of item worn",
    loadout.resistance_multiplier(kinds, NAMI, [GOMU], [blunt], SIZES, defender_equipped_group_ids=[FRUITS]),
    0.25,
)
check(
    "another fruit: the rule about the kind",
    loadout.resistance_multiplier(kinds, NAMI, [MERA], [blunt], SIZES, defender_equipped_group_ids=[FRUITS]),
    0.5,
)

print("=== resistances: one attacker, alone or with what they wield ===")
ZORO_ID, KUINA = 801, 802
duel = [
    R(4.0, character_id=ZORO_ID, against_character_id=KUINA, against_item_id=HASSAIKAI, pk=31),
    R(1.5, character_id=ZORO_ID, against_item_id=HASSAIKAI, pk=32),
    R(0.5, character_id=ZORO_ID, against_character_group_id=SWORDSMEN, against_group_id=BLUNT, pk=33),
    R(2.0, against_character_id=NAMI, pk=34),
]


def duel_hit(defender, items, attacker, attacker_groups=()):
    return loadout.resistance_multiplier(
        duel, defender, [], items, SIZES, attacker_group_ids=list(attacker_groups), attacker_id=attacker
    )


check("Kuina wielding the item: her own rule wins over the one for anybody", duel_hit(ZORO_ID, [blunt], KUINA), 4.0)
check("somebody else wielding it: the rule for anybody", duel_hit(ZORO_ID, [blunt], LUFFY), 1.5)
check("Kuina with empty hands: nothing", duel_hit(ZORO_ID, [], KUINA), 1.0)
check("Kuina wielding it against somebody else: nothing", duel_hit(LUFFY, [blunt], KUINA), 1.0)
other_blunt = (HASSAIKAI + 5000, [WEAPONS, BLUNT])
swordsman_hit = duel_hit(ZORO_ID, [other_blunt], LUFFY, [SWORDSMEN])
check("a swordsman with another blunt weapon: the group and the kind", swordsman_hit, 0.5)
check("not a swordsman, same weapon: nothing", duel_hit(ZORO_ID, [other_blunt], LUFFY), 1.0)
check("an exact item wins over a kind, whoever wields it", duel_hit(ZORO_ID, [blunt], LUFFY, [SWORDSMEN]), 1.5)
check("one attacker named, whatever they wear", duel_hit(LUFFY, [], NAMI), 2.0)
check("the same with an item in hand", duel_hit(LUFFY, [other_blunt], NAMI), 2.0)
check("no attacker given, as the older callers do: nothing about one", duel_hit(LUFFY, [], None), 1.0)

print()
print("ALL PASS" if not failures else f"{len(failures)} FAILURE(S): {', '.join(failures)}")
sys.exit(1 if failures else 0)
