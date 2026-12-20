"""
The crew war: the deeds it can now count, the battle won with berries at stake, and the rules on a battle that
ask something of the deck.

Every deed is an event dispatched on the real bus with the fields the dispatching code fills, and scored by
the real subscriber of the war. What is not real is which war is running: the scratch database holds wars of
its own, so the wars of this file are saved switched off and handed to the scoring code through the short
cache it reads the running war from. Nothing else of a war is replaced, and the rules go through the same
loading and the same sort as in the bot.
"""

import sys

sys.path.insert(0, "/work/battle_tests")
import harness as h  # noqa: E402
from crew_app import admin as crew_admin  # noqa: E402
from crew_app import scoring  # noqa: E402
from crew_app.deck_conditions import RARITY_SCALE  # noqa: E402
from crew_app.models import Crew, CrewMembership, CrewWar, CrewWarEntry, CrewWarRule  # noqa: E402
from django.core.cache import cache  # noqa: E402
from django.core.exceptions import ValidationError  # noqa: E402
from django.db import IntegrityError, transaction  # noqa: E402

from ballsdex.core.game_events import Event, EventContext, bus  # noqa: E402

BLOCK = 31
r = h.Report("t31_war_sources")
Source = CrewWarRule.Source
PREFIX = "ZZTEST "
LUFFY, ZORO, NAMI, USOPP, KUZAN, KAIDO = "Monkey D. Luffy", "Roronoa Zoro", "Nami", "Usopp", "Kuzan", "Kaido"
STRAW_HATS = "Straw Hats"

# the deeds a war could not count before, each with the event that carries it and what that event holds when
# the real code dispatches it. The points are all different, so a line scored under the wrong rule shows.
NEW_SOURCES = [
    (Source.ADVENT_OPEN, Event.ADVENT_OPEN, {"day": 3, "total": 3}, 11),
    (Source.ADVENT_COMPLETE, Event.ADVENT_COMPLETE, {"total": 25}, 12),
    (Source.SANTA_JOIN, Event.SANTA_JOIN, {}, 13),
    (Source.SANTA_GIFT, Event.SANTA_GIFT, {"tokens": 150}, 14),
    (Source.SANTA_OPEN, Event.SANTA_OPEN, {}, 15),
    (Source.AUCTION_SOLD, Event.AUCTION_SOLD, {"price": 20_000, "amount": 20_000}, 16),
    (Source.AUGMENT, Event.AUGMENT, {"price": 500, "amount": -500}, 17),
    (Source.VOTE, Event.VOTE, {}, 18),
    (Source.ACHIEVEMENT_UNLOCK, Event.ACHIEVEMENT_UNLOCK, {"achievement_id": 1, "category_id": 1}, 19),
    (Source.EVENT_SHOP_BUY, Event.EVENT_SHOP_BUY, {"tokens": 60}, 20),
]


def deck(*names: str) -> list:
    return [h.BallInstance(ball_id=h.BALL[name]) for name in names]


def clean_up():
    CrewWar.objects.filter(name__startswith=PREFIX).delete()
    Crew.objects.filter(name__startswith=PREFIX).delete()
    cache.delete(scoring._CACHE_KEY)


def make_war(name: str, rules: list[dict]) -> CrewWar:
    """
    A war saved switched off, so that it can never be the one the bot scores, whatever happens to this run.
    The copy handed back is switched on: it only lives in this process.
    """
    war = CrewWar.objects.create(name=PREFIX + name, enabled=False, reset_crews=False)
    for rule in rules:
        CrewWarRule.objects.create(war=war, **rule)
    war.enabled = True
    return war


