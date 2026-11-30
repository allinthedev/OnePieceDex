"""
The rules a battle is proposed with (`/battle start min_rarity: max_rarity:`): what they keep out of a deck,
for a character, a weapon and a devil fruit alike, by hand and through a preset, and where they are shown.

The rarities used all along are read from the dex at the top of the file rather than written down, since they
are the panel's to change; the scenarios only need them in the order checked by `the_dex`. With the dump of
November 2026: Gomu Gomu 1, Yoru 1, Luffy 5, Wado 9, Enma 12, Goro Goro 12, Zoro 18, Nami 33, Usopp 33,
Kabuto 38.
"""

import sys

sys.path.insert(0, "/work/battle_tests")
import harness as h  # noqa: E402
from battle_app.battle_ext import battle_rules  # noqa: E402

BLOCK = 12
r = h.Report("t12_rules")
bm = h.bm
GOMU = "Gomu Gomu no Mi (Gum Gum)"
GORO = "Goro Goro no Mi (Thunder Thunder)"
LUFFY, ZORO, NAMI, USOPP = "Monkey D. Luffy", "Roronoa Zoro", "Nami", "Usopp"
WADO, ENMA, YORU, KABUTO = "Wado Ichimonji", "Enma", "Yoru", "Kabuto"
SCALE = "(the lower the number, the rarer the treasure)"
FAMILY = "for characters, weapons and devil fruits alike"


def rarity(name: str) -> float:
    return h.bd.balls[h.BALL[name]].rarity


def shown(value: float) -> str:
    return f"{value:g}"


def too_rare(name: str, allowed: str) -> str:
    return (
        f"**{name}** is too rare for this battle: its rarity is **{shown(rarity(name))}**, and the rules take "
        f"{allowed} {SCALE}."
    )


def too_common(name: str, allowed: str) -> str:
    return (
        f"**{name}** is too common for this battle: its rarity is **{shown(rarity(name))}**, and the rules take "
        f"{allowed} {SCALE}."
    )


def between(low: float, high: float) -> str:
    return f"only rarities from **{shown(low)}** to **{shown(high)}**"


def no_rarer(low: float) -> str:
    return f"nothing rarer than rarity **{shown(low)}**"


def no_commoner(high: float) -> str:
    return f"nothing more common than rarity **{shown(high)}**"


def tag(instance_id: int, name: str) -> str:
    return f"#{instance_id:0X} {name}"


def deck(state: dict, side: str = "p1") -> list[tuple]:
    """A deck in short: each character and what it holds."""
    return [(ball["name"], [entry["name"] for entry in ball.get("equipment") or []]) for ball in state[f"{side}_balls"]]


def hexa(*instance_ids: int) -> list[str]:
    return [f"{pk:X}" for pk in instance_ids]


def values(options: list[tuple[str, str]]) -> list[str]:
    return [value for _, value in options]


async def propose(w: h.World, a: int, b: int, **arguments):
    """`/battle start` with whatever rules are given, the way `World.propose` does it without any."""
    await w.player(a)
    await w.player(b)
    interaction = await w.cmd(a, "start", opponent=w.user(b), **arguments)
    proposal = next((m for m in interaction.sent if isinstance(m.view, h.battle_cog.BattleProposalView)), None)
    if proposal is None:
        return interaction, None
    return interaction, h.Fight(w, a, b, proposal, proposal.view.session_id)


async def add(w: h.World, n: int, instance_id: int) -> str:
    return (await w.cmd_card(n, "add", countryball=instance_id)).first


async def equip(w: h.World, n: int, item: int, character: int) -> str:
    return (await w.cmd_card(n, "equip", item=item, character=character)).first


async def save(w: h.World, n: int, name: str, character: int, weapon: int | None = None, fruit: int | None = None):
    arguments = {"name": name, "character": await w.arg(n, character, "preset_save", "character")}
    for key, value in (("weapon", weapon), ("fruit", fruit)):
        if value is not None:
            arguments[key] = await w.arg(n, value, "preset_save", key)
    return await w.cmd_with(n, "preset_save", arguments)


async def the_dex(w: h.World):
    """The scenarios below lean on the order of these rarities, not on their values."""
    order = [rarity(name) for name in (GOMU, LUFFY, WADO, ENMA, ZORO, NAMI, KABUTO)]
    r.ok("the rarities the scenarios are built on are in the expected order", order == sorted(set(order)), order)
    r.check("Yoru is as rare as the Gomu Gomu", rarity(YORU), rarity(GOMU))
    r.check("Goro Goro is as rare as Enma", rarity(GORO), rarity(ENMA))
    r.check("Usopp is as rare as Nami", rarity(USOPP), rarity(NAMI))


