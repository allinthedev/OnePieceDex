"""
14. what the two battle events say of the fight: `Event.BATTLE_WIN` to the winner and `Event.BATTLE_PLAYED` to
both players, each told from the side of the player who receives it.

A probe of its own is subscribed to the game event bus, next to the engines that listen to it in the bot, and
keeps every context it is handed. Each scenario plays a battle through the real cog and reads every field of
the three contexts: the cards of the deck, the opponent, what was staked, what was done during the fight and
the season it was fought in. Seasons made here are named `ZZTEST` and deleted before and after.
"""

import asyncio
import sys
from datetime import timedelta

sys.path.insert(0, "/work/battle_tests")
import harness as h  # noqa: E402

from ballsdex.core.game_events import Event, EventContext, bus  # noqa: E402

BLOCK = 14
r = h.Report("t14_events")
bm = h.bm
PREFIX = "ZZTEST "
PROBE = "t14_probe"
LUFFY = "Monkey D. Luffy"
ACE = "Portgas D. Ace"
GOMU = "Gomu Gomu no Mi (Gum Gum)"
WADO = "Wado Ichimonji"
# what the probe was handed, in the order it came: (player pk, event, context, channel id)
seen: list[tuple] = []


async def probe(player_id, event, context, channel_id):
    seen.append((player_id, event, context, channel_id))


def told(context: EventContext) -> dict:
    """Every battle field of a context, as plain values."""
    return {
        "instances": [card.pk for card in context.instances],
        "partner": context.partner_discord_id,
        "lost": context.lost_count,
        "deck": context.deck_size,
        "opponents": context.opponent_ball_ids,
        "wager": context.wager,
        "heals": context.heals_used,
        "items": context.items_used,
        "capacities": context.capacities_used,
        "season": context.season_id,
        "boosted": context.season_boosted,
    }


def want(w: h.World, cards: list[int], opponent: int, facing: list[str], **more) -> dict:
    """What a player's context should say: their cards, who they faced, and whatever is not the default."""
    wanted = {
        "instances": cards,
        "partner": w.user(opponent).id,
        "lost": 0,
        "deck": len(cards),
        "opponents": tuple(h.BALL[name] for name in facing),
        "wager": 0,
        "heals": 0,
        "items": 0,
        "capacities": 0,
        "season": None,
        "boosted": False,
    }
    wanted.update(more)
    return wanted


async def verdict(w: h.World, label: str, winner: int, loser: int, wanted_winner: dict, wanted_loser: dict):
    """The three events of one battle, read whole, and the probe emptied for the next one."""
    win, lose = await w.player(winner), await w.player(loser)
    events = list(seen)
    seen.clear()
    order = [(player, event) for player, event, _, _ in events]
    wanted = [(win.pk, Event.BATTLE_WIN), (win.pk, Event.BATTLE_PLAYED), (lose.pk, Event.BATTLE_PLAYED)]
    if not r.check(f"{label}: one win for the winner, then one battle played for each", order, wanted):
        return
    r.check(f"{label}: BATTLE_WIN, the winner's side", told(events[0][2]), wanted_winner)
    r.check(f"{label}: BATTLE_PLAYED of the winner", told(events[1][2]), wanted_winner)
    r.check(f"{label}: BATTLE_PLAYED of the loser", told(events[2][2]), wanted_loser)
    r.check(f"{label}: all three carry the channel", {channel for *_, channel in events}, {w.channel.id})


async def clear(w: h.World):
    await w.close_everything()
    w.restore_settings()
    await bm.BattleSeason.objects.filter(name__startswith=PREFIX).adelete()
    await h.awipe_marked_rows()
    seen.clear()


async def make_season(name: str):
    now = h.timezone.now()
    return await bm.BattleSeason.objects.acreate(
        name=PREFIX + name, starts_at=now - timedelta(days=1), ends_at=now + timedelta(days=1), enabled=True
    )


async def use_item(w: h.World, fight: h.Fight, n: int, item) -> h.FakeMessage:
    """Player `n` opens the Item menu of the board and picks `item`. Returns the menu, which says what came of it."""
    opened = await fight.act(n, "item")
    menu = opened.sent[0]
    await w.choose(n, menu.view, item.pk, message=menu)
    return menu