def build() -> dict:
    crew = Crew.objects.create(name=PREFIX + "crew of t31", enabled=False)
    group = h.GROUP[STRAW_HATS]
    nami = h.BALL[NAMI]
    wars = {
        "sources": make_war(
            "new sources",
            [{"source": source, "points": points, "daily_cap": points} for source, _, _, points in NEW_SOURCES]
            + [
                {"source": Source.AUCTION_SOLD, "points": 90, "ball_id": h.BALL[LUFFY]},
                {"source": Source.PONEGLYPH_CLAIMED, "points": 40},
                {"source": Source.HUNT_COMPLETED, "points": 150},
                {"source": Source.BOUNTY_CLAIMED, "points": 75},
            ],
        ),
        "minimum": make_war(
            "minimum on a sale", [{"source": Source.AUCTION_SOLD, "points": 5, "minimum_value": 10_000}]
        ),
        "wager": make_war(
            "wager",
            [
                {"source": Source.BATTLE_WIN, "points": 5},
                {"source": Source.BATTLE_PLAYED, "points": 2},
                {"source": Source.BATTLE_WAGER_WIN, "points": 8, "daily_cap": 16, "minimum_value": 5000},
            ],
        ),
        "loop": make_war(
            "loop", [{"source": Source.VOTE, "points": 7}, {"source": Source.ACHIEVEMENT_UNLOCK, "points": 10}]
        ),
        "conditions": make_war(
            "conditions",
            [
                {"source": Source.BATTLE_WIN, "points": 5},
                {"source": Source.BATTLE_WIN, "points": 20, "ball_id": nami},
                {"source": Source.BATTLE_WIN, "points": 30, "deck_group_id": group},
                {"source": Source.BATTLE_WIN, "points": 60, "ball_id": nami, "deck_group_id": group, "daily_cap": 60},
                {"source": Source.BATTLE_WIN, "points": 12, "deck_min_rarity": 18},
                {"source": Source.BATTLE_WIN, "points": 15, "deck_max_rarity": 18},
                {"source": Source.BATTLE_PLAYED, "points": 2},
                {"source": Source.BATTLE_PLAYED, "points": 7, "deck_group_id": group},
            ],
        ),
        "plain": make_war(
            "as before",
            [
                {"source": Source.BATTLE_WIN, "points": 5, "daily_cap": 25},
                {"source": Source.BATTLE_PLAYED, "points": 2, "daily_cap": 10},
                {"source": Source.CATCH, "points": 1},
                {"source": Source.CATCH, "points": 50, "ball_id": h.BALL[LUFFY]},
            ],
        ),
    }
    return {"crew": crew, "wars": wars}


class Field:
    """A war being scored, the players flying for the test crew, and what the ledger says afterwards."""

    def __init__(self, world: h.World, built: dict):
        self.world = world
        self.crew = built["crew"]
        self.wars = built["wars"]
        self.war: CrewWar | None = None
        self.next_player = 100

    async def run(self, name: str) -> CrewWar:
        """Make this war the one being scored, with its rules read and sorted as the bot reads them."""
        self.war = self.wars[name]
        cache.set(scoring._CACHE_KEY, (self.war, await scoring.rules_by_source(self.war)), 3600)
        return self.war

    async def sailor(self, crew: bool = True) -> int:
        """A new player, in the test crew unless told otherwise. Returns their number."""
        self.next_player += 1
        player = await self.world.player(self.next_player)
        if crew:
            await CrewMembership.objects.acreate(player=player, crew=self.crew)
        return self.next_player

    async def did(self, n: int, event: Event, names: tuple = (), **fields):
        player = await self.world.player(n)
        if names:
            fields.setdefault("deck_size", len(names))
        await bus.dispatch(player, event, context=EventContext(instances=deck(*names), **fields))

    async def ledger(self, n: int) -> list[tuple[str, int]]:
        """(source, points) of every line this player was given in the running war, oldest first."""
        rows = CrewWarEntry.objects.filter(war=self.war, player__discord_id=self.world.user(n).id).order_by("pk")
        return [(row.source, row.points) async for row in rows]

    async def paid(self, event: Event, names: tuple = (), **fields) -> list[tuple[str, int]]:
        """What one deed of a player who never scored is paid."""
        n = await self.sailor()
        await self.did(n, event, names, **fields)
        return await self.ledger(n)


# -- the scenarios ------------------------------------------------------------------------------------------


async def the_map(f: Field):
    mapped = {source: event for source, event, _, _ in NEW_SOURCES}
    r.check(
        "each of the ten events is mapped to its own source",
        {source: scoring.EVENT_SOURCES.get(event) for source, event in mapped.items()},
        {source: source for source in mapped},
    )
    r.check(
        "the events that would score twice or go round in circles are not mapped",
        [
            event
            for event in (Event.CREW_POINTS, Event.HUNT_STONE, Event.HUNT_COMPLETE, Event.BOUNTY_CLAIM)
            if event in scoring.EVENT_SOURCES
        ],
        [],
    )
    r.check(
        "the wager is not an event of its own: it rides on the win",
        Source.BATTLE_WAGER_WIN in scoring.EVENT_SOURCES.values(),
        False,
    )
    choices = dict(Source.choices)
    r.check(
        "the eleven new sources can be picked for a rule",
        sorted(source for source in [s for s, _, _, _ in NEW_SOURCES] + [Source.BATTLE_WAGER_WIN] if source in choices),
        sorted([s for s, _, _, _ in NEW_SOURCES] + [Source.BATTLE_WAGER_WIN]),
    )


