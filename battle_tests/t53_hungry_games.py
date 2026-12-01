"""
The Hungry Games in a crew war, and the ordinary Royale match next to them.

A report is handed to the real `validate` and `ingest` of the bridge, the way the webhook hands them one, and
scored by the real subscriber of the war. What is not real is which war is running: as in t31, the wars of
this file are saved switched off and given to the scoring code through the cache it reads the running war from.
"""

import sys

sys.path.insert(0, "/work/battle_tests")
import harness as h  # noqa: E402
from crew_app import scoring  # noqa: E402
from crew_app.models import Crew, CrewMembership, CrewWar, CrewWarEntry, CrewWarRule  # noqa: E402
from django.core.cache import cache  # noqa: E402
from royale_app.models import RoyaleMatch  # noqa: E402
from royale_app.scoring import HUNGRY_MODE, MODE_EVENTS, ReportError, ingest, validate  # noqa: E402

from ballsdex.core.game_events import Event, bus  # noqa: E402

BLOCK = 53
r = h.Report("t53_hungry_games")
Source = CrewWarRule.Source
PREFIX = "ZZTEST "
MATCH = "zztest:"


def clean_up():
    CrewWar.objects.filter(name__startswith=PREFIX).delete()
    Crew.objects.filter(name__startswith=PREFIX).delete()
    RoyaleMatch.objects.filter(match_id__startswith=MATCH).delete()
    cache.delete(scoring._CACHE_KEY)


def make_war(name: str, rules: list[dict]) -> CrewWar:
    """Saved switched off, so it can never be the war the bot scores; the copy handed back is switched on."""
    war = CrewWar.objects.create(name=PREFIX + name, enabled=False, reset_crews=False)
    for rule in rules:
        CrewWarRule.objects.create(war=war, **rule)
    war.enabled = True
    return war


def build() -> dict:
    return {
        "crew": Crew.objects.create(name=PREFIX + "crew of t53", enabled=False),
        "priced": make_war(
            "everything priced",
            [
                {"source": Source.HUNGRY_PLAYED, "points": 3},
                {"source": Source.HUNGRY_WIN, "points": 20},
                {"source": Source.HUNGRY_KILL, "points": 4},
                {"source": Source.ROYALE_PLAYED, "points": 5},
                {"source": Source.ROYALE_WIN, "points": 50},
                {"source": Source.ROYALE_KILL, "points": 10},
                {"source": Source.ROYALE_CHEST, "points": 2},
                {"source": Source.ROYALE_WAR_KILL, "points": 100},
            ],
        ),
        "capped": make_war("a cap on the games", [{"source": Source.HUNGRY_PLAYED, "points": 3, "daily_cap": 6}]),
        "raids only": make_war("raids only", [{"source": Source.ROYALE_WAR_KILL, "points": 100}]),
    }


def report(match: str, mode: str, lines: list[dict]) -> dict:
    return {
        "version": 1,
        "match_id": MATCH + match,
        "guild_id": 1,
        "channel_id": 2,
        "mode": mode,
        "island": "",
        "rounds": 4,
        "players": lines,
    }


class Field:
    def __init__(self, world: h.World, built: dict):
        self.world = world
        self.built = built
        self.war: CrewWar | None = None
        self.next_player = 100

    async def run(self, name: str):
        self.war = self.built[name]
        cache.set(scoring._CACHE_KEY, (self.war, await scoring.rules_by_source(self.war)), 3600)

    async def sailor(self, crew: bool = True) -> int:
        self.next_player += 1
        player = await self.world.player(self.next_player)
        if crew:
            await CrewMembership.objects.acreate(player=player, crew=self.built["crew"])
        return self.next_player

    def line(self, n: int, **fields) -> dict:
        return {"discord_id": self.world.user(n).id, **fields}

    async def ledger(self, n: int) -> list[tuple[str, int]]:
        rows = CrewWarEntry.objects.filter(war=self.war, player__discord_id=self.world.user(n).id).order_by("pk")
        return [(row.source, row.points) async for row in rows]

    async def total(self, n: int) -> int:
        return sum(points for _, points in await self.ledger(n))


