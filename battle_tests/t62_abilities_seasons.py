"""
62. the catalogue of abilities and what a season can now change: a bonus for one treasure, the one group
allowed to fight, extra dodge, synergies, an ability for the season, equipment rules of a season, the
statuses in the turn loop, the items of the shop that leave a status or belong to a season, and what
`/battle info` says of all that.

Everything goes through the real commands and buttons, and is read back from the battle's state, its log and
its board. Randomness is scripted. Luffy 310/301 (T5) and Kaido 330/390 (T9) share a rarity tier and have no
relation: a hit between the two is multiplied by 0.95 and nothing else.

Seasons, affinity and resistance lines made here are named or noted `ZZTEST t62` and deleted before and
after; Buff rows carry the harness mark and shop items its prefix.
"""

import sys
from datetime import timedelta

sys.path.insert(0, "/work/battle_tests")
import discord  # noqa: E402
import harness as h  # noqa: E402
from battle_app import abilities  # noqa: E402
from battle_app.battle_ext import cog, seasons  # noqa: E402
from battle_app.battle_ext import info as battle_info  # noqa: E402

BLOCK = 62
r = h.Report("t62_abilities_seasons")
bm = h.bm
engine = h.engine
PREFIX = "ZZTEST t62 "
MARK = h.BUFF_MARK
LUFFY = "Monkey D. Luffy"
ZORO = "Roronoa Zoro"
SANJI = "Vinsmoke Sanji"
WADO = "Wado Ichimonji"
GOMU = "Gomu Gomu no Mi (Gum Gum)"
CREW = "Straw Hats"
NOT_YOURS = "It's not your turn."
CLOSING = "-# On top of everything above, for battles started while the season runs."
USED = (LUFFY, "Kaido", "Nami", "Usopp", ZORO, SANJI)


def now():
    return h.timezone.now()


def ball(name: str):
    return h.bd.balls[h.BALL[name]]


async def make_season(name: str, start: float = -1, end: float = 1, enabled: bool = True, **more):
    """A season running from `start` to `end` days from now."""
    return await bm.BattleSeason.objects.acreate(
        name=PREFIX + name,
        starts_at=now() + timedelta(days=start),
        ends_at=now() + timedelta(days=end),
        enabled=enabled,
        **more,
    )


async def switch(season, on: bool):
    await bm.BattleSeason.objects.filter(pk=season.pk).aupdate(enabled=on)


async def clear(w: h.World | None = None):
    """No season, no equipment line, no Buff and no shop item of this file left, and no battle left open."""
    if w is not None:
        await w.close_everything()
        w.restore_settings()
    h.script_random()
    await bm.BattleSeason.objects.filter(name__startswith=PREFIX).adelete()
    await bm.EquipAffinity.objects.filter(note__startswith=PREFIX).adelete()
    await bm.EquipResistance.objects.filter(note__startswith=PREFIX).adelete()
    await h.awipe_marked_rows()


async def buff(name: str, effect: str, value: float, **more):
    """The ability of a character, on its Buff row as the panel writes it. The fraction marks the row as ours."""
    await bm.Buff.objects.filter(ball_id=h.BALL[name]).adelete()
    return await bm.Buff.objects.acreate(
        ball_id=h.BALL[name],
        capacity_effect=effect,
        capacity_value=value + MARK,
        **{f"capacity_{key}": given for key, given in more.items()},
    )


async def planned(w: h.World, a: int, b: int, deck_a: list, deck_b: list) -> h.Fight:
    """A plan with both decks filled through `/battle add`, nobody ready yet."""
    _, fight = await w.propose(a, b)
    assert fight is not None
    for n, deck in ((a, deck_a), (b, deck_b)):
        for entry in deck:
            card = entry if isinstance(entry, int) else await w.give(n, entry)
            added = await w.cmd_card(n, "add", countryball=card)
            assert added.said("Added"), added.texts()
    return fight


async def begin(fight: h.Fight):
    await fight.ready(fight.a)
    await fight.ready(fight.b)
    assert fight.board is not None, "the battle did not start"


async def entered(w: h.World, card_id: int, a: int, b: int) -> dict:
    """A card as `/battle add` writes it into a deck, the plan being closed again at once."""
    _, fight = await w.propose(a, b)
    added = await w.cmd_card(a, "add", countryball=card_id)
    assert added.said("Added"), added.texts()
    state = await fight.state()
    await w.close_everything()
    return state["p1_balls"][0]


def stats(card: dict) -> tuple:
    return card["attack"], card["max_health"]


def names(state: dict, side: str) -> list[str]:
    return [card["name"] for card in state[f"{side}_balls"]]


def hp(state: dict, side: str, index: int = 0) -> int:
    return state[f"{side}_balls"][index]["health"]


def effects(state: dict, side: str, index: int = 0) -> dict:
    return state[f"{side}_balls"][index]["effects"]


async def tier(w: h.World, attacker: str, defender: str) -> float:
    multiplier, _ = engine.tier_scaling(ball(attacker).rarity, ball(defender).rarity, await w.cog.get_settings())
    return multiplier


def hit(attack: float, tier: float = 0.95, relation: float = 1.0, action: float = 1.0) -> int:
    """The damage of one hit at the top of the range, multiplied in the order the engine multiplies."""
    return max(1, round(attack * 1.0 * relation * tier * action))


def share(maximum: int, value: float) -> int:
    """A percentage of max health, as a burn takes it and a heal gives it."""
    return round(maximum * value / 100)


def capacity_of(card: dict) -> tuple:
    keys = ("name", "effect", "value", "turns", "chance", "message")
    return tuple(card[f"capacity_{key}"] for key in keys)


def fields_of(embed: discord.Embed) -> dict[str, str]:
    return {field.name: field.value for field in embed.fields}


# -- 1. a season's bonus for one treasure -----------------------------------------------------------------


async def treasure_bonus(w: h.World):
    luffy, kaido = ball(LUFFY), ball("Kaido")
    mine = await w.give(1, LUFFY)
    other = await w.give(1, "Kaido")
    r.check("no season: Luffy as his card says", stats(await entered(w, mine, 1, 2)), (luffy.attack, luffy.health))

    season = await make_season("bonus")
    await bm.BattleSeasonBallBonus.objects.acreate(season=season, ball=luffy, bonus=2000)
    got = await entered(w, mine, 1, 2)
    r.check(
        "the treasure of the line enters a deck with the bonus on attack and on health",
        stats(got),
        (luffy.attack + 2000, luffy.health + 2000),
    )
    r.check("and remembers what the season gave it", (got["season_bonus"], got["season_health"]), (2000, 2000))
    got = await entered(w, other, 1, 2)
    r.check(
        "a treasure without a line is untouched", (*stats(got), got["season_bonus"]), (kaido.attack, kaido.health, 0)
    )
    w.override_settings(health_multiplier=3.0)
    got = await entered(w, mine, 1, 2)
    r.check(
        "on the health side the bonus is multiplied like the rest (x3)",
        (*stats(got), got["season_health"]),
        (luffy.attack + 2000, luffy.health * 3 + 6000, 6000),
    )
    got = await entered(w, other, 1, 2)
    r.check("which leaves the others at their own health times 3", stats(got), (kaido.attack, kaido.health * 3))
    w.restore_settings()

    fight = await w.fight(1, 2, [mine], ["Kaido"])
    state = await fight.state()
    r.check(
        "once the fight has begun both stand as they entered",
        (stats(state["p1_balls"][0]), stats(state["p2_balls"][0])),
        ((luffy.attack + 2000, luffy.health + 2000), (kaido.attack, kaido.health)),
    )
    kept = state["season"]["ball_bonuses"]
    r.check("the battle keeps the line in its copy of the season", kept, {str(luffy.pk): 2000})
    await w.close_everything()

    # a deck built before the season is switched off is settled when the fight begins
    fight = await planned(w, 1, 2, [mine], ["Kaido"])
    await switch(season, False)
    await begin(fight)
    state = await fight.state()
    r.check(
        "a season gone between the deck and the fight takes its bonus back",
        (*stats(state["p1_balls"][0]), state["p1_balls"][0]["season_bonus"], state["season"]),
        (luffy.attack, luffy.health, 0, None),
    )


# -- 2. a season played with one group --------------------------------------------------------------------


