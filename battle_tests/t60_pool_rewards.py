"""
A pass reward that gives everything and draws one of its treasures from a pool.

Through `grant`, what claiming a tier calls, then through the command that makes up for the claims that gave
nothing. Everything lives on a pass this file creates and removes.
"""

import sys

sys.path.insert(0, "/work/battle_tests")
from datetime import timedelta  # noqa: E402
from io import StringIO  # noqa: E402

import harness as h  # noqa: E402
from django.core.management import call_command  # noqa: E402
from eventpass_app import rewards, wallet  # noqa: E402
from eventpass_app.models import (  # noqa: E402
    EventPass,
    PassTier,
    Reward,
    RewardGrant,
    RewardKind,
    RewardLine,
    RewardMode,
    Source,
)

from bd_models.models import BallGroup, BallInstance, BlacklistedID, groups  # noqa: E402

BLOCK = 60
r = h.Report("t60_pool_rewards")
PREFIX = "ZZTEST60 "
IDS = {name: h.ID_ROOT + BLOCK * 1000 + n for n, name in enumerate(("new", "old", "hand", "banned", "again"))}
POOL = ("Nami", "Usopp")


def clean_up():
    EventPass.objects.filter(name__startswith=PREFIX).delete()
    Reward.objects.filter(name__startswith=PREFIX).delete()
    for pk in BallGroup.objects.filter(name__startswith=PREFIX).values_list("pk", flat=True):
        groups.pop(pk, None)
    BallGroup.objects.filter(name__startswith=PREFIX).delete()
    BlacklistedID.objects.filter(discord_id__in=IDS.values()).delete()
    h.Player.objects.filter(discord_id__in=IDS.values()).delete()


def build():
    now = h.timezone.now()
    players = {name: h.Player.objects.create(discord_id=discord_id).pk for name, discord_id in IDS.items()}
    group = BallGroup.objects.create(name=PREFIX + "crew")
    group.countryballs.set([h.BALL[name] for name in POOL])
    group._ball_ids = frozenset(h.BALL[name] for name in POOL)
    groups[group.pk] = group
    event_pass = EventPass.objects.create(
        name=PREFIX + "pass",
        status=EventPass.Status.ACTIVE,
        starts_at=now - timedelta(days=1),
        ends_at=now + timedelta(days=1),
        currency_name="Snowflake",
    )
    reward = Reward.objects.create(name=PREFIX + "tier reward", mode=RewardMode.ALL)
    special = next(iter(h.SPECIAL.values()))
    RewardLine.objects.create(reward=reward, kind=RewardKind.TOKENS, amount=80, position=0)
    RewardLine.objects.create(reward=reward, ball_id=h.BALL["Franky"], special_id=special, position=1)
    RewardLine.objects.create(reward=reward, group=group, special_id=special, position=2)
    tier = PassTier.objects.create(event_pass=event_pass, name=PREFIX + "Drum", reward=reward)
    return players, event_pass, reward, tier, special


def cards(player_id: int) -> list[str]:
    found = BallInstance.objects.filter(player_id=player_id).select_related("ball")
    return sorted("pool" if card.ball.country in POOL else card.ball.country for card in found)


def run(*args) -> str:
    out = StringIO()
    call_command("give_missing_pool_rewards", "--event-pass", PREFIX + "pass", *args, stdout=out)
    return out.getvalue()


async def main(w: h.World):
    do = h.sync_to_async
    await do(clean_up)()
    try:
        players, event_pass, reward, tier, special = await do(build)()

        async def claim(name):
            return await rewards.grant(players[name], event_pass, reward, source=Source.TIER, source_id=tier.pk)

        r.section("claiming a tier")
        given = await claim("new")
        r.check("the named treasure and one of the pool", await do(cards)(players["new"]), ["Franky", "pool"])
        r.ok("the drawn treasure is named to the player", any(name in given.summary for name in POOL))
        r.ok("it has the special of the line", all(x.special_id == special for x in given.instances))
        r.check("a second click gives nothing", await claim("new"), None)
        bundle = await rewards.agive_bundle(players["again"], event_pass, reward)
        r.check("the advent calendar still gives one, not two", len(bundle.instances), 2)

        r.section("claims from before the fix")
        # what `_grant` wrote then: everything but the pool line
        real = rewards.pool_balls
        rewards.pool_balls = lambda line: []
        for name in ("old", "hand", "banned"):
            await claim(name)
        rewards.pool_balls = real
        await BlacklistedID.objects.acreate(discord_id=IDS["banned"], reason="test")
        r.check("the pool gave nothing", await do(cards)(players["old"]), ["Franky"])

        skip = ("--skip", str(IDS["hand"]))
        out = await do(run)(*skip)
        r.ok("dry run: one claim listed", "1 claim(s) of 1 player(s) incomplete, 2 left out" in out, out)
        r.check("dry run: nothing given", await do(cards)(players["old"]), ["Franky"])
        money = await wallet.abalance(players["old"], event_pass.pk)
        out = await do(run)("--apply", *skip)
        r.ok("applied: one line given", "1 reward line(s) given" in out, out)
        r.check("the missing treasure is there", await do(cards)(players["old"]), ["Franky", "pool"])
        r.check("the currency is not paid again", await wallet.abalance(players["old"], event_pass.pk), money)
        r.check("left out by hand", await do(cards)(players["hand"]), ["Franky"])
        r.check("blacklisted", await do(cards)(players["banned"]), ["Franky"])
        r.check("claimed after the fix: untouched", await do(cards)(players["new"]), ["Franky", "pool"])
        summary = (await RewardGrant.objects.aget(player_id=players["old"])).summary
        r.ok("the grant now says it", any(name in summary for name in POOL), summary)
        out = await do(run)("--apply", *skip)
        r.ok("run twice: nothing more", "0 reward line(s) given" in out, out)
        r.check("still one", await do(cards)(players["old"]), ["Franky", "pool"])
    finally:
        await do(clean_up)()


h.run(BLOCK, main)
r.finish()
