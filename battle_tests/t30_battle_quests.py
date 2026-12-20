"""
Battle quests of the event pass: what a quest can ask of the battle it counts.

Nothing here fights a battle. The battle package fills the fields of `EventContext` when a fight ends, and that
side is tested with the package; this file is about what the pass does with them, so every battle is an event
built by hand and given to the real engine of the pass, the way the bus would.

The quests are loaded from a description, as `load_event_pass` does, into a pass of their own that is deleted
at the end. The engine is held to that pass alone: the scratch database holds other passes, and what they do
with a battle is not what is being looked at.
"""

import sys
from datetime import timedelta

sys.path.insert(0, "/work/battle_tests")
import harness as h  # noqa: E402
from crew_app.deck_conditions import RARITY_SCALE  # noqa: E402
from django.db import transaction  # noqa: E402
from eventpass_app import admin as pass_admin  # noqa: E402
from eventpass_app.engine import engine  # noqa: E402
from eventpass_app.loader import PassLoader  # noqa: E402
from eventpass_app.models import EventPass, PlayerQuest, Quest, QuestType  # noqa: E402
from eventpass_app.types import TYPES, goal_text  # noqa: E402

from ballsdex.core.game_events import Event, EventContext, bus  # noqa: E402

BLOCK = 30
r = h.Report("t30_battle_quests")
bm = h.bm
PASS = "ZZTEST battle quests"
SEASON = "ZZTEST season of t30"
LUFFY, ZORO, NAMI, USOPP, KUZAN = "Monkey D. Luffy", "Roronoa Zoro", "Nami", "Usopp", "Kuzan"
STRAW_HATS = "Straw Hats"
WIN, PLAYED = Event.BATTLE_WIN, Event.BATTLE_PLAYED
BATTLE_TYPES = ("battle_capacity", "battle_opponents", "battle_played", "battle_win")
NEW_SETTINGS = (
    "min_deck_size",
    "max_deck_size",
    "rarer_opponent",
    "max_heals",
    "max_items",
    "in_season",
    "season_id",
    "season_boosted",
)


def rarity(name: str) -> float:
    return h.bd.balls[h.BALL[name]].rarity


def quests(season: int) -> list[dict]:
    """Every condition alone, then a few together. The goals are out of reach unless a scenario says so."""
    far = 50
    return [
        {"name": "plain", "type": "battle_win", "goal": far},
        {"name": "character", "type": "battle_win", "goal": far, "ball": NAMI},
        {"name": "group", "type": "battle_win", "goal": far, "group": STRAW_HATS},
        {"name": "min 18", "type": "battle_win", "goal": far, "min_rarity": 18},
        {"name": "min 19", "type": "battle_win", "goal": far, "min_rarity": 19},
        {"name": "max 18", "type": "battle_win", "goal": far, "max_rarity": 18},
        {"name": "max 17", "type": "battle_win", "goal": far, "max_rarity": 17},
        {"name": "range", "type": "battle_win", "goal": far, "min_rarity": 18, "max_rarity": 33},
        {"name": "small deck", "type": "battle_win", "goal": far, "max_deck_size": 3},
        {"name": "big deck", "type": "battle_win", "goal": far, "min_deck_size": 3},
        {"name": "deck of two or three", "type": "battle_win", "goal": far, "min_deck_size": 2, "max_deck_size": 3},
        {"name": "underdog", "type": "battle_win", "goal": far, "rarer_opponent": True},
        {"name": "flawless", "type": "battle_win", "goal": far, "max_lost": 0},
        {"name": "no heal", "type": "battle_win", "goal": far, "max_heals": 0},
        {"name": "one heal", "type": "battle_win", "goal": far, "max_heals": 1},
        {"name": "no item", "type": "battle_win", "goal": far, "max_items": 0},
        {"name": "wager", "type": "battle_win", "goal": far, "min_currency": 5000},
        {"name": "any season", "type": "battle_win", "goal": far, "in_season": True},
        {"name": "this season", "type": "battle_win", "goal": far, "season": season},
        {"name": "boosted", "type": "battle_win", "goal": far, "season_boosted": True},
        {"name": "opponents", "type": "battle_opponents", "goal": 3},
        {"name": "capacities", "type": "battle_capacity", "goal": 10},
        {"name": "played", "type": "battle_played", "goal": far},
        {"name": "played with the group", "type": "battle_played", "goal": far, "group": STRAW_HATS},
        {
            "name": "three at once",
            "type": "battle_win",
            "goal": far,
            "group": STRAW_HATS,
            "max_deck_size": 3,
            "max_heals": 0,
        },
        {"name": "staked opponents", "type": "battle_opponents", "goal": far, "ball": NAMI, "min_currency": 5000},
        {"name": "capacities in season", "type": "battle_capacity", "goal": far, "in_season": True},
        {
            "name": "everything",
            "type": "battle_win",
            "goal": far,
            "ball": LUFFY,
            "group": STRAW_HATS,
            "min_rarity": 5,
            "max_rarity": 33,
            "min_deck_size": 2,
            "max_deck_size": 3,
            "rarer_opponent": True,
            "max_lost": 1,
            "max_heals": 1,
            "max_items": 0,
            "min_currency": 1000,
            "season": season,
            "season_boosted": True,
        },
    ]


