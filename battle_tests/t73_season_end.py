"""
73. around a season: the passives of the Phoenix and the Yami Yami in a real fight, blacklisted players out of
the ranking, the rewards given once at the end of a season, and the countdown to the next one.

Seasons made here are named `ZZTEST t73` and deleted before and after, like the war and the blacklist entries.
Their dates sit in 2003 whenever records are counted, so that no other battle of the database is in them.
"""

import sys
import threading
from datetime import datetime, timedelta
from datetime import timezone as tz
from types import SimpleNamespace

sys.path.insert(0, "/work/battle_tests")
import harness as h  # noqa: E402
from battle_app.battle_ext import info, season_desk, standings  # noqa: E402
from crew_app.models import Crew, CrewMembership, CrewWar, CrewWarEntry  # noqa: E402
from discord.ext import commands  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.core.exceptions import ValidationError  # noqa: E402
from django.db import connection  # noqa: E402
from django.test import Client  # noqa: E402
from django.urls import reverse  # noqa: E402

from bd_models.models import BlacklistedID  # noqa: E402

BLOCK = 73
r = h.Report("t73_season_end")
bm, engine, sync = h.bm, h.engine, h.sync_to_async
PREFIX = "ZZTEST t73 "
START = datetime(2003, 3, 1, tzinfo=tz.utc)
END = START + timedelta(days=30)
PHOENIX, YAMI, GORO = "Tori Tori:Phoenix", "Yami Yami no Mi (Dark Dark)", "Goro Goro no Mi (Thunder Thunder)"


def clear_rows(base: int):
    bm.BattleSeason.objects.filter(name__startswith=PREFIX).delete()
    CrewWar.objects.filter(name__startswith=PREFIX).delete()
    Crew.objects.filter(name__startswith=PREFIX).delete()
    BlacklistedID.objects.filter(discord_id__gte=base, discord_id__lt=base + 1000).delete()


async def clear(w: h.World):
    await w.close_everything()
    w.restore_settings()
    h.script_random()
    await sync(clear_rows)(w.base)
    mine = {"player1__discord_id__gte": w.base, "player1__discord_id__lt": w.base + 1000}
    await bm.BattleRecord.objects.filter(**mine).adelete()
    await h.BallInstance.objects.filter(player__discord_id__gte=w.base, player__discord_id__lt=w.base + 1000).adelete()


async def season(name: str, start=START, end=END, **more) -> bm.BattleSeason:
    return await bm.BattleSeason.objects.acreate(name=PREFIX + name, starts_at=start, ends_at=end, **more)


async def won(w: h.World, winner: int, loser: int, times: int, at: datetime = START + timedelta(days=1)):
    first, second = await w.player(winner), await w.player(loser)
    for _ in range(times):
        record = await bm.BattleRecord.objects.acreate(player1=first, player2=second, winner=first)
        await bm.BattleRecord.objects.filter(pk=record.pk).aupdate(created_at=at)


async def ranked(w: h.World, of) -> list[tuple[int, int, int]]:
    """The ranking of a season as (tester, wins, losses)."""
    ids = {p.pk: p.discord_id - w.base async for p in h.Player.objects.filter(discord_id__gte=w.base)}
    return [(ids[row.player_id], row.wins, row.losses) for row in await standings.aranking(of)]


async def table(w: h.World):
    """Testers 1 to 5 with 5, 4, 3, 2 and 1 wins, all against tester 9."""
    for n in range(1, 6):
        await w.player(n, 0)
        await won(w, n, 9, 6 - n)


# -- the passives, through the real cog ---------------------------------------------------------------------


async def seeded(w: h.World):
    rows = bm.EquipPassive.objects.select_related("item", "character").order_by("item__country", "percent")
    got = [
        (row.item.country, row.character.country if row.character else None, row.effect, row.percent)
        async for row in rows
    ]
    wanted = [(PHOENIX, None, "recover", 10), (PHOENIX, "Marco", "recover", 20), (YAMI, None, "suppress", 25)]
    r.check("the migration wrote the three lines", got, wanted)
    settings = await w.cog.get_settings()
    marco = await info.character_embed(w.bot, h.bd.balls[h.BALL["Marco"]], settings)
    text = next(f.value for f in marco.fields if f.name == "What its equipment changes")
    r.ok("/battle info tells Marco's own figure, and only his", "**20%**" in text and "**10%**" not in text, text)