# -- 1. the two ways a battle is won ------------------------------------------------------------------------


async def plain_win(w: h.World):
    h.script_random()
    luffy = await w.give(1, LUFFY, special="Shiny")
    nami = await w.give(2, "Nami")
    fight = await w.fight(1, 2, [luffy], [nami])
    await fight.act(1, "attack")
    r.check("Luffy's first hit ends it", await fight.status(), "finished")
    cards = seen[0][2].instances if seen else []
    # reading a relation that was not fetched with the card is a query, which Django refuses from here:
    # that these lines run at all is what says the listeners need none
    read = [(card.ball_id, card.special_id, card.ball.rarity, card.special.name) for card in cards]
    luffy_ball = h.bd.balls[h.BALL[LUFFY]]
    r.check(
        "the cards come with their treasure and their special, read without a query",
        read,
        [(luffy_ball.pk, h.SPECIAL["Shiny"], luffy_ball.rarity, "Shiny")],
    )
    loser_cards = seen[2][2].instances if len(seen) > 2 else []
    r.check(
        "a card with no special says so without one either",
        [(card.ball.country, card.special) for card in loser_cards],
        [("Nami", None)],
    )
    r.ok(
        "each event has a context of its own, a listener keeping one cannot change another's",
        len({id(context) for _, _, context, _ in seen}) == 3
        and len({id(context.instances) for _, _, context, _ in seen}) == 3,
        "",
    )
    await verdict(w, "a plain win", 1, 2, want(w, [luffy], 2, ["Nami"]), want(w, [nami], 1, [LUFFY], lost=1))


async def win_with_losses(w: h.World):
    h.script_random()
    nami, luffy = await w.give(11, "Nami"), await w.give(11, LUFFY)
    ace = await w.give(12, ACE)
    fight = await w.fight(11, 12, [nami, luffy], [ace])
    # Nami heals and falls to Ace, Luffy heals, takes a hit and finishes him
    for n, button in ((11, "heal"), (12, "attack"), (11, "heal"), (12, "attack"), (11, "attack")):
        await fight.act(n, button)
    state = await fight.state()
    fallen = ([card["dead"] for card in state["p1_balls"]], [card["dead"] for card in state["p2_balls"]])
    r.check(
        "Nami fell on the way, and Ace at the end",
        (await fight.status(), fallen),
        ("finished", ([True, False], [True])),
    )
    await verdict(
        w,
        "a win that cost a card",
        11,
        12,
        # both cards are told, in the order of the deck, the fallen one included; a heal by each is two heals
        want(w, [nami, luffy], 12, [ACE], lost=1, heals=2),
        want(w, [ace], 11, ["Nami", LUFFY], lost=1),
    )


# -- 2. battles that are given up ---------------------------------------------------------------------------


async def forfeits(w: h.World):
    h.script_random()
    await w.player(21, money=100)
    await w.player(22, money=100)
    luffy, nami = await w.give(21, LUFFY), await w.give(21, "Nami")
    kaido, usopp = await w.give(22, "Kaido"), await w.give(22, "Usopp")
    fight = await w.fight(21, 22, [luffy, nami], [kaido, usopp], wager=30)
    await fight.act(22, "forfeit")
    r.check("given up before any turn, by the player who was not to play", await fight.status(), "finished")
    # nobody fell, and a forfeit still counts as one loss for each: see the cog
    await verdict(
        w,
        "a forfeit, with a wager",
        21,
        22,
        want(w, [luffy, nami], 22, ["Kaido", "Usopp"], lost=1, wager=30),
        want(w, [kaido, usopp], 21, [LUFFY, "Nami"], lost=1, wager=30),
    )

    w.override_settings(health_multiplier=8.0)
    luffy, kaido = await w.give(23, LUFFY), await w.give(24, "Kaido")
    fight = await w.fight(23, 24, [luffy], [kaido])
    await fight.act(23, "heal")
    await fight.act(24, "attack")
    left = await w.cmd(23, "leave")
    r.check(
        "/battle leave ends a running battle",
        (left.first, await fight.status()),
        ("You forfeited the battle.", "finished"),
    )
    await verdict(
        w,
        "/battle leave",
        24,
        23,
        want(w, [kaido], 23, [LUFFY], lost=1),
        want(w, [luffy], 24, ["Kaido"], lost=1, heals=1),
    )