def description(season: int, quest_list: list[dict] | None = None, name: str = PASS) -> dict:
    now = h.timezone.now()
    return {
        "name": name,
        "starts_at": (now - timedelta(hours=1)).isoformat(),
        "ends_at": (now + timedelta(hours=6)).isoformat(),
        "position": 99,
        "tiers": [{"name": "Battles", "quests": quests(season) if quest_list is None else quest_list}],
    }


def load(data: dict, keep: bool) -> tuple[list[str], dict]:
    """Load a pass as the command does: one transaction, rolled back on any error (and when not kept)."""
    loader = PassLoader(data)
    stored: dict = {}
    with transaction.atomic():
        loader.load()
        if loader.event_pass is not None:
            for quest in Quest.objects.filter(event_pass=loader.event_pass):
                stored[quest.name] = {name: getattr(quest, name) for name in NEW_SETTINGS + ("min_currency",)}
        if loader.errors or not keep:
            transaction.set_rollback(True)
    return loader.errors, stored


def clean_up():
    EventPass.objects.filter(name__startswith="ZZTEST").delete()
    bm.BattleSeason.objects.filter(name__startswith="ZZTEST").delete()


def make_season() -> int:
    now = h.timezone.now()
    # switched off and in the past: it only has to exist for the loader to find it, and must never run
    season = bm.BattleSeason.objects.create(
        name=SEASON, starts_at=now - timedelta(days=30), ends_at=now - timedelta(days=29), enabled=False
    )
    return season.pk


def publish() -> int:
    EventPass.objects.filter(name=PASS).update(status=EventPass.Status.ACTIVE)
    return EventPass.objects.get(name=PASS).pk


def deck(*names: str) -> list:
    """The characters of a deck as the event carries them. Only what they are is read, so they are not saved."""
    return [h.BallInstance(ball_id=h.BALL[name]) for name in names]


class Arena:
    """Sends battles to the engine and reads back what the quests of the test pass made of them."""

    def __init__(self, world: h.World, pass_id: int):
        self.world = world
        self.pass_id = pass_id
        self.next_player = 100

    def fresh(self) -> int:
        """A player nobody used yet: every check starts from quests at zero."""
        self.next_player += 1
        return self.next_player

    async def battle(self, n: int, event: Event = WIN, names: tuple = (), **fields):
        """One battle of player `n`, described by the fields of the event. The deck size follows the deck."""
        player = await self.world.player(n)
        fields.setdefault("deck_size", len(names))
        context = EventContext(instances=deck(*names), **fields)
        await engine.handle_event(player.pk, event, context, None)

    async def progress(self, n: int, quest: str) -> int:
        row = await PlayerQuest.objects.filter(
            player__discord_id=self.world.user(n).id, quest__event_pass_id=self.pass_id, quest__name=quest
        ).afirst()
        return row.progress if row else 0

    async def counted(self, quest: str, event: Event = WIN, names: tuple = (), **fields) -> int:
        """How far one battle moves one quest, for a player who never fought."""
        n = self.fresh()
        await self.battle(n, event, names, **fields)
        return await self.progress(n, quest)


async def hold_engine_to(pass_id: int, world: h.World):
    engine.configure(world.bot, None)
    await engine.active_quests()
    engine._quests = [quest for quest in engine._quests if quest.event_pass_id == pass_id]
    # the quests are never read again: a reload a minute in would bring the other passes back
    engine.CACHE_TTL = 10**9


# -- the scenarios ------------------------------------------------------------------------------------------


async def the_dex(a: Arena):
    r.check(
        "the rarities the thresholds below are built on (a lower number is a rarer treasure)",
        (rarity(LUFFY), rarity(ZORO), rarity(NAMI), rarity(USOPP)),
        (5.0, 18.0, 33.0, 33.0),
    )
    group = h.bd.groups[h.GROUP[STRAW_HATS]]
    inside = [h.BALL[name] in group._ball_ids for name in (LUFFY, ZORO, NAMI, USOPP, KUZAN)]
    r.check("Luffy, Zoro, Nami and Usopp are Straw Hats, Kuzan is not", inside, [True, True, True, True, False])