async def wiring(w: h.World):
    for name in ("min_rarity", "max_rarity"):
        parameter = w.parameter("start", name)
        r.check(
            f"/battle start {name}: optional, a whole number, never negative",
            (parameter.required, parameter.type.name, parameter.min_value, parameter.default),
            (False, "integer", 0, None),
        )
        text = str(parameter.description)
        r.ok(f"its description fits Discord's 100 characters ({len(text)})", len(text) <= 100, text)
    low = str(w.parameter("start", "min_rarity").description)
    high = str(w.parameter("start", "max_rarity").description)
    r.ok(
        "min_rarity says it is the RAREST allowed and which way the scale goes", "RAREST" in low and "rarer" in low, low
    )
    r.ok("max_rarity says it is the MOST COMMON allowed", "MOST COMMON" in high and "more common" in high, high)
    r.ok("both say items are bound too", "items included" in low and "items included" in high, "")

    # the helper on its own: what every way into a deck asks
    luffy = h.bd.balls[h.BALL[LUFFY]]
    exact = rarity(LUFFY)
    r.check("no rules: nothing is kept", battle_rules.make(), {})
    r.check("only what was asked is kept", battle_rules.make(max_rarity=7), {"max_rarity": 7})
    r.check("a bound of 0 is a bound, not nothing", battle_rules.make(min_rarity=0), {"min_rarity": 0})
    r.check("no rules allow anything", battle_rules.refusal({}, luffy), None)
    r.check("a state from before the rules has none", battle_rules.of({"deck_size": 4}), {})
    allowed = [
        battle_rules.refusal(battle_rules.make(low, high), luffy) is None
        for low, high in (
            (exact, None),
            (None, exact),
            (exact, exact),
            (exact + 1, None),
            (None, exact - 1),
            (exact - 1, exact + 1),
        )
    ]
    r.check(
        "the bounds themselves are allowed, one step past them is not", allowed, [True, True, True, False, False, True]
    )
    r.check("no rules, no line on the Battle Plan", battle_rules.summary({}), [])
    r.check("no rules, nothing to filter a list by", battle_rules.lookups({}), {})
    r.check(
        "the same rules as filters for the lists",
        battle_rules.lookups({"min_rarity": 3, "max_rarity": 9}),
        {"ball__rarity__gte": 3, "ball__rarity__lte": 9},
    )
    r.check("a rarity that is not whole is shown as it is", battle_rules.number(12.5), "12.5")


async def no_rules(w: h.World):
    luffy = await w.give(1, LUFFY)
    nami = await w.give(1, NAMI)
    gomu = await w.give(1, GOMU)
    kabuto = await w.give(1, KABUTO)
    usopp = await w.give(2, USOPP)

    _, fight = await w.propose(1, 2)
    state = await fight.state()
    r.check("a battle proposed without rules carries none", state["rules"], {})
    r.ok("and its Battle Plan says nothing of rules", "Rules" not in fight.proposal.text(), fight.proposal.text())
    told = [
        await add(w, 1, luffy),
        await add(w, 1, nami),
        await equip(w, 1, gomu, luffy),
        await equip(w, 1, kabuto, nami),
    ]
    r.check(
        "the rarest and the most common both go in, items too",
        [text.split("!")[0].split(":")[0] for text in told],
        [
            f"Added `{tag(luffy, LUFFY)}`",
            f"Added `{tag(nami, NAMI)}`",
            f"**{LUFFY}** now holds **{GOMU}**",
            f"**{NAMI}** now holds **{KABUTO}**",
        ],
    )
    r.check(
        "the lists offer everything",
        (values(await w.options(1, "add", "countryball")), values(await w.options(1, "equip", "item"))),
        (hexa(luffy, nami), hexa(gomu, kabuto)),
    )
    await w.close_everything()

    # a plan opened by a version of the cog that knew no rules: its state has no such key at all
    _, fight = await w.propose(1, 2)
    session = await fight.session()
    del session.state["rules"]
    await session.asave(update_fields=("state",))
    r.ok("a plan from before the rules: /battle add works", (await add(w, 1, luffy)).startswith("Added"), "")
    r.ok("/battle equip works", "now holds" in await equip(w, 1, gomu, luffy), "")
    r.ok("the Battle Plan is drawn, without rules", "Rules" not in fight.proposal.text(), "")
    r.check("the lists work", values(await w.options(1, "add", "countryball")), hexa(luffy, nami))
    await add(w, 2, usopp)
    await fight.ready(1)
    await fight.ready(2)
    r.check("and it starts", await fight.status(), "active")
    await w.close_everything()