async def wagers(w: h.World):
    h.script_random()
    await w.player(31, money=100)
    await w.player(32, money=100)
    luffy, nami = await w.give(31, LUFFY), await w.give(32, "Nami")
    fight = await w.fight(31, 32, [luffy], [nami], wager=60)
    await fight.act(31, "attack")
    r.check("the pot went to the winner", (await w.money(31) > 100, await w.money(32)), (True, 40))
    await verdict(
        w,
        "a wager: what each player staked, not the pot",
        31,
        32,
        want(w, [luffy], 32, ["Nami"], wager=60),
        want(w, [nami], 31, [LUFFY], lost=1, wager=60),
    )


# -- 3. what was done during the fight ----------------------------------------------------------------------


async def actions(w: h.World):
    h.script_random()
    w.override_settings(health_multiplier=8.0)
    s = await w.cog.get_settings()
    r.check("two heals and one Capacity per character", (s.heal_uses_per_battle, s.capacity_uses_per_battle), (2, 1))
    rage = await bm.BattleItem.objects.acreate(
        name=h.ITEM_PREFIX + "Rage", price=1, effect_type="attack_boost", effect_value=1.5
    )
    potion = await bm.BattleItem.objects.acreate(
        name=h.ITEM_PREFIX + "Potion", price=1, effect_type="extra_heal", effect_value=20
    )
    # Kaido's Capacity heals: it is a Capacity all the same, and no heal
    await bm.Buff.objects.acreate(
        ball_id=h.BALL["Kaido"], capacity_effect="heal_percent", capacity_value=40 + h.BUFF_MARK
    )
    player = await w.player(41)
    await bm.PlayerBattleItem.objects.acreate(player=player, item=rage, quantity=1)
    await bm.PlayerBattleItem.objects.acreate(player=player, item=potion, quantity=2)
    luffy, kaido = await w.give(41, LUFFY), await w.give(42, "Kaido")
    fight = await w.fight(41, 42, [luffy], [kaido])

    await fight.act(41, "heal")
    await fight.act(42, "capacity")
    await use_item(w, fight, 41, rage)
    await fight.act(42, "heal")
    await use_item(w, fight, 41, potion)
    await fight.act(42, "attack")
    state = await fight.state()
    r.check("six turns played", (state["turn"], state["active"]), (6, "p1"))
    r.check("the items used are counted in the battle's state", state.get("p1_items_used"), 2)
    r.ok("and nothing is counted for a player who used none", "p2_items_used" not in state, sorted(state))

    # an item that is refused is not used, and so not counted
    menu = await use_item(w, fight, 41, potion)
    state = await fight.state()
    r.ok("a healing item with no heal left is refused", "would be wasted" in (menu.content or ""), menu.content)
    r.check("it costs neither the turn nor a count", (state["turn"], state["p1_items_used"]), (6, 2))
    # a Heal and a Capacity asked for once they are used up are played as a plain attack: neither is counted
    stale = fight.board.view
    await fight.act(41, "heal", force_view=stale)
    stale = fight.board.view
    await fight.act(42, "capacity", force_view=stale)
    state = await fight.state()
    spent = [(card["heal_uses"], card["capacity_uses"]) for card in (state["p1_balls"][0], state["p2_balls"][0])]
    r.check(
        "a third heal and a second Capacity were attacks",
        (state["turn"], spent, "attacks instead" in state["log"][-1]),
        (8, [(2, 0), (1, 1)], True),
    )
    await fight.act(41, "forfeit")
    await verdict(
        w,
        "heals, items and a Capacity",
        42,
        41,
        want(w, [kaido], 41, [LUFFY], lost=1, heals=1, capacities=1),
        # a heal by the button and one by the potion; the potion is an item too
        want(w, [luffy], 42, ["Kaido"], lost=1, heals=2, items=2),
    )