async def as_before(a: Arena):
    r.check("a quest with no condition counts a win that says nothing at all", await a.counted("plain"), 1)
    r.check("and a win that says everything", await a.counted("plain", names=(NAMI, KUZAN), wager=100), 1)
    r.check("a win is not a battle played", await a.counted("played"), 0)
    r.check("a battle played is counted by the quest about those", await a.counted("played", PLAYED), 1)
    r.check("and is not a win", await a.counted("plain", PLAYED), 0)
    r.check("max_lost still works: no loss counts", await a.counted("flawless", lost_count=0), 1)
    r.check("one loss does not", await a.counted("flawless", lost_count=1), 0)


async def the_character(a: Arena):
    r.check("the character in the deck counts", await a.counted("character", names=(KUZAN, NAMI)), 1)
    r.check("alone too", await a.counted("character", names=(NAMI,)), 1)
    r.check("a deck without them does not", await a.counted("character", names=(KUZAN, ZORO)), 0)
    r.check("nor an empty deck", await a.counted("character"), 0)
    r.check(
        "facing the character is not fielding it",
        await a.counted("character", names=(ZORO,), opponent_ball_ids=(h.BALL[NAMI],)),
        0,
    )


async def the_group(a: Arena):
    r.check("a team entirely of the group counts", await a.counted("group", names=(LUFFY, ZORO, NAMI)), 1)
    r.check("one character of the group alone counts", await a.counted("group", names=(USOPP,)), 1)
    r.check("one outsider in the team and it does not", await a.counted("group", names=(LUFFY, ZORO, KUZAN)), 0)
    r.check("a team of outsiders does not", await a.counted("group", names=(KUZAN,)), 0)
    r.check("an empty deck is not a team of the group", await a.counted("group"), 0)
    r.check("nor an empty deck that says it held three", await a.counted("group", deck_size=3), 0)
    r.check(
        "a deck with a card missing cannot be vouched for",
        await a.counted("group", names=(LUFFY, ZORO), deck_size=3),
        0,
    )
    r.check(
        "battles played ask the same of the deck",
        (
            await a.counted("played with the group", PLAYED, names=(NAMI, USOPP)),
            await a.counted("played with the group", PLAYED, names=(NAMI, KUZAN)),
            await a.counted("played with the group", PLAYED),
        ),
        (1, 0, 0),
    )


async def the_rarity(a: Arena):
    # "min" keeps the rare cards out: every rarity at or above the figure
    r.check("at or above 18: a team at 18 and 33 counts", await a.counted("min 18", names=(ZORO, NAMI)), 1)
    r.check("exactly on the threshold counts", await a.counted("min 18", names=(ZORO,)), 1)
    r.check("one character rarer than 18 and it does not", await a.counted("min 18", names=(ZORO, LUFFY)), 0)
    r.check("at or above 19: a character at 18 is just too rare", await a.counted("min 19", names=(ZORO,)), 0)
    r.check("while one at 33 is fine", await a.counted("min 19", names=(NAMI,)), 1)
    # "max" asks for rare cards only: every rarity at or below the figure
    r.check("at or below 18: a team at 5 and 18 counts", await a.counted("max 18", names=(LUFFY, ZORO)), 1)
    r.check("exactly on the threshold counts", await a.counted("max 18", names=(ZORO,)), 1)
    r.check("one character more common than 18 and it does not", await a.counted("max 18", names=(ZORO, NAMI)), 0)
    r.check("at or below 17: a character at 18 is just too common", await a.counted("max 17", names=(ZORO,)), 0)
    r.check("while one at 5 is fine", await a.counted("max 17", names=(LUFFY,)), 1)
    # both
    r.check("between 18 and 33, both ends in", await a.counted("range", names=(ZORO, NAMI)), 1)
    r.check("a character at 5 is outside", await a.counted("range", names=(ZORO, NAMI, LUFFY)), 0)
    r.check(
        "an empty deck meets no rarity condition, in either direction",
        (await a.counted("min 18"), await a.counted("max 18"), await a.counted("range")),
        (0, 0, 0),
    )


async def the_deck_size(a: Arena):
    three, four, two = (LUFFY, ZORO, NAMI), (LUFFY, ZORO, NAMI, USOPP), (LUFFY, ZORO)
    r.check(
        "at most three: three counts, four does not, one does",
        (
            await a.counted("small deck", names=three),
            await a.counted("small deck", names=four),
            await a.counted("small deck", names=(NAMI,)),
        ),
        (1, 0, 1),
    )
    r.check(
        "at least three: three counts, two does not, four does",
        (
            await a.counted("big deck", names=three),
            await a.counted("big deck", names=two),
            await a.counted("big deck", names=four),
        ),
        (1, 0, 1),
    )
    r.check(
        "two or three: one, two, three, four",
        [await a.counted("deck of two or three", names=names) for names in ((NAMI,), two, three, four)],
        [0, 1, 1, 0],
    )
    r.check(
        "a battle that does not say how big the deck was is no small deck",
        (await a.counted("small deck", deck_size=0), await a.counted("big deck", deck_size=0)),
        (0, 0),
    )
    r.check(
        "the size is the one the battle gives, even when a card has gone since",
        await a.counted("small deck", names=(NAMI,), deck_size=4),
        0,
    )


