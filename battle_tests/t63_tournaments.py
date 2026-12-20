"""
63. tournaments: announced at a date with Join and Leave, drawn at another, one thread per match, a forfeit
for whoever is not ready in time, winners meeting until one is left, and every place paid once.

The real cogs are driven: the tournament loop is replaced by calls to its `tick` with the time it is
supposed to be, and the matches are played through the real plan, commands and buttons. Tournaments made
here are named `ZZTEST t63` and deleted before and after.
"""

import sys
from datetime import timedelta

sys.path.insert(0, "/work/battle_tests")
import harness as h  # noqa: E402
from battle_app.battle_ext import sessions, tournaments  # noqa: E402
from currency_app.models import BerryTransaction  # noqa: E402
from django.db.models import Sum  # noqa: E402
from eventpass_app import wallet  # noqa: E402
from eventpass_app.models import EventPass  # noqa: E402

BLOCK = 63
r = h.Report("t63_tournaments")
bm = h.bm
PREFIX = "ZZTEST t63 "
T0 = h.timezone.now()
START = T0 + timedelta(hours=1)
MINUTES = timedelta(minutes=10)


async def clear(w: h.World | None = None):
    if w is not None:
        await w.close_everything()
        w.restore_settings()
    h.script_random()
    await bm.BattleTournament.objects.filter(name__startswith=PREFIX).adelete()


async def make(w: h.World, name: str, **more) -> bm.BattleTournament:
    values = dict(
        name=PREFIX + name,
        enabled=True,
        channel_id=w.channel.id,
        announce_at=T0 - timedelta(hours=1),
        starts_at=START,
        deck_size=1,
        pick_minutes=10,
    )
    values.update(more)
    return await bm.BattleTournament.objects.acreate(**values)


async def fresh(tournament) -> bm.BattleTournament:
    return await bm.BattleTournament.objects.select_related("winner").aget(pk=tournament.pk)


async def matches(tournament, number: int) -> list:
    rows = bm.BattleTournamentMatch.objects.filter(tournament=tournament, round=number)
    return [match async for match in rows.select_related("player1", "player2", "winner").order_by("position")]


def num(w: h.World, player) -> int:
    return player.discord_id - w.base


def announcement(w: h.World, tournament):
    return w.channel.messages[tournament.message_id]


async def join(w: h.World, tournament, *players: int) -> list:
    message = announcement(w, tournament)
    return [await w.click(n, message.view, message.view.children[0], message) for n in players]


async def announced(w: h.World, cog, name: str, players: tuple[int, ...], **more):
    """A tournament announced and joined by these players, registration still open."""
    for n in players:
        await w.player(n, 0)
    tournament = await make(w, name, **more)
    await cog.tick(T0)
    tournament = await fresh(tournament)
    await join(w, tournament, *players)
    return tournament


def plan(w: h.World, match) -> h.Fight:
    """The battle plan the tournament posted in the thread of a match."""
    thread = w.threads[match.thread_id]
    posted = [m for m in thread.messages.values() if isinstance(m.view, h.cog.BattleProposalView)]
    return h.Fight(w, num(w, match.player1), num(w, match.player2), posted[-1], match.session_id)


async def play(w: h.World, match, strong_first: bool = True) -> h.Fight:
    """Both players put one character in and press Ready, then hit until one falls. Kaido beats Nami."""
    fight = plan(w, match)
    decks = ("Kaido", "Nami") if strong_first else ("Nami", "Kaido")
    for n, name in zip((fight.a, fight.b), decks):
        added = await w.cmd_card(n, "add", countryball=await w.give(n, name))
        assert added.said("Added"), added.texts()
    await fight.ready(fight.a)
    await fight.ready(fight.b)
    await fight.play_out()
    return fight


async def paid(tournament, w: h.World, n: int) -> int:
    rows = BerryTransaction.objects.filter(
        player__discord_id=w.base + n, description__startswith=f"Tournament {tournament.name}"
    )
    return (await rows.aaggregate(total=Sum("amount")))["total"] or 0


# -- the rules on their own ---------------------------------------------------------------------------------