async def allowed_group(w: h.World):
    crew = h.bd.groups[h.GROUP[CREW]]
    inside = ball(LUFFY).pk in crew._ball_ids and ball("Kaido").pk not in crew._ball_ids
    r.ok("Luffy is a Straw Hat and Kaido is not", inside, "")
    season = await make_season("crew only", allowed_group_id=crew.pk)
    kaido = await w.give(11, "Kaido")
    luffy = await w.give(11, LUFFY)

    _, fight = await w.propose(11, 12)
    i = await w.cmd_card(11, "add", countryball=kaido)
    sentence = f"**Kaido** sits **{season.name}** out: this season is played with the characters of **{CREW}** only."
    r.check("/battle add turns away a character outside the group, naming the season and the group", i.first, sentence)
    r.check("and nothing went into the deck", names(await fight.state(), "p1"), [])
    i = await w.cmd_card(11, "add", countryball=luffy)
    r.ok("a character of the group gets in", i.said("Added"), i.texts())
    r.check("the deck holds that one only", names(await fight.state(), "p1"), [LUFFY])
    await w.close_everything()

    await bm.BattleSeason.objects.filter(pk=season.pk).aupdate(allowed_group=None)
    _, fight = await w.propose(11, 12)
    i = await w.cmd_card(11, "add", countryball=kaido)
    r.ok("with no group set on the season everybody gets in", i.said("Added"), i.texts())
    await w.close_everything()

    # decks built before the restricted season starts, one of them already ready
    await switch(season, False)
    await bm.BattleSeason.objects.filter(pk=season.pk).aupdate(allowed_group=crew)
    fight = await planned(w, 11, 12, [kaido, luffy], ["Kaido", "Nami"])
    await fight.ready(12)
    r.check("before the season, a deck with an outsider is called ready", (await fight.state())["p2_ready"], True)
    await switch(season, True)
    i = await fight.ready(11)
    only = f"**{season.name}** is played with the characters of **{CREW}** only."
    told = (
        f"Outside the rules of this battle, so taken out of your deck: Kaido. {only} "
        "Press Ready again once your deck is set."
    )
    r.check("Ready takes out of a deck the character put in before the season began", i.first, told)
    state = await fight.state()
    left = (names(state, "p1"), state["p1_ready"])
    r.check("the deck is left with the character of the group, and is not ready", left, ([LUFFY], False))
    i = await fight.ready(11)
    told = (
        "The other player's deck broke the rules of this battle: Kaido was taken out of it, and they have to "
        f"press Ready again. {only}"
    )
    r.check("the deck called ready before the season is looked at again as the fight is about to begin", i.first, told)
    state = await fight.state()
    r.check(
        "its outsider is out and its player has to press Ready again",
        (names(state, "p2"), state["p2_ready"], state["p1_ready"]),
        (["Nami"], False, True),
    )
    await fight.ready(12)
    session = await fight.session()
    r.check(
        "the fight then begins in the season, with the group it allows in its copy",
        (session.status, session.state["season"]["name"], session.state["season"]["allowed_group"]),
        ("active", season.name, CREW),
    )


# -- 3. extra dodge ---------------------------------------------------------------------------------------


async def dodge(w: h.World):
    rng = h.script_random()
    w.override_settings(health_multiplier=10.0)
    season = await make_season("dodge")
    await bm.BattleSeasonDodge.objects.acreate(season=season, group_id=h.GROUP[CREW], chance=20)
    await bm.BattleSeasonDodge.objects.acreate(season=season, ball=ball(LUFFY), chance=15)
    fight = await planned(w, 21, 22, [LUFFY, "Nami"], ["Kaido"])
    state = await fight.state()
    r.check(
        "while the deck is being built nobody carries any dodge yet",
        [card["dodge_bonus"] for card in state["p1_balls"] + state["p2_balls"]],
        [0.0, 0.0, 0.0],
    )
    await begin(fight)
    state = await fight.state()
    carried = {card["name"]: card["dodge_bonus"] for card in state["p1_balls"] + state["p2_balls"]}
    r.check(
        "once the fight begins: the group's line alone is 0.2, the character's own adds up to 0.35, others 0",
        carried,
        {LUFFY: 0.35, "Nami": 0.2, "Kaido": 0.0},
    )
    s = await w.cog.get_settings()
    r.check("the settings give everybody 0.15 on their own", s.dodge_chance, 0.15)

    # a roll of 0.45 is above Kaido's 0.15 and under Luffy's 0.15 + 0.35
    rng.queue(0.45)
    await fight.act(21, "attack")
    state = await fight.state()
    r.check("a roll of 0.45 does not save a fighter without the bonus", 3900 - hp(state, "p2"), hit(310))
    rng.queue(0.45)
    await fight.act(22, "attack")
    state = await fight.state()
    r.check(
        "the same roll is a dodge for the fighter the season boosts",
        (hp(state, "p1"), state["log"][-1]),
        (3010, "Turn 2: **Monkey D. Luffy** dodges Kaido's attack!"),
    )
    await fight.act(21, "attack")
    rng.queue(0.55)
    await fight.act(22, "attack")
    state = await fight.state()
    r.check("and a roll above 0.5 lands on it", 3010 - hp(state, "p1"), hit(330))


# -- 4. synergies -----------------------------------------------------------------------------------------


async def synergy(w: h.World):
    zoro, sanji, kaido = ball(ZORO), ball(SANJI), ball("Kaido")
    season = await make_season("synergy")
    await bm.BattleSeasonSynergy.objects.acreate(season=season, first=zoro, second=sanji, percent=50)

    fight = await planned(w, 31, 32, [ZORO, SANJI], ["Kaido"])
    state = await fight.state()
    r.check(
        "while the deck is being built the two are as their cards say",
        [stats(card) for card in state["p1_balls"]],
        [(zoro.attack, zoro.health), (sanji.attack, sanji.health)],
    )
    told = [field.value.count("🤝 Synergy **+50%** once the fight begins") for field in fight.proposal.embed.fields]
    r.check("the plan already says it on both of them, and nothing on the opponent", told, [2, 0])
    await begin(fight)
    state = await fight.state()
    board = [
        cog.deck_lines(state[f"{side}_balls"], state["season"]).count("🤝 Synergy **+50%**") for side in ("p1", "p2")
    ]
    r.check("and so does the board, once it is counted", board, [2, 0])
    more = {b.pk: (round(b.attack * 50 / 100), round(b.health * 50 / 100)) for b in (zoro, sanji)}
    r.check(
        "both in the same deck: once the fight begins each has half of its own attack and health more",
        [(card["attack"], card["max_health"], card["health"]) for card in state["p1_balls"]],
        [(b.attack + more[b.pk][0], b.health + more[b.pk][1], b.health + more[b.pk][1]) for b in (zoro, sanji)],
    )
    r.check(
        "each remembers what the synergy gave it",
        [(card["synergy_attack"], card["synergy_health"]) for card in state["p1_balls"]],
        [more[zoro.pk], more[sanji.pk]],
    )
    r.check("the opponent gets nothing of it", stats(state["p2_balls"][0]), (kaido.attack, kaido.health))
    await w.close_everything()

    fight = await w.fight(31, 32, [ZORO, "Nami"], ["Kaido"])
    state = await fight.state()
    r.check(
        "only one of the two: no synergy is announced",
        "🤝" in cog.deck_lines(state["p1_balls"], state["season"]),
        False,
    )
    r.check(
        "only one of the two in the deck: nothing",
        (*stats(state["p1_balls"][0]), state["p1_balls"][0]["synergy_attack"]),
        (zoro.attack, zoro.health, 0),
    )
    await w.close_everything()

    fight = await w.fight(31, 32, [ZORO], [SANJI])
    state = await fight.state()
    r.check(
        "the second one in the other player's deck does not count, for either of them",
        (stats(state["p1_balls"][0]), stats(state["p2_balls"][0])),
        ((zoro.attack, zoro.health), (sanji.attack, sanji.health)),
    )
    await w.close_everything()

    # a group on its own: its members together
    await bm.BattleSeasonSynergy.objects.filter(season=season).adelete()
    crew = h.bd.groups[h.GROUP[CREW]]
    await bm.BattleSeasonSynergy.objects.acreate(season=season, first_group=crew, percent=20)
    fight = await w.fight(31, 32, [ZORO, SANJI, "Kaido"], ["Nami"])
    state = await fight.state()
    r.check(
        "a group alone: two of its members in a deck both get it, the outsider next to them does not",
        [card["synergy_attack"] for card in state["p1_balls"]],
        [round(zoro.attack * 20 / 100), round(sanji.attack * 20 / 100), 0],
    )
    r.check("one member alone in a deck gets nothing", state["p2_balls"][0]["synergy_attack"], 0)
    await w.close_everything()
    fight = await w.fight(31, 32, [ZORO, ZORO], ["Kaido"])
    state = await fight.state()
    r.check("two cards of the same character are not two members", state["p1_balls"][0]["synergy_attack"], 0)
    await w.close_everything()

    # a character with a group
    await bm.BattleSeasonSynergy.objects.filter(season=season).adelete()
    await bm.BattleSeasonSynergy.objects.acreate(season=season, first=kaido, second_group=crew, percent=30)
    fight = await w.fight(31, 32, ["Kaido", ZORO, SANJI], [ZORO, SANJI])
    state = await fight.state()
    r.check(
        "a character with a group: the character and every member of the group in its deck get it",
        [card["synergy_attack"] for card in state["p1_balls"]],
        [round(b.attack * 30 / 100) for b in (kaido, zoro, sanji)],
    )
    r.check(
        "the members of the group without that character get nothing",
        [card["synergy_attack"] for card in state["p2_balls"]],
        [0, 0],
    )
    await w.close_everything()

    # a group with a group, read where a turn reads it
    others = [g for g in h.bd.groups.values() if kaido.pk in g._ball_ids and zoro.pk not in g._ball_ids]
    if others:
        row = {"first_group": crew.pk, "second_group": others[0].pk, "percent": 25}
        snapshot = {"synergies": [row]}
        both = {zoro.pk, kaido.pk}
        got = [seasons.synergy_percent(snapshot, pk, both) for pk in (zoro.pk, kaido.pk)]
        r.check("a group with a group: one of each in the deck and both get it", got, [25, 25])
        alone = seasons.synergy_percent(snapshot, zoro.pk, {zoro.pk, sanji.pk})
        r.check("two of the same group and nobody of the other: nothing", alone, 0)
    else:
        r.note("Kaido is in no group of his own here: a group with a group is not played")
    old = {"synergies": [{"first": zoro.pk, "second": sanji.pk, "percent": 50}]}
    kept = seasons.synergy_percent(old, zoro.pk, {zoro.pk, sanji.pk})
    r.check("a battle begun before groups could be named keeps its synergy", kept, 50)


