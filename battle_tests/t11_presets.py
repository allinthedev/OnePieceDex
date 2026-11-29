"""
Presets: a character saved with a weapon and a devil fruit (`/battle preset save`, `list`, `delete`), and
`/battle add preset:` dropping one into a deck.

The yardstick all along is the deck built by hand: a preset has to leave in the state exactly what
`/battle add` then `/battle equip` leave there, and answer in their words. So most figures here are not
written down: the same cards are put into a deck both ways and the two results are compared.
"""

import asyncio
import sys

sys.path.insert(0, "/work/battle_tests")
import harness as h  # noqa: E402
from django.contrib import admin  # noqa: E402
from django.db import connection  # noqa: E402

BLOCK = 11
r = h.Report("t11_presets")
bm = h.bm
GOMU = "Gomu Gomu no Mi (Gum Gum)"
GORO = "Goro Goro no Mi (Thunder Thunder)"
NO_PLAN = "You don't have a battle being set up right now!"
FROZEN = "You cannot change your deck, you're already ready."
NO_ROLE = "Only characters can fight: ships, crews and the like sit battles out for now."
BOTH = "Give either a character or a preset, not both: a preset already comes with its character."
NEITHER = "Pick a character to add, or one of your presets with `preset:`."
NONE_YET = (
    "You have no preset yet. Save one with `/battle preset save`: a character, and the weapon and devil fruit "
    "they hold."
)
MOVE_IT = "Take it off with `/battle unequip` to move it."
REPAIR = "-# Save it again with `/battle preset save`, or delete it with `/battle preset delete`."


def unknown(name: str) -> str:
    return f"You have no preset named **{name}**. See yours with `/battle preset list`."


def tag(instance_id: int, name: str) -> str:
    return f"#{instance_id:0X} {name}"


async def save(w: h.World, n: int, name: str, character: int, weapon: int | None = None, fruit: int | None = None):
    """`/battle preset save` as Discord runs it: each card read and checked by its own argument first."""
    arguments = {"name": name, "character": await w.arg(n, character, "preset_save", "character")}
    for key, value in (("weapon", weapon), ("fruit", fruit)):
        if value is not None:
            arguments[key] = await w.arg(n, value, "preset_save", key)
    return await w.cmd_with(n, "preset_save", arguments)


async def delete(w: h.World, n: int, name: str):
    return await w.cmd_with(n, "preset_delete", {"name": name})


async def add_preset(w: h.World, n: int, name: str):
    return await w.cmd(n, "add", preset=name)


async def kept(w: h.World, n: int) -> list[tuple]:
    """The presets of player `n` as the table holds them: (name, character, weapon, fruit), by name."""
    rows = bm.BattlePreset.objects.filter(player__discord_id=w.user(n).id).order_by("name")
    return [(row.name, row.character_id, row.weapon_id, row.fruit_id) async for row in rows]


async def listed(w: h.World, n: int) -> str:
    return (await w.cmd(n, "preset_list")).first


def deck(state: dict, side: str = "p1") -> list[tuple]:
    """A deck in short: each character and what it holds."""
    return [(ball["name"], [entry["name"] for entry in ball.get("equipment") or []]) for ball in state[f"{side}_balls"]]


async def wiring(w: h.World):
    group = h.battle_cog.Battle.preset
    r.check(
        "the commands sit under /battle preset",
        (group.name, sorted(c.name for c in group.commands)),
        ("preset", ["delete", "list", "save"]),
    )
    arguments = {
        ("add", "countryball"): "CharacterTransformer",
        ("add", "preset"): "PresetTransformer",
        ("preset_save", "character"): "CharacterTransformer",
        ("preset_save", "weapon"): "WeaponTransformer",
        ("preset_save", "fruit"): "FruitTransformer",
        ("preset_delete", "name"): "PresetTransformer",
    }
    got = {key: type(w.parameter(*key)._annotation).__name__ for key in arguments}
    r.check("each argument has the list made for it", got, arguments)
    required = {key: w.parameter(*key).required for key in arguments}
    wanted = dict.fromkeys(arguments, False) | {("preset_save", "character"): True, ("preset_delete", "name"): True}
    r.check("both arguments of /battle add are optional, the items of a preset too", required, wanted)
    name = w.parameter("preset_save", "name")
    r.check("a preset's name is 1 to 32 characters", (name.min_value, name.max_value), (1, 32))
    typed = await w.parameter("add", "preset")._annotation.transform(h.FakeInteraction(w, w.user(1)), "  my   deck ")
    r.check("a name typed by hand loses its stray spaces", typed, "my deck")
    r.check("ten presets by default", bm.BattleSettings._meta.get_field("max_presets").default, 10)
    r.check("and the cog reads that figure from the settings", (await w.cog.get_settings()).max_presets, 10)