def rules():
    r.check("four players make two matches", tournaments.pairs([1, 2, 3, 4]), [(1, 2), (3, 4)])
    r.check("the odd one out goes through on a bye", tournaments.pairs([1, 2, 3]), [(1, 2), (3, None)])
    ready = {"p1_ready": True, "p1_balls": [1], "p2_ready": False, "p2_balls": [1]}
    r.check("the side that was ready takes a plan that never started", tournaments.no_show_winner(ready), "p1")
    deck = {"p1_ready": False, "p1_balls": [], "p2_ready": False, "p2_balls": [1]}
    r.check("failing that, the only side that put a character in", tournaments.no_show_winner(deck), "p2")
    r.check("two sides that did nothing are both out", tournaments.no_show_winner({}), None)
    both = {"p1_ready": False, "p1_balls": [1], "p2_ready": False, "p2_balls": [1]}
    r.check("and so are two sides that did the same", tournaments.no_show_winner(both), None)
    bracket = [
        {"round": 1, "player1": 1, "player2": 2, "winner": 1, "note": ""},
        {"round": 1, "player1": 3, "player2": 4, "winner": 3, "note": "forfeit"},
        {"round": 2, "player1": 1, "player2": 3, "winner": 3, "note": ""},
    ]
    found = tournaments.places(bracket, 2, 3)
    r.check(
        "winner, finalist, and the semi-finalist who played; none for the one who forfeited", found, {3: 1, 1: 2, 2: 4}
    )


# -- announcement, Join and Leave ---------------------------------------------------------------------------


async def registration(w: h.World):
    cog = tournaments.Tournaments(w.bot)
    off = await make(w, "off", enabled=False)
    later = await make(w, "later", announce_at=T0 + timedelta(minutes=30))
    tournament = await make(w, "cup", description="A cup for the brave.", max_players=3)
    await bm.BattleTournamentReward.objects.acreate(tournament=tournament, place=1, berries=1000)
    before = len(w.channel.messages)
    await cog.tick(T0)
    tournament = await fresh(tournament)
    posted = len(w.channel.messages) - before
    r.check("one announcement is posted, for the tournament that is due and enabled", posted, 1)
    states = ((await fresh(off)).status, (await fresh(later)).status, tournament.status)
    r.check("the one switched off and the one due later are left alone", states, ("draft", "draft", "announced"))
    message = announcement(w, tournament)
    labels = [button.label for button in message.view.children]
    r.check("it has a Join and a Leave button", labels, ["Join", "Leave"])
    text = message.text()
    r.ok("it tells the name, the description and the start", "A cup for the brave." in text and "Starts" in text, text)
    fields = {field.name: field.value for field in message.embed.fields}
    r.ok("it tells the prizes by place", fields.get("Prizes", "").startswith("**Winner**: 1,000"), fields)
    r.check("and nobody has joined yet", fields["Players"], "0 / 3")
    await cog.tick(T0 + timedelta(minutes=1))
    r.check("it is not announced twice", len(w.channel.messages) - before, 1)

    first = (await join(w, tournament, 1))[0]
    r.ok("Join puts a player in", first.said("You are in"), first.texts())
    again = (await join(w, tournament, 1))[0]
    r.check("joining twice changes nothing", again.first, "You are already in.")
    await join(w, tournament, 2, 3)
    full = (await join(w, tournament, 4))[0]
    r.check("a full tournament takes nobody else", full.first, "This tournament is full.")
    shown = {field.name: field.value for field in announcement(w, tournament).embed.fields}["Players"]
    r.check("the announcement counts the players", shown, "3 / 3")
    left = await w.click(3, message.view, message.view.children[1], message)
    r.ok("Leave takes a player out", left.said("You left"), left.texts())
    out = await w.click(3, message.view, message.view.children[1], message)
    r.check("leaving twice changes nothing", out.first, "You were not in.")
    count = await bm.BattleTournamentEntry.objects.filter(tournament=tournament).acount()
    r.check("two players are left in", count, 2)

    await cog.register_views()
    kept = [message_id for view, message_id in w.bot.views if view.tournament_id == tournament.pk]
    r.check("after a restart the buttons are put back under the announcement", kept, [tournament.message_id])

    await bm.BattleTournament.objects.filter(pk=tournament.pk).aupdate(starts_at=T0 - timedelta(seconds=1))
    late = (await join(w, tournament, 5))[0]
    r.check("past the start nobody joins", late.first, "Registration for this tournament is closed.")