# -- 5. an ability for the season -------------------------------------------------------------------------


async def season_ability(w: h.World):
    rng = h.script_random()
    w.override_settings(health_multiplier=10.0)
    await buff(LUFFY, "damage_multiplier", 2)
    own = ("Stretchy", "damage_multiplier", 2 + MARK, 0, 100.0, "")
    season = await make_season("ability")
    seal = {"effect": "seal", "value": 1.25, "turns": 3, "chance": 40, "message": "{user} grins at {target}."}
    await bm.BattleSeasonAbility.objects.acreate(season=season, ball=ball(LUFFY), name="Sea Stone Grip", **seal)
    await bm.BattleSeasonAbility.objects.acreate(season=season, ball=ball("Nami"), effect="guard", value=50)

    fight = await planned(w, 41, 42, [LUFFY, "Nami"], ["Kaido"])
    state = await fight.state()
    r.check("in the deck the fighter still carries the ability of its Buff", capacity_of(state["p1_balls"][0]), own)
    await begin(fight)
    state = await fight.state()
    card = state["p1_balls"][0]
    r.check(
        "once the fight begins it carries the season's: name, effect, power, turns, chance and message",
        capacity_of(card),
        ("Sea Stone Grip", "seal", 1.25, 3, 40.0, "{user} grins at {target}."),
    )
    r.check("its own is kept aside for when the season is over", tuple(card["own_capacity"]), (*own, "both"))
    r.check(
        "a season ability with no name keeps the name of the character's own Capacity",
        capacity_of(state["p1_balls"][1])[:3],
        ("Cat burglar", "guard", 50.0),
    )
    r.check(
        "a fighter the season says nothing about keeps the plain special attack",
        (capacity_of(state["p2_balls"][0])[:3], state["p2_balls"][0]["own_capacity"]),
        (("Strongest creature", "", 0.0), []),
    )
    r.check("the button of the turn carries the season's name", fight.board.view.capacity.label, "Sea Stone Grip")
    rng.queue(0.99, 0.39)  # not dodged, then the seal takes hold (chance 40)
    await fight.act(41, "capacity")
    state = await fight.state()
    told = (
        "Turn 1: *Monkey D. Luffy grins at Kaido.*\n"
        f"**Monkey D. Luffy** unleashes **Sea Stone Grip** on **Kaido** for **{hit(310, action=1.25)}**!\n"
        "-# 🔒 Kaido's Capacity is sealed for **3 turns**."
    )
    r.check("used, it says its message, hits at its power and leaves its status", state["log"][-1], told)
    r.check("for the turns the season wrote", effects(state, "p2"), {"sealed": {"turns": 3, "value": 0.0}})
    await w.close_everything()

    await switch(season, False)
    fight = await w.fight(41, 42, [LUFFY], ["Kaido"])
    state = await fight.state()
    r.check(
        "a battle begun with no season: the fighter carries its Buff's own, and nothing aside",
        (capacity_of(state["p1_balls"][0]), state["p1_balls"][0]["own_capacity"], state["season"]),
        (own, [], None),
    )
    await fight.act(41, "capacity")
    state = await fight.state()
    plain = f"Turn 1: **Monkey D. Luffy** unleashes **Stretchy** on **Kaido** for **{hit(310, action=2 + MARK)}**!"
    r.check("and plays it", state["log"][-1], plain)


# -- 6. an equip affinity of a season ---------------------------------------------------------------------


async def seasonal_affinity(w: h.World):
    kaido, wado = ball("Kaido"), ball(WADO)
    if await bm.EquipAffinity.objects.filter(character=kaido, item=wado).aexists():
        r.note("Kaido already has a line for this blade in this database: this scenario needs a pair without one")
        return

    async def held(n: int) -> tuple[int, bool]:
        """The percent at which `/battle equip` hands the blade to Kaido now, and whether it says so."""
        _, fight = await w.propose(n, n + 1)
        bearer = await w.give(n, "Kaido")
        await w.cmd_card(n, "add", countryball=bearer)
        told = await w.cmd_card(n, "equip", item=await w.give(n, WADO), character=bearer)
        percent = (await fight.state())["p1_balls"][0]["equipment"][0]["percent"]
        await w.close_everything()
        return percent, told.said(f"({percent}% of its stats)")

    default, _ = await held(51)
    await bm.EquipAffinity.objects.acreate(character=kaido, item=wado, percent=80, note=PREFIX + "all year")
    r.ok("the pair had no line of its own", default != 80, default)
    r.check("no season: the year-round line of the pair applies", await held(51), (80, True))

    first = await make_season("affinity", start=-2)
    await bm.EquipAffinity.objects.acreate(
        character=kaido, item=wado, percent=170, season=first, note=PREFIX + "season"
    )
    got = await held(51)
    r.check("during its season the seasonal line wins over the year-round one for the same pair", got, (170, True))
    other = await make_season("another", start=-1)
    running = await bm.BattleSeason.arunning()
    r.check("a second season starts and is the one running", running.pk, other.pk)
    r.check("in another season the line is ignored", await held(51), (80, True))
    await switch(other, False)
    r.check("back in its own it applies again", await held(51), (170, True))
    await switch(first, False)
    r.check("and with no season running it is ignored", await held(51), (80, True))

    # handed over with no season running, played in the season: the share is the one of the fight
    _, fight = await w.propose(51, 52)
    bearer = await w.give(51, "Kaido")
    await w.cmd_card(51, "add", countryball=bearer)
    await w.cmd_card(51, "equip", item=await w.give(51, WADO), character=bearer)
    await w.cmd_card(52, "add", countryball=await w.give(52, "Nami"))
    before = (await fight.state())["p1_balls"][0]
    await switch(first, True)
    await begin(fight)
    after = (await fight.state())["p1_balls"][0]
    shares = (before["equipment"][0]["percent"], after["equipment"][0]["percent"])
    r.check(
        "an item handed over before the season is held at the season's share once the fight begins", shares, (80, 170)
    )
    r.ok(
        "and its bearer is counted again on it", after["attack"] > before["attack"], (before["attack"], after["attack"])
    )
    await w.close_everything()
    _, fight = await w.propose(51, 52)
    bearer = await w.give(51, "Kaido")
    await w.cmd_card(51, "add", countryball=bearer)
    await w.cmd_card(51, "equip", item=await w.give(51, WADO), character=bearer)
    await w.cmd_card(52, "add", countryball=await w.give(52, "Nami"))
    await switch(first, False)
    await begin(fight)
    after = (await fight.state())["p1_balls"][0]
    r.check(
        "and one handed over in the season is back at the year-round share in a fight begun after it",
        after["equipment"][0]["percent"],
        80,
    )


async def weakening(w: h.World):
    """A kind of item that works against a whole group of characters: the devil fruits on the fishmen."""
    zoro, kaido, luffy = ball(ZORO), ball("Kaido"), ball(LUFFY)
    crew, fruits = h.bd.groups[h.GROUP[CREW]], h.bd.groups[h.GROUP["Devil fruits"]]
    await bm.EquipAffinity.objects.acreate(character_group=crew, item_group=fruits, percent=-50, note=PREFIX + "malus")
    battle_settings = await h.battle_cog.BattleSettings.aload()
    gomu = ball(GOMU)
    share_of = h.battle_cog.equip_percent
    got = [await share_of(b.pk, gomu.pk, battle_settings) for b in (zoro, luffy, kaido)]
    r.check(
        "the group's line for its members, but not over a character's own item, nor for an outsider",
        got[:2],
        [-50, 200],
    )
    r.ok("an outsider keeps a share above zero", got[2] >= 0, got[2])

    _, fight = await w.propose(51, 52)
    bearer = await w.give(51, ZORO)
    await w.cmd_card(51, "add", countryball=bearer)
    await w.cmd_card(52, "add", countryball=await w.give(52, "Kaido"))
    bare = (await fight.state())["p1_balls"][0]
    told = await w.cmd_card(51, "equip", item=await w.give(51, GOMU), character=bearer)
    held = (await fight.state())["p1_balls"][0]
    entry = held["equipment"][0]
    lost = (round(entry["attack"] * 50 / 100), round(entry["health"] * 50 / 100))
    r.ok("the fruit has something to take", min(lost) > 0, lost)
    r.check(
        "half of the fruit's stats is taken away from its bearer, never under 1",
        stats(held)[:2],
        (max(1, bare["attack"] - lost[0]), max(1, bare["max_health"] - lost[1])),
    )
    r.ok("the player is told it weakens", told.said("**weakens**") and told.said(f"-{lost[0]} ATK"), told.texts())
    r.ok(
        "and the deck marks it",
        "(-50%) ⚠️" in fight.proposal.embed.fields[0].value,
        fight.proposal.embed.fields[0].value,
    )
    await w.cmd_card(51, "equip", item=await w.give(51, WADO), character=bearer)
    both = (await fight.state())["p1_balls"][0]
    blade = next(e for e in both["equipment"] if e["slot"] == "weapon")
    gain = h.loadout.contribution(blade["attack"], blade["percent"])
    r.check("with a weapon next to it, no full set bonus", both["attack"], max(1, bare["attack"] - lost[0] + gain))
    await begin(fight)
    after = (await fight.state())["p1_balls"][0]
    r.check("the fight begins on the same figures", stats(after)[:2], stats(both)[:2])
    await w.close_everything()

    text = await battle_info._equipment_field(zoro, battle_settings)
    r.ok(
        "/battle info says what weakens it",
        "What weakens it" in text and "any of **Devil fruits**: **-50%**" in text,
        text,
    )

    line = bm.EquipAffinity(character=zoro, character_group=crew, item_group=fruits, percent=-50)
    try:
        line.clean()
        r.ok("a character and a group on the same line are refused", False, "accepted")
    except Exception as error:
        r.ok("a character and a group on the same line are refused", "not both" in str(error), error)