async def the_rarer_deck(a: Arena):
    ids = {name: h.BALL[name] for name in (LUFFY, ZORO, NAMI, USOPP, KUZAN)}
    r.check(
        "an average of 33 beating an average of 5: the other deck was rarer",
        await a.counted("underdog", names=(NAMI, USOPP), opponent_ball_ids=(ids[LUFFY],)),
        1,
    )
    r.check(
        "the other way round does not count",
        await a.counted("underdog", names=(LUFFY,), opponent_ball_ids=(ids[NAMI], ids[USOPP])),
        0,
    )
    r.check(
        "two decks of the same average are equals",
        await a.counted("underdog", names=(NAMI,), opponent_ball_ids=(ids[USOPP],)),
        0,
    )
    # averages, not the rarest card: 5 and 33 make 19, against a deck at 18
    r.check(
        "it is the average that is compared, not the rarest card: 19 against 18 counts",
        await a.counted("underdog", names=(LUFFY, NAMI), opponent_ball_ids=(ids[ZORO],)),
        1,
    )
    r.check(
        "and 18 against 19 does not, although the deck beaten holds the rarest card of all",
        await a.counted("underdog", names=(ZORO,), opponent_ball_ids=(ids[LUFFY], ids[NAMI])),
        0,
    )
    r.check(
        "nothing to compare: no opponent deck, no deck of one's own, a card nobody knows",
        (
            await a.counted("underdog", names=(NAMI,)),
            await a.counted("underdog", opponent_ball_ids=(ids[LUFFY],)),
            await a.counted("underdog", names=(NAMI,), opponent_ball_ids=(2_000_000_000,)),
        ),
        (0, 0, 0),
    )


async def the_fight(a: Arena):
    r.check(
        "without healing: 0 heals, then 1",
        (await a.counted("no heal", heals_used=0), await a.counted("no heal", heals_used=1)),
        (1, 0),
    )
    r.check(
        "one heal at most: 0, 1, 2", [await a.counted("one heal", heals_used=used) for used in (0, 1, 2)], [1, 1, 0]
    )
    r.check(
        "without an item of the battle shop: 0 items, then 1",
        (await a.counted("no item", items_used=0), await a.counted("no item", items_used=1)),
        (1, 0),
    )
    r.check("healing is not using an item", await a.counted("no item", heals_used=3), 1)
    r.check("and an item is not a heal", await a.counted("no heal", items_used=3), 1)


async def the_wager(a: Arena):
    r.check(
        "at least 5,000 staked: 4,999, 5,000, 50,000, nothing",
        [await a.counted("wager", wager=staked) for staked in (4999, 5000, 50000, 0)],
        [0, 1, 1, 0],
    )


async def different_opponents(a: Arena):
    n = a.fresh()
    base = a.world.base
    seen = []
    for opponent in (base + 801, base + 801, base + 802, base + 801):
        await a.battle(n, partner_discord_id=opponent)
        seen.append(await a.progress(n, "opponents"))
    r.check("the same opponent beaten again counts once", seen, [1, 1, 2, 2])
    await a.battle(n)
    r.check("a win against nobody in particular counts nobody", await a.progress(n, "opponents"), 2)
    await a.battle(n, PLAYED, partner_discord_id=base + 803)
    r.check("a battle lost to a new opponent is not a win against them", await a.progress(n, "opponents"), 2)
    await a.battle(n, partner_discord_id=base + 803)
    row = await PlayerQuest.objects.filter(
        player__discord_id=a.world.user(n).id, quest__event_pass_id=a.pass_id, quest__name="opponents"
    ).afirst()
    r.check(
        "the third different opponent completes the quest, and the row keeps who they were",
        (row.progress, row.completed_at is not None, sorted(row.seen)),
        (3, True, [base + 801, base + 802, base + 803]),
    )
    await a.battle(n, partner_discord_id=base + 804)
    r.check("a completed quest moves no further", await a.progress(n, "opponents"), 3)

    # with conditions: only the wins that meet them count their opponent
    m = a.fresh()
    await a.battle(m, names=(NAMI,), wager=5000, partner_discord_id=base + 811)
    await a.battle(m, names=(NAMI,), wager=100, partner_discord_id=base + 812)
    await a.battle(m, names=(ZORO,), wager=5000, partner_discord_id=base + 813)
    await a.battle(m, names=(NAMI, ZORO), wager=9000, partner_discord_id=base + 814)
    r.check("opponents beaten with Nami and 5,000 staked: two of the four", await a.progress(m, "staked opponents"), 2)