async def phoenix(w: h.World):
    w.override_settings(dodge_chance=0.0, health_multiplier=10.0)
    for n, (holder, share) in enumerate((("Marco", 0.2), ("Nami", 0.1)), start=1):
        h.script_random()
        fight = await w.fight(n * 2, n * 2 + 1, [("Kaido", [GORO])], [(holder, [PHOENIX])])
        before = await fight.state()
        await fight.act(n * 2, "attack")
        state = await fight.state()
        line = state["log"][-1]
        hit = int(line.split(" for **")[1].split("**")[0])
        lost = fight.card(before, "p2")["health"] - fight.card(state, "p2")["health"]
        r.check(f"{holder} takes {hit} and recovers {share:.0%} of it", lost, hit - round(hit * share))
        r.ok("the log says so", f"{holder} recovers **{round(hit * share)}** HP" in line, line)
        r.check("whoever struck loses nothing", fight.card(state, "p1")["health"], fight.card(before, "p1")["health"])
        await fight.act(n * 2 + 1, "forfeit")


async def yami(w: h.World):
    w.override_settings(dodge_chance=0.0, health_multiplier=10.0)
    dice = h.script_random()
    fight = await w.fight(11, 12, [("Kaido", [YAMI])], [("Marco", [PHOENIX])])
    whole = fight.card(await fight.state(), "p2")
    # the dodge, then the passive: a plain attack rolls for nothing else
    dice.queue(0.99, 0.10)
    await fight.act(11, "attack")
    state = await fight.state()
    marco, line = fight.card(state, "p2"), state["log"][-1]
    r.check("a lucky hit shuts the fruit off for 2 turns", marco["effects"]["suppressed"]["turns"], 2)
    r.ok("Marco's stats go down with it", marco["attack"] < whole["attack"], (whole["attack"], marco["attack"]))
    r.ok("a Phoenix shut off by the hit closes no wound", "recovers" not in line and "shut off" in line, line)
    await fight.act(12, "attack")
    await fight.act(11, "attack")
    state = await fight.state()
    r.check("not rolled again, not started over", fight.card(state, "p2")["effects"]["suppressed"]["turns"], 1)
    await fight.act(12, "attack")
    marco = fight.card(await fight.state(), "p2")
    r.check("the fruit is back after 2 turns", (marco["effects"], marco["attack"]), ({}, whole["attack"]))
    # the price: the line that was there before this one
    settings = await w.cog.get_settings()
    state = await fight.state()
    kaido, marco = [engine.BattleBall.from_dict(fight.card(state, side)) for side in ("p1", "p2")]
    gear = await h.battle_cog.get_equipment_multiplier(marco, kaido, settings)
    r.check("and the Yami Yami still makes its holder take x1.25 from a fruit", gear, 1.25)
    await bm.EquipPassive.objects.filter(item_id=h.BALL[YAMI]).aupdate(percent=0)
    try:
        dice.queue(0.99, 0.0)
        await fight.act(11, "attack")
        r.check("0 in the panel turns it off", fight.card(await fight.state(), "p2")["effects"], {})
    finally:
        await bm.EquipPassive.objects.filter(item_id=h.BALL[YAMI]).aupdate(percent=25)


# -- the ranking --------------------------------------------------------------------------------------------


async def blacklisted(w: h.World):
    of = await season("ranking")
    await table(w)
    await won(w, 1, 2, 1)
    r.check("before", (await ranked(w, of))[:3], [(1, 6, 0), (2, 4, 1), (3, 3, 0)])
    await BlacklistedID.objects.acreate(discord_id=w.user(1).id, reason="t73")
    after = await ranked(w, of)
    r.check("a blacklisted player is out and the others move up", [n for n, _, _ in after], [2, 3, 4, 5])
    r.check("the loss they gave stays", after[0], (2, 4, 1))
    everybody = [n for n, _, _ in await ranked(w, None)]
    r.ok("out of the all time ranking too", 1 not in everybody and 2 in everybody, everybody)
    text = "\n".join((await w.cmd(2, "leaderboard", scope="all")).texts())
    r.ok("and out of the command", "Tester1\n" not in text, text[:200])
    await won(w, 6, 9, 3, START + timedelta(days=2))
    order = [n for n, _, _ in await ranked(w, of)]
    r.check("same wins, same losses: the first to get there", order, [2, 3, 6, 4, 5])