# -- 7. an equip resistance of a season -------------------------------------------------------------------


async def seasonal_resistance(w: h.World):
    h.script_random()
    w.override_settings(health_multiplier=10.0, dodge_chance=0.0)
    kaido, wado = ball("Kaido"), ball(WADO)
    season = await make_season("resistance", start=-2)
    await bm.EquipResistance.objects.acreate(
        character=kaido, against_item=wado, multiplier=0.5, season=season, note=PREFIX + "season"
    )
    rarer = await tier(w, ZORO, "Kaido")
    resisted = "-# 🛡️ Resisted: what they wear changed this hit (x0.5)."

    async def strike(fight: h.Fight) -> tuple[int, int, bool]:
        """Zoro hits with his blade: his attack, the damage dealt, and whether the log speaks of a resistance."""
        before = await fight.state()
        await fight.act(fight.a, "attack")
        after = await fight.state()
        return before["p1_balls"][0]["attack"], hp(before, "p2") - hp(after, "p2"), resisted in after["log"][-1]

    fight = await w.fight(61, 62, [(ZORO, [WADO])], ["Kaido"])
    attack, damage, said = await strike(fight)
    halved = hit(attack, rarer, 0.5)
    r.ok("Zoro fights with his blade in hand", attack > ball(ZORO).attack, attack)
    r.check("a battle of the season: the hit is halved, and the log says why", (damage, said), (halved, True))
    await switch(season, False)
    await fight.act(62, "attack")
    _, damage, said = await strike(fight)
    r.check("that battle keeps the rule once the season is switched off", (damage, said), (halved, True))
    await w.close_everything()

    fight = await w.fight(61, 62, [(ZORO, [WADO])], ["Kaido"])
    attack, damage, said = await strike(fight)
    r.check("a battle begun with no season: the full hit, no word of it", (damage, said), (hit(attack, rarer), False))
    r.ok("which is more than the halved one", hit(attack, rarer) > halved, (hit(attack, rarer), halved))
    await w.close_everything()

    await switch(season, True)
    other = await make_season("elsewhere", start=-1)
    fight = await w.fight(61, 62, [(ZORO, [WADO])], ["Kaido"])
    state = await fight.state()
    attack, damage, said = await strike(fight)
    r.check(
        "a battle of another season: the full hit as well",
        (state["season"]["id"], damage, said),
        (other.pk, hit(attack, rarer), False),
    )


# -- 8. the statuses in the turn loop ---------------------------------------------------------------------


async def stun(w: h.World):
    h.script_random()
    w.override_settings(health_multiplier=10.0, dodge_chance=0.0)
    await buff(LUFFY, "stun", 1, chance=100)
    fight = await w.fight(71, 72, [LUFFY], ["Kaido"])
    await fight.act(71, "capacity")
    state = await fight.state()
    told = [
        f"Turn 1: **Monkey D. Luffy** unleashes **Stretchy** on **Kaido** for **{hit(310, action=1 + MARK)}**!\n"
        "-# 💫 Kaido loses **1 turn**.",
        "💫 **Kaido** cannot move and loses its turn!",
    ]
    r.check("a stun that lands: the log says the opponent loses its turn", state["log"], told)
    played = (state["turn"], state["active"])
    r.check("one turn was counted and the hand is back with the same player", played, (1, "p1"))
    r.check("the stun is spent with the turn it took", effects(state, "p2"), {})
    view = fight.board.view
    r.check("the buttons on the board are that player's again", (view.active_user_id, view.turn), (w.user(71).id, 1))
    i = await fight.act(72, "attack")
    r.check("the stunned player's click is turned away", i.first, NOT_YOURS)
    await fight.act(71, "attack")
    state = await fight.state()
    r.check(
        "the same player plays again, and only then is it the other's turn",
        (state["turn"], state["active"], 3900 - hp(state, "p2")),
        (2, "p2", hit(310, action=1 + MARK) + hit(310)),
    )
    await fight.act(72, "attack")
    state = await fight.state()
    r.check("who plays it as usual", (state["turn"], state["active"], 3010 - hp(state, "p1")), (3, "p1", hit(330)))


async def seal(w: h.World):
    h.script_random()
    w.override_settings(health_multiplier=10.0, dodge_chance=0.0)
    await buff("Kaido", "seal", 1, chance=100, turns=2)
    fight = await w.fight(73, 74, ["Kaido"], [LUFFY])
    await fight.act(73, "capacity")
    state = await fight.state()
    told = (
        "Turn 1: **Kaido** unleashes **Strongest creature** on **Monkey D. Luffy** for "
        f"**{hit(330, action=1 + MARK)}**!\n-# 🔒 Monkey D. Luffy's Capacity is sealed for **2 turns**."
    )
    r.check("a seal that lands is told in the log", state["log"][-1], told)
    r.check("and sits on the opponent for two turns", effects(state, "p2"), {"sealed": {"turns": 2, "value": 0.0}})
    view = fight.board.view
    greyed = (view.capacity.disabled, view.attack.disabled, view.active_user_id)
    r.check(
        "in the opponent's turn view the Capacity button is greyed out, alone", greyed, (True, False, w.user(74).id)
    )
    text = fight.board.text()
    r.ok("the board shows the lock and the turns left next to the fighter", "🔒2" in text, text)
    i = await fight.act(74, "capacity")
    r.check("a click on the greyed button reaches nothing", i.dead, True)
    await fight.act(74, "capacity", force_view=view)  # a click that was already on its way
    state = await fight.state()
    fallback = (
        "Turn 2: 🔒 **Monkey D. Luffy**'s Capacity is sealed, it attacks instead!\n"
        f"**Monkey D. Luffy** hits **Kaido** for **{hit(310)}**"
    )
    r.check("a Capacity forced through falls back on a plain attack", state["log"][-1], fallback)
    r.check("which lands", 3900 - hp(state, "p1"), hit(310))
    r.check("the Capacity was not spent", state["p2_balls"][0]["capacity_uses"], 0)
    r.check("the seal has one turn left", effects(state, "p2"), {"sealed": {"turns": 1, "value": 0.0}})
    await fight.act(73, "attack")
    r.check("still greyed out on the second of its turns", fight.board.view.capacity.disabled, True)
    await fight.act(74, "attack")
    r.check("after which the seal is gone", effects(await fight.state(), "p2"), {})
    await fight.act(73, "attack")
    r.check("and the button is back", fight.board.view.capacity.disabled, False)
    await fight.act(74, "capacity")
    state = await fight.state()
    plain = f"Turn 6: **Monkey D. Luffy** unleashes **Stretchy** on **Kaido** for **{hit(310, action=1.5)}**!"
    thrown = (state["log"][-1], state["p2_balls"][0]["capacity_uses"])
    r.check("the Capacity kept for later is thrown for real", thrown, (plain, 1))