async def commands(w: h.World):
    await w.player(1)
    await w.player(2)
    zoro = await w.give(1, "Roronoa Zoro")
    luffy = await w.give(1, "Monkey D. Luffy")
    wado = await w.give(1, "Wado Ichimonji")
    gomu = await w.give(1, GOMU)
    ship = await w.give(1, "Shark Superb")
    sora = await w.give(1, "Vinsmoke Sora")
    usopp = await w.give(2, "Usopp")

    r.check("list with nothing saved", await listed(w, 1), NONE_YET)
    i = await delete(w, 1, "swords")
    r.check("delete with nothing saved", i.first, unknown("swords"))

    i = await save(w, 1, "  The   Swords ", zoro, weapon=wado, fruit=gomu)
    told = (
        f"Saved preset **The Swords**: `{tag(zoro, 'Roronoa Zoro')}` with `{tag(wado, 'Wado Ichimonji')}` and "
        f"`{tag(gomu, GOMU)}`.\n-# Drop it into a deck with `/battle add preset:The Swords`."
    )
    r.check("save: a character, a weapon and a fruit", i.first, told)
    r.ok("the answer is for the player alone", i.sent[0].ephemeral, "")
    r.check("the row holds the ids of the cards and a tidy name", await kept(w, 1), [("The Swords", zoro, wado, gomu)])
    columns = sorted(field.name for field in bm.BattlePreset._meta.get_fields())
    r.check(
        "and nothing else: no copy of a stat",
        columns,
        ["character", "created_at", "fruit", "id", "name", "player", "updated_at", "weapon"],
    )

    i = await save(w, 1, "captain", luffy)
    r.check(
        "save: a character alone",
        i.first,
        f"Saved preset **captain**: `{tag(luffy, 'Monkey D. Luffy')}`.\n"
        "-# Drop it into a deck with `/battle add preset:captain`.",
    )
    text = await listed(w, 1)
    wanted = (
        "Your presets (2/10)\n"
        f"**captain** — `{tag(luffy, 'Monkey D. Luffy')}`\n"
        f"**The Swords** — `{tag(zoro, 'Roronoa Zoro')}` · weapon `{tag(wado, 'Wado Ichimonji')}` · "
        f"devil fruit `{tag(gomu, GOMU)}`"
    )
    r.check("list: every preset, by name, with what it holds and how many are left", text, wanted)

    # saving again under a name already taken is how a preset is changed
    i = await save(w, 1, "the swords", zoro, fruit=gomu)
    r.ok("saving under the same name, whatever the capitals, replaces", i.first.startswith("Replaced preset"), i.first)
    r.check(
        "one preset, whole: the weapon it no longer names is gone",
        await kept(w, 1),
        [("captain", luffy, None, None), ("the swords", zoro, None, gomu)],
    )

    r.check("nobody else sees them", await listed(w, 2), NONE_YET)
    i = await delete(w, 2, "captain")
    r.check("nor can delete them", (i.first, len(await kept(w, 1))), (unknown("captain"), 2))
    i = await save(w, 2, "captain", usopp)
    r.ok("two players can use the same name", i.said("Saved preset **captain**"), i.first)
    r.check("each keeps their own", (await kept(w, 1))[0][1:2] + (await kept(w, 2))[0][1:2], (luffy, usopp))

    i = await delete(w, 1, "CAPTAIN")
    r.check("delete, whatever the capitals", i.first, "Deleted preset **captain**.")
    r.check("only that one went", (await kept(w, 1), len(await kept(w, 2))), ([("the swords", zoro, None, gomu)], 1))
    r.ok("the cards themselves are still there", await h.BallInstance.objects.filter(pk=luffy).aexists(), "")

    # what /battle add would turn away is not saved either, and in the same words
    before = await kept(w, 1)
    i = await save(w, 1, "x", wado)
    r.ok("a weapon as the character is refused", i.said("A weapon does not fight on its own"), i.first)
    i = await save(w, 1, "x", ship)
    r.check("a ship as the character is refused", i.first, NO_ROLE)
    i = await save(w, 1, "x", sora)
    r.check(
        "a retired character is refused",
        i.first,
        "**Vinsmoke Sora** has been retired from the dex and sits battles out.",
    )
    i = await save(w, 1, "x", zoro, weapon=gomu)
    r.check("a fruit in the weapon slot is refused", i.first, f"`{tag(gomu, GOMU)}` is not a weapon.")
    i = await save(w, 1, "x", zoro, fruit=wado)
    r.check("a weapon in the fruit slot is refused", i.first, f"`{tag(wado, 'Wado Ichimonji')}` is not a devil fruit.")
    i = await save(w, 1, "x", zoro, weapon=zoro)
    r.ok("a character in the weapon slot is refused", i.said("is not a weapon."), i.first)
    i = await save(w, 1, "   ", zoro)
    r.check("a name made of spaces is refused", i.first, "A preset needs a name.")
    for label, cards in (("character", {"character": usopp}), ("weapon", {"character": zoro, "weapon": usopp})):
        try:
            await save(w, 1, "x", **cards)
            r.ok(f"somebody else's card as the {label} is refused before the command runs", False)
        except h.commands.BadArgument as error:
            r.ok(f"somebody else's card as the {label} is refused before the command runs", True, str(error))
    r.check("none of those refusals saved anything", await kept(w, 1), before)