async def clock(w: h.World):
    h.script_random()
    w.override_settings(health_multiplier=8.0, turn_timeout_seconds=1)
    luffy, kaido = await w.give(51, LUFFY), await w.give(52, "Kaido")
    fight = await w.fight(51, 52, [luffy], [kaido])
    await asyncio.sleep(1.5)
    state = await fight.state()
    r.check(
        "the first turn was played by the clock, as a plain attack",
        (state["turn"], state["active"], "hits" in state["log"][-1]),
        (1, "p2", True),
    )
    await fight.act(52, "heal")
    await fight.act(51, "forfeit")
    await verdict(
        w,
        "a turn played by the clock counts for nothing",
        52,
        51,
        want(w, [kaido], 51, [LUFFY], lost=1, heals=1),
        want(w, [luffy], 52, ["Kaido"], lost=1),
    )
    w.restore_settings()


async def restart(w: h.World):
    h.script_random()
    w.override_settings(health_multiplier=8.0)
    rage = await bm.BattleItem.objects.acreate(
        name=h.ITEM_PREFIX + "Rage", price=1, effect_type="attack_boost", effect_value=1.5
    )
    await bm.PlayerBattleItem.objects.acreate(player=await w.player(61), item=rage, quantity=1)
    luffy, kaido = await w.give(61, LUFFY), await w.give(62, "Kaido")
    fight = await w.fight(61, 62, [luffy], [kaido])
    await use_item(w, fight, 61, rage)
    await fight.act(62, "capacity")
    # the package is loaded again in the middle of the battle: what was done is in the battle's row
    await w.reload()
    w.override_settings(health_multiplier=8.0)
    r.check("the battle is still running", await fight.status(), "active")
    await w.cmd(62, "leave")
    await verdict(
        w,
        "after a reload of the package mid-battle",
        61,
        62,
        want(w, [luffy], 62, ["Kaido"], lost=1, items=1),
        want(w, [kaido], 61, [LUFFY], lost=1, capacities=1),
    )


# -- 4. seasons ---------------------------------------------------------------------------------------------