async def suppress(w: h.World):
    h.script_random()
    w.override_settings(health_multiplier=10.0, dodge_chance=0.0)
    kaido, zoro, luffy, wado = ball("Kaido"), ball(ZORO), ball(LUFFY), ball(WADO)
    season = await make_season("chains")
    note = PREFIX + "chains"
    # everything the engine reads off the blade: worn by the one hit, wielded by the one hitting, and a dodge
    await bm.EquipResistance.objects.acreate(
        character=zoro, equipped_item=wado, against_character=kaido, multiplier=0.5, season=season, note=note
    )
    await bm.EquipResistance.objects.acreate(
        character=kaido, against_item=wado, multiplier=0.5, season=season, note=note
    )
    await bm.BattleSeasonDodge.objects.acreate(season=season, ball=zoro, equipped_item=wado, chance=45)
    await bm.BattleSeasonDodge.objects.acreate(season=season, ball=zoro, chance=10)
    await buff("Kaido", "suppress", 1, chance=100, turns=2)
    s = await w.cog.get_settings()
    down, up = await tier(w, "Kaido", ZORO), await tier(w, ZORO, "Kaido")
    resisted = "-# 🛡️ Resisted: what they wear changed this hit (x0.5)."

    def dodging(card: dict) -> float:
        return round(engine.dodge_chance(engine.BattleBall.from_dict(card), s), 2)

    async def strike(fight: h.Fight, n: int) -> tuple[int, bool]:
        """A plain attack by that player: the damage dealt, and whether the log speaks of a resistance."""
        side = "p2" if n == fight.a else "p1"
        before = await fight.state()
        await fight.act(n, "attack")
        after = await fight.state()
        line = next(text for text in reversed(after["log"]) if text.startswith("Turn "))
        return hp(before, side) - hp(after, side), resisted in line

    # -- both slots, from the Buff: the whole life of the status --
    fight = await w.fight(171, 172, ["Kaido"], [(ZORO, [WADO, GOMU])])
    state = await fight.state()
    built = state["p2_balls"][0]
    might = state["p1_balls"][0]["attack"]
    full, own = stats(built), (built["base_attack"], built["base_health"])
    r.ok("Zoro fights with a blade and a fruit, each adding to his own", full[0] > own[0] and full[1] > own[1], full)
    held = {entry["slot"]: entry for entry in built["equipment"]}
    r.check(
        "as the fight begins, the blade is given the points of dodge that hang on it, the fruit none",
        (held["weapon"].get("dodge"), held["fruit"].get("dodge"), built["dodge_bonus"], dodging(built)),
        (45, None, 0.55, 0.55),
    )
    r.check("Kaido's hit on Zoro holding the blade is halved", await strike(fight, 171), (hit(might, down, 0.5), True))
    r.check("and Zoro's blade is halved on Kaido", await strike(fight, 172), (hit(full[0], up, 0.5), True))
    before = await fight.state()
    await fight.act(171, "capacity")
    state = await fight.state()
    card = state["p2_balls"][0]
    thrown = hit(might, down, 0.5, 1 + MARK)
    told = (
        f"Turn 3: **Kaido** unleashes **Strongest creature** on **Roronoa Zoro** for **{thrown}**!\n"
        f"-# ⛓️ Roronoa Zoro's **{WADO}** and **{GOMU}** are shut off for **2 turns**.\n{resisted}"
    )
    r.check("the Suppress hits Zoro as he stood, blade in hand, then says what it shut off", state["log"][-1], told)
    aside = hp(before, "p2") - thrown - own[1]
    r.ok("he had more health left than he has of his own", aside > 0, aside)
    r.check("his attack and max health are his own, and his health fits under it", stats(card), own)
    r.check("the health above it is set aside, not lost", card["health"], own[1])
    r.check(
        "the status says which slots, for how long, and what it took to the point",
        card["effects"],
        {
            "suppressed": {
                "turns": 2,
                "value": 0.0,
                "slots": ["fruit", "weapon"],
                "attack": full[0] - own[0],
                "max_health": full[1] - own[1],
                "health": aside,
            }
        },
    )
    r.check("what he wears has not moved in the state", card["equipment"], built["equipment"])
    r.check("the dodge that needed the blade is gone, the one that needs nothing stays", dodging(card), 0.1)
    text = fight.board.text()
    struck = [f"{entry['name']} ({entry['percent']}%)~~ ⛓️" in text for entry in built["equipment"]]
    r.ok("the board shows the chain with its turns, and both items struck through", "⛓️2" in text and all(struck), text)
    r.check(
        "Zoro hits with his own attack, and a blade he cannot use is resisted by nobody",
        await strike(fight, 172),
        (hit(own[0], up), False),
    )
    r.check("one of his turns is gone", effects(await fight.state(), "p2")["suppressed"]["turns"], 1)
    r.check("Kaido's hit is whole: the blade is not worn", await strike(fight, 171), (hit(might, down), False))
    before = await fight.state()
    r.check("Zoro's second turn is played without his items too", await strike(fight, 172), (hit(own[0], up), False))
    state = await fight.state()
    card = state["p2_balls"][0]
    back = f"⛓️ **Roronoa Zoro**'s **{WADO}** and **{GOMU}** are back."
    r.check("and ends the Suppress, which the log says", state["log"][-1], back)
    r.check(
        "attack and max health are back to the point, with the health that was set aside",
        (stats(card), card["health"], card["effects"]),
        (full, hp(before, "p2") + aside, {}),
    )
    r.check("and so is his dodge", dodging(card), 0.55)
    text = fight.board.text()
    cleared = "~~" not in text and not any(f"⛓️{left}" in text for left in (1, 2))
    r.ok("the board shows neither the chain next to him nor a strike any more", cleared, text)
    r.check("Kaido's hit is halved again", await strike(fight, 171), (hit(might, down, 0.5), True))
    r.check("and so is Zoro's blade, at his full attack", await strike(fight, 172), (hit(full[0], up, 0.5), True))
    i = await w.cmd(171, "info", character=kaido)
    told = next(value for name, value in fields_of(i.sent[0].embed).items() if name.startswith("Capacity:"))
    does = f"An attack at **x{abilities.number(1 + MARK)}** that shuts off the opponent's devil fruit and weapon"
    r.ok("/battle info tells the ability with what it shuts off", told.startswith(f"{does} for **2 turns**."), told)
    await w.close_everything()

    # -- the weapon alone, against somebody who holds none --
    row = await buff("Kaido", "suppress", 1, chance=100, turns=3, slots="weapon")
    r.ok("the list of the panel says which slot", row.capacity_summary.endswith("opponent's weapon for 3 turns"), "")
    fight = await w.fight(173, 174, ["Kaido"], [LUFFY])
    await fight.act(173, "capacity")
    state = await fight.state()
    told = (
        "Turn 1: **Kaido** unleashes **Strongest creature** on **Monkey D. Luffy** for "
        f"**{hit(might, action=1 + MARK)}**!\n"
        "-# ⛓️ Monkey D. Luffy holds no weapon: there was nothing to suppress."
    )
    r.check(
        "a fighter with nothing in the slot: the hit lands, and the log says why nothing follows",
        state["log"][-1],
        told,
    )
    r.check(
        "no status is left on it", (effects(state, "p2"), 3010 - hp(state, "p2")), ({}, hit(might, action=1 + MARK))
    )
    await w.close_everything()

    # -- the fruit alone, from an ability of the season, on a battle that ends before it lifts --
    await bm.BattleSeasonAbility.objects.acreate(
        season=season, ball=luffy, name="Sea Stone Net", effect="suppress", value=1, turns=3, chance=100, slots="fruit"
    )
    fight = await w.fight(175, 176, [LUFFY], [(ZORO, [WADO, GOMU])])
    state = await fight.state()
    caster = state["p1_balls"][0]
    r.check(
        "the season's ability comes with its slot, the fighter's own kept aside with its own",
        (capacity_of(caster)[:4], caster["capacity_slots"], caster["own_capacity"][-1]),
        (("Sea Stone Net", "suppress", 1.0, 3), "fruit", "both"),
    )
    older = engine.BattleBall.from_dict({**caster, "own_capacity": caster["own_capacity"][:6]})
    seasons._settle_ability(older, None)
    r.check(
        "a deck built before Suppress, six values aside, gets its own ability back whole",
        (older.capacity_effect, older.capacity_slots, older.own_capacity),
        (caster["own_capacity"][1], "both", []),
    )
    await fight.act(175, "capacity")
    state = await fight.state()
    card = state["p2_balls"][0]
    blade = next(entry for entry in card["equipment"] if entry["slot"] == "weapon")
    armed = (
        own[0] + h.loadout.contribution(blade["attack"], blade["percent"]),
        own[1] + h.loadout.contribution(blade["health"], blade["percent"]),
    )
    r.check(
        "only the fruit is named",
        state["log"][-1].split("\n")[-1],
        f"-# ⛓️ Roronoa Zoro's **{GOMU}** is shut off for **3 turns**.",
    )
    r.check(
        "he keeps what the blade gives, and loses the rest",
        (stats(card), card["effects"]["suppressed"]["slots"]),
        (armed, ["fruit"]),
    )
    r.check("the blade still counts for his dodge", dodging(card), 0.55)
    text = fight.board.text()
    r.ok(
        "the board strikes the fruit alone",
        text.count("~~ ⛓️") == 1 and f"{GOMU} ({held['fruit']['percent']}%)~~" in text,
        text,
    )
    i = await w.cmd(175, "info", character=luffy)
    told = fields_of(i.sent[0].embed).get(f"Season: {season.name}") or ""
    line = (
        "- Its Capacity this season, in place of its own: **Sea Stone Net**: an attack at **x1** that shuts off "
        "the opponent's devil fruit for **3 turns**."
    )
    r.ok("/battle info tells the season's ability with its slot", line in told, told)
    await fight.act(176, "forfeit")
    session = await fight.session()
    card = session.state["p2_balls"][0]
    r.check(
        "a battle that ends on a suppressed fighter keeps its deck as it was built",
        (session.status, stats(card), "suppressed" in card["effects"]),
        ("finished", full, False),
    )
    await w.close_everything()

    # -- the same two rules written for a kind of item --
    kinds = held["weapon"]["group_ids"]
    if not kinds:
        r.note(f"{WADO} belongs to no group in this database: the rules about a kind of item are not replayed")
        return
    await bm.EquipResistance.objects.filter(note=note).adelete()
    await bm.BattleSeasonAbility.objects.filter(season=season).adelete()
    await bm.EquipResistance.objects.acreate(
        character=zoro, equipped_group_id=kinds[0], against_character=kaido, multiplier=0.5, season=season, note=note
    )
    await bm.EquipResistance.objects.acreate(
        character=kaido, against_group_id=kinds[0], multiplier=0.5, season=season, note=note
    )
    fight = await w.fight(177, 178, ["Kaido"], [(ZORO, [WADO])])
    wielding = (await fight.state())["p2_balls"][0]["attack"]
    r.check(
        "wearing a blade of that kind, Zoro takes half from Kaido",
        await strike(fight, 177),
        (hit(might, down, 0.5), True),
    )
    r.check("and a blade of that kind is halved on Kaido", await strike(fight, 178), (hit(wielding, up, 0.5), True))
    await fight.act(177, "capacity")
    r.check("shut off, it is no blade of any kind in his hand", await strike(fight, 178), (hit(own[0], up), False))
    r.check("nor one he wears", await strike(fight, 177), (hit(might, down), False))