async def minimum_only(w: h.World):
    luffy = await w.give(11, LUFFY)
    zoro = await w.give(11, ZORO)
    nami = await w.give(11, NAMI)
    gomu = await w.give(11, GOMU)
    wado = await w.give(11, WADO)
    enma = await w.give(11, ENMA)
    goro = await w.give(11, GORO)
    kabuto = await w.give(11, KABUTO)
    await w.give(12, USOPP)
    floor = int(rarity(ZORO))

    said, fight = await propose(w, 11, 12, min_rarity=floor)
    r.check("min_rarity alone: only that bound is kept", (await fight.state())["rules"], {"min_rarity": floor})
    r.ok("the proposal is posted as usual", said.said("is proposing a battle"), said.first)
    refused = await add(w, 11, luffy)
    r.check(
        "a character rarer than the minimum is refused, with its rarity and the range",
        refused,
        too_rare(LUFFY, no_rarer(floor)),
    )
    r.check("and is not in the deck", deck(await fight.state()), [])
    r.check("a character exactly at the minimum goes in", await add(w, 11, zoro), f"Added `{tag(zoro, ZORO)}`!")
    r.check("a more common one too, however common", await add(w, 11, nami), f"Added `{tag(nami, NAMI)}`!")
    r.check(
        "a weapon rarer than the minimum is refused", await equip(w, 11, wado, zoro), too_rare(WADO, no_rarer(floor))
    )
    r.check(
        "a devil fruit rarer than the minimum is refused",
        await equip(w, 11, gomu, zoro),
        too_rare(GOMU, no_rarer(floor)),
    )
    r.ok("a common enough weapon is handed over", "now holds" in await equip(w, 11, kabuto, zoro), "")
    r.check(
        "the deck holds what was allowed and nothing else", deck(await fight.state()), [(ZORO, [KABUTO]), (NAMI, [])]
    )
    await w.close_everything()

    # the same bound on an item: Enma and the Goro Goro sit exactly on it
    edge = int(rarity(ENMA))
    _, fight = await propose(w, 11, 12, min_rarity=edge)
    await add(w, 11, zoro)
    r.ok("a weapon exactly at the minimum is handed over", "now holds" in await equip(w, 11, enma, zoro), "")
    r.ok("a devil fruit exactly at the minimum too", "now holds" in await equip(w, 11, goro, zoro), "")
    r.check("one step rarer is refused", await equip(w, 11, wado, zoro), too_rare(WADO, no_rarer(edge)))
    r.check("the refusal took nothing off the character", deck(await fight.state()), [(ZORO, [ENMA, GORO])])
    await w.close_everything()

    _, fight = await propose(w, 11, 12, min_rarity=0)
    r.check("a minimum of 0 is kept as a rule", (await fight.state())["rules"], {"min_rarity": 0})
    r.ok("and keeps nothing out", (await add(w, 11, luffy)).startswith("Added"), "")
    await w.close_everything()


async def maximum_only(w: h.World):
    luffy = await w.give(21, LUFFY)
    zoro = await w.give(21, ZORO)
    nami = await w.give(21, NAMI)
    gomu = await w.give(21, GOMU)
    wado = await w.give(21, WADO)
    enma = await w.give(21, ENMA)
    goro = await w.give(21, GORO)
    kabuto = await w.give(21, KABUTO)
    await w.give(22, USOPP)
    ceiling = int(rarity(ZORO))

    _, fight = await propose(w, 21, 22, max_rarity=ceiling)
    r.check("max_rarity alone: only that bound is kept", (await fight.state())["rules"], {"max_rarity": ceiling})
    refused = await add(w, 21, nami)
    r.check("a character more common than the maximum is refused", refused, too_common(NAMI, no_commoner(ceiling)))
    r.check("a character exactly at the maximum goes in", await add(w, 21, zoro), f"Added `{tag(zoro, ZORO)}`!")
    r.check("a rarer one too, however rare", await add(w, 21, luffy), f"Added `{tag(luffy, LUFFY)}`!")
    r.check(
        "a weapon more common than the maximum is refused",
        await equip(w, 21, kabuto, zoro),
        too_common(KABUTO, no_commoner(ceiling)),
    )
    r.ok("the rarest devil fruit is handed over", "now holds" in await equip(w, 21, gomu, luffy), "")
    r.check("the deck holds what was allowed", deck(await fight.state()), [(ZORO, []), (LUFFY, [GOMU])])
    await w.close_everything()

    edge = int(rarity(ENMA))
    _, fight = await propose(w, 21, 22, max_rarity=edge)
    await add(w, 21, luffy)
    r.ok("a weapon exactly at the maximum is handed over", "now holds" in await equip(w, 21, enma, luffy), "")
    r.ok("a devil fruit exactly at the maximum too", "now holds" in await equip(w, 21, goro, luffy), "")
    await w.close_everything()
    _, fight = await propose(w, 21, 22, max_rarity=edge - 1)
    await add(w, 21, luffy)
    r.check(
        "one step lower and the same weapon is refused",
        await equip(w, 21, enma, luffy),
        too_common(ENMA, no_commoner(edge - 1)),
    )
    r.check("and the same devil fruit", await equip(w, 21, goro, luffy), too_common(GORO, no_commoner(edge - 1)))
    r.ok("while a rarer weapon is handed over", "now holds" in await equip(w, 21, wado, luffy), "")
    await w.close_everything()