async def too_few(w: h.World):
    cog = tournaments.Tournaments(w.bot)
    tournament = await announced(w, cog, "lonely", (11,))
    await cog.tick(START)
    tournament = await fresh(tournament)
    r.check("with one player the tournament is called off", tournament.status, "cancelled")
    r.check("its buttons are gone", announcement(w, tournament).view, None)
    r.ok("and the channel is told", "called off" in w.channel.texts()[-1], w.channel.texts()[-1])
    r.check("no match was made", await bm.BattleTournamentMatch.objects.filter(tournament=tournament).acount(), 0)


# -- a whole tournament -------------------------------------------------------------------------------------


async def whole(w: h.World):
    h.script_random()
    w.override_settings(dodge_chance=0.0)
    cog = tournaments.Tournaments(w.bot)
    event_pass = await EventPass.objects.afirst()
    special = next(iter(h.bd.specials.values()), None)
    tournament = await announced(w, cog, "grand", (21, 22, 23, 24), event_pass=event_pass)
    rewards = bm.BattleTournamentReward.objects
    card = await rewards.acreate(
        tournament=tournament, place=1, berries=1000, ball_id=h.BALL["Kaido"], special=special, amount=2
    )
    await rewards.acreate(tournament=tournament, place=2, berries=500)
    await rewards.acreate(tournament=tournament, place=4, berries=100)
    await rewards.acreate(
        tournament=tournament, place=0, berries=10, war_points=5, pass_currency=7 if event_pass else 0
    )

    await cog.tick(START - timedelta(seconds=1))
    r.check("nothing starts before the date", (await fresh(tournament)).status, "announced")
    await cog.tick(START)
    tournament = await fresh(tournament)
    r.check(
        "at the date the tournament is being played, round 1", (tournament.status, tournament.round), ("running", 1)
    )
    r.check("registration is closed: the buttons are gone", announcement(w, tournament).view, None)
    first, second = await matches(tournament, 1)
    drawn = sorted(num(w, p) for m in (first, second) for p in (m.player1, m.player2))
    r.check("the four players are drawn into two matches", drawn, [21, 22, 23, 24])
    r.ok("the channel is told the draw", "round 1" in w.channel.texts()[-1], w.channel.texts()[-1])
    r.check("each match has its thread", len(w.channel.threads), 2)
    thread = w.threads[first.thread_id]
    r.ok("named after the tournament, the round and the players", "· R1 · Tester" in thread.name, thread.name)
    r.ok("where both players are called", f"<@{first.player1.discord_id}>" in thread.texts()[0], thread.texts())
    r.check("with ten minutes to be ready", first.deadline, START + MINUTES)
    session = await bm.BattleSession.objects.aget(pk=first.session_id)
    told = (
        first.status,
        session.status,
        session.channel_id,
        session.state["tournament_match"],
        session.state["deck_size"],
    )
    r.check(
        "a battle plan is open in the thread, tied to its match", told, ("open", "proposed", thread.id, first.pk, 1)
    )

    fight = plan(w, first)
    refused = await w.click(fight.a, fight.proposal.view, "cancel", fight.proposal)
    r.ok("the plan of a match cannot be cancelled with its button", refused.said("tournament match"), refused.texts())
    refused = await w.cmd(fight.a, "leave")
    r.ok("nor with /battle leave", refused.said("tournament match"), refused.texts())
    r.check("it is still open", (await fight.status()), "proposed")
    await w.player(29)
    busy, _ = await w.propose(29, fight.b)
    r.ok(
        "a player in a match cannot be taken into another battle", busy.said("already in another battle"), busy.texts()
    )
    r.check("and the plan of the match stands", (await fight.status()), "proposed")

    # match 1 is played, match 2 is left with one player ready
    await play(w, first)
    first = (await matches(tournament, 1))[0]
    r.check("a battle that ends settles its match at once", (first.status, num(w, first.winner)), ("done", fight.a))
    lone = plan(w, second)
    await w.cmd_card(lone.b, "add", countryball=await w.give(lone.b, "Nami"))
    await lone.ready(lone.b)
    await cog.tick(START + MINUTES - timedelta(seconds=1))
    r.check("nobody forfeits before the time is up", (await matches(tournament, 1))[1].status, "open")
    await cog.tick(START + MINUTES)
    second = (await matches(tournament, 1))[1]
    got = (second.status, num(w, second.winner), second.note, await lone.status())
    r.check(
        "time up: the player who was ready goes through, the plan is closed",
        got,
        ("done", lone.b, "forfeit", "cancelled"),
    )
    told = w.threads[second.thread_id].texts()[-1]
    r.ok("the thread says so", "Time is up" in told and f"<@{second.winner.discord_id}>" in told, told)

    tournament = await fresh(tournament)
    r.check("both matches over: the next round is drawn in the same pass", tournament.round, 2)
    final = (await matches(tournament, 2))[0]
    r.check(
        "it is the final, between the two winners",
        sorted([num(w, final.player1), num(w, final.player2)]),
        sorted([fight.a, lone.b]),
    )
    r.ok("the channel calls it the final", "the final" in w.channel.texts()[-1], w.channel.texts()[-1])
    later = START + MINUTES + timedelta(minutes=1)
    await cog.tick(later)
    final = (await matches(tournament, 2))[0]
    r.check("its thread and its plan open on the next pass", (final.status, len(w.channel.threads)), ("open", 3))

    # a restart of the bot calls every open battle off
    await sessions.acancel(final.session_id)
    gone = final.session_id
    await cog.tick(later + timedelta(minutes=5))
    final = (await matches(tournament, 2))[0]
    again = (final.status, final.session_id != gone, final.deadline)
    r.check(
        "a battle called off by a restart is opened again, with its time again",
        again,
        ("open", True, later + timedelta(minutes=15)),
    )
    r.ok("the thread is told", "interrupted" in " ".join(w.threads[final.thread_id].texts()), "")

    last = await play(w, final)
    await cog.tick(later + timedelta(minutes=6))
    tournament = await fresh(tournament)
    champion, runner_up = last.a, last.b
    r.check(
        "the final played: the tournament is over and has its winner",
        (tournament.status, num(w, tournament.winner)),
        ("finished", champion),
    )
    placed = {
        num(w, entry.player): entry.place
        async for entry in bm.BattleTournamentEntry.objects.filter(tournament=tournament).select_related("player")
    }
    semi = fight.b
    forfeiter = lone.a
    want = {champion: 1, runner_up: 2, semi: 4, forfeiter: None}
    r.check("winner, finalist, semi-finalist, and no place for the one who forfeited", placed, want)
    told = w.channel.texts()[-1]
    r.ok("the channel is told the podium", "is over" in told and f"<@{w.base + champion}>" in told, told)

    money = [await paid(tournament, w, n) for n in (champion, runner_up, semi, forfeiter)]
    r.check("each place is paid its berries, and everyone the common prize", money, [1010, 510, 110, 10])
    cards = bm.BallInstance.objects.filter(player__discord_id=w.base + champion, ball_id=h.BALL["Kaido"])
    count = await cards.filter(special=special).exclude(pk__in=[]).acount()
    r.ok("the winner gets the two cards, wearing the special", count >= 2, count)
    if event_pass is not None:
        champion_row = await bm.Player.objects.aget(discord_id=w.base + champion)
        r.check("everyone gets the pass currency", await wallet.abalance(champion_row.pk, event_pass.pk), 7)
    else:
        r.note("no event pass in this database: the pass currency of a prize is not played")
    payouts = await bm.BattleTournamentPayout.objects.filter(reward__tournament=tournament).acount()
    r.check("one payout row per prize and player", payouts, 1 + 1 + 1 + 4)
    summary = (await bm.BattleTournamentPayout.objects.aget(reward=card)).summary
    r.ok("which says what was given", "Kaido" in summary and "1,000" in summary, summary)

    await cog.tick(later + timedelta(minutes=7))
    leftover = await h.sync_to_async(tournaments.pay)(tournament.pk)
    again = [await paid(tournament, w, n) for n in (champion, runner_up, semi, forfeiter)]
    r.check("paying again gives nothing more", (again, leftover), ([1010, 510, 110, 10], []))