async def limit(w: h.World):
    await w.player(11)
    nami = await w.give(11, "Nami")
    zoro = await w.give(11, "Roronoa Zoro")
    w.override_settings(max_presets=3)
    for name in ("a", "b", "c"):
        await save(w, 11, name, nami)
    i = await save(w, 11, "d", nami)
    full = (
        "You already keep 3 presets, the most there is room for. Delete one with `/battle preset delete`, or "
        "save over one by reusing its name."
    )
    r.check("one more than the settings allow is refused", (i.first, len(await kept(w, 11))), (full, 3))
    r.ok("the list says how many there is room for", (await listed(w, 11)).startswith("Your presets (3/3)"), "")
    i = await save(w, 11, "B", zoro)
    r.ok("saving over one of them still works at the limit", i.said("Replaced preset **B**"), i.first)
    r.check("and changed that one", (await kept(w, 11))[0], ("B", zoro, None, None))
    await delete(w, 11, "a")
    i = await save(w, 11, "d", nami)
    r.ok("deleting one makes room", i.said("Saved preset **d**") and len(await kept(w, 11)) == 3, i.first)

    await delete(w, 11, "d")
    first, second = await asyncio.gather(save(w, 11, "e", nami), save(w, 11, "f", nami))
    outcomes = sorted(i.first.split(" ")[0] for i in (first, second))
    r.check("two saves at once for the last place: one of them gets it", outcomes, ["Saved", "You"])
    r.check("and the table holds three", len(await kept(w, 11)), 3)
    first, second = await asyncio.gather(save(w, 11, "same", zoro), save(w, 11, "SAME", nami))
    r.check("two saves at once under one name do not make two presets", len(await kept(w, 11)), 3)

    # lowering the figure in the panel deletes nothing
    w.override_settings(max_presets=1)
    r.ok("a lowered limit leaves the presets alone", (await listed(w, 11)).startswith("Your presets (3/1)"), "")
    i = await save(w, 11, "g", nami)
    r.ok("and only stops new ones", i.said("You already keep 1 presets"), i.first)
    w.restore_settings()

    def bounds():
        low, high = bm.BattleSettings(max_presets=0), bm.BattleSettings(max_presets=26)
        refused = []
        for row in (low, high):
            try:
                row.clean()
                refused.append(False)
            except Exception as error:
                refused.append("max_presets" in str(error))
        return refused

    r.check("the panel refuses a limit of 0 or above Discord's 25 choices", bounds(), [True, True])


async def by_hand_and_by_preset(w: h.World):
    await w.player(21)
    await w.player(22)
    zoro = await w.give(21, "Roronoa Zoro", attack_bonus=10)
    wado = await w.give(21, "Wado Ichimonji")
    gomu = await w.give(21, GOMU, health_bonus=-5)
    luffy = await w.give(21, "Monkey D. Luffy")
    usopp = await w.give(22, "Usopp")
    await save(w, 21, "swords", zoro, weapon=wado, fruit=gomu)

    i = await add_preset(w, 21, "swords")
    r.check("add preset: with no battle being set up", i.first, NO_PLAN)

    # the preset was saved at x1; the card is then improved and the multiplier turned to x2
    await h.BallInstance.objects.filter(pk=zoro).aupdate(attack_bonus=20)
    w.override_settings(health_multiplier=2.0)

    _, fight = await w.propose(21, 22)
    said = [
        (await w.cmd_card(21, "add", countryball=zoro)).first,
        (await w.cmd_card(21, "equip", item=wado, character=zoro)).first,
        (await w.cmd_card(21, "equip", item=gomu, character=zoro)).first,
    ]
    by_hand = (await fight.state())["p1_balls"]
    board_by_hand = fight.proposal.text()
    await w.close_everything()

    _, fight = await w.propose(21, 22)
    i = await w.cmd(21, "add")
    r.check("add: neither a character nor a preset", i.first, NEITHER)
    i = await w.cmd(21, "add", countryball=await w.arg(21, luffy), preset="swords")
    r.check("add: both a character and a preset", i.first, BOTH)
    r.check("neither refusal touched the deck", (await fight.state())["p1_balls"], [])
    i = await add_preset(w, 21, "nothing like it")
    r.check("add preset: a name that is not one of theirs", i.first, unknown("nothing like it"))
    i = await add_preset(w, 22, "swords")
    r.check("add preset: somebody else's preset is not theirs to use", i.first, unknown("swords"))
    r.check("the opponent's deck stayed empty", (await fight.state())["p2_balls"], [])

    i = await add_preset(w, 21, " SWORDS ")
    r.check("add preset: answers what add and both equips answer, in that order", i.first, "\n".join(said))
    r.ok("for the player alone", i.sent[0].ephemeral and len(i.sent) == 1, "")
    by_preset = (await fight.state())["p1_balls"]
    r.check("the deck holds exactly what the deck built by hand held", by_preset, by_hand)
    card = by_preset[0]
    r.check(
        "the character, its weapon and its fruit",
        deck(await fight.state()),
        [("Roronoa Zoro", ["Wado Ichimonji", GOMU])],
    )
    battle_settings = await w.cog.get_settings()
    fresh = await h.battle_cog.serialize_ball(await w.arg(21, zoro), w.user(21).id, w.bot, battle_settings)
    r.check(
        "stats are read when it is added: the card as it is now, health at today's x2",
        (card["base_attack"], card["base_health"]),
        (fresh.attack, fresh.health),
    )
    r.check("the Battle Plan shows the same thing either way", fight.proposal.text(), board_by_hand)
    r.ok("and it does show the items", "Wado Ichimonji" in fight.proposal.text(), "")

    # the same checks as by hand
    i = await add_preset(w, 21, "swords")
    again = await w.cmd_card(21, "add", countryball=zoro)
    r.check("a preset whose character is already in the deck: add's own refusal", i.first, again.first)
    r.ok("which is the one about adding twice", "twice" in i.first, i.first)
    r.check("and the deck did not move", (await fight.state())["p1_balls"], by_hand)

    await save(w, 21, "thief", luffy, weapon=wado, fruit=gomu)
    i = await add_preset(w, 21, "thief")
    held = f"That one is already on **Roronoa Zoro**. {MOVE_IT}"
    wanted = (
        f"Added `{tag(luffy, 'Monkey D. Luffy')}`!\n"
        f"⚠️ The weapon of **thief** was left out: {held}\n"
        f"⚠️ The devil fruit of **thief** was left out: {held}"
    )
    r.check("items already held by another character: the character goes in, the items are left out", i.first, wanted)
    r.check(
        "nothing was taken from the character holding them",
        deck(await fight.state()),
        [("Roronoa Zoro", ["Wado Ichimonji", GOMU]), ("Monkey D. Luffy", [])],
    )

    # the opponent, at the same table, with their own
    await save(w, 22, "swords", usopp)
    i = await add_preset(w, 22, "swords")
    r.check("the opponent's preset of the same name is their own", i.first, f"Added `{tag(usopp, 'Usopp')}`!")
    r.check("and went into their deck", deck(await fight.state(), "p2"), [("Usopp", [])])

    ready = await fight.ready(21)
    i = await add_preset(w, 21, "swords")
    r.check("add preset once Ready", (ready.first[:7], i.first), ("Waiting", FROZEN))
    await fight.ready(22)
    r.check("a deck built from presets fights", await fight.status(), "active")
    i = await add_preset(w, 21, "swords")
    r.check("add preset during a battle", i.first, NO_PLAN)
    await fight.act(21, "forfeit")
    w.restore_settings()
    r.check("the presets are still there once the battle is over", len(await kept(w, 21)), 2)