async def seasons(w: h.World):
    h.script_random()
    straw_hats = h.GROUP["Straw Hats"]
    kaido_ball = h.bd.balls[h.BALL["Kaido"]]
    luffy_ball = h.bd.balls[h.BALL[LUFFY]]
    running = [s.name async for s in bm.BattleSeason.candidates()]
    r.check("no season is running when this scenario begins", running, [])

    async def duel(a: int, deck_a: list, facing_a: list[str], deck_b: list, facing_b: list[str]):
        """Player `a` against `a + 1`, given up at once by the second: the winner's and the loser's context."""
        cards_a = [await w._own(a, entry[0] if isinstance(entry, tuple) else entry) for entry in deck_a]
        cards_b = [await w._own(a + 1, entry[0] if isinstance(entry, tuple) else entry) for entry in deck_b]
        deck_a = [(card, entry[1]) if isinstance(entry, tuple) else card for card, entry in zip(cards_a, deck_a)]
        deck_b = [(card, entry[1]) if isinstance(entry, tuple) else card for card, entry in zip(cards_b, deck_b)]
        fight = await w.fight(a, a + 1, deck_a, deck_b)
        return fight, (cards_a, facing_b), (cards_b, facing_a)

    async def given_up(label: str, a: int, fight, mine, theirs, **flags):
        await fight.act(a + 1, "forfeit")
        season = flags.get("season")
        await verdict(
            w,
            label,
            a,
            a + 1,
            want(w, mine[0], a + 1, mine[1], lost=1, season=season, boosted=flags.get("winner", False)),
            want(w, theirs[0], a, theirs[1], lost=1, season=season, boosted=flags.get("loser", False)),
        )

    fight, mine, theirs = await duel(71, [LUFFY], [LUFFY], ["Kaido"], ["Kaido"])
    await given_up("no season", 71, fight, mine, theirs)

    bare = await make_season("bare")
    fight, mine, theirs = await duel(71, [LUFFY], [LUFFY], ["Kaido"], ["Kaido"])
    await given_up("a season that changes nothing: its id, and nobody boosted", 71, fight, mine, theirs, season=bare.pk)
    await bm.BattleSeason.objects.filter(pk=bare.pk).adelete()

    # a group bonus: the Straw Hat is boosted, Kaido is not
    season = await make_season("groups")
    await bm.BattleSeasonGroupBonus.objects.acreate(season=season, group_id=straw_hats, bonus=200)
    fight, mine, theirs = await duel(71, [LUFFY], [LUFFY], ["Kaido"], ["Kaido"])
    state = await fight.state()
    r.check("Luffy entered with the bonus of his crew", state["p1_balls"][0]["season_bonus"], 200)
    await given_up(
        "a group bonus: with a boosted character, and without", 71, fight, mine, theirs, season=season.pk, winner=True
    )
    # one boosted character among others is enough, wherever it sits in the deck
    fight, mine, theirs = await duel(71, ["Kaido"], ["Kaido"], [ACE, "Nami"], [ACE, "Nami"])
    await given_up(
        "one boosted character at the back of a deck is enough", 71, fight, mine, theirs, season=season.pk, loser=True
    )

    # the season ends while the battle is played: the battle is still the season's
    fight, mine, theirs = await duel(71, [LUFFY], [LUFFY], ["Kaido"], ["Kaido"])
    await bm.BattleSeason.objects.filter(pk=season.pk).aupdate(ends_at=h.timezone.now() - timedelta(seconds=1))
    r.check("the season is over", await bm.BattleSeason.arunning(), None)
    await given_up(
        "a season that ended mid-battle still counts for it", 71, fight, mine, theirs, season=season.pk, winner=True
    )
    await bm.BattleSeason.objects.filter(pk=season.pk).adelete()

    # a bonus for a special
    season = await make_season("specials")
    await bm.BattleSeasonSpecialBonus.objects.acreate(season=season, special_id=h.SPECIAL["Shiny"], bonus=300)
    shiny = {"ball": "Kaido", "special": "Shiny"}
    fight, mine, theirs = await duel(71, ["Kaido"], ["Kaido"], [shiny], ["Kaido"])
    await given_up(
        "a special bonus: the card wearing it, not the plain one", 71, fight, mine, theirs, season=season.pk, loser=True
    )
    await bm.BattleSeason.objects.filter(pk=season.pk).adelete()

    # a boosted group of items: the character is boosted through what it holds
    season = await make_season("items")
    await bm.BattleSeasonGroupBonus.objects.acreate(season=season, group_id=h.GROUP["Weapons"], bonus=100)
    fight, mine, theirs = await duel(71, [("Kaido", [WADO])], ["Kaido"], [("Kaido", [GOMU])], ["Kaido"])
    state = await fight.state()
    held = [state[f"{side}_balls"][0]["equipment"][0]["season_bonus"] for side in ("p1", "p2")]
    bonuses = [state[f"{side}_balls"][0]["season_bonus"] for side in ("p1", "p2")]
    r.check("the weapon is boosted, the fruit and the two characters are not", (held, bonuses), ([100, 0], [0, 0]))
    await given_up(
        "an item of a boosted group counts for whoever holds it", 71, fight, mine, theirs, season=season.pk, winner=True
    )
    await bm.BattleSeason.objects.filter(pk=season.pk).adelete()

    # matchups: only the favoured side is boosted
    season = await make_season("harder")
    await bm.BattleSeasonMatchup.objects.acreate(
        season=season, attacker_group_id=straw_hats, defender=kaido_ball, damage_multiplier=1.5
    )
    fight, mine, theirs = await duel(71, [LUFFY], [LUFFY], ["Kaido"], ["Kaido"])
    await given_up(
        "a matchup hitting harder favours the attacking side", 71, fight, mine, theirs, season=season.pk, winner=True
    )
    fight, mine, theirs = await duel(71, [LUFFY], [LUFFY], [ACE], [ACE])
    await given_up("and nobody when the two it names do not meet", 71, fight, mine, theirs, season=season.pk)
    fight, mine, theirs = await duel(71, [ACE, "Kaido"], [ACE, "Kaido"], ["Nami"], ["Nami"])
    await given_up(
        "it counts for a character that never stepped in", 71, fight, mine, theirs, season=season.pk, loser=True
    )
    await bm.BattleSeason.objects.filter(pk=season.pk).adelete()

    season = await make_season("softer")
    await bm.BattleSeasonMatchup.objects.acreate(
        season=season, attacker=kaido_ball, defender=luffy_ball, damage_multiplier=0.8
    )
    fight, mine, theirs = await duel(71, [LUFFY], [LUFFY], ["Kaido"], ["Kaido"])
    await given_up(
        "a matchup holding back favours the defending side", 71, fight, mine, theirs, season=season.pk, winner=True
    )
    # the most precise line applies alone, as in a turn: the pair's own x1 hides the crew's x1.5
    await bm.BattleSeasonMatchup.objects.acreate(
        season=season, attacker_group_id=straw_hats, defender_group_id=h.GROUP["Characters"], damage_multiplier=1.5
    )
    await bm.BattleSeasonMatchup.objects.acreate(
        season=season, attacker=luffy_ball, defender=kaido_ball, damage_multiplier=1.0
    )
    await bm.BattleSeasonMatchup.objects.filter(season=season, damage_multiplier=0.8).adelete()
    fight, mine, theirs = await duel(71, [LUFFY], [LUFFY], ["Kaido"], ["Kaido"])
    await given_up(
        "a line about the exact pair hides the one about their groups", 71, fight, mine, theirs, season=season.pk
    )
    fight, mine, theirs = await duel(71, ["Nami"], ["Nami"], ["Kaido"], ["Kaido"])
    await given_up("which still holds for the rest of the crew", 71, fight, mine, theirs, season=season.pk, winner=True)