# -- byes, double forfeits, busy players --------------------------------------------------------------------


async def odd(w: h.World):
    cog = tournaments.Tournaments(w.bot)
    tournament = await announced(w, cog, "odd", (31, 32, 33))
    await cog.tick(START)
    real, bye = await matches(tournament, 1)
    r.check(
        "with three players one goes through without a match",
        (bye.player2, bye.status, bye.note),
        (None, "done", "bye"),
    )
    r.check("and only the real match gets a thread", len(w.channel.threads), 1)
    await cog.tick(START + MINUTES)
    real = (await matches(tournament, 1))[0]
    r.check(
        "neither player did anything in time: both are out",
        (real.status, real.winner, real.note),
        ("done", None, "forfeit"),
    )
    tournament = await fresh(tournament)
    r.check("the one left wins the tournament", (tournament.status, tournament.winner_id), ("finished", bye.player1_id))
    placed = [
        entry.place async for entry in bm.BattleTournamentEntry.objects.filter(tournament=tournament).order_by("place")
    ]
    r.check("the two who forfeited have no place", sorted(placed, key=lambda place: place or 9), [1, None, None])


async def nobody(w: h.World):
    cog = tournaments.Tournaments(w.bot)
    tournament = await announced(w, cog, "ghosts", (41, 42))
    await cog.tick(START)
    await cog.tick(START + MINUTES)
    tournament = await fresh(tournament)
    r.check(
        "a final nobody turned up to ends the tournament with no winner",
        (tournament.status, tournament.winner),
        ("finished", None),
    )
    r.ok("and the channel says so", "no winner" in w.channel.texts()[-1], w.channel.texts()[-1])