async def deck_rules(w: h.World):
    await w.player(31)
    await w.player(32)
    zoro = await w.give(31, "Roronoa Zoro")
    nami = await w.give(31, "Nami")
    wado = await w.give(31, "Wado Ichimonji")
    yoru = await w.give(31, "Yoru")
    gomu = await w.give(31, GOMU)
    await w.give(32, "Usopp")
    await save(w, 31, "zoro", zoro, weapon=wado, fruit=gomu)
    await save(w, 31, "nami", nami, weapon=yoru)

    _, fight = await w.propose(31, 32, max_size=1)
    await add_preset(w, 31, "nami")
    i = await add_preset(w, 31, "zoro")
    r.ok("a full deck refuses a preset as it refuses a character", i.said("cannot add more than 1"), i.first)
    r.check("and nothing of it got in, items included", deck(await fight.state()), [("Nami", ["Yoru"])])
    await w.close_everything()

    # a preset only adds: what the deck already holds is handled as by hand
    _, fight = await w.propose(31, 32)
    await w.cmd_card(31, "add", countryball=nami)
    await w.cmd_card(31, "equip", item=wado, character=nami)
    i = await add_preset(w, 31, "zoro")
    r.ok(
        "an item lent by hand to somebody else is left where it is",
        i.said("The weapon of **zoro** was left out: That one is already on **Nami**."),
        i.first,
    )
    r.ok("the other item still follows", i.said(f"**Roronoa Zoro** now holds **{GOMU}**"), i.first)
    r.check("the deck after that", deck(await fight.state()), [("Nami", ["Wado Ichimonji"]), ("Roronoa Zoro", [GOMU])])
    # and what a preset put in is changed with the usual commands
    i = await w.cmd_card(31, "unequip", item=gomu)
    r.ok("an item that came with a preset can be taken back", i.said("Took"), i.first)
    i = await w.cmd_card(31, "remove", countryball=zoro)
    r.ok("a character that came with a preset can be removed", i.said("Removed"), i.first)
    i = await add_preset(w, 31, "zoro")
    r.ok("and the preset added again", i.said("Added") and i.said(GOMU), i.first)
    await w.close_everything()