async def burn(w: h.World):
    h.script_random()
    w.override_settings(health_multiplier=10.0, dodge_chance=0.0)
    await buff(LUFFY, "burn", 10, chance=100, turns=2)
    fight = await w.fight(75, 76, [LUFFY], ["Kaido"])
    await fight.act(75, "capacity")
    state = await fight.state()
    told = (
        f"Turn 1: **Monkey D. Luffy** unleashes **Stretchy** on **Kaido** for **{hit(310)}**!\n"
        "-# 🔥 Kaido is burning for **2 turns**."
    )
    r.check("a burn comes with a plain hit and is told in the log", state["log"][-1], told)
    burning = {"burn": {"turns": 2, "value": 10 + MARK}}
    r.check("it sits on the opponent with its strength, for the turns of the Buff", effects(state, "p2"), burning)
    left = 3900 - hit(310)
    r.check("nothing has burnt yet: the victim has not played", hp(state, "p2"), left)
    burnt = share(3900, 10 + MARK)

    await fight.act(76, "attack")
    state = await fight.state()
    left -= burnt
    r.check(
        "at the end of the victim's turn it loses that share of its max health",
        (hp(state, "p2"), state["log"][-1]),
        (left, f"🔥 **Kaido** burns for **{burnt}**"),
    )
    r.check("one turn of the burn is gone", effects(state, "p2"), {"burn": {"turns": 1, "value": 10 + MARK}})
    await fight.act(75, "attack")
    left -= hit(310)
    r.check("the burner's own turn burns nothing", hp(await fight.state(), "p2"), left)
    await fight.act(76, "attack")
    state = await fight.state()
    left -= burnt
    r.check("a second and last time at the end of its next turn", (hp(state, "p2"), effects(state, "p2")), (left, {}))
    await fight.act(75, "attack")
    left -= hit(310)
    await fight.act(76, "attack")
    state = await fight.state()
    r.check(
        "expired: its third turn ends with no burn",
        (hp(state, "p2"), state["log"][-1]),
        (left, f"Turn 6: **Kaido** hits **Monkey D. Luffy** for **{hit(330)}**"),
    )


async def burnt_out(w: h.World):
    h.script_random()
    w.override_settings(health_multiplier=10.0, dodge_chance=0.0)
    await buff(LUFFY, "burn", 60, chance=100)
    burnt = share(3900, 60 + MARK)

    # with a crewmate behind it, the fight goes on
    fight = await w.fight(77, 78, [LUFFY], ["Kaido", "Nami"])
    await fight.act(77, "capacity")
    burning = {"burn": {"turns": 3, "value": 60 + MARK}}
    r.check("left to itself a burn lasts three turns", effects(await fight.state(), "p2"), burning)
    await fight.act(78, "attack")
    await fight.act(77, "attack")
    await fight.act(78, "attack")
    session = await fight.session()
    state = session.state
    r.check("a fighter can fall to its burn", (state["p2_balls"][0]["dead"], hp(state, "p2")), (True, 0))
    r.check("the log says so", state["log"][-1], f"🔥 **Kaido** burns for **{burnt}** — Kaido is defeated!")
    r.check(
        "with a crewmate left the battle goes on, the hand passing as usual",
        (session.status, state["active"], state["turn"]),
        ("active", "p1", 4),
    )
    text = fight.board.text()
    r.ok("the board strikes it out and shows the next one", "~~ Kaido~~ 💀" in text and "Nami" in text, text)
    await w.close_everything()

    # alone, the battle is over and the other side wins
    fight = await w.fight(77, 78, [LUFFY], ["Kaido"])
    await fight.act(77, "capacity")
    await fight.act(78, "attack")
    await fight.act(77, "attack")
    state = await fight.state()
    r.check("before its second turn the last fighter still stands", hp(state, "p2"), 3900 - 2 * hit(310) - burnt)
    await fight.act(78, "attack")
    session = await fight.session()
    state = session.state
    fallen = (state["p2_balls"][0]["dead"], hp(state, "p2"), state["p1_balls"][0]["dead"])
    r.check("its burn takes the last fighter at the end of its own turn", fallen, (True, 0, False))
    r.check("the battle is over", session.status, "finished")
    mine = bm.BattleRecord.objects.filter(player1__discord_id=w.user(77).id)
    record = await mine.select_related("winner").alatest("pk")
    r.check("won by the other side, in the turns played", (record.winner.discord_id, record.turns), (w.user(77).id, 4))
    text = fight.board.text()
    r.ok("the board announces the winner", "**Winner: Tester77**" in text and "Battle: Complete!" in text, text[:120])
    r.check("and its buttons are gone", fight.board.view, None)


async def rally(w: h.World):
    h.script_random()
    w.override_settings(health_multiplier=10.0, dodge_chance=0.0)
    await buff("Nami", "rally", 30, turns=2)
    fight = await w.fight(79, 80, ["Nami", "Usopp"], ["Kaido"])
    await fight.act(79, "attack")
    await fight.act(80, "attack")
    await fight.act(79, "capacity")
    state = await fight.state()
    plain = hit(89, await tier(w, "Nami", "Kaido"))
    r.ok(
        "the log tells the whole crew is raised",
        "the attack of the whole crew goes up" in state["log"][-1],
        state["log"],
    )
    r.check("nobody is hit by it", hp(state, "p2"), 3900 - plain)
    raised = [(card["effects"].get("attack_up") or {}).get("turns") for card in state["p1_balls"]]
    r.check("the caster and the crewmate waiting behind both carry it, and the state keeps it", raised, [2, 2])
    r.check("its power is the one of the row", effects(state, "p1", 1)["attack_up"]["value"], 30 + MARK)
    spent = (state["p1_balls"][0]["capacity_uses"], state["turn"], state["active"])
    r.check("the Capacity is spent and the turn handed over", spent, (1, 3, "p2"))
    await fight.act(80, "attack")
    await fight.act(79, "attack")
    state = await fight.state()
    boosted = hit(89 * (1 + (30 + MARK) / 100), await tier(w, "Nami", "Kaido"))
    r.check("the caster's next hit is that much harder", hp(state, "p2"), 3900 - plain - boosted)
    left = [(card["effects"].get("attack_up") or {}).get("turns") for card in state["p1_balls"]]
    r.check("its own boost loses a turn, the one of the crewmate who played none is whole", left, [1, 2])


# -- 9. the shop ------------------------------------------------------------------------------------------