async def both_bounds(w: h.World):
    luffy = await w.give(31, LUFFY)
    zoro = await w.give(31, ZORO)
    nami = await w.give(31, NAMI)
    gomu = await w.give(31, GOMU)
    wado = await w.give(31, WADO)
    enma = await w.give(31, ENMA)
    kabuto = await w.give(31, KABUTO)
    his_luffy = await w.give(32, LUFFY)
    his_zoro = await w.give(32, ZORO)
    usopp = await w.give(32, USOPP)
    his_gomu = await w.give(32, GOMU)
    his_wado = await w.give(32, WADO)
    low, high = int(rarity(WADO)), int(rarity(ZORO))
    allowed = between(low, high)

    _, fight = await propose(w, 31, 32, min_rarity=low, max_rarity=high)
    r.check("both bounds are kept", (await fight.state())["rules"], {"min_rarity": low, "max_rarity": high})

    # the challenger set the rules and is held to them like anybody
    r.check("the challenger: a character too rare is refused", await add(w, 31, luffy), too_rare(LUFFY, allowed))
    r.check("the challenger: a character too common is refused", await add(w, 31, nami), too_common(NAMI, allowed))
    r.check(
        "the challenger: a character at the upper bound goes in", await add(w, 31, zoro), f"Added `{tag(zoro, ZORO)}`!"
    )
    r.check(
        "the challenger: a devil fruit too rare is refused", await equip(w, 31, gomu, zoro), too_rare(GOMU, allowed)
    )
    r.check(
        "the challenger: a weapon too common is refused", await equip(w, 31, kabuto, zoro), too_common(KABUTO, allowed)
    )
    r.ok(
        "the challenger: a weapon at the lower bound is handed over", "now holds" in await equip(w, 31, wado, zoro), ""
    )
    r.ok(
        "replacing it by another allowed weapon works as ever",
        "Wado Ichimonji was put back" in await equip(w, 31, enma, zoro),
        "",
    )
    r.check(
        "a refused weapon does not take the place of the one held",
        (await equip(w, 31, kabuto, zoro), deck(await fight.state())),
        (too_common(KABUTO, allowed), [(ZORO, [ENMA])]),
    )

    # and so is the player who was invited
    r.check("the opponent: a character too rare is refused", await add(w, 32, his_luffy), too_rare(LUFFY, allowed))
    r.check("the opponent: a character too common is refused", await add(w, 32, usopp), too_common(USOPP, allowed))
    r.check("the opponent: an allowed character goes in", await add(w, 32, his_zoro), f"Added `{tag(his_zoro, ZORO)}`!")
    r.check(
        "the opponent: a devil fruit too rare is refused",
        await equip(w, 32, his_gomu, his_zoro),
        too_rare(GOMU, allowed),
    )
    r.ok("the opponent: an allowed weapon is handed over", "now holds" in await equip(w, 32, his_wado, his_zoro), "")
    state = await fight.state()
    r.check(
        "both decks hold only what the rules allow",
        (deck(state, "p1"), deck(state, "p2")),
        ([(ZORO, [ENMA])], [(ZORO, [WADO])]),
    )
    r.ok("a refusal is for the player alone", (await w.cmd_card(32, "add", countryball=usopp)).sent[0].ephemeral, "")

    # what the rules do not touch still answers first, in its own words
    i = await w.cmd_card(31, "add", countryball=gomu)
    r.ok(
        "a devil fruit put forward as a character is told what it is, not its rarity",
        i.said("does not fight on its own"),
        i.first,
    )
    i = await w.cmd_card(31, "equip", item=wado, character=luffy)
    r.ok(
        "an allowed weapon for a character who is not in the deck: the usual refusal",
        i.said("is not in your deck"),
        i.first,
    )
    await fight.ready(31)
    await fight.ready(32)
    r.check("a deck within the rules starts", await fight.status(), "active")
    r.check(
        "and the battle keeps its rules once started",
        (await fight.state())["rules"],
        {"min_rarity": low, "max_rarity": high},
    )
    await w.close_everything()

    # one rarity only
    _, fight = await propose(w, 31, 32, min_rarity=high, max_rarity=high)
    only = f"only rarity **{high}**"
    r.check("min = max is accepted", (await fight.state())["rules"], {"min_rarity": high, "max_rarity": high})
    r.check("then one rarity goes in", await add(w, 31, zoro), f"Added `{tag(zoro, ZORO)}`!")
    r.check("and what is rarer does not", await add(w, 31, luffy), too_rare(LUFFY, only))
    r.check("nor what is more common", await add(w, 31, nami), too_common(NAMI, only))
    await w.close_everything()