async def broken(w: h.World):
    await w.player(41)
    await w.player(42)
    zoro = await w.give(41, "Roronoa Zoro")
    luffy = await w.give(41, "Monkey D. Luffy")
    nami = await w.give(41, "Nami")
    wado = await w.give(41, "Wado Ichimonji")
    enma = await w.give(41, "Enma")
    gomu = await w.give(41, GOMU)
    goro = await w.give(41, GORO)
    await w.give(42, "Usopp")
    await save(w, 41, "zoro", zoro, weapon=wado, fruit=gomu)
    await save(w, 41, "luffy", luffy, weapon=enma, fruit=goro)
    await save(w, 41, "nami", nami)

    # -- an item left the player
    await w.hand_over(wado, 42)
    lost = f"**Wado Ichimonji** (`#{wado:0X}`) is no longer yours."
    text = await listed(w, 41)
    wanted = (
        f"⚠️ **zoro** — `{tag(zoro, 'Roronoa Zoro')}` · weapon `{tag(wado, 'Wado Ichimonji')}` · "
        f"devil fruit `{tag(gomu, GOMU)}`\n-# ┗ Broken: {lost}"
    )
    r.ok("list: a preset whose weapon was traded away is shown as broken, with the reason", wanted in text, text)
    r.ok("list: the others are not marked", f"\n**nami** — `{tag(nami, 'Nami')}`" in text, "")
    r.check("the preset was not deleted", len(await kept(w, 41)), 3)

    _, fight = await w.propose(41, 42)
    i = await add_preset(w, 41, "zoro")
    lines = i.first.split("\n")
    r.check("add: the character goes in", lines[0], f"Added `{tag(zoro, 'Roronoa Zoro')}`!")
    r.check("add: the lost weapon is left out, and said so", lines[1], f"⚠️ The weapon of **zoro** was left out: {lost}")
    r.ok("add: the fruit still follows", lines[2].startswith(f"**Roronoa Zoro** now holds **{GOMU}**"), lines[2])
    r.check("the deck holds what could be added", deck(await fight.state()), [("Roronoa Zoro", [GOMU])])
    r.ok("no full-set bonus is claimed for one item", "together" not in i.first, "")

    # -- the character left the player
    await w.hand_over(luffy, 42)
    gone = f"**Monkey D. Luffy** (`#{luffy:0X}`) is no longer yours."
    before = (await fight.state())["p1_balls"]
    i = await add_preset(w, 41, "luffy")
    r.check(
        "add: a preset whose character was traded away explains",
        i.first,
        f"Preset **luffy** cannot be added: {gone}\n{REPAIR}",
    )
    r.check("and adds nothing, not even its items", (await fight.state())["p1_balls"], before)
    r.ok("list says the same", f"-# ┗ Broken: {gone}" in await listed(w, 41), "")
    i = await add_preset(w, 42, "luffy")
    r.check("the new owner of the card did not get the preset with it", i.first, unknown("luffy"))

    # -- a card traded away after the preset put it in the deck: Ready still checks, as for any card
    await w.hand_over(gomu, 42)
    i = await fight.ready(41)
    r.ok(
        "Ready still takes out what left after a preset was added", i.said("No longer yours") and i.said(GOMU), i.first
    )
    await w.close_everything()

    # -- deleted cards: the flag every command of the bot sets, then the row itself
    await h.BallInstance.all_objects.filter(pk=enma).aupdate(deleted=True)
    try:
        await h.BallInstance.all_objects.filter(pk=goro).adelete()
        r.ok("deleting the row of a card a preset names does not fail", True)
    except Exception as error:
        r.ok("deleting the row of a card a preset names does not fail", False, repr(error))
    await w.hand_over(luffy, 41)
    text = await listed(w, 41)
    for label, kind, pk in (("marked as deleted", "weapon", enma), ("whose row is gone", "devil fruit", goro)):
        told = f"-# ┗ Broken: The {kind} card `#{pk:0X}` no longer exists."
        r.ok(f"list: a card {label} is named by its id", told in text, text)
    _, fight = await w.propose(41, 42)
    i = await add_preset(w, 41, "luffy")
    r.check(
        "add: both are left out, the character goes in",
        (i.first.count("was left out"), i.first.count("no longer exists"), deck(await fight.state())),
        (2, 2, [("Monkey D. Luffy", [])]),
    )
    r.check("the preset still names them", (await kept(w, 41))[0], ("luffy", luffy, enma, goro))
    await h.BallInstance.all_objects.filter(pk=nami).aupdate(deleted=True)
    i = await add_preset(w, 41, "nami")
    told = f"Preset **nami** cannot be added: The character card `#{nami:0X}` no longer exists.\n{REPAIR}"
    r.check("add: a preset whose character was deleted explains", i.first, told)
    await h.BallInstance.all_objects.filter(pk=nami).aupdate(deleted=False)
    await w.close_everything()

    # -- retired from the dex since. The bot reads that from its cache, which is all that is changed here
    await w.hand_over(wado, 41)
    await w.hand_over(gomu, 41)
    retired_note = "has been retired from the dex and sits battles out."
    sword = h.bd.balls[h.BALL["Wado Ichimonji"]]
    swordsman = h.bd.balls[h.BALL["Roronoa Zoro"]]
    _, fight = await w.propose(41, 42)
    try:
        sword.enabled = False
        r.ok(
            "list: a retired item breaks the preset",
            f"Broken: **Wado Ichimonji** {retired_note}" in await listed(w, 41),
            "",
        )
        i = await add_preset(w, 41, "zoro")
        told = f"⚠️ The weapon of **zoro** was left out: **Wado Ichimonji** {retired_note}"
        r.ok("add: a retired item is left out in equip's own words", told in i.first.split("\n"), i.first)
        r.check("the character and the other item went in", deck(await fight.state()), [("Roronoa Zoro", [GOMU])])
        await w.cmd_card(41, "remove", countryball=zoro)
        swordsman.enabled = False
        i = await add_preset(w, 41, "zoro")
        told = f"Preset **zoro** cannot be added: **Roronoa Zoro** {retired_note}\n{REPAIR}"
        r.check("add: a retired character keeps the preset out", (i.first, deck(await fight.state())), (told, []))
    finally:
        sword.enabled = True
        swordsman.enabled = True

    # -- a card that no longer plays the part it was saved for: the panel moved the groups around
    w.override_settings(weapon_group_id=h.GROUP["Devil fruits"])
    text = await listed(w, 41)
    r.ok("list: a weapon that is no longer one", "Broken: **Wado Ichimonji** is no longer a weapon." in text, text)
    r.ok(
        "list: a fruit now counted as a weapon is no longer a fruit",
        f"Broken: **{GOMU}** is no longer a devil fruit." in text,
        "",
    )
    i = await add_preset(w, 41, "zoro")
    r.check(
        "add: neither slips into the other slot",
        (i.first.count("was left out"), deck(await fight.state())),
        (2, [("Roronoa Zoro", [])]),
    )
    await w.cmd_card(41, "remove", countryball=zoro)
    w.override_settings(character_group_id=h.GROUP["Weapons"])
    i = await add_preset(w, 41, "zoro")
    told = f"Preset **zoro** cannot be added: **Roronoa Zoro** is no longer a character.\n{REPAIR}"
    r.check("add: a character that is no longer one keeps the preset out", i.first, told)
    w.restore_settings()

    # -- repaired by saving it again
    i = await add_preset(w, 41, "zoro")
    r.ok("with the groups back, the preset works again as it is", i.said("Weapon and fruit together"), i.first)
    await save(w, 41, "luffy", luffy)
    text = await listed(w, 41)
    r.ok("saving a broken preset again repairs it", f"\n**luffy** — `{tag(luffy, 'Monkey D. Luffy')}`\n" in text, text)
    await w.close_everything()