async def new_sources(f: Field):
    await f.run("sources")
    for source, event, fields, points in NEW_SOURCES:
        n = await f.sailor()
        await f.did(n, event, **fields)
        once = await f.ledger(n)
        await f.did(n, event, **fields)
        twice = await f.ledger(n)
        r.check(
            f"{source}: scored once, then stopped by its daily cap",
            (once, twice),
            ([(str(source), points)], [(str(source), points)]),
        )
    n = await f.sailor(crew=False)
    for _, event, fields, _ in NEW_SOURCES:
        await f.did(n, event, **fields)
    r.check("a player with no crew scores none of them", await f.ledger(n), [])

    announced = [
        (context.points, context.deed)
        for _, name, context, _ in f.world.events
        if name == str(Event.CREW_POINTS) and context.points == 18
    ]
    r.check("the points are announced on the bus under the name of the deed", announced, [(18, "Voted for the bot")])

    r.check(
        "a parcel wrapped with a card scores like one paid for",
        await f.paid(Event.SANTA_GIFT, names=(NAMI,)),
        [("santa_gift", 14)],
    )
    r.check(
        "an advent door bought open late scores too",
        await f.paid(Event.ADVENT_OPEN, day=2, total=5, amount=-2500),
        [("advent_open", 11)],
    )
    r.check(
        "a listing sold can name its treasure, and the rule naming it wins",
        await f.paid(Event.AUCTION_SOLD, names=(LUFFY,), price=20_000, amount=20_000),
        [("auction_sold", 90)],
    )


async def the_minimum(f: Field):
    await f.run("minimum")
    r.check(
        "a sale under the minimum of its rule scores nothing, one at the minimum does",
        (
            await f.paid(Event.AUCTION_SOLD, price=9_999, amount=9_999),
            await f.paid(Event.AUCTION_SOLD, price=10_000, amount=10_000),
        ),
        ([], [("auction_sold", 5)]),
    )


async def hunts_and_posters(f: Field):
    await f.run("sources")
    n = await f.sailor()
    for event in (Event.HUNT_STONE, Event.HUNT_COMPLETE, Event.BOUNTY_CLAIM):
        await f.did(n, event, total=1)
    r.check("the hunt and poster events score nothing through the bus", await f.ledger(n), [])
    player = await f.world.player(n)
    for source in (Source.PONEGLYPH_CLAIMED, Source.HUNT_COMPLETED, Source.BOUNTY_CLAIMED):
        await scoring.score_quietly(player.pk, source)
    r.check(
        "they are scored where they happen, once each, as before",
        await f.ledger(n),
        [("poneglyph_claimed", 40), ("hunt_completed", 150), ("bounty_claimed", 75)],
    )


async def the_wager(f: Field):
    await f.run("wager")
    r.check("a win for nothing is a win", await f.paid(Event.BATTLE_WIN), [("battle_win", 5)])
    r.check(
        "a win with the minimum staked is a win and a wager won",
        await f.paid(Event.BATTLE_WIN, wager=5000),
        [("battle_win", 5), ("battle_wager_win", 8)],
    )
    r.check(
        "under the minimum the wager line is not paid, the win still is",
        await f.paid(Event.BATTLE_WIN, wager=4999),
        [("battle_win", 5)],
    )
    r.check(
        "taking part with berries at stake is not winning them",
        await f.paid(Event.BATTLE_PLAYED, wager=50_000),
        [("battle_played", 2)],
    )
    n = await f.sailor()
    for _ in range(3):
        await f.did(n, Event.BATTLE_WIN, wager=20_000)
    r.check(
        "the wager line has its own daily cap, which leaves the wins alone",
        await f.ledger(n),
        [("battle_win", 5), ("battle_wager_win", 8), ("battle_win", 5), ("battle_wager_win", 8), ("battle_win", 5)],
    )
    await f.run("plain")
    r.check(
        "a war with no rule for the wager pays a staked win like any other",
        await f.paid(Event.BATTLE_WIN, wager=20_000),
        [("battle_win", 5)],
    )