async def upside_down(w: h.World):
    await w.player(41)
    await w.player(42)
    said, fight = await propose(w, 41, 42, min_rarity=50, max_rarity=10)
    wanted = (
        "These rules leave nothing to play with: `min_rarity` (50) is the rarest treasure allowed and `max_rarity` "
        "(10) the most common one, so `min_rarity` cannot be the higher of the two. Remember, the lower the "
        "number, the rarer the treasure."
    )
    r.check("min above max is refused, in words", (said.first, fight), (wanted, None))
    r.ok("for the challenger alone", said.sent[0].ephemeral and len(said.sent) == 1, "")
    opened = await bm.BattleSession.objects.filter(player1__discord_id=w.user(41).id).acount()
    r.check("and no battle was opened", opened, 0)
    said, fight = await propose(w, 41, 42, min_rarity=11, max_rarity=10)
    r.ok("one step apart is refused too", fight is None and said.said("leave nothing to play with"), said.first)
    said, fight = await propose(w, 41, 42, min_rarity=10, max_rarity=11)
    r.ok("the right way round is accepted right after", fight is not None, said.first)
    await w.close_everything()
    # the other refusals of /battle start still come first or after, unchanged
    said, fight = await propose(w, 41, 41, min_rarity=50, max_rarity=10)
    r.check("challenging oneself is still what is said first", said.first, "You must pick another player.")
    said, fight = await propose(w, 41, 42, max_size=11, min_rarity=1, max_rarity=10)
    r.ok(
        "a deck too large is still refused with rules given",
        fight is None and said.said("characters at most"),
        said.first,
    )


async def with_presets(w: h.World):
    zoro = await w.give(51, ZORO)
    luffy = await w.give(51, LUFFY)
    wado = await w.give(51, WADO)
    yoru = await w.give(51, YORU)
    goro = await w.give(51, GORO)
    gomu = await w.give(51, GOMU)
    await w.give(52, USOPP)
    low, high = int(rarity(WADO)), int(rarity(ZORO))
    allowed = between(low, high)
    await save(w, 51, "fine", zoro, weapon=wado, fruit=goro)
    await save(w, 51, "fruit out", zoro, weapon=wado, fruit=gomu)
    await save(w, 51, "weapon out", zoro, weapon=yoru, fruit=goro)
    await save(w, 51, "both out", zoro, weapon=yoru, fruit=gomu)
    await save(w, 51, "captain", luffy, weapon=wado, fruit=goro)

    async def add_preset(name: str) -> str:
        return (await w.cmd(51, "add", preset=name)).first

    async def take_out():
        await w.cmd_card(51, "remove", countryball=zoro)

    _, fight = await propose(w, 51, 52, min_rarity=low, max_rarity=high)
    by_hand = [await add(w, 51, zoro), await equip(w, 51, wado, zoro), await equip(w, 51, goro, zoro)]
    hand_state = (await fight.state())["p1_balls"]
    await take_out()

    told = await add_preset("fine")
    r.check("a preset wholly within the rules: what add and both equips answer", told, "\n".join(by_hand))
    r.check("and the same deck as built by hand", (await fight.state())["p1_balls"], hand_state)
    await take_out()

    told = (await add_preset("fruit out")).split("\n")
    left_fruit = f"⚠️ The devil fruit of **fruit out** was left out: {too_rare(GOMU, allowed)}"
    r.check("fruit outside the rules: the character goes in", told[0], f"Added `{tag(zoro, ZORO)}`!")
    r.check("the weapon is handed over", told[1], by_hand[1])
    r.check("the fruit is left out, named, with its rarity and the range", told[2:], [left_fruit])
    r.check("the deck holds the character and the weapon", deck(await fight.state()), [(ZORO, [WADO])])
    await take_out()

    told = (await add_preset("weapon out")).split("\n")
    left_weapon = f"⚠️ The weapon of **weapon out** was left out: {too_rare(YORU, allowed)}"
    r.check(
        "weapon outside the rules: the character goes in, the weapon is left out",
        told[:2],
        [f"Added `{tag(zoro, ZORO)}`!", left_weapon],
    )
    r.ok("the fruit is handed over", told[2].startswith(f"**{ZORO}** now holds **{GORO}**"), told[2])
    r.ok("no full-set bonus is claimed for one item", "together" not in "\n".join(told), "")
    r.check("the deck holds the character and the fruit", deck(await fight.state()), [(ZORO, [GORO])])
    await take_out()

    told = await add_preset("both out")
    wanted = (
        f"Added `{tag(zoro, ZORO)}`!\n"
        f"⚠️ The weapon of **both out** was left out: {too_rare(YORU, allowed)}\n"
        f"⚠️ The devil fruit of **both out** was left out: {too_rare(GOMU, allowed)}"
    )
    r.check("both outside the rules: the character goes in alone, both are named", told, wanted)
    r.check("the deck holds the bare character", deck(await fight.state()), [(ZORO, [])])
    bare = (await fight.state())["p1_balls"][0]
    r.check("at its own stats", (bare["attack"], bare["max_health"]), (bare["base_attack"], bare["base_health"]))

    before = (await fight.state())["p1_balls"]
    told = await add_preset("captain")
    r.check(
        "character outside the rules: the refusal /battle add gives, and nothing else", told, too_rare(LUFFY, allowed)
    )
    r.check("nothing was added, not even its allowed items", (await fight.state())["p1_balls"], before)
    r.check(
        "the presets themselves are untouched",
        await bm.BattlePreset.objects.filter(player__discord_id=w.user(51).id).acount(),
        5,
    )
    await w.close_everything()

    # the same presets in a battle without rules go in whole
    _, fight = await w.propose(51, 52)
    told = await add_preset("both out")
    r.ok("without rules the same preset goes in with everything", "left out" not in told and "together" in told, told)
    r.ok("and so does the one whose character was refused", (await add_preset("captain")).startswith("Added"), "")
    await w.close_everything()


