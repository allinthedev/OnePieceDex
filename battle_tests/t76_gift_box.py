"""
76. the gift box: the Christmas sleigh under a name staff choose, for any event.

Everything players read has to carry that name, and never the word "sleigh".
"""

import sys

sys.path.insert(0, "/work/battle_tests")
from datetime import timedelta  # noqa: E402

import harness as h  # noqa: E402
from sleigh_app.models import Sleigh, SleighCard  # noqa: E402
from sleigh_app.package import cog as box_cog  # noqa: E402

from bd_models.models import BallInstance, Special  # noqa: E402

BLOCK = 76
NAME = "ZZT76 fireworks crate"
r = h.Report("t76_gift_box")
said: list[str] = []


async def run(w, n: int, command, *args, **kwargs) -> str:
    click = h.FakeInteraction(w, w.user(n))
    await command.callback(box_cog.SleighCog(w.bot), click, *args, **kwargs)
    message = click.sent[-1]
    embeds = [
        " | ".join([e.title or "", e.description or "", *(f"{f.name}: {f.value}" for f in e.fields)])
        for e in getattr(message, "embeds", None) or []
    ]
    text = " | ".join([getattr(message, "content", None) or "", *embeds])
    said.append(text)
    return text


async def main(w: h.World):
    Cog = box_cog.SleighCog
    others = [pk async for pk in Sleigh.objects.filter(enabled=True).values_list("pk", flat=True)]
    await Sleigh.objects.filter(pk__in=others).aupdate(enabled=False)
    await Sleigh.objects.filter(name=NAME).adelete()

    async def staff(interaction, *perms):
        return True

    real, box_cog.is_staff = box_cog.is_staff, staff
    try:
        text = await run(w, 1, Cog.view)
        r.ok("with none set up", "no gift box" in text, text)
        now = h.timezone.now()
        special = await Special.objects.afirst()
        box = await Sleigh.objects.acreate(
            name=NAME,
            emoji="🎆",
            gift_name="rocket",
            special=special,
            opens_at=now - timedelta(hours=1),
            closes_at=now + timedelta(hours=1),
            goal=2,
            per_day=2,
            announce_to="none",
        )
        text = await run(w, 1, Cog.view)
        r.ok("the box under its own name", f"🎆 {NAME}" in text and "Still inside: 0 rockets" in text, text)
        for expected in ("0/2", "1/2"):
            r.ok(f"a bar at {expected}", expected in await run(w, 1, Cog.view), said[-1])
            card = await BallInstance.objects.aget(pk=await w.give(1, "Kaido"))
            text = await run(w, 1, Cog.give, card)
            r.ok("a card goes in", f"is in **{NAME}**" in text and special.name in text, text)
        text = await run(w, 1, Cog.view)
        r.ok("full", f"**{NAME} is full.**" in text and "From you: 2 rockets" in text, text)
        card = await BallInstance.objects.aget(pk=await w.give(1, "Kaido"))
        text = await run(w, 1, Cog.give, card)
        r.ok("not more than its share of the day", f"**{NAME}** takes 2 a day" in text, text)
        r.ok("the ranking", "2 rockets" in await run(w, 2, Cog.top), said[-1])
        text = await run(w, 2, Cog.admin_give, w.user(3), 1)
        r.ok("staff hand one out", "1 rocket:" in text, text)
        await run(w, 2, Cog.admin_give, w.user(3), 5)
        text = await run(w, 2, Cog.admin_give, w.user(3), 1)
        r.ok("empty", f"**{NAME}** is empty" in text, text)
        await Sleigh.objects.filter(pk=box.pk).aupdate(closes_at=now)
        text = await run(w, 1, Cog.give, card)
        r.ok("closed", f"**{NAME}** is closed" in text, text)
        box.gift_name, box.gift_plural_name = "wish", "wishes"
        r.check("a plural of its own", [box.gifts(1), box.gifts(1200)], ["1 wish", "1,200 wishes"])
        r.check("the word sleigh is never said", [text for text in said if "sleigh" in text.lower()], [])
        docs = [Cog.view, Cog.give, Cog.top, Cog.admin_give, Cog.admin_spawn]
        r.check("nor by the commands", [c.name for c in docs if "sleigh" in c.description.lower()], [])
    finally:
        box_cog.is_staff = real
        await SleighCard.objects.filter(sleigh__name=NAME).adelete()
        await Sleigh.objects.filter(name=NAME).adelete()
        await Sleigh.objects.filter(pk__in=others).aupdate(enabled=True)


h.run(BLOCK, main)
r.finish()
