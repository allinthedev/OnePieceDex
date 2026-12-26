"""
A boost scheduled ahead from the panel: nothing before its hour, everything at its hour, and nobody's purchase
swallowed by it.

The real admin pages through Django's test client, and the real loop of the shop cog against a spawner that
counts instead of sending.
"""

import sys

sys.path.insert(0, "/work/battle_tests")
from datetime import timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import harness as h  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.test import Client  # noqa: E402
from django.urls import reverse  # noqa: E402
from eventshop_app import boosts  # noqa: E402
from eventshop_app.models import ActiveBoost, Boost, BoostKind  # noqa: E402
from eventshop_app.package import cog as shop_cog  # noqa: E402

BLOCK = 69
r = h.Report("t69_scheduled_boosts")
PREFIX = "ZZTEST69 "
MAIN = 690_000
ADD = "admin:eventshop_app_activeboost_add"
CHANGE = "admin:eventshop_app_activeboost_change"


def clean_up():
    ActiveBoost.objects.filter(label__startswith=PREFIX).delete()
    Boost.objects.filter(name__startswith=PREFIX).delete()
    get_user_model().objects.filter(username=PREFIX.strip()).delete()


def when(at) -> dict[str, str]:
    return {"started_at_0": at.strftime("%Y-%m-%d"), "started_at_1": at.strftime("%H:%M:%S")}


def panel():
    """Schedule, move and refuse through the real pages."""
    user = get_user_model().objects.create_superuser(PREFIX.strip(), "", "x")
    client = Client(HTTP_HOST="localhost")
    client.force_login(user)
    now = h.timezone.now().replace(microsecond=0)
    midnight = now + timedelta(hours=6)

    rain = Boost.objects.create(name=PREFIX + "rain", kind=BoostKind.SPAWN_PARTY, spawns=60, duration_minutes=10)
    berries = Boost.objects.create(name=PREFIX + "berries", kind=BoostKind.BERRIES, magnitude=50, duration_minutes=60)
    off = Boost.objects.create(name=PREFIX + "off", kind=BoostKind.BERRIES, enabled=False)

    r.check("the page to schedule a boost opens", client.get(reverse(ADD)).status_code, 200)
    for boost in (rain, berries):
        page = client.post(reverse(ADD), {"boost": boost.pk, **when(midnight)})
        r.check(f"{boost.name}: scheduled", page.status_code, 302)
    page = client.post(reverse(ADD), {"boost": off.pk, **when(midnight)})
    r.check("a boost that is turned off is refused", page.status_code, 200)
    page = client.post(reverse(ADD), {"boost": "", **when(midnight)})
    r.check("no boost at all is refused", page.status_code, 200)

    run = ActiveBoost.objects.get(boost=rain)
    r.check("the rain starts at midnight", run.started_at, midnight)
    r.check("the rain carries its spawns", run.spawns_left, 60)
    r.ok("the rain has time for all of them", run.ends_at - run.started_at >= timedelta(seconds=30 * 60))
    run = ActiveBoost.objects.get(boost=berries)
    r.check("the berries are copied from the boost", (run.kind, run.magnitude), ("berries", 50))
    r.check("and run for an hour", run.ends_at - run.started_at, timedelta(hours=1))

    r.check("the list opens", client.get(reverse("admin:eventshop_app_activeboost_changelist")).status_code, 200)
    url = reverse(CHANGE, args=(run.pk,))
    r.check("its page opens", client.get(url).status_code, 200)
    ends = {"ends_at_0": run.ends_at.strftime("%Y-%m-%d"), "ends_at_1": run.ends_at.strftime("%H:%M:%S")}
    data = {"label": run.label, "spawns_left": 0, "channel_id": "", "announced_at_0": "", "announced_at_1": ""}
    page = client.post(url, data | ends | when(midnight + timedelta(hours=1)))
    r.check("its start can be moved", page.status_code, 302)
    run.refresh_from_db()
    r.check("the start moved", run.started_at, midnight + timedelta(hours=1))
    r.check("and the end with it", run.ends_at - run.started_at, timedelta(hours=1))

    client.post(reverse(ADD), {"boost": berries.pk, **when(now - timedelta(days=1))})
    late = ActiveBoost.objects.filter(boost=berries).order_by("started_at").first()
    r.ok("a time gone by starts now", late.is_live() and late.started_at >= now)
    r.check("for its whole length", late.ends_at - late.started_at, timedelta(hours=1))
    page = client.get(reverse(CHANGE, args=(late.pk,)))
    r.ok("a running boost no longer offers its start", b'name="started_at_0"' not in page.content)
    late.delete()
    return rain, berries


async def main(w: h.World):
    await h.sync_to_async(clean_up)()
    spawned = []

    class Ball:
        async def spawn(self, channel):
            spawned.append(channel)

    async def get_random(bot, guild_id=None):
        return Ball()

    said = []

    async def send(**kwargs):
        said.append(kwargs["embed"].title)

    channel = SimpleNamespace(id=1, guild=SimpleNamespace(id=MAIN), send=send)

    async def spawn_channel(bot, channel_id=None):
        return channel

    spawner = SimpleNamespace(countryball_cls=SimpleNamespace(get_random=get_random))
    cog = shop_cog.EventShopCog(SimpleNamespace(get_cog=lambda name: spawner))
    kept = shop_cog.main_spawn_channel, boosts.settings.main_server_id
    shop_cog.main_spawn_channel, boosts.settings.main_server_id = spawn_channel, MAIN
    tick = shop_cog.EventShopCog.tick.coro
    try:
        rain, berries = await h.sync_to_async(panel)()
        ours = ActiveBoost.objects.filter(label__startswith=PREFIX)

        await tick(cog)
        r.check("before the hour, nothing spawns", len(spawned), 0)
        r.ok("nothing of ours is announced", not any(PREFIX in title for title in said))
        r.check("and berries pay as usual", boosts.current(MAIN).berry_factor, 1.0)

        bought = await h.sync_to_async(boosts.buy_or_extend)(berries, None, label=PREFIX + "bought")
        r.ok("a boost bought meanwhile starts at once", bought.is_live())
        r.check("and leaves the scheduled one alone", await ours.filter(boost=berries).acount(), 2)
        again = await h.sync_to_async(boosts.buy_or_extend)(berries, None)
        r.check("buying it again extends the one running", again.pk, bought.pk)
        await bought.adelete()

        # the hour comes
        now = h.timezone.now()
        await ours.aupdate(started_at=now - timedelta(seconds=1), ends_at=now + timedelta(hours=1))
        await tick(cog)
        r.check("at the hour, the first treasure spawns", len(spawned), 1)
        r.check("both boosts are announced", sum(PREFIX in title for title in said), 2)
        r.check("and berries pay half as much again", boosts.current(MAIN).berry_factor, 1.5)
        r.check("only on the main server", boosts.current(MAIN + 1).berry_factor, 1.0)
        await tick(cog)
        r.check("one more per tick", len(spawned), 2)
        r.check("and nothing is announced twice", sum(PREFIX in title for title in said), 2)
        for _ in range(60):
            await tick(cog)
        r.check("the rain stops at its count", len(spawned), 60)
    finally:
        shop_cog.main_spawn_channel, boosts.settings.main_server_id = kept
        await h.sync_to_async(clean_up)()
        await boosts.refresh()


h.run(BLOCK, main)
r.finish()