async def past_seasons(w: h.World):
    of = await season("Old War")
    later = await season("Later War", END, END + timedelta(days=5))
    off = await season("Switched Off", enabled=False)
    secret = await season("Secret", h.timezone.now() + timedelta(days=5), h.timezone.now() + timedelta(days=9))
    await table(w)
    await won(w, 5, 9, 1, END + timedelta(days=1))

    listed = [(c.name, c.value) for c in await w.cog.leaderboard_scope(None, "zztest t73")]
    wanted = [(later.name, str(later.pk)), (of.name, str(of.pk))]
    r.check("the seasons that started are listed, the latest first", listed, wanted)
    narrowed = [c.value for c in await w.cog.leaderboard_scope(None, "OLD w")]
    r.check("typing a part of the name narrows the list", narrowed, [str(of.pk)])

    text = "\n".join((await w.cmd(1, "leaderboard", scope=str(of.pk))).texts())
    first = "### 🥇\n> Tester1\n> **5W - 0L**" in text
    r.ok("the ranking of a season that is over", of.name in text and first, text[:200])
    r.ok("said to have ended", "· ended <t:" in text, text[:200])
    text = "\n".join((await w.cmd(1, "leaderboard", scope=str(later.pk))).texts())
    r.ok("another season has its own", "> Tester5\n> **1W - 0L**" in text and "Tester1\n" not in text, text[:200])
    text = "\n".join((await w.cmd(1, "leaderboard", scope=of.name.lower())).texts())
    r.ok("a name typed by hand is understood", first and of.name in text, text[:200])

    for title, asked in (
        ("switched off", str(off.pk)),
        ("not started, by id", str(secret.pk)),
        ("not started, by name", secret.name),
        ("unknown", "zz nothing"),
        ("too long a number", "9" * 40),
    ):
        i = await w.cmd(1, "leaderboard", scope=asked)
        refused = i.first.startswith("There is no such battle season.") and i.sent[0].ephemeral
        r.ok(f"refused: {title}", refused, i.first)

    for n in range(30):
        await season(f"many {n}", START - timedelta(days=60), START - timedelta(days=50))
    r.check("never more than the 25 Discord takes", len(await w.cog.leaderboard_scope(None, "")), 25)


# -- the rewards --------------------------------------------------------------------------------------------


async def purse(w: h.World, *players: int) -> list[int]:
    return [await w.money(n) for n in players]


async def rewards(w: h.World):
    await table(w)
    await BlacklistedID.objects.acreate(discord_id=w.user(1).id, reason="t73")
    crew = await Crew.objects.acreate(name=PREFIX + "crew")
    others = [pk async for pk in CrewWar.objects.filter(enabled=True).values_list("pk", flat=True)]
    await CrewWar.objects.filter(pk__in=others).aupdate(enabled=False)
    try:
        now = h.timezone.now()
        await CrewWar.objects.acreate(
            name=PREFIX + "war",
            enabled=True,
            starts_at=now - timedelta(days=1),
            ends_at=now + timedelta(days=1),
            reset_crews=False,
        )
        await CrewMembership.objects.acreate(player=await w.player(2), crew=crew)
        of = await season("rewards", rewards_channel_id=w.channel.id)
        kaido = h.BALL["Kaido"]
        lines = [
            dict(first_place=1, last_place=1, berries=500, war_points=40, ball_id=kaido, amount=2),
            dict(first_place=2, last_place=3, berries=100, war_points=40),
        ]
        for line in lines:
            await bm.BattleSeasonReward.objects.acreate(season=of, **line)
        desk = season_desk.SeasonDesk(w.bot)
        await desk.tick(END - timedelta(seconds=1))
        r.check("nothing before the end", await purse(w, 1, 2, 3, 4, 5), [0] * 5)
        await desk.tick(END + timedelta(seconds=30))
        r.check("nor while the last battles are being written", await purse(w, 1, 2, 3, 4, 5), [0] * 5)
        await desk.tick(END + timedelta(minutes=3))
        paid = [0, 500, 100, 100, 0]
        r.check("the blacklisted first gets nothing, the next three are paid", await purse(w, 1, 2, 3, 4, 5), paid)
        cards = h.BallInstance.objects.filter(player__discord_id__gte=w.base, ball_id=kaido)
        r.check("the two cards went to the first", [c.player_id async for c in cards], [(await w.player(2)).pk] * 2)
        points = CrewWarEntry.objects.filter(war__name=PREFIX + "war").values_list("player_id", "points")
        r.check("war points only to who is in a crew", [p async for p in points], [((await w.player(2)).pk, 40)])
        said = w.channel.texts()[-1]
        r.ok("the channel reads the results", f"🥇 <@{w.user(2).id}>" in said and "500" in said, said)
        r.check("and is told of war points only where they were given", said.count("crew war points"), 1)
        told = len(w.channel.messages)

        # a restart is a new cog that knows nothing: only the tables can stop it
        for _ in range(2):
            await season_desk.SeasonDesk(w.bot).tick(END + timedelta(minutes=5))
        r.check("a restart gives nothing more", await purse(w, 1, 2, 3, 4, 5), paid)
        r.check("no second card, no second message", (await cards.acount(), len(w.channel.messages)), (2, told))
        # even with the date that closes the season lost, and somebody else first since
        await bm.BattleSeason.objects.filter(pk=of.pk).aupdate(rewards_given_at=None)
        await BlacklistedID.objects.filter(discord_id=w.user(1).id).adelete()
        await desk.tick(END + timedelta(minutes=6))
        r.check("nor does a season reopened by accident", await purse(w, 1, 2, 3, 4, 5), paid)
    finally:
        await CrewWar.objects.filter(pk__in=others).aupdate(enabled=True)