async def the_season(a: Arena, season: int):
    r.check(
        "during any season: one running, none",
        (await a.counted("any season", season_id=season), await a.counted("any season")),
        (1, 0),
    )
    r.check("another season is still a season", await a.counted("any season", season_id=season + 1), 1)
    r.check(
        "this season only: it, another one, none",
        [await a.counted("this season", season_id=value) for value in (season, season + 1, None)],
        [1, 0, 0],
    )
    r.check(
        "a deck the season touches: touched, not touched, touched but said outside any season",
        [
            await a.counted("boosted", season_id=season, season_boosted=True),
            await a.counted("boosted", season_id=season, season_boosted=False),
            await a.counted("boosted", season_boosted=True),
        ],
        [1, 0, 1],
    )


async def capacities(a: Arena):
    n = a.fresh()
    steps = []
    for event, used in ((PLAYED, 3), (PLAYED, 0), (WIN, 4), (PLAYED, 2)):
        await a.battle(n, event, capacities_used=used)
        steps.append(await a.progress(n, "capacities"))
    r.check("each battle played adds the Capacities used in it; the win event adds nothing twice", steps, [3, 3, 3, 5])
    await a.battle(n, PLAYED, capacities_used=9)
    row = await PlayerQuest.objects.filter(
        player__discord_id=a.world.user(n).id, quest__event_pass_id=a.pass_id, quest__name="capacities"
    ).afirst()
    r.check(
        "the count stops at the goal and completes the quest", (row.progress, row.completed_at is not None), (10, True)
    )
    r.check(
        "with a condition: only the battles that meet it bring their Capacities",
        (
            await a.counted("capacities in season", PLAYED, capacities_used=2, season_id=1),
            await a.counted("capacities in season", PLAYED, capacities_used=2),
        ),
        (2, 0),
    )


async def together(a: Arena, season: int):
    trio = (LUFFY, ZORO, NAMI)
    r.check("group, small deck, no heal: all three met", await a.counted("three at once", names=trio), 1)
    r.check("an outsider in the team", await a.counted("three at once", names=(LUFFY, ZORO, KUZAN)), 0)
    r.check("a fourth character", await a.counted("three at once", names=trio + (USOPP,)), 0)
    r.check("one heal", await a.counted("three at once", names=trio, heals_used=1), 0)

    luffy = h.BALL[LUFFY]
    met = {
        "names": (LUFFY, NAMI),
        "opponent_ball_ids": (luffy,),
        "lost_count": 1,
        "heals_used": 1,
        "items_used": 0,
        "wager": 1000,
        "season_id": season,
        "season_boosted": True,
    }
    r.check("every condition there is, all met", await a.counted("everything", **met), 1)
    broken = {
        "the character is missing": {"names": (ZORO, NAMI)},
        "an outsider": {"names": (LUFFY, KUZAN)},
        "four characters": {"names": (LUFFY, NAMI, ZORO, USOPP)},
        "one character": {"names": (LUFFY,)},
        "a deck no rarer than one's own": {"opponent_ball_ids": (h.BALL[NAMI],)},
        "two losses": {"lost_count": 2},
        "two heals": {"heals_used": 2},
        "an item": {"items_used": 1},
        "too small a stake": {"wager": 999},
        "another season": {"season_id": season + 1},
        "a deck the season does not touch": {"season_boosted": False},
    }
    failed = {}
    for label, change in broken.items():
        failed[label] = await a.counted("everything", **{**met, **change})
    r.check("and each of them failing alone is enough to refuse the battle", failed, dict.fromkeys(broken, 0))


async def through_the_bus(a: Arena):
    """Once from end to end: real cards of a real player, dispatched on the bus as the battle package does."""
    n = a.fresh()
    cards = [await a.world.give(n, name) for name in (NAMI, USOPP)]
    rows = [x async for x in h.BallInstance.objects.filter(pk__in=cards).select_related("ball", "special")]
    player = await a.world.player(n)
    bus.subscribe("eventpass", engine.handle_event)
    try:
        context = EventContext(instances=rows, deck_size=2, partner_discord_id=a.world.base + 820, capacities_used=2)
        await bus.dispatch(player, WIN, context=context)
        await bus.dispatch(player, PLAYED, context=context)
    finally:
        bus.unsubscribe("eventpass")
    got = {name: await a.progress(n, name) for name in ("plain", "character", "group", "opponents", "capacities")}
    r.check(
        "a win and its participation event, dispatched on the bus with saved cards",
        got,
        {"plain": 1, "character": 1, "group": 1, "opponents": 1, "capacities": 2},
    )


def descriptions(pass_id: int, season: int) -> dict[str, str]:
    found = Quest.objects.filter(event_pass_id=pass_id).select_related("ball", "group", "special")
    return {quest.name: goal_text(quest) for quest in found}