async def no_loop(f: Field):
    await f.run("loop")
    heard: list[int] = []

    async def achievements(player_id, event, context, channel_id):
        """Stands for the achievement engine: every time a crew scores, an achievement falls."""
        if event == Event.CREW_POINTS:
            heard.append(context.points)
            await bus.dispatch(player_id, Event.ACHIEVEMENT_UNLOCK, context=EventContext(achievement_id=1))

    bus.subscribe("zz_achievements", achievements)
    try:
        n = await f.sailor()
        await f.did(n, Event.VOTE)
        r.check(
            "an achievement unlocked by scoring does not score: the vote is paid, and that is all",
            (await f.ledger(n), heard),
            ([("vote", 7)], [7]),
        )
        await f.did(n, Event.ACHIEVEMENT_UNLOCK, achievement_id=2)
        r.check(
            "an achievement unlocked by playing scores once, and the one its points unlock does not",
            (await f.ledger(n), heard),
            ([("vote", 7), ("achievement_unlock", 10)], [7, 10]),
        )
        await f.did(n, Event.VOTE)
        r.check(
            "the next deed scores again: the mark does not outlive the announcement",
            (await f.ledger(n), heard),
            ([("vote", 7), ("achievement_unlock", 10), ("vote", 7)], [7, 10, 7]),
        )
        r.check("and nothing is left marked", scoring._announcing.get(), False)
    finally:
        bus.unsubscribe("zz_achievements")


async def conditions(f: Field):
    war = await f.run("conditions")
    rules = (await scoring.rules_by_source(war))[Source.BATTLE_WIN]
    r.check(
        "the rules of a win, most specific first, the better paid first among equals",
        [(rule.named, rule.points) for rule in rules],
        [(2, 60), (1, 30), (1, 20), (1, 15), (1, 12), (0, 5)],
    )
    win = Event.BATTLE_WIN
    r.check(
        "the rarities these decks are built on",
        [h.bd.balls[h.BALL[name]].rarity for name in (LUFFY, KAIDO, KUZAN, ZORO, NAMI)],
        [5.0, 9.0, 13.0, 18.0, 33.0],
    )
    cases = [
        ("Nami among Straw Hats: the rule naming both", (NAMI, ZORO), 60),
        ("Straw Hats without Nami: the group", (ZORO, LUFFY), 30),
        ("Nami next to an outsider: the character", (NAMI, KUZAN), 20),
        ("outsiders, all at 18 or rarer: the rarity ceiling", (KUZAN, KAIDO), 15),
        ("nobody rarer than 18, no Straw Hat team: the rarity floor", (h.bd.balls[COMMON].country,), 12),
        ("a deck that fits none of them: the plain win", (KAIDO, h.bd.balls[COMMON].country), 5),
        ("an empty deck: the plain win, never a rule about the whole team", (), 5),
    ]
    for label, names, points in cases:
        r.check(label, await f.paid(win, names), [("battle_win", points)])
    r.check(
        "a team said to hold three with two cards left cannot be vouched for",
        await f.paid(win, (ZORO, LUFFY), deck_size=3),
        [("battle_win", 5)],
    )
    r.check(
        "on the threshold: a single character at 18 fits the ceiling (15 beats the floor's 12)",
        await f.paid(win, (h.bd.balls[OUTSIDER_18].country,)),
        [("battle_win", 15)],
    )
    r.check(
        "battles played have rules of their own: the group, then the plain one",
        (await f.paid(Event.BATTLE_PLAYED, (USOPP, NAMI)), await f.paid(Event.BATTLE_PLAYED, (USOPP, KUZAN))),
        ([("battle_played", 7)], [("battle_played", 2)]),
    )
    n = await f.sailor()
    for _ in range(2):
        await f.did(n, win, (NAMI, ZORO))
    r.check(
        "a rule with conditions keeps its own daily cap, and does not fall back on a cheaper rule once spent",
        await f.ledger(n),
        [("battle_win", 60)],
    )
    player = await f.world.player(n)
    r.check(
        "a win scored with no detail at all only fits the plain rule",
        await scoring.score(player.pk, Source.BATTLE_WIN),
        5,
    )
    labels = {(rule.named, rule.points): rule.label for rule in rules}
    r.check(
        "what the rules are called",
        labels,
        {
            (0, 5): "Won a battle",
            (1, 20): "Won a battle — Nami",
            (1, 30): "Won a battle — with a team made up entirely of Straw Hats characters",
            (2, 60): "Won a battle — Nami, with a team made up entirely of Straw Hats characters",
            (1, 12): "Won a battle — with every character of your team T18 or more common (rarity 18 or above; "
            f"{RARITY_SCALE})",
            (
                1,
                15,
            ): f"Won a battle — with every character of your team T18 or rarer (rarity 18 or below; {RARITY_SCALE})",
        },
    )