async def halfway(w: h.World):
    await table(w)
    of = await season("halfway")
    await bm.BattleSeasonReward.objects.acreate(season=of, first_place=1, last_place=3, berries=100)
    real, calls = season_desk.hand_over, []

    def breaks(reward, player_id, *args):
        calls.append(player_id)
        if len(calls) == 2:
            raise RuntimeError("the bot stops here")
        real(reward, player_id, *args)

    season_desk.hand_over = breaks
    try:
        await season_desk.SeasonDesk(w.bot).tick(END + timedelta(hours=1))
    finally:
        season_desk.hand_over = real
    r.check("stopped after one player, nobody has anything", (len(calls), await purse(w, 1, 2, 3)), (2, [0] * 3))
    r.check("and no payout is written", await bm.BattleSeasonPayout.objects.filter(reward__season=of).acount(), 0)

    def close(answers):
        try:
            answers.append(season_desk.close_season(of.pk))
        finally:
            connection.close()

    def together():
        answers: list = []
        threads = [threading.Thread(target=close, args=(answers,)) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return answers

    answers = await sync(together)()
    r.check("four at the same moment: one gives", sorted(len(a) if a else 0 for a in answers), [0, 0, 0, 3])
    r.check("each player is paid once", await purse(w, 1, 2, 3, 4), [100, 100, 100, 0])


async def nothing_due(w: h.World):
    await table(w)
    bare, off = await season("bare"), await season("off", enabled=False)
    await bm.BattleSeasonReward.objects.acreate(season=off, berries=100)
    await season_desk.SeasonDesk(w.bot).tick()
    for row, why in ((bare, "with no line"), (off, "switched off")):
        await row.arefresh_from_db()
        r.check(f"a season {why} is left alone", row.rewards_given_at, None)
    r.check("and nobody is paid", await purse(w, 1), [0])
    for bad in (dict(first_place=5, last_place=2), dict(special_id=1)):
        try:
            bm.BattleSeasonReward(season=bare, **bad).clean()
            refused = False
        except ValidationError:
            refused = True
        r.check(f"the panel refuses {bad}", refused, True)
    await bm.BattleSeasonReward.objects.acreate(season=bare, first_place=2, last_place=4, berries=1500)
    text = await info.season_prizes(w.bot, bare)
    r.ok("/battle info lists what can be won", "**Places 2 to 4**: 1,500" in text, text)


def panel():
    """The pages of the panel, opened and saved as a superuser would."""
    user = get_user_model().objects.create_superuser(username="ZZTEST73", password=None)
    try:
        client = Client(SERVER_NAME="localhost")
        client.force_login(user)
        passives = client.get(reverse("admin:battle_app_equippassive_changelist"))
        r.check("the list of passives opens, percent editable", b"form-0-percent" in passives.content, True)
        page = reverse("admin:battle_app_battleseason_add")
        r.check("the page of a season opens", client.get(page).status_code, 200)
        inlines = "pages special_bonuses group_bonuses ball_bonuses matchups dodges synergies abilities".split()
        form = {f"{name}-{key}": "0" for name in ["rewards", *inlines] for key in ("TOTAL_FORMS", "INITIAL_FORMS")}
        form |= {"name": PREFIX + "panel", "enabled": "on", "rewards-TOTAL_FORMS": "1"}
        form |= {"starts_at_0": "2003-03-01", "starts_at_1": "00:00", "ends_at_0": "2003-03-31", "ends_at_1": "00:00"}
        line = {"first_place": 4, "last_place": 10, "berries": 1000, "pass_currency": 0, "war_points": 0, "amount": 1}
        line["battle_coins"] = 0
        answer = client.post(page, form | {f"rewards-0-{key}": value for key, value in line.items()})
        saved = bm.BattleSeasonReward.objects.filter(season__name=PREFIX + "panel").values_list(
            "first_place", "last_place", "berries"
        )
        r.check("and a season is saved with its rewards", (answer.status_code, list(saved)), (302, [(4, 10, 1000)]))
    finally:
        user.delete()


async def in_panel(w: h.World):
    await sync(panel)()


# -- the countdown ------------------------------------------------------------------------------------------


async def countdown(w: h.World):
    command = season_desk.SeasonDesk.seasoncountdown
    others = [pk async for pk in bm.BattleSeason.upcoming().values_list("pk", flat=True)]
    await bm.BattleSeason.objects.filter(pk__in=others).aupdate(enabled=False)
    try:
        desk = season_desk.SeasonDesk(w.bot)
        ctx = SimpleNamespace(channel=w.channel, send=w.channel.send)
        await command.callback(desk, ctx)
        r.ok("no season to come: it says where to make one", "admin panel" in w.channel.texts()[-1])

        now = h.timezone.now()
        starts = now + timedelta(days=12, hours=5, minutes=30)
        of = await season("next", starts, starts + timedelta(days=30), description="Into the snow.")
        await season("later", starts + timedelta(days=40), starts + timedelta(days=70))
        await command.callback(desk, ctx)
        message = list(w.channel.messages.values())[-1]
        text = message.text()
        r.ok("Discord is sent a message it can read", len(message.view.to_components()) == 1 and len(text) < 4000)
        r.ok("the next season is the one shown", of.name in text and "Into the snow." in text)
        r.ok("days, hours and minutes", "║  12  ║ ║  05  ║ ║  30  ║" in text or "║  12  ║ ║  05  ║ ║  29  ║" in text)
        r.ok("the real date, live in Discord", f"<t:{int(starts.timestamp())}:R>" in text)

        await desk.tick(now)
        edits = len(message.edits)
        await desk.tick(now)
        r.check("nothing new to read, no edit", len(message.edits), edits)
        await season_desk.SeasonDesk(w.bot).tick(starts - timedelta(hours=2))
        r.ok("after a restart it goes on", "║  00  ║ ║  02  ║ ║  00  ║" in message.text() and "99%" in message.text())
        await bm.BattleSeason.objects.filter(pk=of.pk).aupdate(enabled=False)
        await desk.tick(starts - timedelta(hours=1))
        r.ok("switched off, it is on hold", "on hold" in message.text())
        await bm.BattleSeason.objects.filter(pk=of.pk).aupdate(enabled=True)
        await desk.tick(starts)
        r.ok("then the season has begun", "has begun" in message.text() and "DAYS" not in message.text())
        rows = bm.BattleSeasonCountdown.objects.filter(channel_id=w.channel.id)
        r.check("and the countdown is over", await rows.acount(), 0)

        await command.callback(desk, ctx)
        await command.callback(desk, ctx)
        r.check("one countdown per channel", await rows.acount(), 1)
        list(w.channel.messages.values())[-1].deleted = True
        await desk.tick(starts - timedelta(days=1))
        r.check("a deleted message is forgotten", await rows.acount(), 0)
    finally:
        await bm.BattleSeason.objects.filter(pk__in=others).aupdate(enabled=True)

    left = season_desk.time_left
    r.check("a second before the start still reads a minute", left(starts, starts - timedelta(seconds=1)), (0, 0, 1))
    r.check("a day to the minute", left(starts, starts - timedelta(days=1)), (1, 0, 0))

    async def not_owner(user):
        return False

    async def allowed(n: int) -> bool:
        bot = SimpleNamespace(is_owner=not_owner)
        ctx = SimpleNamespace(bot=bot, author=w.user(n), guild=object())
        try:
            return all([await commands.core.discord.utils.maybe_coroutine(check, ctx) for check in command.checks])
        except commands.CheckFailure:
            return False

    r.check("a player cannot post one", await allowed(1), False)


async def main(w: h.World):
    await clear(w)
    scenarios = [
        ("the lines of the migration", seeded),
        ("the Phoenix", phoenix),
        ("the Yami Yami", yami),
        ("blacklisted players and ties", blacklisted),
        ("the ranking of past seasons", past_seasons),
        ("the rewards of a season", rewards),
        ("stopped halfway, and four at once", halfway),
        ("seasons that give nothing", nothing_due),
        ("the panel", in_panel),
        ("the countdown", countdown),
    ]
    try:
        for title, scenario in scenarios:
            await r.scenario(title, scenario, w)
            await clear(w)
        r.check("no callback raised along the way", [repr(e) for e in w.errors], [])
    finally:
        await clear(w)


h.run(BLOCK, main)
r.finish()