async def what_players_read(a: Arena, season: int):
    text = await h.sync_to_async(descriptions)(a.pass_id, season)
    scale = f"({RARITY_SCALE})"
    wanted = {
        "plain": "Win 50 battles.",
        "character": "Win 50 battles with Nami in your deck.",
        "group": "Win 50 battles with a team made up entirely of Straw Hats characters.",
        "min 18": "Win 50 battles with every character of your team T18 or more common (rarity 18 or above; "
        f"{RARITY_SCALE}).",
        "max 18": "Win 50 battles with every character of your team T18 or rarer (rarity 18 or below; "
        f"{RARITY_SCALE}).",
        "range": "Win 50 battles with every character of your team between T33 and T18 (rarity 18 to 33; "
        f"{RARITY_SCALE}).",
        "small deck": "Win 50 battles with a deck of at most 3 characters.",
        "big deck": "Win 50 battles with a deck of at least 3 characters.",
        "deck of two or three": "Win 50 battles with a deck of 2 to 3 characters.",
        "underdog": f"Win 50 battles against a deck rarer than yours on average {scale}.",
        "flawless": "Win 50 battles without losing a single treasure.",
        "no heal": "Win 50 battles without healing.",
        "one heal": "Win 50 battles healing at most 1 time.",
        "no item": "Win 50 battles without using an item of the battle shop.",
        "wager": "Win 50 battles with at least 5,000 berries staked.",
        "any season": "Win 50 battles during a battle season.",
        "this season": f"Win 50 battles during battle season #{season}.",
        "boosted": "Win 50 battles with a character the season's modifiers apply to.",
        "opponents": "Win a battle against 3 different players.",
        "capacities": "Use a Capacity 10 times in battles.",
        "played": "Take part in 50 battles.",
        "played with the group": "Take part in 50 battles with a team made up entirely of Straw Hats characters.",
        "three at once": "Win 50 battles with a team made up entirely of Straw Hats characters, with a deck of at "
        "most 3 characters, without healing.",
        "staked opponents": "Win a battle against 50 different players with Nami in your deck, with at least 5,000 "
        "berries staked.",
        "capacities in season": "Use a Capacity 50 times, in battles fought during a battle season.",
    }
    for name, sentence in wanted.items():
        r.check(f"what the quest '{name}' says", text.get(name), sentence)
    about_rarity = [name for name in text if name.startswith(("min ", "max ", "range", "underdog", "everything"))]
    r.check(
        "every sentence about rarity says which way the scale runs",
        sorted(name for name in about_rarity if RARITY_SCALE not in text[name]),
        [],
    )
    r.check("seven quests speak of rarity", len(about_rarity), 7)
    everything = text["everything"]
    pieces = (
        "with Monkey D. Luffy in your deck",
        "entirely of Straw Hats characters",
        "between T33 and T5",
        "a deck of 2 to 3 characters",
        "rarer than yours on average",
        "losing at most 1 treasure",
        "healing at most 1 time",
        "without using an item of the battle shop",
        "at least 1,000 berries staked",
        f"during battle season #{season}",
        "the season's modifiers apply to",
    )
    r.check("the quest asking everything says all eleven things", [p for p in pieces if p not in everything], [])
    r.note(everything)