async def lists(w: h.World):
    luffy = await w.give(61, LUFFY)
    zoro = await w.give(61, ZORO)
    nami = await w.give(61, NAMI)
    gomu = await w.give(61, GOMU)
    wado = await w.give(61, WADO)
    enma = await w.give(61, ENMA)
    kabuto = await w.give(61, KABUTO)
    his_luffy = await w.give(62, LUFFY)
    his_zoro = await w.give(62, ZORO)
    his_usopp = await w.give(62, USOPP)
    his_wado = await w.give(62, WADO)
    his_kabuto = await w.give(62, KABUTO)
    await w.give(63, LUFFY)
    low, high = int(rarity(WADO)), int(rarity(ZORO))

    everything = (hexa(luffy, zoro, nami), hexa(gomu, wado, enma, kabuto))

    async def offered(n: int) -> tuple:
        return (values(await w.options(n, "add", "countryball")), values(await w.options(n, "equip", "item")))

    r.check("with no battle being set up the lists offer everything", await offered(61), everything)

    _, fight = await propose(w, 61, 62, min_rarity=low, max_rarity=high)
    r.check(
        "in a plan with rules, the challenger is offered only what they allow",
        await offered(61),
        (hexa(zoro), hexa(wado, enma)),
    )
    r.check("and so is the opponent, from the same rules", await offered(62), (hexa(his_zoro), hexa(his_wado)))
    r.check(
        "typing the name of a refused character finds nothing", await w.options(61, "add", "countryball", "luffy"), []
    )
    r.check("typing the name of a refused item finds nothing", await w.options(61, "equip", "item", "kabuto"), [])
    r.check("typing still narrows what is allowed", values(await w.options(61, "equip", "item", "enma")), hexa(enma))
    r.check("=Name of a refused character finds nothing", await w.options(61, "add", "countryball", f"={LUFFY}"), [])
    r.check(
        "a refused treasure given anyway, past the list, gets the command's own refusal",
        await add(w, 61, luffy),
        too_rare(LUFFY, between(low, high)),
    )
    r.check(
        "/battle preset save still lists the whole collection: a preset belongs to no battle",
        values(await w.options(61, "preset_save", "character")),
        hexa(luffy, zoro, nami),
    )
    r.check(
        "its weapon and fruit lists too",
        (values(await w.options(61, "preset_save", "weapon")), values(await w.options(61, "preset_save", "fruit"))),
        (hexa(wado, enma, kabuto), hexa(gomu)),
    )
    r.check(
        "somebody who is in no battle is offered everything they own", len(await w.options(63, "add", "countryball")), 1
    )
    await w.close_everything()
    r.check("once the plan is closed the lists offer everything again", await offered(61), everything)

    _, fight = await propose(w, 61, 62, min_rarity=int(rarity(NAMI)))
    r.check("min only: nothing rarer is offered", await offered(61), (hexa(nami), hexa(kabuto)))
    r.check("for the opponent either", await offered(62), (hexa(his_usopp), hexa(his_kabuto)))
    await w.close_everything()
    _, fight = await propose(w, 61, 62, max_rarity=int(rarity(LUFFY)))
    r.check("max only: nothing more common is offered", await offered(61), (hexa(luffy), hexa(gomu)))
    r.check("for the opponent either (they own no item that rare)", await offered(62), (hexa(his_luffy), []))
    await w.close_everything()
    _, fight = await w.propose(61, 62)
    r.check("a plan without rules offers everything", await offered(61), everything)
    await w.close_everything()

    # a battle that started is no longer a plan: nothing is being put in a deck
    _, fight = await propose(w, 61, 62, max_rarity=high)
    await add(w, 61, zoro)
    await add(w, 62, his_zoro)
    await fight.ready(61)
    await fight.ready(62)
    r.check("during the fight the lists are the plain ones again", await offered(61), everything)
    await w.close_everything()


