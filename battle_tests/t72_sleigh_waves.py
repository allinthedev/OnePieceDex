"""
The waves of the sleigh: a card every ten seconds, and a restart in the middle that neither starts the wave
again nor sends a card twice.

The real loop body of the sleigh cog, against a spawner that counts instead of sending.
"""

import sys

sys.path.insert(0, "/work/battle_tests")
from datetime import timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import harness as h  # noqa: E402
from asgiref.sync import async_to_sync  # noqa: E402
from sleigh_app.models import Sleigh, SleighCard, SleighWave  # noqa: E402
from sleigh_app.package import cog as sleigh_cog  # noqa: E402

from bd_models.models import Ball, Special  # noqa: E402

r = h.Report("t72_sleigh_waves")
NAME = "ZZTEST72"
CARDS = 6
spawned: list[int] = []
announced: list[str] = []


class FakeBall:
    def __init__(self, bot, model):
        self.model = model

    async def spawn(self, channel):
        spawned.append(self.atk_bonus)
        return True


class FakeChannel:
    async def send(self, embed):
        announced.append(embed.title)


async def fake_channel(bot, channel_id):
    return FakeChannel()


def new_cog():
    """What a restart leaves: a brand new cog, that knows only what the database says."""
    spawner = SimpleNamespace(countryball_cls=FakeBall)
    return sleigh_cog.SleighCog(SimpleNamespace(get_cog=lambda name: spawner))


async def ticks(cog, count):
    for _ in range(count):
        await cog.plan_waves()
        await cog.run_waves()


def main():
    now = h.timezone.now()
    special = Special.objects.first() or Special.objects.create(name=NAME, rarity=0)
    ball = Ball.objects.first()
    sleigh = Sleigh.objects.create(
        name=NAME,
        special=special,
        opens_at=now - timedelta(days=2),
        closes_at=now - timedelta(days=1),
        empty_at=now - timedelta(minutes=1),
        wave_count=1,
    )
    # the attack bonus numbers the cards, so a card sent twice shows
    for number in range(CARDS):
        SleighCard.objects.create(sleigh=sleigh, ball=ball, rarity=1, attack_bonus=number)

    r.check("the loop turns every ten seconds", sleigh_cog.SleighCog.tick.seconds, 10)
    async_to_sync(ticks)(new_cog(), 2)
    r.check("one card per turn", len(spawned), 2)
    async_to_sync(ticks)(new_cog(), 1)
    r.check("after a restart the wave carries on", len(spawned), 3)
    r.check("the count is in the database", SleighWave.objects.get(sleigh=sleigh).sent, 3)
    async_to_sync(ticks)(new_cog(), 10)
    r.check("every card went out once, none twice", sorted(spawned), list(range(CARDS)))
    r.check("the wave was announced once", len(announced), 1)


sleigh_cog.main_spawn_channel = fake_channel
others = list(Sleigh.objects.filter(empty_at__isnull=False).values_list("pk", "empty_at"))
Sleigh.objects.filter(name=NAME).delete()
try:
    if others or SleighWave.objects.exists():
        raise SystemExit("another sleigh is emptying in the scratch database: this test would send its cards")
    main()
finally:
    Sleigh.objects.filter(name=NAME).delete()
    Special.objects.filter(name=NAME).delete()
r.finish()