# -- 5. what is in `instances`, and what is not --------------------------------------------------------------


async def equipment(w: h.World):
    h.script_random()
    luffy, gomu, wado = await w.give(81, LUFFY), await w.give(81, GOMU), await w.give(81, WADO)
    nami, kaido = await w.give(81, "Nami"), await w.give(82, "Kaido")
    fight = await w.fight(81, 82, [(luffy, [gomu, wado]), nami], [kaido])
    state = await fight.state()
    worn = sorted(entry["instance_id"] for entry in state["p1_balls"][0]["equipment"])
    r.check("Luffy holds a fruit and a weapon", worn, sorted([gomu, wado]))
    await fight.act(82, "forfeit")
    await verdict(
        w,
        "a deck with equipment: the characters only, and a deck of two",
        81,
        82,
        want(w, [luffy, nami], 82, ["Kaido"], lost=1),
        # nor does the opponent see the items among the characters they faced
        want(w, [kaido], 81, [LUFFY, "Nami"], lost=1),
    )


async def deleted_cards(w: h.World):
    h.script_random()
    w.override_settings(health_multiplier=8.0)
    nami, luffy = await w.give(91, "Nami"), await w.give(91, LUFFY)
    kaido, usopp = await w.give(92, "Kaido"), await w.give(92, "Usopp")
    fight = await w.fight(91, 92, [nami, luffy], [kaido, usopp])
    await fight.act(91, "attack")
    # one card is marked as deleted, as the bot does it, the other is taken out of the table
    await h.BallInstance.all_objects.filter(pk=nami).aupdate(deleted=True)
    await h.BallInstance.all_objects.filter(pk=usopp).adelete()
    left = await h.BallInstance.all_objects.filter(pk__in=[nami, usopp]).acount()
    r.check("one row is left, flagged, and the other is gone", left, 1)
    await fight.act(92, "attack")
    await fight.act(91, "forfeit")
    r.check("the battle goes to its end all the same", await fight.status(), "finished")
    await verdict(
        w,
        "cards deleted mid-battle are absent, the deck is still counted whole",
        92,
        91,
        want(w, [kaido], 91, ["Nami", LUFFY], lost=1, deck=2),
        want(w, [luffy], 92, ["Kaido", "Usopp"], lost=1, deck=2),
    )


async def main(w: h.World):
    bus.subscribe(PROBE, probe)
    scenarios = [
        ("a plain win", plain_win),
        ("a win with losses", win_with_losses),
        ("a forfeit and /battle leave", forfeits),
        ("a wager", wagers),
        ("heals, items and a Capacity", actions),
        ("a turn played by the clock", clock),
        ("the counts outlive a reload of the package", restart),
        ("seasons, with and without a boosted character", seasons),
        ("a battle with equipment", equipment),
        ("a card deleted mid-battle", deleted_cards),
    ]
    try:
        await clear(w)
        for title, scenario in scenarios:
            await r.scenario(title, scenario, w)
            await clear(w)
        r.check("no callback raised along the way", [repr(e) for e in w.errors], [])
    finally:
        bus.unsubscribe(PROBE)
        await clear(w)


h.run(BLOCK, main)
r.finish()
