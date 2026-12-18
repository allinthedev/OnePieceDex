"""
The daily berry streak past its seventh day, for a player and for a whole crew.

The bonus table of /daily runs over seven days and starts again; the quests ask for ten, seventeen or
twenty-three days in a row. The real command is played, its event handed to a quest engine of this file's own.
"""

import sys

sys.path.insert(0, "/work/battle_tests")
from datetime import timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import harness as h  # noqa: E402
from crew_app.models import Crew, CrewMembership  # noqa: E402
from currency_app.models import BerryTransaction, CurrencySettings  # noqa: E402
from django.core.exceptions import ValidationError  # noqa: E402
from eventpass_app.engine import EventPassEngine  # noqa: E402
from eventpass_app.models import CrewQuest, EventPass, PlayerQuest, Quest, QuestType  # noqa: E402

from ballsdex.packages.money import cog as money_cog  # noqa: E402
from bd_models.models import Player  # noqa: E402

BLOCK = 61
r = h.Report("t61_daily_streak")
PREFIX = "ZZTEST61 "
NAMES = ("steady", "late", "fresh", "best", "mate", "alone")
IDS = {name: h.ID_ROOT + BLOCK * 1000 + n for n, name in enumerate(NAMES)}


def clean_up():
    EventPass.objects.filter(name__startswith=PREFIX).delete()
    Crew.objects.filter(name__startswith=PREFIX).delete()
    Player.objects.filter(discord_id__in=IDS.values()).delete()


def past_claims(name: str, days: list[int], streak_day: int | None = None):
    """Daily claims made that many days ago, as the ledger and the old code left them: no total kept."""
    now = h.timezone.now()
    player = Player.objects.get(discord_id=IDS[name])
    for day in sorted(days, reverse=True):
        row = BerryTransaction.objects.create(
            player=player, amount=1, balance_after=1, reason=BerryTransaction.Reason.DAILY
        )
        BerryTransaction.objects.filter(pk=row.pk).update(created_at=now - timedelta(days=day, minutes=5))
    player.extra_data["daily_last_claim_at"] = (now - timedelta(days=min(days), minutes=5)).isoformat()
    player.extra_data["daily_streak_day"] = streak_day or (len(days) - 1) % 7 + 1
    player.save(update_fields=("extra_data",))


def build():
    now = h.timezone.now()
    for discord_id in IDS.values():
        Player.objects.create(discord_id=discord_id)
    crew = Crew.objects.create(name=PREFIX + "crew", enabled=False)
    for name in ("best", "mate"):
        CrewMembership.objects.create(player=Player.objects.get(discord_id=IDS[name]), crew=crew)
    event_pass = EventPass.objects.create(
        name=PREFIX + "pass",
        status=EventPass.Status.ACTIVE,
        starts_at=now - timedelta(days=1),
        ends_at=now + timedelta(days=1),
    )
    common = {"event_pass": event_pass, "type": QuestType.CURRENCY_STREAK, "target": 10}
    return crew, {
        "own": Quest.objects.create(name="ten days", **common),
        "crew": Quest.objects.create(name="ten days, crew", shared_with_crew=True, **common),
    }


def refusal(quest_type) -> str:
    quest = Quest(name="x", type=quest_type, shared_with_crew=True, event_pass=EventPass(name="x"))
    try:
        quest.clean()
    except ValidationError as error:
        return str(error)
    return ""


async def main(w: h.World):
    do = h.sync_to_async
    await do(clean_up)()
    real_bus = money_cog.bus
    try:
        crew, quests = await do(build)()
        grace = (await CurrencySettings.aload()).streak_grace_hours // 24
        tracker = EventPassEngine()
        tracker.configure(w.bot, None)
        tracker._loaded_at = float("-inf")
        mine = {quest.pk for quest in quests.values()}
        tracker._quests = [quest for quest in await tracker.active_quests() if quest.pk in mine]

        async def dispatch(player, event, context, channel_id=None):
            await tracker.handle_event(player.pk, event, context, None)

        money_cog.bus = SimpleNamespace(dispatch=dispatch)

        async def claim(name: str) -> str:
            interaction = h.FakeInteraction(w, h.FakeUser(IDS[name], name))
            await money_cog.Money.daily.callback(money_cog.Money(w.bot), interaction)
            return "\n".join(interaction.texts())

        async def progress(name: str, quest) -> tuple[int, bool]:
            row = await PlayerQuest.objects.filter(player__discord_id=IDS[name], quest=quest).afirst()
            return (row.progress, row.completed_at is not None) if row else (0, False)

        r.section("a player already past the seventh day")
        await do(past_claims)("steady", list(range(1, 10)))
        text = await claim("steady")
        r.ok("the bonus table still goes back to day 3 of 7", "3/7 days streak" in text, text)
        r.ok("and the real streak is shown", "(10 days in a row)" in text, text)
        r.check("ten days in a row: done", await progress("steady", quests["own"]), (10, True))
        player = await Player.objects.aget(discord_id=IDS["steady"])
        r.check("kept for the next claim", player.extra_data["daily_streak_total"], 10)

        r.section("a streak broken in the past")
        await do(past_claims)("late", [1, 2, 3, 3 + grace + 2, 3 + grace + 3, 3 + grace + 4], 3)
        await claim("late")
        r.check("only the days since the break", await progress("late", quests["own"]), (4, False))

        r.section("a first claim")
        text = await claim("fresh")
        r.ok("one day", "1/7 days streak" in text and "in a row" not in text, text)
        r.check("one", await progress("fresh", quests["own"]), (1, False))
        player = await Player.objects.aget(discord_id=IDS["fresh"])
        player.extra_data["daily_last_claim_at"] = (h.timezone.now() - timedelta(hours=25)).isoformat()
        player.extra_data.pop("berry_daily_cooldown")
        await player.asave(update_fields=("extra_data",))
        await claim("fresh")
        r.check("then two", await progress("fresh", quests["own"]), (2, False))

        r.section("counted for the whole crew")
        await do(past_claims)("mate", [1, 2, 3])
        await claim("mate")
        counter = await CrewQuest.objects.aget(crew=crew, quest=quests["crew"])
        r.check("the crew stands where its only claimer does", counter.progress, 4)
        await do(past_claims)("best", list(range(1, 11)))
        await claim("best")
        await counter.arefresh_from_db()
        r.check("then at its longest streak, nothing added up", counter.progress, 11)
        r.check("the one who did it has it", (await progress("best", quests["crew"]))[1], True)
        mate = await Player.objects.aget(discord_id=IDS["mate"])
        await tracker.sync_player(mate.pk)
        r.check("the others have it when they open the pass", (await progress("mate", quests["crew"]))[1], True)
        await do(past_claims)("alone", list(range(1, 12)))
        await claim("alone")
        r.check("no crew, no crew quest", await progress("alone", quests["crew"]), (0, False))

        r.section("the panel")
        r.check("a streak can be shared", await do(refusal)(QuestType.CURRENCY_STREAK), "")
        r.ok("different people cannot, and it says so", "never move" in await do(refusal)(QuestType.TRADE_PARTNERS))
    finally:
        money_cog.bus = real_bus
        await do(clean_up)()


h.run(BLOCK, main)
r.finish()