async def the_loader(a: Arena, season: int):
    stored = a.stored
    r.check(
        "each new key reached its column",
        {
            "min_deck_size": stored["big deck"]["min_deck_size"],
            "max_deck_size": stored["small deck"]["max_deck_size"],
            "rarer_opponent": stored["underdog"]["rarer_opponent"],
            "max_heals": stored["no heal"]["max_heals"],
            "max_items": stored["no item"]["max_items"],
            "in_season": stored["any season"]["in_season"],
            "season_id": stored["this season"]["season_id"],
            "season_boosted": stored["boosted"]["season_boosted"],
            "min_currency": stored["wager"]["min_currency"],
        },
        {
            "min_deck_size": 3,
            "max_deck_size": 3,
            "rarer_opponent": True,
            "max_heals": 0,
            "max_items": 0,
            "in_season": True,
            "season_id": season,
            "season_boosted": True,
            "min_currency": 5000,
        },
    )
    r.check(
        "a quest that sets none of them has none of them",
        stored["plain"],
        {
            "min_deck_size": None,
            "max_deck_size": None,
            "rarer_opponent": False,
            "max_heals": None,
            "max_items": None,
            "in_season": False,
            "season_id": None,
            "season_boosted": False,
            "min_currency": None,
        },
    )

    async def refused(label: str, quest: dict, needle: str):
        data = description(season, [{"name": "q", "type": "battle_win", **quest}], name="ZZTEST refused")
        errors, _ = await h.sync_to_async(load)(data, False)
        r.ok(label, len(errors) == 1 and needle in errors[0], errors)

    async def accepted(label: str, quest: dict):
        data = description(season, [{"name": "q", "type": "battle_win", **quest}], name="ZZTEST accepted")
        errors, _ = await h.sync_to_async(load)(data, False)
        r.check(label, errors, [])

    whole = "is a whole number"
    await refused("min_deck_size: 0 is no deck", {"min_deck_size": 0}, f'"min_deck_size" {whole}, 1 or more, not 0')
    await refused(
        "max_deck_size: text", {"max_deck_size": "three"}, f"\"max_deck_size\" {whole}, 1 or more, not 'three'"
    )
    await refused("max_deck_size: half a character", {"max_deck_size": 2.5}, f'"max_deck_size" {whole}')
    await refused("max_heals: below zero", {"max_heals": -1}, f'"max_heals" {whole}, 0 or more, not -1')
    await refused("max_heals: true is not a number", {"max_heals": True}, f'"max_heals" {whole}, 0 or more, not True')
    await refused("max_items: text", {"max_items": "none"}, f"\"max_items\" {whole}, 0 or more, not 'none'")
    await refused(
        "rarer_opponent: not a switch", {"rarer_opponent": "yes"}, "\"rarer_opponent\" is true or false, not 'yes'"
    )
    await refused("in_season: not a switch", {"in_season": 1}, '"in_season" is true or false, not 1')
    await refused("season_boosted: not a switch", {"season_boosted": "no"}, '"season_boosted" is true or false')
    await refused("season: text", {"season": "winter"}, f"\"season\" {whole}, 1 or more, not 'winter'")
    await refused(
        "season: one that does not exist", {"season": 2_000_000_000}, "no battle season has the id 2000000000"
    )
    await refused(
        "deck sizes the wrong way round",
        {"min_deck_size": 4, "max_deck_size": 2},
        "min_deck_size (4) is above max_deck_size (2)",
    )
    await refused(
        "rarities the wrong way round, with the direction of the scale",
        {"min_rarity": 30, "max_rarity": 10},
        "min_rarity (30) is above max_rarity (10), so no rarity fits both. A lower rarity number is a rarer",
    )
    await refused("a group that does not exist", {"group": "Straw Hatz"}, 'No group named "Straw Hatz".')
    await refused("a character that does not exist", {"ball": "Namy"}, 'No treasure named "Namy".')
    await refused("a key nobody knows", {"max_heal": 0}, "unknown setting(s) max_heal")
    for key, value in (("max_heals", 0), ("rarer_opponent", True), ("season", season), ("max_deck_size", 3)):
        data = description(season, [{"name": "q", "type": "catch", key: value}], name="ZZTEST refused")
        errors, _ = await h.sync_to_async(load)(data, False)
        r.ok(
            f"a catch quest has no {key}",
            len(errors) == 1 and f'a "Catch treasures" quest has no "{key}" setting' in errors[0],
            errors,
        )
    await accepted("the lowest values that mean something", {"min_deck_size": 1, "max_deck_size": 1, "max_heals": 0})
    await accepted("equal bounds", {"min_rarity": 18, "max_rarity": 18, "min_deck_size": 3, "max_deck_size": 3})
    await accepted("switches set to false", {"rarer_opponent": False, "in_season": False, "season_boosted": False})
    for quest_type in BATTLE_TYPES:
        data = description(season, [{**quests(season)[-1], "name": "q", "type": quest_type}], "ZZTEST ok")
        errors, _ = await h.sync_to_async(load)(data, False)
        r.check(f"{quest_type} takes every battle setting at once", errors, [])
    r.check(
        "nothing of the refused or dry loads was kept",
        await EventPass.objects.filter(name__startswith="ZZTEST").exclude(name=PASS).acount(),
        0,
    )
    errors, again = await h.sync_to_async(load)({**description(season), "name": "ZZTEST twice"}, False)
    r.check("the whole description loads a second time under another name, without an error", errors, [])


def panel(pass_id: int, season: int) -> dict:
    """The quest form of the panel, filled as the page would post it."""
    out = {}
    out["types"] = sorted(t for t in QuestType.values if t.startswith("battle_"))
    out["fine"] = [name for name in NEW_SETTINGS if name not in pass_admin.FINE_FILTERS]
    form = pass_admin.QuestAdminForm()
    out["tagged"] = {
        name: form.fields[name].widget.attrs.get("data-quest-types") for name in NEW_SETTINGS if name in form.fields
    }
    base = {
        "event_pass": pass_id,
        "name": "from the panel",
        "target": 2,
        "measure": "count",
        "reset": "none",
        "announce": "public",
        "after_logic": "all",
        "time_unit": "days",
        "position": 0,
        "enabled": "on",
        "claim_required": "on",
        "ball": h.BALL[NAMI],
        "group": h.GROUP[STRAW_HATS],
        "min_rarity": 5,
        "max_rarity": 33,
        "min_deck_size": 2,
        "max_deck_size": 3,
        "rarer_opponent": "on",
        "max_heals": 0,
        "max_items": 0,
        "min_currency": 5000,
        "in_season": "on",
        "season_id": season,
        "season_boosted": "on",
        "max_lost": 0,
    }
    kept = ("ball", "group", "min_rarity", "max_rarity", "min_currency", "max_lost") + NEW_SETTINGS

    def short(value):
        return value.pk if hasattr(value, "pk") else value

    for quest_type in ("battle_win", "catch"):
        form = pass_admin.QuestAdminForm(data={**base, "type": quest_type})
        valid = form.is_valid()
        out[quest_type] = (valid, {name: short(form.cleaned_data.get(name)) for name in kept} if valid else form.errors)
    form = pass_admin.QuestAdminForm(data={**base, "type": "battle_win", "min_deck_size": 4})
    out["sizes"] = (form.is_valid(), list(form.errors))
    return out


