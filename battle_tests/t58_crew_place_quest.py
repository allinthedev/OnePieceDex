"""
The pass quest on the war ranking: the place of the player, or of the crew they fly for.

Driven through `EventPassEngine.sync_player`, what opening the pass calls, with wars, crews and a pass this
file creates and removes. The war is saved switched off and handed to the engine in place of the running one.
"""

import sys

sys.path.insert(0, "/work/battle_tests")
from datetime import timedelta  # noqa: E402

import harness as h  # noqa: E402
from crew_app import scoring  # noqa: E402
from crew_app.models import Crew, CrewMembership, CrewWar, CrewWarEntry, CrewWarRule  # noqa: E402
from eventpass_app.engine import EventPassEngine  # noqa: E402
from eventpass_app.models import EventPass, PlayerQuest, Quest, QuestType  # noqa: E402
from eventpass_app.types import goal_text  # noqa: E402

BLOCK = 58
r = h.Report("t58_crew_place_quest")
PREFIX = "ZZTEST58 "
IDS = {name: h.ID_ROOT + BLOCK * 1000 + n for n, name in enumerate(("ace", "ben", "cal", "dee", "eve", "fox", "gus"))}

# crew -> {member: points}. Alpha leads although ben never scored; delta is fourth; gus flies no flag
CREWS = {
    "alpha": {"ace": 500, "ben": 0},
    "beta": {"cal": 400},
    "gamma": {"dee": 300},
    "delta": {"eve": 200},
    "idle": {"fox": 0},
}


def clean_up():
    CrewWar.objects.filter(name__startswith=PREFIX).delete()
    EventPass.objects.filter(name__startswith=PREFIX).delete()
    Crew.objects.filter(name__startswith=PREFIX).delete()
    h.Player.objects.filter(discord_id__in=IDS.values()).delete()


def build():
    now = h.timezone.now()
    players = {name: h.Player.objects.create(discord_id=discord_id).pk for name, discord_id in IDS.items()}
    war = CrewWar.objects.create(name=PREFIX + "war", enabled=False, reset_crews=False)
    crews = {}
    for name, members in CREWS.items():
        crews[name] = Crew.objects.create(name=PREFIX + name, enabled=False)
        for member, points in members.items():
            CrewMembership.objects.create(player_id=players[member], crew=crews[name])
            if points:
                CrewWarEntry.objects.create(
                    war=war,
                    crew=crews[name],
                    player_id=players[member],
                    source=CrewWarRule.Source.MANUAL,
                    points=points,
                )
    event_pass = EventPass.objects.create(
        name=PREFIX + "pass",
        status=EventPass.Status.ACTIVE,
        starts_at=now - timedelta(days=1),
        ends_at=now + timedelta(days=1),
    )
    common = {"event_pass": event_pass, "type": QuestType.CREW_RANK, "max_place": 3}
    quests = {
        "crew": Quest.objects.create(name="crew place", for_crew=True, **common),
        "player": Quest.objects.create(name="player place", **common),
    }
    return players, crews, war, quests


def done(quest) -> list[str]:
    names = {discord_id: name for name, discord_id in IDS.items()}
    rows = PlayerQuest.objects.filter(quest=quest, completed_at__isnull=False)
    return sorted(names[x] for x in rows.values_list("player__discord_id", flat=True))


async def main(w: h.World):
    await h.sync_to_async(clean_up)()
    real = scoring.live_war
    try:
        players, crews, war, quests = await h.sync_to_async(build)()
        live = [None]

        async def live_war():
            return live[0]

        scoring.live_war = live_war
        tracker = EventPassEngine()
        tracker.configure(w.bot, None)
        # the cache ages on the uptime of the machine: right after a boot, 0 would still look fresh
        tracker._loaded_at = float("-inf")
        mine = {quest.pk for quest in quests.values()}
        # only this file's quests: whatever else the scratch database has open is left alone
        everything = await tracker.active_quests()
        tracker._quests = [quest for quest in everything if quest.pk in mine]
        r.check("both quests are active", len(tracker._quests), 2)

        async def open_passes():
            for player_id in players.values():
                await tracker.sync_player(player_id)

        r.section("no war running")
        await open_passes()
        r.check("nobody has the crew quest", await h.sync_to_async(done)(quests["crew"]), [])

        r.section("the war is running")
        live[0] = (war, {})
        await open_passes()
        r.check(
            "every member of the first three crews, scorer or not",
            await h.sync_to_async(done)(quests["crew"]),
            ["ace", "ben", "cal", "dee"],
        )
        r.check(
            "without the option, still the first three players",
            await h.sync_to_async(done)(quests["player"]),
            ["ace", "cal", "dee"],
        )

        r.section("a tie for third")
        await CrewWarEntry.objects.acreate(
            war=war, crew=crews["delta"], player_id=players["eve"], source=CrewWarRule.Source.MANUAL, points=100
        )
        await open_passes()
        r.check(
            "the crew level with the third has it too",
            await h.sync_to_async(done)(quests["crew"]),
            ["ace", "ben", "cal", "dee", "eve"],
        )

        r.section("what the player reads")
        r.check("crew", goal_text(quests["crew"]), "Be in a crew in the top 3 of the running crew war.")
        r.check("player", goal_text(quests["player"]), "Be in the top 3 of the running crew war's contributors.")
    finally:
        scoring.live_war = real
        await h.sync_to_async(clean_up)()


h.run(BLOCK, main)
r.finish()