async def shop(w: h.World):
    h.script_random()
    w.override_settings(health_multiplier=10.0, dodge_chance=0.0)
    season = await make_season("shop", start=-2)
    prefix = h.ITEM_PREFIX
    make = bm.BattleItem.objects.acreate
    pills = await make(
        name=prefix + "Pills", price=10, effect_type="attack_up", effect_value=50, turns=2, season=season
    )
    await make(name=prefix + "Rage", price=30, effect_type="attack_boost", effect_value=1.5)
    player = await w.player(81, money=100)
    await w.player(82, money=0)
    _, fight = await w.propose(81, 82)

    async def shelves() -> h.FakeInteraction:
        return await w.click(81, fight.proposal.view, "shop", message=fight.proposal)

    async def refused() -> bool:
        try:
            await h.sessions.abuy(player.pk, pills.pk)
        except h.sessions.ItemGone:
            return True
        return False

    async def owned() -> int:
        row = await bm.PlayerBattleItem.objects.filter(player=player, item=pills).afirst()
        return row.quantity if row else 0

    i = await shelves()
    r.ok("while its season runs the item is on the shelves", i.said(f"**{prefix}Pills** — 10"), i.first)
    told = f"-# ┗ **+50%** attack for **2 turns**, then attacks · {season.name} only"
    r.ok("with what it does and the season it belongs to", i.said(told), i.first)
    both = i.said(f"**{prefix}Rage** — 30") and i.said("-# ┗ Attacks at **x1.5**")
    r.ok("next to the items sold all year, which name no season", both and i.first.count(" only") == 1, i.first)
    menu = i.sent[0]
    await w.choose(81, menu.view, pills.pk, message=menu)
    bought = (await owned(), await w.money(81), "You now have **1**" in menu.text())
    r.check("it can be bought", bought, (1, 90, True))

    await switch(season, False)
    i = await w.choose(81, menu.view, pills.pk, message=menu)
    gone = "That item is no longer available."
    r.check("picked in a menu left open past the end of the season: no longer sold", i.first, gone)
    r.check("nothing was sold and nothing paid", (await owned(), await w.money(81)), (1, 90))
    r.check("`sessions.buy` raises ItemGone outside the season", await refused(), True)
    i = await shelves()
    listed = (i.said("Pills"), i.said(f"**{prefix}Rage**"))
    r.check("the shop no longer lists it, and still lists the rest", listed, (False, True))

    await switch(season, True)
    other = await make_season("shop elsewhere", start=-1)
    i = await shelves()
    listed = (i.said("Pills"), i.said(f"**{prefix}Rage**"))
    r.check("another season running: not listed either", listed, (False, True))
    r.check("and not sold", (await refused(), await owned(), await w.money(81)), (True, 1, 90))
    await switch(other, False)
    i = await shelves()
    r.ok("its own season running again: back on the shelves", i.said(f"**{prefix}Pills** — 10"), i.first)
    await switch(season, False)

    # what was bought stays its buyer's, and usable, after the season
    for n, name in ((81, LUFFY), (82, "Kaido")):
        await w.cmd_card(n, "add", countryball=await w.give(n, name))
    await begin(fight)
    i = await fight.act(81, "item")
    menu = i.sent[0]
    labels = [option.label for option in menu.view.children[0].options]
    r.check("the Item button of a battle offers the item bought during the season", labels, [f"{prefix}Pills (x1)"])
    await w.choose(81, menu.view, pills.pk, message=menu)
    state = await fight.state()
    told = (
        "Turn 1: -# 📈 Monkey D. Luffy: **+50%** attack for **2 turns**.\n"
        f"**Monkey D. Luffy** hits **Kaido** for **{hit(310 * 1.5)}**"
    )
    r.check("used, it puts its status on its user and plays an attack with it", state["log"][-1], told)
    r.check("the damage is the boosted one", 3900 - hp(state, "p2"), hit(310 * 1.5))
    r.check(
        "the status stays on the user, the turn it was taken in counted",
        effects(state, "p1"),
        {"attack_up": {"turns": 1, "value": 50.0}},
    )
    r.check("nothing was put on the opponent", effects(state, "p2"), {})
    used = (await owned(), state["p1_items_used"], state["turn"], state["active"])
    r.check("the item is used up and counted, and the turn played", used, (0, 1, 1, "p2"))
    r.check("the menu says what was used", menu.content, f"Used **{prefix}Pills**.")
    text = fight.board.text()
    r.ok("the board shows the status next to the fighter", "📈1" in text, text)
    await fight.act(82, "attack")
    await fight.act(81, "attack")
    state = await fight.state()
    r.check(
        "the second turn of the two is boosted too, and is the last",
        (3900 - hit(310 * 1.5) - hp(state, "p2"), effects(state, "p1")),
        (hit(310 * 1.5), {}),
    )
    await fight.act(82, "attack")
    before = hp(await fight.state(), "p2")
    await fight.act(81, "attack")
    r.check("the third is a plain attack again", before - hp(await fight.state(), "p2"), hit(310))


# -- 10. /battle info -------------------------------------------------------------------------------------


async def told_by_info(w: h.World):
    luffy, zoro, kaido = ball(LUFFY), ball(ZORO), ball("Kaido")
    season = await make_season("told")
    await bm.BattleSeasonBallBonus.objects.acreate(season=season, ball=luffy, bonus=2000)
    await bm.BattleSeasonAbility.objects.acreate(
        season=season, ball=luffy, name="Sea Stone Grip", effect="seal", value=1.25, turns=3, chance=40
    )
    await bm.BattleSeasonDodge.objects.acreate(season=season, group_id=h.GROUP[CREW], chance=20)
    await bm.BattleSeasonDodge.objects.acreate(season=season, ball=luffy, chance=15)
    await bm.BattleSeasonSynergy.objects.acreate(season=season, first=luffy, second=zoro, percent=50)
    s = await w.cog.get_settings()
    does = "an attack at **x1.25** that has a **40%** chance and then seals the opponent's Capacity for **3 turns**"
    r.check("the catalogue tells the ability with its three numbers", abilities.describe("seal", 1.25, 3, 40), does)
    r.check("`capacity_text` says the same", battle_info.capacity_text("seal", 1.25, s, 3, 40), does)

    async def season_field(character) -> str | None:
        i = await w.cmd(91, "info", character=character)
        return fields_of(i.sent[0].embed).get(f"Season: {season.name}")

    await w.player(91)
    wanted = (
        "- On its own: **+2000 ATK and +2000 HP**.\n"
        f"- Its Capacity this season, in place of its own: **Sea Stone Grip**: {does}.\n"
        "- Dodges more: **+35%** on top of the usual chance.\n"
        "- **Monkey D. Luffy** and **Roronoa Zoro** in the same deck: both get **+50%** ATK and HP.\n" + CLOSING
    )
    got = await season_field(luffy)
    r.check("/battle info character: its bonus on its own, its season ability, its dodge and its synergy", got, wanted)
    wanted = (
        "- Dodges more: **+20%** on top of the usual chance.\n"
        "- **Monkey D. Luffy** and **Roronoa Zoro** in the same deck: both get **+50%** ATK and HP.\n" + CLOSING
    )
    r.check("the crewmate is told the group's dodge and the synergy from its side", await season_field(zoro), wanted)
    nothing = "Nothing in this season touches this character.\n" + CLOSING
    r.check("a character none of it touches is told so", await season_field(kaido), nothing)

    blocks = (await battle_info.season_modifiers(season, s)).split("\n\n")
    wanted = [
        "**Treasures**\n- **Monkey D. Luffy**: **+2000 ATK and +2000 HP**.",
        f"**Dodge**\n- The **{CREW}** group: **+20%** chance to dodge.\n"
        "- **Monkey D. Luffy**: **+15%** chance to dodge.",
        "**Synergies**\n- **Monkey D. Luffy** and **Roronoa Zoro** in the same deck: both get **+50%** ATK and HP.",
    ]
    r.check(
        "the season page lists the treasure, the dodges and the synergy, each under its heading", blocks[:3], wanted
    )
    last = f"**Abilities this season**\n- **Monkey D. Luffy** (**Sea Stone Grip**): {does}.\n-# All of it comes on top"
    r.ok("and the ability of the season, before its closing lines", blocks[-1].startswith(last), blocks[-1])
    r.check("in four blocks", len(blocks), 4)

    await bm.BattleSeason.objects.filter(pk=season.pk).aupdate(allowed_group_id=h.GROUP[CREW])
    season = await bm.BattleSeason.objects.aget(pk=season.pk)
    text = await battle_info.season_modifiers(season, s)
    who = f"**Who can fight**\n- Only the characters of **{CREW}** can be put in a deck this season."
    r.ok("a season played with one group says who can fight", who in text, text)
    sits = f"- **Sits this season out**: it is played with the characters of **{CREW}** only.\n" + CLOSING
    r.check("and a character outside the group is told it sits the season out", await season_field(kaido), sits)
    i = await w.cmd(91, "info")
    r.ok("/battle info with no character answers with the season", i.said(season.name), i.first[:120])


# -- 15. a rule against a group of characters, a kind of item worn, a dodge that needs an item ---------------


async def attacker_group(w: h.World):
    h.script_random()
    w.override_settings(health_multiplier=10.0, dodge_chance=0.0)
    kaido, wado = ball("Kaido"), ball(WADO)
    crew = h.GROUP[CREW]
    assert crew in seasons.group_ids_of(ball(ZORO).pk), "Zoro is not a Straw Hat in this database"
    season = await make_season("named")
    await bm.EquipResistance.objects.acreate(
        character=kaido,
        equipped_item=wado,
        against_character_group_id=crew,
        multiplier=0.5,
        season=season,
        note=PREFIX + "named",
    )
    rarer = await tier(w, ZORO, "Kaido")
    resisted = "-# 🛡️ Resisted: what they wear changed this hit (x0.5)."

    async def strike(fight: h.Fight) -> tuple[int, bool]:
        before = await fight.state()
        attack = before["p1_balls"][0]["attack"]
        await fight.act(fight.a, "attack")
        after = await fight.state()
        return (hp(before, "p2") - hp(after, "p2")) - hit(attack, rarer), resisted in after["log"][-1]

    fight = await w.fight(151, 152, [ZORO], [("Kaido", [WADO])])
    state = await fight.state()
    attack = state["p1_balls"][0]["attack"]
    lost, said = await strike(fight)
    r.check(
        "a Straw Hat with empty hands hits Kaido holding the blade: halved, and the log says why",
        (lost, said),
        (hit(attack, rarer, 0.5) - hit(attack, rarer), True),
    )
    await w.close_everything()
    fight = await w.fight(151, 152, [ZORO], ["Kaido"])
    r.check("Kaido without the blade: the full hit, no word of it", await strike(fight), (0, False))
    await w.close_everything()
    fight = await w.fight(151, 152, ["Kaido"], [("Kaido", [WADO])])
    before = await fight.state()
    await fight.act(fight.a, "attack")
    after = await fight.state()
    r.check(
        "an attacker who is not of the group: the full hit",
        (hp(before, "p2") - hp(after, "p2"), resisted in after["log"][-1]),
        (hit(before["p1_balls"][0]["attack"]), False),
    )
    await w.close_everything()

    await bm.EquipResistance.objects.filter(note=PREFIX + "named").adelete()
    kind = seasons.group_ids_of(wado.pk)[0]
    await bm.EquipResistance.objects.acreate(
        equipped_group_id=kind, against_character_group_id=crew, multiplier=0.5, season=season, note=PREFIX + "kind"
    )
    fight = await w.fight(151, 152, [ZORO], [("Kaido", [WADO])])
    state = await fight.state()
    attack = state["p1_balls"][0]["attack"]
    r.check(
        "anybody holding an item of that kind takes half from a Straw Hat",
        await strike(fight),
        (hit(attack, rarer, 0.5) - hit(attack, rarer), True),
    )
    await w.close_everything()
    fight = await w.fight(151, 152, [ZORO], ["Kaido"])
    r.check("and the full hit holding nothing of that kind", await strike(fight), (0, False))

    def refused(**fields) -> bool:
        try:
            bm.EquipResistance(multiplier=0.5, **fields).clean()
        except Exception:
            return True
        return False

    r.check(
        "the panel asks what the rule is against, with one way to say each thing",
        (
            refused(character=kaido),
            refused(against_item=wado, against_group_id=kind),
            refused(against_character=kaido, against_character_group_id=crew),
            refused(against_character_group_id=crew, equipped_item=wado, equipped_group_id=kind),
            refused(against_character_group_id=crew),
            refused(against_item=wado),
            refused(against_item=wado, against_character_group_id=crew),
            refused(against_group_id=kind, against_character=kaido),
            refused(against_character=kaido),
        ),
        (True, True, True, True, False, False, False, False, False),
    )