async def the_panel(a: Arena, season: int):
    got = await h.sync_to_async(panel)(a.pass_id, season)
    r.check("the four battle types are offered", got["types"], list(BATTLE_TYPES))
    r.check("the new settings sit in the fine tuning of the quest page", got["fine"], [])
    r.check(
        "and are shown for the four battle types only",
        got["tagged"],
        dict.fromkeys(NEW_SETTINGS, ",".join(("battle_win", "battle_played", "battle_opponents", "battle_capacity"))),
    )
    r.check(
        "a battle quest saved from the panel keeps every condition",
        got["battle_win"],
        (
            True,
            {
                "ball": h.BALL[NAMI],
                "group": h.GROUP[STRAW_HATS],
                "min_rarity": 5.0,
                "max_rarity": 33.0,
                "min_currency": 5000,
                "max_lost": 0,
                "min_deck_size": 2,
                "max_deck_size": 3,
                "rarer_opponent": True,
                "max_heals": 0,
                "max_items": 0,
                "in_season": True,
                "season_id": season,
                "season_boosted": True,
            },
        ),
    )
    r.check(
        "a catch quest posted with them drops the ones it has no use for",
        got["catch"],
        (
            True,
            {
                "ball": h.BALL[NAMI],
                "group": h.GROUP[STRAW_HATS],
                "min_rarity": 5.0,
                "max_rarity": 33.0,
                "min_currency": None,
                "max_lost": None,
                "min_deck_size": None,
                "max_deck_size": None,
                "rarer_opponent": False,
                "max_heals": None,
                "max_items": None,
                "in_season": False,
                "season_id": None,
                "season_boosted": False,
            },
        ),
    )
    r.check("deck sizes the wrong way round are refused by the form", got["sizes"], (False, ["max_deck_size"]))
    r.check(
        "the battle package is declared as what the two new types need",
        [TYPES[name].integration.key for name in ("battle_opponents", "battle_capacity")],
        ["battles", "battles"],
    )


async def main(w: h.World):
    await h.sync_to_async(clean_up)()
    season = await h.sync_to_async(make_season)()
    try:
        errors, stored = await h.sync_to_async(load)(description(season), True)
        r.check("the description of the test pass loads without an error", errors, [])
        r.check("with its twenty-eight quests", len(stored), 28)
        pass_id = await h.sync_to_async(publish)()
        await hold_engine_to(pass_id, w)
        r.check("the engine only knows the quests of the test pass", len(engine._quests), 28)
        arena = Arena(w, pass_id)
        arena.stored = stored
        await r.scenario("what the tests stand on", the_dex, arena)
        await r.scenario("a quest with no condition counts what it always counted", as_before, arena)
        await r.scenario("1. a character in the deck", the_character, arena)
        await r.scenario("2. a team entirely of one group, and the empty deck", the_group, arena)
        await r.scenario("3. every rarity at or above, at or below", the_rarity, arena)
        await r.scenario("4. the size of the deck", the_deck_size, arena)
        await r.scenario("5. a deck rarer than one's own", the_rarer_deck, arena)
        await r.scenario("6. heals and items", the_fight, arena)
        await r.scenario("7. the wager", the_wager, arena)
        await r.scenario("8. different opponents", different_opponents, arena)
        await r.scenario("9. the season", the_season, arena, season)
        await r.scenario("10. Capacities", capacities, arena)
        await r.scenario("conditions together", together, arena, season)
        await r.scenario("through the bus", through_the_bus, arena)
        await r.scenario("what players read", what_players_read, arena, season)
        await r.scenario("the loader: every key accepted and refused", the_loader, arena, season)
        await r.scenario("the panel", the_panel, arena, season)
    finally:
        engine.configure(None, None)
        await h.sync_to_async(clean_up)()
    r.check(
        "nothing of the test is left: no pass, no season",
        (
            await EventPass.objects.filter(name__startswith="ZZTEST").acount(),
            await bm.BattleSeason.objects.filter(name__startswith="ZZTEST").acount(),
        ),
        (0, 0),
    )
    r.check("no callback raised along the way", [repr(e) for e in w.errors], [])


h.run(BLOCK, main)
r.finish()