async def lists(w: h.World):
    await w.player(51)
    await w.player(52)
    zoro = await w.give(51, "Roronoa Zoro")
    luffy = await w.give(51, "Monkey D. Luffy")
    nami = await w.give(51, "Nami")
    wado = await w.give(51, "Wado Ichimonji")
    gomu = await w.give(51, GOMU)
    await w.give(51, "Shark Superb")
    usopp = await w.give(52, "Usopp")

    def hexa(*instance_ids: int) -> list[str]:
        return [f"{pk:X}" for pk in instance_ids]

    def values(options: list[tuple[str, str]]) -> list[str]:
        return [value for _, value in options]

    r.check(
        "/battle preset save character lists characters only",
        values(await w.options(51, "preset_save", "character")),
        hexa(luffy, zoro, nami),
    )
    r.check("weapon lists weapons only", values(await w.options(51, "preset_save", "weapon")), hexa(wado))
    r.check("fruit lists devil fruits only", values(await w.options(51, "preset_save", "fruit")), hexa(gomu))
    r.check(
        "typing narrows them as everywhere", values(await w.options(51, "preset_save", "character", "zor")), hexa(zoro)
    )
    r.check("a fruit's name finds nothing under weapon", await w.options(51, "preset_save", "weapon", "gomu"), [])

    r.check("/battle add preset lists nothing when nothing is saved", await w.options(51, "add", "preset"), [])
    await save(w, 51, "swords", zoro, weapon=wado, fruit=gomu)
    await save(w, 51, "Captain", luffy, fruit=gomu)
    await save(w, 51, "alone", nami)
    await save(w, 52, "sniper", usopp)
    wanted = [
        ("alone — Nami", "alone"),
        (f"Captain — Monkey D. Luffy — holds {GOMU}", "Captain"),
        (f"swords — Roronoa Zoro — holds Wado Ichimonji, {GOMU}", "swords"),
    ]
    options = await w.options(51, "add", "preset")
    r.check("/battle add preset lists the player's presets: name, character, what it holds", options, wanted)
    r.check("/battle preset delete lists the same", await w.options(51, "preset_delete", "name"), wanted)
    r.check(
        "somebody else gets their own and nothing of ours",
        await w.options(52, "add", "preset"),
        [("sniper — Usopp", "sniper")],
    )
    r.check("typing part of a name narrows it", values(await w.options(51, "add", "preset", "CAP")), ["Captain"])
    r.check("typing a character finds its preset", values(await w.options(51, "add", "preset", "zoro")), ["swords"])
    r.check(
        "typing an item finds who holds it", values(await w.options(51, "add", "preset", "gomu")), ["Captain", "swords"]
    )
    r.check("typing something that is not there finds nothing", await w.options(51, "add", "preset", "usopp"), [])
    r.check(
        "no battle is needed to be offered the list",
        await bm.BattleSession.objects.filter(player1__discord_id=w.user(51).id).acount(),
        0,
    )

    await w.hand_over(wado, 52)
    options = await w.options(51, "add", "preset")
    told = f"⚠ swords — broken: Wado Ichimonji (#{wado:0X}) is no longer yours."
    r.check("a broken preset is still listed, marked, with the reason in plain text", options[2], (told, "swords"))
    r.check(
        "what is picked is the name, so the command can explain",
        (await add_preset(w, 51, options[2][1])).first,
        NO_PLAN,
    )

    # as many presets as the panel can allow, under the longest names
    await w.player(53)
    battle_settings = await w.cog.get_settings()
    characters = [b for b in h.bd.groups[h.GROUP["Characters"]].balls if b.enabled]
    longest = max(characters, key=lambda b: (len(b.country), b.pk))
    gear = {}
    for slot, group in (("weapon", "Weapons"), ("fruit", "Devil fruits")):
        pool = [b for b in h.bd.groups[h.GROUP[group]].balls if b.enabled]
        gear[slot] = await w.give(53, max(pool, key=lambda b: (len(b.country), b.pk)).pk)
    bearer = await w.give(53, longest.pk)
    w.override_settings(max_presets=25)
    for number in range(26):
        await save(w, 53, f"{number:02d} " + "n" * 29, bearer, **gear)
    many = await w.options(53, "add", "preset")
    lengths = [len(label) for label, _ in many]
    r.check(
        "twenty-five presets with long names: 25 choices, none over Discord's 100 characters",
        (len(await kept(w, 53)), len(many), max(lengths) <= 100, max(lengths) == 100),
        (25, 25, True, True),
    )
    text = (await w.cmd(53, "preset_list")).sent[0]
    r.ok("and the list of them fits in one embed", len(text.embed.description) <= 4096, len(text.embed.description))
    w.restore_settings()
    del battle_settings