async def attacker_character(w: h.World):
    h.script_random()
    w.override_settings(health_multiplier=10.0, dodge_chance=0.0)
    kaido, zoro, wado = ball("Kaido"), ball(ZORO), ball(WADO)
    season = await make_season("duel")
    await bm.EquipResistance.objects.acreate(
        character=kaido, against_character=zoro, against_item=wado, multiplier=0.5, season=season, note=PREFIX + "duel"
    )
    rarer = await tier(w, ZORO, "Kaido")
    resisted = "-# 🛡️ Resisted: what they wear changed this hit (x0.5)."

    async def strike(fight: h.Fight, band: float | None) -> tuple[int, bool]:
        before = await fight.state()
        attack = before["p1_balls"][0]["attack"]
        await fight.act(fight.a, "attack")
        after = await fight.state()
        full = hit(attack, band) if band is not None else hit(attack)
        return (hp(before, "p2") - hp(after, "p2")) - full, resisted in after["log"][-1]

    fight = await w.fight(161, 162, [(ZORO, [WADO])], ["Kaido"])
    attack = (await fight.state())["p1_balls"][0]["attack"]
    r.check(
        "Zoro wielding the blade hits Kaido: halved, and the log says why",
        await strike(fight, rarer),
        (hit(attack, rarer, 0.5) - hit(attack, rarer), True),
    )
    await w.close_everything()
    fight = await w.fight(161, 162, [ZORO], ["Kaido"])
    r.check("Zoro with empty hands: the full hit", await strike(fight, rarer), (0, False))
    await w.close_everything()
    fight = await w.fight(161, 162, [("Kaido", [WADO])], ["Kaido"])
    r.check("somebody else wielding the same blade: the full hit", await strike(fight, None), (0, False))
    await w.close_everything()

    await w.player(163)
    i = await w.cmd(163, "info", character=zoro)
    told = f"- This season, holding **{WADO}**: deals **x0.5** damage to **Kaido**."
    page = "\n".join(fields_of(i.sent[0].embed).values())
    r.ok("/battle info tells it on the attacker's page", told in page, page)
    i = await w.cmd(163, "info", character=kaido)
    told = f"- This season, whatever it holds: takes **x0.5** damage from **{ZORO}** wielding **{WADO}**."
    page = "\n".join(fields_of(i.sent[0].embed).values())
    r.ok("and on the defender's", told in page, page)


async def dodge_with_item(w: h.World):
    h.script_random()
    w.override_settings(health_multiplier=10.0)
    season = await make_season("smoke")
    wado = ball(WADO)
    await bm.BattleSeasonDodge.objects.acreate(season=season, ball=ball(ZORO), equipped_item=wado, chance=45)
    await bm.BattleSeasonDodge.objects.acreate(season=season, group_id=h.GROUP[CREW], chance=10)
    fight = await w.fight(161, 162, [(ZORO, [WADO]), LUFFY], [ZORO, (LUFFY, [WADO])])
    state = await fight.state()
    carried = [(card["name"], card["dodge_bonus"]) for card in state["p1_balls"] + state["p2_balls"]]
    r.check(
        "Zoro holding the blade adds the line to his group's; without it, or on somebody else, the group's alone",
        carried,
        [(ZORO, 0.55), (LUFFY, 0.1), (ZORO, 0.1), (LUFFY, 0.1)],
    )
    old = dict(state["season"], dodges=[{"ball_id": ball(ZORO).pk, "group_id": None, "chance": 30}])
    r.check(
        "a season copied into a battle before the field existed still counts its lines",
        seasons.dodge_bonus(old, ball(ZORO).pk, set()),
        0.3,
    )
    i = await w.cmd(161, "info", character=ball(ZORO))
    told = fields_of(i.sent[0].embed).get(f"Season: {season.name}") or ""
    r.ok(
        "/battle info of Zoro tells the dodge that needs the blade apart from the one he always has",
        f"- Holding **{WADO}**: dodges more, **+45%** on top of the usual chance." in told
        and "- Dodges more: **+10%** on top of the usual chance." in told,
        told,
    )
    await bm.EquipResistance.objects.acreate(
        character=ball("Kaido"),
        equipped_item=wado,
        against_character_group_id=h.GROUP[CREW],
        multiplier=0.5,
        season=season,
        note=PREFIX + "told",
    )
    i = await w.cmd(161, "info", character=ball("Kaido"))
    told = fields_of(i.sent[0].embed).get(f"Season: {season.name}") or ""
    line = f"- This season, holding **{WADO}**: takes **x0.5** damage from the characters of **{CREW}**."
    r.ok("/battle info of Kaido tells the rule against the group", line in told, told)
    i = await w.cmd(161, "info", character=ball(ZORO))
    told = fields_of(i.sent[0].embed).get(f"Season: {season.name}") or ""
    line = f"- This season, as one of the **{CREW}**: deals **x0.5** damage to **Kaido** holding **{WADO}**."
    r.ok("and the one of Zoro tells it from the other side", line in told, told)


# -- the catalogue ----------------------------------------------------------------------------------------


def catalogue():
    keys = [ability.key for ability in abilities.CATALOGUE]
    r.check("the catalogue holds 31 abilities, each under a key of its own", (len(keys), len(set(keys))), (31, 31))
    r.check("the panel offers exactly those", [key for key, _ in abilities.CHOICES], keys)
    told = {key: abilities.describe(key, 7, 2, 50) for key in keys}
    filled = all(text and "{" not in text for text in told.values())
    r.ok("each one can be told in words, with nothing left to fill in", filled, told)
    sold = set(abilities.ITEM_STATUSES) <= set(bm.BattleItemEffect.values)
    r.check("every effect that leaves a status is an effect the shop can sell", sold, True)
    statuses = {key for _, key in abilities.ITEM_STATUSES.values() if key}
    known = set(abilities.NEGATIVE) | set(abilities.POSITIVE)
    r.check("and leaves a status the board has an icon for", statuses <= known and known == set(abilities.ICONS), True)


async def main(w: h.World):
    await clear()
    foreign = [s.name async for s in bm.BattleSeason.candidates().exclude(name__startswith=PREFIX)]
    taken = [name for name in USED if await bm.Buff.objects.filter(ball_id=h.BALL[name]).aexists()]
    if foreign or taken:
        r.note(f"a season ({foreign}) or a Buff row ({taken}) that is not this file's is in the way: nothing is tested")
        return
    scenarios = [
        ("a season's bonus for one treasure", treasure_bonus),
        ("a season played with the characters of one group", allowed_group),
        ("a season's extra dodge", dodge),
        ("a season's synergy between two characters of a deck", synergy),
        ("an ability for the season, in place of the character's own", season_ability),
        ("an equip affinity of a season", seasonal_affinity),
        ("a kind of item that weakens a group of characters", weakening),
        ("an equip resistance of a season", seasonal_resistance),
        ("a stun takes the opponent's next turn", stun),
        ("a seal closes the opponent's Capacity", seal),
        ("a suppress shuts off what the opponent wears", suppress),
        ("a burn at the end of each of the victim's turns", burn),
        ("a fighter killed by its burn", burnt_out),
        ("a rally reaches the crewmate behind", rally),
        ("the shop: an item of a season, an item that leaves a status", shop),
        ("/battle info tells what the season changes", told_by_info),
        ("a rule against a group of characters, and a kind of item worn", attacker_group),
        ("a rule against one character wielding one item", attacker_character),
        ("a season's dodge that needs an item", dodge_with_item),
    ]
    try:
        r.section("the catalogue of abilities")
        catalogue()
        for title, scenario in scenarios:
            await r.scenario(title, scenario, w)
            await clear(w)
        r.check("no callback raised along the way", [repr(e) for e in w.errors], [])
    finally:
        await clear(w)


h.run(BLOCK, main)
r.finish()
