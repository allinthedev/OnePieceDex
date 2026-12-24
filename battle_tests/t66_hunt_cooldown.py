"""
The head start of a hunt: whoever claimed a stone in the previous hunt waits when the next one opens.

The real cog is played: `/hunt`, a stone opened, its hand-in button, and `HuntCog.claim`, which is what a
confirmed hand-in calls. Time is moved by moving the hunts' own dates, which is all the rule reads.
"""

import sys

sys.path.insert(0, "/work/battle_tests")
from datetime import timedelta  # noqa: E402

import harness as h  # noqa: E402
from crew_app.models import Crew, CrewMembership  # noqa: E402
from django.contrib import admin  # noqa: E402
from django.core.exceptions import ValidationError  # noqa: E402
from hunt_app import headstart  # noqa: E402
from hunt_app.admin import HuntAdmin  # noqa: E402
from hunt_app.models import Hunt, Poneglyph, PoneglyphClaim, PoneglyphRequirement  # noqa: E402
from hunt_app.package import cog as hunt_cog  # noqa: E402

from bd_models.models import Ball, BallInstance, Player  # noqa: E402

BLOCK = 66
r = h.Report("t66_hunt_cooldown")
PREFIX = "ZZTEST66 "
# the players, by the number the harness knows them under
VETERAN, NEWCOMER, OLD_TIMER, MATE = 1, 2, 3, 4
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
do = h.sync_to_async


def clean_up():
    Hunt.objects.filter(name__startswith=PREFIX).delete()
    Crew.objects.filter(name__startswith=PREFIX).delete()


def stamp(moment) -> str:
    """A moment the way Discord is asked to count it down."""
    return f"<t:{int(moment.timestamp())}:R>"


def make_hunt(name: str, started: timedelta, lasts: timedelta | None, consume: bool = False, **settings) -> Hunt:
    """A hunt that started that long ago, with one stone asking for one copy of the first treasure."""
    now = h.timezone.now()
    hunt = Hunt.objects.create(
        name=PREFIX + name,
        starts_at=now - started,
        ends_at=None if lasts is None else now - started + lasts,
        announce_to="none",
        **settings,
    )
    stone = Poneglyph.objects.create(hunt=hunt, name="stone")
    PoneglyphRequirement.objects.create(poneglyph=stone, ball=Ball.objects.order_by("pk").first(), consume=consume)
    return hunt


def restart(hunt: Hunt, started: timedelta, lasts: timedelta | None = None):
    """Move a hunt in time: it started that long ago, and keeps its length unless told another."""
    now = h.timezone.now()
    if lasts is None and hunt.ends_at is not None:
        lasts = hunt.ends_at - hunt.starts_at
    hunt.starts_at = now - started
    hunt.ends_at = None if lasts is None else hunt.starts_at + lasts
    hunt.save(update_fields=("starts_at", "ends_at"))


def past_claim(hunt: Hunt, player: Player, ago: timedelta, crew: Crew | None = None):
    """A stone this player took in that hunt, that long ago."""
    claim = PoneglyphClaim.objects.create(poneglyph=hunt.poneglyphs.get(), player=player, crew=crew)
    PoneglyphClaim.objects.filter(pk=claim.pk).update(claimed_at=h.timezone.now() - ago)


def give_card(player: Player) -> BallInstance:
    return BallInstance.objects.create(
        player=player, ball=Ball.objects.order_by("pk").first(), attack_bonus=0, health_bonus=0
    )


def holds(hunt: Hunt, player: Player) -> int:
    return PoneglyphClaim.objects.filter(poneglyph__hunt=hunt, player=player).count()


def cards_left(player: Player) -> int:
    return BallInstance.objects.filter(player=player, deleted=False).count()


def panel_fields() -> list[str]:
    return [field for _, options in HuntAdmin.fieldsets for field in options["fields"]]


def validation_error(hunt: Hunt) -> str:
    try:
        hunt.clean_fields(exclude=["name"])
    except ValidationError as error:
        return str(error)
    return ""