async def together(w: h.World):
    await w.player(61)
    await w.player(62)
    zoro = await w.give(61, "Roronoa Zoro")
    luffy = await w.give(61, "Monkey D. Luffy")
    nami = await w.give(61, "Nami")
    wado = await w.give(61, "Wado Ichimonji")
    enma = await w.give(61, "Enma")
    gomu = await w.give(61, GOMU)
    usopp = await w.give(62, "Usopp")
    kabuto = await w.give(62, "Kabuto")
    await save(w, 61, "zoro", zoro, weapon=wado, fruit=gomu)
    await save(w, 61, "luffy", luffy, weapon=enma)
    await save(w, 61, "rival", nami, weapon=wado)
    await save(w, 62, "usopp", usopp, weapon=kabuto)
    # what a round trip to Discord costs: the window two commands sent together land in
    w.latency = 0.05

    _, fight = await w.propose(61, 62)
    first, second = await asyncio.gather(add_preset(w, 61, "zoro"), add_preset(w, 61, "luffy"))
    r.ok(
        "two different presets at once: both are told they were added", first.said("Added") and second.said("Added"), ""
    )
    r.check(
        "and both are in the deck, each with its items",
        sorted(deck(await fight.state())),
        [("Monkey D. Luffy", ["Enma"]), ("Roronoa Zoro", ["Wado Ichimonji", GOMU])],
    )
    await w.close_everything()

    _, fight = await w.propose(61, 62)
    first, second = await asyncio.gather(add_preset(w, 61, "zoro"), add_preset(w, 61, "zoro"))
    told = sorted(("Added" if i.said("Added") else "twice" if i.said("twice") else i.first) for i in (first, second))
    r.check("the same preset twice at once: added once, refused once", told, ["Added", "twice"])
    r.check("one Zoro in the deck, armed once", deck(await fight.state()), [("Roronoa Zoro", ["Wado Ichimonji", GOMU])])
    await w.close_everything()

    _, fight = await w.propose(61, 62)
    first, second = await asyncio.gather(add_preset(w, 61, "zoro"), add_preset(w, 61, "rival"))
    state = await fight.state()
    holders = [name for name, held in deck(state) if "Wado Ichimonji" in held]
    left_out = [i.said("The weapon of") and i.said("was left out") for i in (first, second)]
    r.check(
        "two presets sharing a weapon at once: both characters in, one holds it",
        (len(deck(state)), len(holders)),
        (2, 1),
    )
    r.check("and the other one was told its weapon was left out", sorted(left_out), [False, True])
    await w.close_everything()

    _, fight = await w.propose(61, 62)
    first, second = await asyncio.gather(add_preset(w, 61, "zoro"), add_preset(w, 62, "usopp"))
    state = await fight.state()
    r.check(
        "both players adding a preset at once: neither deck loses the other's change",
        (deck(state, "p1"), deck(state, "p2")),
        ([("Roronoa Zoro", ["Wado Ichimonji", GOMU])], [("Usopp", ["Kabuto"])]),
    )
    r.ok(
        "the Battle Plan ends up showing both",
        all(name in fight.proposal.text() for name in ("Roronoa Zoro", "Usopp", "Kabuto", "Wado")),
        "",
    )
    await w.close_everything()

    _, fight = await w.propose(61, 62, max_size=1)
    first, second = await asyncio.gather(add_preset(w, 61, "zoro"), add_preset(w, 61, "luffy"))
    told = sorted(
        ("Added" if i.said("Added") else "full" if i.said("cannot add more than 1") else i.first)
        for i in (first, second)
    )
    r.check(
        "two presets at once for the last place of a deck: one gets it",
        (told, len(deck(await fight.state()))),
        (["Added", "full"], 1),
    )
    await w.close_everything()

    _, fight = await w.propose(61, 62)
    first, second = await asyncio.gather(add_preset(w, 61, "zoro"), w.cmd_card(61, "add", countryball=zoro))
    told = sorted(("Added" if i.said("Added") else "twice" if i.said("twice") else i.first) for i in (first, second))
    r.check("a preset and its own character by hand at once: one of the two", told, ["Added", "twice"])
    r.check("one card in the deck", len((await fight.state())["p1_balls"]), 1)
    w.latency = 0.0
    await w.close_everything()