async def battle_plan(w: h.World):
    zoro = await w.give(71, ZORO)
    wado = await w.give(71, WADO)
    luffy = await w.give(71, LUFFY)
    await w.give(72, USOPP)
    low, high = int(rarity(WADO)), int(rarity(ZORO))

    def rules_lines(text: str) -> list[str]:
        return [line for line in text.split("\n") if line.startswith("**Rules:**")]

    _, fight = await propose(w, 71, 72, min_rarity=low, max_rarity=high)
    wanted = f"**Rules:** {between(low, high)}, {FAMILY} {SCALE}"
    r.check(
        "both bounds: the Battle Plan shows them as soon as it is posted", rules_lines(fight.proposal.text()), [wanted]
    )
    description = fight.proposal.embed.description
    r.ok(
        "in the description, under the instructions",
        description.startswith("Add characters with") and description.endswith(wanted),
        description,
    )
    await add(w, 71, zoro)
    await equip(w, 71, wado, zoro)
    r.check("they are still there once decks fill up", rules_lines(fight.proposal.text()), [wanted])
    await add(w, 71, luffy)
    r.ok("a refused character does not appear on the plan", LUFFY not in fight.proposal.text(), "")

    # a reload of the package: the plan is read back from the database
    before = (await fight.session()).state
    await w.reload(ready=True)
    after = (await fight.session()).state
    r.check("the plan survives a reload of the package", await fight.status(), "proposed")
    r.check(
        "with its rules, read back from the database as they were",
        (after["rules"], after == before),
        ({"min_rarity": low, "max_rarity": high}, True),
    )
    r.ok("as whole numbers, not text", all(type(value) is int for value in after["rules"].values()), after["rules"])
    r.check(
        "after the reload a character outside the rules is still refused",
        await add(w, 71, luffy),
        too_rare(LUFFY, between(low, high)),
    )
    r.check("the lists still follow the rules", values(await w.options(71, "add", "countryball")), [f"{zoro:X}"])
    i = await w.cmd_card(71, "unequip", item=wado)
    r.ok(
        "a change made after the reload redraws the plan", i.said("Took") and WADO not in fight.proposal.text(), i.first
    )
    r.check("and the redrawn plan still shows the rules", rules_lines(fight.proposal.text()), [wanted])
    await w.close_everything()

    _, fight = await propose(w, 71, 72, min_rarity=low, wager=0)
    r.check(
        "min only on the plan", rules_lines(fight.proposal.text()), [f"**Rules:** {no_rarer(low)}, {FAMILY} {SCALE}"]
    )
    await w.close_everything()
    await w.player(71, money=500)
    await w.player(72, money=500)
    _, fight = await propose(w, 71, 72, max_rarity=high, wager=100)
    lines = fight.proposal.embed.description.split("\n")
    r.check(
        "max only, with a wager: the wager, then the rules",
        (lines[-2].startswith("**Wager:** 100"), lines[-1]),
        (True, f"**Rules:** {no_commoner(high)}, {FAMILY} {SCALE}"),
    )
    await w.close_everything()

    # a restart: every open battle is called off, with or without rules
    _, fight = await propose(w, 71, 72, min_rarity=low, max_rarity=high)
    await w.reload(ready=False)
    r.check("a restart calls a plan with rules off like any other", await fight.status(), "cancelled")
    r.check(
        "its rules stay in what is kept of it", (await fight.state())["rules"], {"min_rarity": low, "max_rarity": high}
    )