# -- the scenarios ------------------------------------------------------------------------------------------


async def the_names(f: Field):
    r.check(
        "the mode raises three events, and none for a chest or a bounty",
        MODE_EVENTS[HUNGRY_MODE],
        {"played": Event.HUNGRY_PLAYED, "win": Event.HUNGRY_WIN, "kills": Event.HUNGRY_KILL},
    )
    r.check(
        "each event is a deed a war can price",
        [scoring.EVENT_SOURCES.get(e) for e in (Event.HUNGRY_PLAYED, Event.HUNGRY_WIN, Event.HUNGRY_KILL)],
        [Source.HUNGRY_PLAYED, Source.HUNGRY_WIN, Source.HUNGRY_KILL],
    )
    labels = dict(Source.choices)
    r.check(
        "and the panel names them",
        [labels[s] for s in (Source.HUNGRY_PLAYED, Source.HUNGRY_WIN, Source.HUNGRY_KILL)],
        ["Played a Hungry Games", "Won a Hungry Games", "Killed someone in a Hungry Games"],
    )


async def a_game(f: Field):
    await f.run("priced")
    winner, killer, quiet, alone = await f.sailor(), await f.sailor(), await f.sailor(), await f.sailor(crew=False)
    stranger = 999_000_000_000_053
    body = validate(
        report(
            "hg-1",
            HUNGRY_MODE,
            [
                f.line(winner, place=1, winner=True, kills=2),
                f.line(killer, place=2, winner=False, kills=3),
                f.line(quiet, place=3, winner=False, kills=0),
                f.line(alone, place=4, winner=False, kills=1),
                {"discord_id": stranger, "place": 5, "winner": False, "kills": 0},
            ],
        )
    )
    row, created = await ingest(body)
    r.check("the game is written down as new", created, True)
    r.check("under its mode", row.mode, HUNGRY_MODE)
    r.check(
        "the winner: played, won, two kills",
        await f.ledger(winner),
        [(Source.HUNGRY_PLAYED, 3), (Source.HUNGRY_WIN, 20), (Source.HUNGRY_KILL, 4), (Source.HUNGRY_KILL, 4)],
    )
    r.check(
        "a tribute who killed three and lost",
        await f.ledger(killer),
        [(Source.HUNGRY_PLAYED, 3)] + [(Source.HUNGRY_KILL, 4)] * 3,
    )
    r.check("a tribute who only took part", await f.ledger(quiet), [(Source.HUNGRY_PLAYED, 3)])
    r.check("a tribute with no crew scores nothing", await f.ledger(alone), [])
    r.check("five reported, four known to the bot", (row.players_reported, row.players_known), (5, 4))
    r.check("the row says what the game gave", row.points_awarded, 31 + 15 + 3)

    again, created = await ingest(body)
    r.check("the same report a second time is a duplicate", created, False)
    r.check("and pays nothing again", await f.total(winner), 31)


async def chests_are_ignored(f: Field):
    await f.run("priced")
    n = await f.sailor()
    body = validate(
        report("hg-2", HUNGRY_MODE, [f.line(n, winner=False, kills=1, chests_opened=4, bounties_claimed=2)])
    )
    await ingest(body)
    r.check(
        "a chest or a bounty in a Hungry Games report raises nothing, and nothing breaks",
        await f.ledger(n),
        [(Source.HUNGRY_PLAYED, 3), (Source.HUNGRY_KILL, 4)],
    )