def table_facts() -> dict:
    """What the database itself says of the table: its foreign keys, and what deleting a player does to it."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT a.attname, c.confdeltype FROM pg_constraint c "
            "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey) "
            "WHERE c.conrelid = 'battlepreset'::regclass AND c.contype = 'f'"
        )
        return {name: bytes(action).decode() if not isinstance(action, str) else action for name, action in cursor}


def delete_behind_django(player_id: int) -> int:
    """Delete a player with plain SQL, as Django does when the battle package is not installed."""
    with connection.cursor() as cursor:
        cursor.execute('DELETE FROM "player" WHERE "id" = %s', [player_id])
        return cursor.rowcount


def admin_rows(player_ids: list[int]) -> dict:
    """The presets of these players as the admin page lists them."""
    page = admin.site._registry[bm.BattlePreset]
    rows = page.get_queryset(None).filter(player_id__in=player_ids)
    return {
        row.name: (page.character_card(row), page.weapon_card(row), page.fruit_card(row), page.usable(row))
        for row in rows
    }


async def lasting(w: h.World):
    owner = await w.player(71)
    other = await w.player(72)
    zoro = await w.give(71, "Roronoa Zoro")
    wado = await w.give(71, "Wado Ichimonji")
    gomu = await w.give(71, GOMU)
    usopp = await w.give(72, "Usopp")
    await save(w, 71, "zoro", zoro, weapon=wado, fruit=gomu)
    await save(w, 71, "bare", zoro)
    await save(w, 72, "usopp", usopp)

    # a restart: the process is gone, every open battle is called off
    _, fight = await w.propose(71, 72)
    await add_preset(w, 71, "zoro")
    await w.reload(ready=False)
    r.check("the battle left open was called off by the restart", await fight.status(), "cancelled")
    r.check("the presets were not", (len(await kept(w, 71)), len(await kept(w, 72))), (2, 1))
    _, fight = await w.propose(71, 72)
    i = await add_preset(w, 71, "zoro")
    r.ok(
        "and work in the next battle, after a restart", i.said("Added") and i.said("Weapon and fruit together"), i.first
    )
    await w.reload(ready=True)
    r.ok("a reload of the package keeps them too", (await listed(w, 71)).startswith("Your presets (2/10)"), "")
    await w.close_everything()

    # the admin page
    await w.hand_over(wado, 72)
    await h.BallInstance.all_objects.filter(pk=gomu).aupdate(deleted=True)
    rows = await h.sync_to_async(admin_rows)([owner.pk, other.pk])
    wanted = {
        "zoro": (
            tag(zoro, "Roronoa Zoro"),
            tag(wado, "Wado Ichimonji") + " (no longer theirs)",
            f"#{gomu:0X} (gone)",
            False,
        ),
        "bare": (tag(zoro, "Roronoa Zoro"), "-", "-", True),
        "usopp": (tag(usopp, "Usopp"), "-", "-", True),
    }
    r.check("the admin page lists every preset, broken ones included, and says what is wrong", rows, wanted)
    page = admin.site._registry[bm.BattlePreset]
    r.check(
        "it is read-only: nothing added or edited from the panel",
        (page.has_add_permission(None), page.has_change_permission(None)),
        (False, False),
    )

    # deleting a player's data
    facts = await h.sync_to_async(table_facts)()
    r.check(
        "the only foreign key of the table is the player, cascading in the database itself", facts, {"player_id": "c"}
    )
    await bm.BattlePreset.objects.acreate(player=other, name="of somebody else's cards", character_id=zoro)
    deleted, _ = await h.Player.objects.filter(pk=owner.pk).adelete()
    r.ok("deleting a player through Django goes through, cards and presets with them", deleted > 0, deleted)
    r.check("their presets are gone", await bm.BattlePreset.objects.filter(player_id=owner.pk).acount(), 0)
    text = await listed(w, 72)
    r.ok(
        "a preset of another player naming one of the deleted cards stays, broken",
        f"The character card `#{zoro:0X}` no longer exists." in text and "**usopp**" in text,
        text,
    )
    # with the package switched off Django knows nothing of the table: only the database can cascade.
    # The player deleted that way owns nothing but presets, every other table being Django's to empty
    lonely = await w.player(73)
    await bm.BattlePreset.objects.acreate(player=lonely, name="left behind", character_id=usopp)
    try:
        gone = await h.sync_to_async(delete_behind_django)(lonely.pk)
        r.check("deleting a player behind Django's back, as with the package off, goes through", gone, 1)
    except Exception as error:
        r.ok("deleting a player behind Django's back, as with the package off, goes through", False, repr(error))
    r.check(
        "and the database took their presets along",
        await bm.BattlePreset.objects.filter(player_id=lonely.pk).acount(),
        0,
    )
    r.check("leaving everybody else's", len(await kept(w, 72)), 2)


async def main(w: h.World):
    await r.scenario("which command, which argument, which list", wiring, w)
    await r.scenario("save, list, replace, delete", commands, w)
    await r.scenario("the limit", limit, w)
    await r.scenario("/battle add: a character or a preset, and the same deck either way", by_hand_and_by_preset, w)
    await r.scenario("the rules of a deck apply to a preset", deck_rules, w)
    await r.scenario("a preset whose cards left, were deleted, retired or changed role", broken, w)
    await r.scenario("the lists under the arguments", lists, w)
    await r.scenario("two commands at once", together, w)
    await r.scenario("restarts, the admin page, and deleting a player", lasting, w)
    r.check("no callback raised along the way", [repr(e) for e in w.errors], [])


h.run(BLOCK, main)
r.finish()