async def as_before(f: Field):
    war = await f.run("plain")
    rules = await scoring.rules_by_source(war)
    battle = rules[Source.BATTLE_WIN][0]
    r.check(
        "a rule with no condition names nothing, matches anything and is called as before",
        (battle.named, battle.is_targeted, bool(battle.deck_conditions), battle.matches(None), battle.label),
        (0, False, False, True, "Won a battle"),
    )
    r.check(
        "a win as the battle package sends it today", await f.paid(Event.BATTLE_WIN, lost_count=1), [("battle_win", 5)]
    )
    full = {
        "deck_size": 2,
        "opponent_ball_ids": (h.BALL[KUZAN],),
        "heals_used": 2,
        "items_used": 1,
        "capacities_used": 3,
        "season_id": 4,
        "season_boosted": True,
        "partner_discord_id": 123,
    }
    r.check(
        "a win carrying everything the battle package now says",
        await f.paid(Event.BATTLE_WIN, (NAMI, ZORO), **full),
        [("battle_win", 5)],
    )
    r.check("a battle played", await f.paid(Event.BATTLE_PLAYED, (NAMI, ZORO), **full), [("battle_played", 2)])
    n = await f.sailor()
    for _ in range(7):
        await f.did(n, Event.BATTLE_WIN, (NAMI,), **{**full, "deck_size": 1})
    r.check("the daily cap of 25 stops the sixth win", await f.ledger(n), [("battle_win", 5)] * 5)
    r.check(
        "a rule naming a treasure still beats the plain one, and only one of them pays",
        (await f.paid(Event.CATCH, (LUFFY,)), await f.paid(Event.CATCH, (NAMI,))),
        ([("catch", 50)], [("catch", 1)]),
    )


def refusals() -> dict:
    war = CrewWar.objects.get(name=PREFIX + "as before")
    group = h.GROUP[STRAW_HATS]
    out = {}

    def problems(**fields) -> list[str]:
        try:
            CrewWarRule(war=war, points=1, **fields).clean()
        except ValidationError as error:
            return sorted(error.message_dict)
        return []

    out["deck on a catch"] = problems(source=Source.CATCH, deck_group_id=group, deck_min_rarity=1, deck_max_rarity=9)
    out["deck on a vote"] = problems(source=Source.VOTE, deck_max_rarity=20)
    out["treasure on a vote"] = problems(source=Source.VOTE, ball_id=h.BALL[NAMI])
    out["bounds the wrong way round"] = problems(source=Source.BATTLE_WIN, deck_min_rarity=30, deck_max_rarity=10)
    out["everything on a win"] = problems(
        source=Source.BATTLE_WIN, ball_id=h.BALL[NAMI], deck_group_id=group, deck_min_rarity=5, deck_max_rarity=33
    )
    out["everything on a wager won"] = problems(
        source=Source.BATTLE_WAGER_WIN, ball_id=h.BALL[NAMI], deck_group_id=group, minimum_value=5000
    )
    out["a group on a battle played"] = problems(source=Source.BATTLE_PLAYED, deck_group_id=group)
    out["a treasure on a listing sold"] = problems(source=Source.AUCTION_SOLD, ball_id=h.BALL[NAMI])

    def twice(**fields) -> bool:
        """Whether the table takes a second rule with exactly these fields."""
        try:
            with transaction.atomic():
                CrewWarRule.objects.create(war=war, points=1, **fields)
                CrewWarRule.objects.create(war=war, points=2, **fields)
                transaction.set_rollback(True)
        except IntegrityError:
            return False
        return True

    out["two identical rules with a condition"] = twice(source=Source.BATTLE_PLAYED, deck_max_rarity=20)
    try:
        with transaction.atomic():
            for value in (10, 20):
                CrewWarRule.objects.create(war=war, points=1, source=Source.BATTLE_PLAYED, deck_max_rarity=value)
            for value in (group, h.GROUP["Marines"]):
                CrewWarRule.objects.create(war=war, points=1, source=Source.BATTLE_PLAYED, deck_group_id=value)
            transaction.set_rollback(True)
        out["rules differing only by a condition"] = True
    except IntegrityError:
        out["rules differing only by a condition"] = False
    out["second plain rule"] = twice(source=Source.FRIEND)
    out["inline"] = [
        name
        for name in ("deck_group", "deck_min_rarity", "deck_max_rarity")
        if name not in crew_admin.CrewWarRuleInline.fields
    ]
    return out