async def last_look(w: h.World):
    """Something outside the rules that got into a deck all the same must not reach the fight."""
    await w.player(81, money=500)
    await w.player(82, money=500)
    zoro = await w.give(81, ZORO)
    spare = await w.give(81, ZORO)
    wado = await w.give(81, WADO)
    his_zoro = await w.give(82, ZORO)
    his_wado = await w.give(82, WADO)
    low, high = int(rarity(WADO)), int(rarity(ZORO))
    swordsman = h.bd.balls[h.BALL[ZORO]]
    sword = h.bd.balls[h.BALL[WADO]]
    kept = (swordsman.rarity, sword.rarity)

    _, fight = await propose(w, 81, 82, min_rarity=low, max_rarity=high, wager=100)
    await add(w, 81, zoro)
    await equip(w, 81, wado, zoro)
    await add(w, 82, his_zoro)
    await equip(w, 82, his_wado, his_zoro)
    armed = (await fight.state())["p1_balls"][0]
    try:
        # the panel moves the sword out of the range after it was handed over
        sword.rarity = low - 1
        i = await fight.ready(81)
        r.check(
            "Ready with an item now outside the rules: it is taken out and said so",
            i.first,
            f"Outside the rules of this battle, so taken out of your deck: {WADO}. "
            "Press Ready again once your deck is set.",
        )
        state = await fight.state()
        bare = state["p1_balls"][0]
        r.check("the player is not ready", state["p1_ready"], False)
        r.check("the character stays, without it", deck(state), [(ZORO, [])])
        r.check(
            "and is back at its own stats",
            (bare["attack"], bare["max_health"], bare["attack"] < armed["attack"]),
            (bare["base_attack"], bare["base_health"], True),
        )
        r.ok("the Battle Plan no longer shows the item on that side", fight.proposal.text().count(WADO) == 1, "")
        i = await fight.ready(81)
        r.ok("Ready again, deck within the rules: taken", i.said("Waiting for the other player"), i.first)

        # the other deck is looked at again when the battle is about to start
        i = await fight.ready(82)
        r.check(
            "the opponent is held to the same last look on their own deck",
            i.first,
            f"Outside the rules of this battle, so taken out of your deck: {WADO}. "
            "Press Ready again once your deck is set.",
        )
        r.check("no battle started", await fight.status(), "proposed")
        i = await fight.ready(82)
        r.check(
            "with both decks clean it starts",
            (await fight.status(), await w.money(81), await w.money(82)),
            ("active", 400, 400),
        )
    finally:
        swordsman.rarity, sword.rarity = kept
    await w.close_everything()

    # the deck of the player who pressed Ready first, gone bad while they waited
    await w.player(81, money=500)
    await w.player(82, money=500)
    _, fight = await propose(w, 81, 82, min_rarity=low, max_rarity=high, wager=100)
    await add(w, 81, zoro)
    await add(w, 81, spare)
    await equip(w, 81, wado, spare)
    await add(w, 82, his_zoro)
    await fight.ready(81)
    r.check("the first player is ready", (await fight.state())["p1_ready"], True)
    try:
        sword.rarity = low - 1
        i = await fight.ready(82)
        r.check(
            "start refused: the deck that was ready broke the rules meanwhile",
            i.first,
            f"The other player's deck broke the rules of this battle: {WADO} was taken out of it, and they have "
            "to press Ready again.",
        )
        state = await fight.state()
        r.check("the battle did not start", await fight.status(), "proposed")
        r.check("nobody was charged the wager", (await w.money(81), await w.money(82)), (500, 500))
        r.check("the offending item is out, the rest of the deck stays", deck(state), [(ZORO, []), (ZORO, [])])
        r.check(
            "that player has to press Ready again, the other one is ready",
            (state["p1_ready"], state["p2_ready"]),
            (False, True),
        )
        r.ok("the Battle Plan shows it", WADO not in fight.proposal.text(), "")
    finally:
        swordsman.rarity, sword.rarity = kept

    # a character this time, and the whole deck with it
    try:
        swordsman.rarity = high + 1
        i = await fight.ready(81)
        r.check(
            "Ready with characters now outside the rules: all taken out",
            i.first,
            f"Outside the rules of this battle, so taken out of your deck: {ZORO}, {ZORO}. "
            "Press Ready again once your deck is set.",
        )
        r.check("the deck is empty", deck(await fight.state()), [])
        i = await fight.ready(81)
        r.check(
            "and an empty deck cannot be ready",
            i.first,
            "Add at least one character with `/battle add` before pressing Ready.",
        )
        r.check(
            "still no battle, still no wager taken",
            (await fight.status(), await w.money(81), await w.money(82)),
            ("proposed", 500, 500),
        )
    finally:
        swordsman.rarity, sword.rarity = kept
    await w.close_everything()

    # a state written past the commands: the rules tightened under a deck already filled
    _, fight = await propose(w, 81, 82, max_rarity=high)
    await add(w, 81, zoro)
    await equip(w, 81, wado, zoro)
    await add(w, 82, his_zoro)
    session = await fight.session()
    session.state["rules"] = {"min_rarity": low + 1, "max_rarity": high}
    await session.asave(update_fields=("state",))
    i = await fight.ready(81)
    r.ok(
        "whatever way it got there, what the rules forbid is found at Ready",
        i.said(f"taken out of your deck: {WADO}."),
        i.first,
    )
    await fight.ready(81)
    await fight.ready(82)
    r.check(
        "and the battle starts on what is left",
        (await fight.status(), deck(await fight.state())),
        ("active", [(ZORO, [])]),
    )
    await w.close_everything()


async def main(w: h.World):
    await r.scenario("the rarities of the dex the scenarios lean on", the_dex, w)
    await r.scenario("the options of /battle start and the helper behind them", wiring, w)
    await r.scenario("no rules: nothing changes", no_rules, w)
    await r.scenario("min_rarity only", minimum_only, w)
    await r.scenario("max_rarity only", maximum_only, w)
    await r.scenario("both bounds, and both players held to them", both_bounds, w)
    await r.scenario("min above max", upside_down, w)
    await r.scenario("presets under rules", with_presets, w)
    await r.scenario("the lists under the arguments", lists, w)
    await r.scenario("the Battle Plan, a reload and a restart", battle_plan, w)
    await r.scenario("the last look at Ready", last_look, w)
    r.check("no callback raised along the way", [repr(e) for e in w.errors], [])


h.run(BLOCK, main)
r.finish()