async def kept_apart(f: Field):
    await f.run("priced")
    royale, hungry = await f.sailor(), await f.sailor()
    await ingest(validate(report("rm-1", "normal", [f.line(royale, winner=True, kills=1, chests_opened=2)])))
    await ingest(validate(report("hg-3", HUNGRY_MODE, [f.line(hungry, winner=True, kills=1)])))
    r.check(
        "an ordinary Royale match is paid at the Royale prices",
        await f.ledger(royale),
        [(Source.ROYALE_PLAYED, 5), (Source.ROYALE_WIN, 50), (Source.ROYALE_KILL, 10)] + [(Source.ROYALE_CHEST, 2)] * 2,
    )
    r.check(
        "a Hungry Games at its own",
        await f.ledger(hungry),
        [(Source.HUNGRY_PLAYED, 3), (Source.HUNGRY_WIN, 20), (Source.HUNGRY_KILL, 4)],
    )


async def the_cap(f: Field):
    await f.run("capped")
    n = await f.sailor()
    for index in range(4):
        await ingest(validate(report(f"hg-cap-{index}", HUNGRY_MODE, [f.line(n, winner=True, kills=5)])))
    r.check(
        "four games with a cap of 6 a day: two are paid, and neither a win nor a kill without a rule",
        await f.ledger(n),
        [(Source.HUNGRY_PLAYED, 3)] * 2,
    )


async def no_rule_no_points(f: Field):
    """What happened in production: a war whose only Royale rules are about raids."""
    await f.run("raids only")
    n = await f.sailor()
    row, _ = await ingest(validate(report("rm-2", "normal", [f.line(n, winner=True, kills=4, chests_opened=1)])))
    r.check("an ordinary match in a war with rules for raids only scores nothing", await f.ledger(n), [])
    r.check(
        "it is written down all the same, at zero", (row.mode, row.players_known, row.points_awarded), ("normal", 1, 0)
    )
    row, _ = await ingest(validate(report("hg-4", HUNGRY_MODE, [f.line(n, winner=True, kills=4)])))
    r.check("and so is a Hungry Games", (await f.ledger(n), row.points_awarded), ([], 0))
    row, _ = await ingest(validate(report("xx-1", "something new", [f.line(n, winner=True, kills=4)])))
    r.check("a mode nobody knows still raises nothing", (await f.ledger(n), row.points_awarded), ([], 0))


async def bad_reports(f: Field):
    for label, lines in (
        ("a kill count that is not a number", [{"discord_id": 5, "kills": "3"}]),
        ("a negative kill count", [{"discord_id": 5, "kills": -1}]),
        ("no discord id", [{"kills": 1}]),
    ):
        try:
            validate(report("bad", HUNGRY_MODE, lines))
            refused = False
        except ReportError:
            refused = True
        r.check(f"refused: {label}", refused, True)


async def main(w: h.World):
    await h.sync_to_async(clean_up)()
    bus.subscribe(scoring.SUBSCRIBER, scoring.handle_event)
    try:
        field = Field(w, await h.sync_to_async(build)())
        await r.scenario("the names", the_names, field)
        await r.scenario("a Hungry Games, scored", a_game, field)
        await r.scenario("fields the mode has no deed for", chests_are_ignored, field)
        await r.scenario("a Royale match and a Hungry Games are priced apart", kept_apart, field)
        await r.scenario("the daily cap", the_cap, field)
        await r.scenario("a war with no rule for them", no_rule_no_points, field)
        await r.scenario("reports refused", bad_reports, field)
    finally:
        bus.unsubscribe(scoring.SUBSCRIBER)
        await h.sync_to_async(clean_up)()
    r.check(
        "nothing of the test is left: no war, no crew, no match",
        (
            await CrewWar.objects.filter(name__startswith=PREFIX).acount(),
            await Crew.objects.filter(name__startswith=PREFIX).acount(),
            await RoyaleMatch.objects.filter(match_id__startswith=MATCH).acount(),
        ),
        (0, 0, 0),
    )
    r.check("no callback raised along the way", [repr(e) for e in w.errors], [])


h.run(BLOCK, main)
r.finish()