async def busy(w: h.World):
    h.script_random()
    w.override_settings(dodge_chance=0.0)
    cog = tournaments.Tournaments(w.bot)
    tournament = await announced(w, cog, "busy", (51, 52))
    # one of them is in a battle of their own that has started, the other has a plan left open
    casual = await w.fight(51, 58, ["Kaido"], ["Kaido"])
    _, idle = await w.propose(52, 59)
    await cog.tick(START)
    match = (await matches(tournament, 1))[0]
    r.check(
        "the match has its thread but no plan while a player is in a battle",
        (match.status, match.thread_id is not None, match.session_id),
        ("pending", True, None),
    )
    r.check("the battle being played is left alone", await casual.status(), "active")
    r.check("the plan that had not started is closed for its player", await idle.status(), "cancelled")
    await cog.tick(START + MINUTES)
    match = (await matches(tournament, 1))[0]
    r.check(
        "still busy when the time is up: the other player goes through",
        (match.status, num(w, match.winner), match.note),
        ("done", 52, "forfeit"),
    )
    r.check("and wins, being the last one in", (await fresh(tournament)).winner_id, match.winner_id)


async def main(w: h.World):
    await clear()
    scenarios = [
        ("the announcement, Join and Leave", registration),
        ("a tournament nobody joined", too_few),
        ("a whole tournament of four", whole),
        ("three players: a bye and a double forfeit", odd),
        ("a final nobody turned up to", nobody),
        ("a player busy elsewhere", busy),
    ]
    try:
        r.section("the rules on their own")
        rules()
        for title, scenario in scenarios:
            await r.scenario(title, scenario, w)
            await clear(w)
            w.channel.threads.clear()
        r.check("no callback raised along the way", [repr(e) for e in w.errors], [])
    finally:
        await clear(w)


h.run(BLOCK, main)
r.finish()