async def the_panel(f: Field):
    got = await h.sync_to_async(refusals)()
    r.check(
        "a deck condition on a deed that carries no deck is refused, field by field",
        (got["deck on a catch"], got["deck on a vote"]),
        (["deck_group", "deck_max_rarity", "deck_min_rarity"], ["deck_max_rarity"]),
    )
    r.check("a treasure on a deed that carries none is still refused", got["treasure on a vote"], ["ball"])
    r.check("rarity bounds the wrong way round are refused", got["bounds the wrong way round"], ["deck_max_rarity"])
    r.check(
        "the three battle deeds take the conditions, and a listing sold a treasure",
        (
            got["everything on a win"],
            got["everything on a wager won"],
            got["a group on a battle played"],
            got["a treasure on a listing sold"],
        ),
        ([], [], [], []),
    )
    r.check(
        "the table takes rules that differ by a condition, and no two that are the same",
        (
            got["rules differing only by a condition"],
            got["two identical rules with a condition"],
            got["second plain rule"],
        ),
        (True, False, False),
    )
    r.check("the three conditions can be set on a rule from the page of the war", got["inline"], [])


def pick_outsiders() -> tuple[int, int]:
    """Two treasures outside the Straw Hats: a common one, and one sitting exactly on rarity 18."""
    straw_hats = h.bd.groups[h.GROUP[STRAW_HATS]]._ball_ids
    outside = [ball for ball in h.bd.balls.values() if ball.pk not in straw_hats and ball.enabled]
    common = min((ball for ball in outside if ball.rarity >= 100), key=lambda ball: (ball.rarity, ball.pk))
    on_18 = min((ball for ball in outside if ball.rarity == 18), key=lambda ball: ball.pk)
    return common.pk, on_18.pk


COMMON, OUTSIDER_18 = pick_outsiders()


async def main(w: h.World):
    await h.sync_to_async(clean_up)()
    bus.subscribe(scoring.SUBSCRIBER, scoring.handle_event)
    try:
        field = Field(w, await h.sync_to_async(build)())
        r.note(
            f"outsiders: {h.bd.balls[COMMON].country} (rarity {h.bd.balls[COMMON].rarity:g}) and "
            f"{h.bd.balls[OUTSIDER_18].country} (rarity {h.bd.balls[OUTSIDER_18].rarity:g})"
        )
        await r.scenario("which event is which deed", the_map, field)
        await r.scenario("B.1 the ten new sources", new_sources, field)
        await r.scenario("the minimum of a rule", the_minimum, field)
        await r.scenario("hunts and posters are not scored twice", hunts_and_posters, field)
        await r.scenario("B.2 a battle won with berries at stake", the_wager, field)
        await r.scenario("no loop through the achievements", no_loop, field)
        await r.scenario("B.3 rules that ask something of the deck", conditions, field)
        await r.scenario("a war with no such rule behaves as before", as_before, field)
        await r.scenario("the panel and the table", the_panel, field)
    finally:
        bus.unsubscribe(scoring.SUBSCRIBER)
        await h.sync_to_async(clean_up)()
    r.check(
        "nothing of the test is left: no war, no crew",
        (
            await CrewWar.objects.filter(name__startswith=PREFIX).acount(),
            await Crew.objects.filter(name__startswith=PREFIX).acount(),
        ),
        (0, 0),
    )
    r.check("no callback raised along the way", [repr(e) for e in w.errors], [])


h.run(BLOCK, main)
r.finish()