async def main(w: h.World):
    await do(clean_up)()
    cog = hunt_cog.HuntCog(w.bot)
    players = {}
    for n in (VETERAN, NEWCOMER, OLD_TIMER, MATE):
        players[n] = await Player.objects.acreate(discord_id=w.user(n).id)

    async def claim(n: int, hunt: Hunt) -> tuple[bool, str]:
        """A confirmed hand-in of the hunt's one stone, the bot's own pick of copies agreed to."""
        stone = await hunt.poneglyphs.aget()
        try:
            lines = await do(hunt_cog.handin.lines_of)(stone, players[n])
        except hunt_cog.handin.Refused as refusal:
            return False, str(refusal)
        picks = {line.requirement.pk: list(line.chosen) for line in lines}
        return await cog.claim(hunt, stone, players[n], None, h.GUILD_ID, picks)

    async def open_stone(n: int, hunt: Hunt) -> hunt_cog.PoneglyphView:
        stone = await hunt.poneglyphs.aget()
        return await hunt_cog.PoneglyphView(cog, hunt, stone, players[n], None).load()

    async def a_previous_claimer_waits():
        await do(clean_up)()
        oldest = await do(make_hunt)("oldest", 20 * DAY, 5 * DAY)
        before = await do(make_hunt)("before", 10 * DAY, 5 * DAY)
        await do(past_claim)(oldest, players[OLD_TIMER], 18 * DAY)
        await do(past_claim)(before, players[VETERAN], 8 * DAY)
        hunt = await do(make_hunt)("now", HOUR, 6 * DAY, consume=True)
        for n in (VETERAN, NEWCOMER, OLD_TIMER):
            await do(give_card)(players[n])
        until = hunt.starts_at + 24 * HOUR

        r.check("a new hunt asks for 24 hours", hunt.previous_claimers_wait_hours, 24)
        r.check("and 30% when it is short", hunt.short_hunt_wait_percent, 30)
        r.check("the wait ends 24 hours after the start", await do(headstart.wait_ends_at)(hunt), until)
        r.check("the hunt before is the one that began last", (await do(headstart.previous_hunt)(hunt)).pk, before.pk)

        # everything short of claiming stays as it was
        interaction = h.FakeInteraction(w, w.user(VETERAN))
        await hunt_cog.HuntCog.hunt.callback(cog, interaction, hunt.name)
        public = interaction.first
        r.ok("the veteran still reads the hunt", hunt.name in public and "stone" in public, public)
        r.ok("which says nothing of who is waiting", "head start" not in public.lower(), public)
        view = await open_stone(VETERAN, hunt)
        own = "\n".join(f"{field.name}\n{field.value}" for field in view.embed().fields)
        r.ok("and still sees what the stone asks for", "Bring these" in own and "1/1" in own, own)
        r.ok("their own view of the stone says until when they wait", stamp(until) in own, own)
        r.check("the hand-in button is not taken away", view.hand_in.disabled, False)

        click = h.FakeInteraction(w, w.user(VETERAN))
        await view.hand_in.callback(click)
        r.ok("pressing it is refused with the reason", before.name in click.first, click.first)
        r.ok("and the moment the wait ends, counted down", stamp(until) in click.first, click.first)
        r.check("in private", click.sent[0].ephemeral, True)
        r.check("without asking which copies go", click.sent[0].view, None)

        claimed, said = await claim(VETERAN, hunt)
        r.check("a hand-in that got past the button is refused too", claimed, False)
        r.ok("with the same words", stamp(until) in said and before.name in said, said)
        r.check("no claim is written", await do(holds)(hunt, players[VETERAN]), 0)
        r.check("and no card is consumed", await do(cards_left)(players[VETERAN]), 1)

        view = await open_stone(NEWCOMER, hunt)
        own = "\n".join(f"{field.name}\n{field.value}" for field in view.embed().fields)
        r.ok("a newcomer is told nothing about waiting", "Head start" not in own, own)
        claimed, said = await claim(NEWCOMER, hunt)
        r.ok("and claims at once", claimed, said)
        r.check("their card went with the set", await do(cards_left)(players[NEWCOMER]), 0)
        claimed, said = await claim(OLD_TIMER, hunt)
        r.ok("so does someone whose last claim was two hunts ago", claimed, said)

        await do(restart)(hunt, 23 * HOUR + 59 * timedelta(minutes=1))
        r.check("a minute before the end the veteran still waits", (await claim(VETERAN, hunt))[0], False)
        await do(restart)(hunt, 24 * HOUR + timedelta(minutes=1))
        claimed, said = await claim(VETERAN, hunt)
        r.ok("once the wait is over the veteran claims", claimed, said)
        r.check("the claim is written", await do(holds)(hunt, players[VETERAN]), 1)
        r.check("and the card consumed", await do(cards_left)(players[VETERAN]), 0)
        view = await open_stone(MATE, hunt)
        r.check("nobody is marked as waiting any more", view.waiting, None)

    async def a_short_hunt_uses_its_percentage():
        await do(clean_up)()
        before = await do(make_hunt)("before", 10 * DAY, 5 * DAY)
        await do(past_claim)(before, players[VETERAN], 8 * DAY)
        hunt = await do(make_hunt)("short", 2 * HOUR, 10 * HOUR)
        for n in (VETERAN, NEWCOMER):
            await do(give_card)(players[n])
        until = hunt.starts_at + 3 * HOUR

        r.check("30% of a 10-hour hunt is 3 hours", headstart.wait_of(hunt), 3 * HOUR)
        claimed, said = await claim(VETERAN, hunt)
        r.check("two hours in, the veteran waits", claimed, False)
        r.ok("and is told the 3-hour mark, not the 24-hour one", stamp(until) in said, said)
        r.ok("the newcomer does not", (await claim(NEWCOMER, hunt))[0])
        await do(restart)(hunt, 3 * HOUR + timedelta(minutes=1))
        claimed, said = await claim(VETERAN, hunt)
        r.ok("past three hours the veteran claims", claimed, said)

        hunt.short_hunt_wait_percent = 50
        r.check("the percentage is the panel's", headstart.wait_of(hunt), 5 * HOUR)
        day_long = Hunt(starts_at=hunt.starts_at, ends_at=hunt.starts_at + 24 * HOUR)
        r.check("a hunt of exactly 24 hours is short too", headstart.wait_of(day_long), 7.2 * HOUR)
        longer = Hunt(starts_at=hunt.starts_at, ends_at=hunt.starts_at + 25 * HOUR)
        r.check("one of 25 hours waits the full 24", headstart.wait_of(longer), 24 * HOUR)
        two_days = Hunt(starts_at=hunt.starts_at, ends_at=hunt.starts_at + 30 * HOUR, previous_claimers_wait_hours=48)
        r.check("short is measured against the hours set", headstart.wait_of(two_days), 9 * HOUR)

    async def the_rule_switched_off():
        await do(clean_up)()
        before = await do(make_hunt)("before", 10 * DAY, 5 * DAY)
        await do(past_claim)(before, players[VETERAN], 8 * DAY)
        hunt = await do(make_hunt)("open to all", HOUR, 6 * DAY, previous_claimers_wait_hours=0)
        await do(give_card)(players[VETERAN])
        r.check("0 hours is no wait at all", headstart.wait_of(hunt), None)
        view = await open_stone(VETERAN, hunt)
        r.check("the veteran is not marked as waiting", view.waiting, None)
        claimed, said = await claim(VETERAN, hunt)
        r.ok("and claims an hour in", claimed, said)

    async def no_hunt_before():
        await do(clean_up)()
        # created first, so it has the lower id, but it starts after the other: dates decide
        later = await do(make_hunt)("later", 2 * HOUR, 6 * DAY, previous_claimers_wait_hours=0)
        hunt = await do(make_hunt)("first", 3 * HOUR, 6 * DAY)
        await do(past_claim)(later, players[VETERAN], HOUR)
        await do(give_card)(players[VETERAN])
        foreign = await Hunt.objects.exclude(name__startswith=PREFIX).filter(poneglyphs__claims__isnull=False).aexists()
        if foreign:
            r.note("hunts of somebody else were claimed in on this database: not asking that there is none before")
        else:
            r.check("no hunt came before", await do(headstart.previous_hunt)(hunt), None)
        r.check(
            "a claim in a hunt that started later earns no wait",
            await do(headstart.held_back)(hunt, players[VETERAN]),
            None,
        )
        claimed, said = await claim(VETERAN, hunt)
        r.ok("the veteran claims in the first hunt", claimed, said)
        # older than anything a database can hold, whoever else has hunts in it
        ancient = await do(make_hunt)("ancient", 9000 * DAY, None)
        r.check("the very first hunt has none before it", await do(headstart.previous_hunt)(ancient), None)

        await do(clean_up)()
        before = await do(make_hunt)("before", 10 * DAY, 5 * DAY)
        await do(past_claim)(before, players[VETERAN], 8 * DAY)
        undated = await do(make_hunt)("undated", HOUR, None)
        await Hunt.objects.filter(pk=undated.pk).aupdate(starts_at=None)
        await undated.arefresh_from_db()
        r.check(
            "a hunt with no start date holds nobody back",
            await do(headstart.held_back)(undated, players[VETERAN]),
            None,
        )
        claimed, said = await claim(VETERAN, undated)
        r.ok("the veteran claims in it", claimed, said)

    async def who_counts_as_a_previous_claimer():
        await do(clean_up)()
        crew = await Crew.objects.acreate(name=PREFIX + "crew", enabled=False)
        for n in (VETERAN, MATE):
            await CrewMembership.objects.acreate(player=players[n], crew=crew)
        await do(make_hunt)("nobody claimed", 4 * DAY, DAY)
        before = await do(make_hunt)("crew race", 10 * DAY, 20 * DAY, mode=Hunt.Mode.CREW)
        await do(past_claim)(before, players[VETERAN], 8 * DAY, crew)
        hunt = await do(make_hunt)("now", HOUR, 6 * DAY)
        r.check("a hunt nobody claimed in is passed over", (await do(headstart.previous_hunt)(hunt)).pk, before.pk)
        r.ok("the member who handed the set in waits", await do(headstart.held_back)(hunt, players[VETERAN]))
        r.check("the crewmate who did not is free", await do(headstart.held_back)(hunt, players[MATE]), None)
        # the hunt before is still running, and the newcomer takes a stone in it after this one started
        await do(past_claim)(before, players[NEWCOMER], timedelta(minutes=10))
        r.check(
            "a claim made after this hunt started earns no wait",
            await do(headstart.held_back)(hunt, players[NEWCOMER]),
            None,
        )
        await CrewMembership.objects.filter(crew=crew).adelete()

    async def the_panel():
        await do(clean_up)()
        fields = await do(panel_fields)()
        r.ok("the hours are in the hunt's form", "previous_claimers_wait_hours" in fields, fields)
        r.ok("and the percentage", "short_hunt_wait_percent" in fields, fields)
        panel = HuntAdmin(Hunt, admin.site)
        before = await do(make_hunt)("before", 10 * DAY, 5 * DAY)
        await do(past_claim)(before, players[VETERAN], 8 * DAY)
        await do(past_claim)(before, players[MATE], 8 * DAY)
        hunt = await do(make_hunt)("now", HOUR, 6 * DAY)
        said = await do(panel.head_start_preview)(hunt)
        r.ok("the form says who waits", f"2 player(s) who claimed a stone in {before.name}" in said, said)
        r.ok("and until when", f"{hunt.starts_at + DAY:%d %b %Y, %H:%M} UTC" in said, said)
        hunt.previous_claimers_wait_hours = 0
        r.ok("or that the rule is off", (await do(panel.head_start_preview)(hunt)).startswith("Off"))
        r.check("0 hours is accepted", await do(validation_error)(hunt), "")
        hunt.short_hunt_wait_percent = 0
        r.ok("0% is not: that is what 0 hours is for", "short_hunt_wait_percent" in await do(validation_error)(hunt))
        hunt.short_hunt_wait_percent = 101
        r.ok("nor more than the whole hunt", "short_hunt_wait_percent" in await do(validation_error)(hunt))

    try:
        await r.scenario("a previous claimer is refused, then accepted", a_previous_claimer_waits)
        await r.scenario("a short hunt uses its percentage", a_short_hunt_uses_its_percentage)
        await r.scenario("the rule switched off", the_rule_switched_off)
        await r.scenario("a first hunt, and a hunt without a start date", no_hunt_before)
        await r.scenario("who counts as a previous claimer", who_counts_as_a_previous_claimer)
        await r.scenario("the panel", the_panel)
    finally:
        await do(clean_up)()


h.run(BLOCK, main)
r.finish()
