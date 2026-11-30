"""
The crew war: a rung of the ladder that pays the currency of an event pass.

The payout is the real one (`crew_app.payouts.hand_out`, what the panel's action and the bot's auto finish both
call), on wars, passes and crews this file creates and removes: the Winter War and the Christmas pass the
scratch database holds are read to check they did not move, and never written. The wars are saved switched
off, so none of them can ever be the one the bot scores; `/crew rewards` is handed the war instead of looking
for the one that is running.

What a player reads is taken from the real cog: the embed of `/crew rewards` and the direct message of the
payout, sent to a fake user that keeps it.
"""

import sys

sys.path.insert(0, "/work/battle_tests")
from datetime import timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import harness as h  # noqa: E402
from crew_app import admin as crew_admin  # noqa: E402
from crew_app import payouts  # noqa: E402
from crew_app.models import (  # noqa: E402
    Crew,
    CrewMembership,
    CrewWar,
    CrewWarEntry,
    CrewWarPayout,
    CrewWarReward,
    CrewWarRewardCard,
    CrewWarRule,
)
from crew_app.package.cog import CrewCog  # noqa: E402
from currency_app.models import BerryTransaction  # noqa: E402
from django.contrib import admin  # noqa: E402
from django.core.exceptions import ValidationError  # noqa: E402
from django.db import IntegrityError, transaction  # noqa: E402
from django.db.models import ProtectedError  # noqa: E402
from eventpass_app import wallet  # noqa: E402
from eventpass_app.models import CrewPassWallet, EventPass, PassWallet, PassWalletEntry  # noqa: E402

from ballsdex.core.game_events import Event  # noqa: E402
from settings.utils import format_currency  # noqa: E402

BLOCK = 42
r = h.Report("t42_war_tokens")
PREFIX = "ZZTEST "
Scope = CrewWarReward.Scope
NAMI = "Nami"
FLAKES, SHELLS = "❄️ Snowflakes", "🐚 Shells"

# who is who in the main war: (number, crew they fly for now, crew their points went to, points)
ACE, BEN, CAL, DEE, EVE = 1, 2, 3, 4, 5
SAILORS = [
    (ACE, "alpha", "alpha", 250),
    (BEN, "alpha", "alpha", 60),
    (CAL, "beta", "beta", 10),
    # flies the winning flag and brought nothing: the berries of a crew rung pass her by, and so must the currency
    (DEE, "alpha", None, 0),
    # scored for alpha and flies no flag any more: the player rungs are his, the crew rungs are not
    (EVE, None, "alpha", 30),
]


def berries(amount: int) -> str:
    return format_currency(amount, False)


def clean_up():
    # the wars first: a pass a rung still pays in is protected, and must outlive nothing of this file
    CrewWar.objects.filter(name__startswith=PREFIX).delete()
    EventPass.objects.filter(name__startswith=PREFIX).delete()
    Crew.objects.filter(name__startswith=PREFIX).delete()


def foreign() -> dict:
    """What this file must leave alone: every rung, pass, wallet line and payout that is not its own."""
    return {
        "rungs": list(
            CrewWarReward.objects.exclude(war__name__startswith=PREFIX)
            .order_by("pk")
            .values_list("pk", "money", "tokens", "event_pass_id")
        ),
        "passes": list(
            EventPass.objects.exclude(name__startswith=PREFIX)
            .order_by("pk")
            .values_list("pk", "name", "status", "currency_name", "updated_at")
        ),
        "wallet lines": PassWalletEntry.objects.exclude(wallet__player__discord_id__gte=h.ID_ROOT).count(),
        "payouts": CrewWarPayout.objects.exclude(reward__war__name__startswith=PREFIX).count(),
    }


def make_pass(name: str, currency: str = "", emoji: str = "", *, over: bool = False) -> EventPass:
    now = h.timezone.now()
    if over:
        # ended a month ago with no extra time to claim, and archived on top: as closed as a pass gets
        starts, ends, status = now - timedelta(days=60), now - timedelta(days=30), EventPass.Status.ARCHIVED
    else:
        starts, ends, status = now - timedelta(days=1), now + timedelta(days=10), EventPass.Status.ACTIVE
    return EventPass.objects.create(
        name=PREFIX + name, status=status, starts_at=starts, ends_at=ends, currency_name=currency, currency_emoji=emoji
    )


def make_war(name: str) -> CrewWar:
    """Saved switched off, so that it can never be the war the bot scores, whatever happens to this run."""
    return CrewWar.objects.create(name=PREFIX + name, enabled=False, reset_crews=False)


def rung(war: CrewWar, scope, threshold: int, name: str, money: int = 0, tokens: int = 0, event_pass=None, card=None):
    made = CrewWarReward.objects.create(
        war=war, scope=scope, threshold=threshold, name=name, money=money, tokens=tokens, event_pass=event_pass
    )
    if card:
        CrewWarRewardCard.objects.create(reward=made, ball_id=h.BALL[card], amount=1)
    return made


def build(players: dict[int, int]) -> dict:
    flakes = make_pass("pass of t42", "Snowflakes", "❄️")
    bare = make_pass("pass with no currency")
    over = make_pass("pass that ended", "Shells", "🐚", over=True)
    fading = make_pass("pass that loses its currency", "Embers", "🔥")
    crews = {name: Crew.objects.create(name=f"{PREFIX}{name} of t42", enabled=False) for name in ("alpha", "beta")}

    main = make_war("the war of t42")
    rungs = {
        "rookie": rung(main, Scope.PLAYER, 1, "Rookie", money=1000),
        "veteran": rung(main, Scope.PLAYER, 50, "Veteran", money=2000, tokens=120, event_pass=flakes, card=NAMI),
        "legend": rung(main, Scope.PLAYER, 200, "Legend", tokens=300, event_pass=flakes),
        "winners": rung(main, Scope.CREW, 1, "Winners", money=5000, tokens=400, event_pass=flakes),
        "field": rung(main, Scope.CREW, 0, "Took the field", tokens=25, event_pass=over),
    }
    for number, flag, scored_for, points in SAILORS:
        if flag:
            CrewMembership.objects.create(player_id=players[number], crew=crews[flag])
        if scored_for:
            CrewWarEntry.objects.create(
                war=main,
                crew=crews[scored_for],
                player_id=players[number],
                source=CrewWarRule.Source.MANUAL,
                points=points,
            )

    # one player each, so that what a war does to a wallet can be read on its own
    def lone_war(name: str, number: int, **paid) -> CrewWar:
        war = make_war(name)
        rung(war, Scope.PLAYER, 1, "Only rung", **paid)
        CrewWarEntry.objects.create(
            war=war, crew=crews["beta"], player_id=players[number], source=CrewWarRule.Source.MANUAL, points=5
        )
        return war

    return {
        "passes": {"flakes": flakes, "bare": bare, "over": over, "fading": fading},
        "crews": crews,
        "main": main,
        "rungs": rungs,
        "plain": lone_war("as before", 6, money=900, card=NAMI),
        "breaking": lone_war("a payout that breaks", 7, money=700, tokens=70, event_pass=flakes, card=NAMI),
        "fading": lone_war("a currency that lost its name", 8, tokens=40, event_pass=fading),
    }


# -- what the tests read back ------------------------------------------------------------------------------


def holds(player_id: int, event_pass: EventPass) -> tuple[int, int] | None:
    """(balance, earned) of the player's wallet for this pass, or None when they have no wallet at all."""
    return (
        PassWallet.objects.filter(player_id=player_id, event_pass=event_pass).values_list("balance", "earned").first()
    )


def wallet_lines(player_id: int, event_pass: EventPass | None = None) -> list[tuple]:
    """(amount, balance after, reason, description) of every line of the player's wallets, oldest first."""
    rows = PassWalletEntry.objects.filter(wallet__player_id=player_id)
    if event_pass is not None:
        rows = rows.filter(wallet__event_pass=event_pass)
    return list(rows.order_by("pk").values_list("amount", "balance_after", "reason", "description"))


def berry_lines(player_id: int) -> list[tuple]:
    rows = BerryTransaction.objects.filter(player_id=player_id).order_by("pk")
    return sorted(rows.values_list("amount", "reason", "description"))


def summaries(player_id: int, war: CrewWar) -> dict[str, str]:
    rows = CrewWarPayout.objects.filter(player_id=player_id, reward__war=war)
    return {row.reward.name: row.summary for row in rows.select_related("reward")}


def state(player_id: int, world: dict) -> dict:
    """Everything a payout can leave on one player, in one comparable value."""
    return {
        "berries": h.Player.objects.get(pk=player_id).money,
        "flakes": holds(player_id, world["passes"]["flakes"]),
        "shells": holds(player_id, world["passes"]["over"]),
        "cards": h.BallInstance.objects.filter(player_id=player_id).count(),
        "rungs": CrewWarPayout.objects.filter(player_id=player_id).count(),
        "wallet lines": len(wallet_lines(player_id)),
        "berry lines": len(berry_lines(player_id)),
    }


# -- the scenarios -----------------------------------------------------------------------------------------


def the_payout(world: dict, players: dict[int, int]) -> dict:
    war, flakes, over = world["main"], world["passes"]["flakes"], world["passes"]["over"]
    out = {"plan": {owed.player_id: [reward.name for reward in owed.rewards] for owed in payouts.plan(war)}}
    out["first"] = payouts.hand_out(war)
    out["after one"] = {number: state(players[number], world) for number in players}
    out["second"] = payouts.hand_out(war)
    out["after two"] = {number: state(players[number], world) for number in players}
    out["lines"] = {number: wallet_lines(players[number], flakes) for number in (ACE, BEN)}
    out["shell lines"] = wallet_lines(players[CAL], over)
    out["berry lines"] = berry_lines(players[ACE])
    out["summaries"] = {number: summaries(players[number], war) for number in (ACE, CAL, EVE)}
    out["pots"] = CrewPassWallet.objects.filter(crew__in=world["crews"].values()).count()
    out["nami"] = h.BallInstance.objects.filter(player_id=players[ACE], ball_id=h.BALL[NAMI]).count()
    return out


async def paying(world: dict, players: dict[int, int], w: h.World):
    got = await h.sync_to_async(the_payout)(world, players)
    name = world["main"].name
    crew_rungs_of_alpha = ["Took the field", "Winners"]
    r.check(
        "who is owed what: the player rungs by points, the crew rungs by the flag flown now",
        got["plan"],
        {
            players[ACE]: ["Legend", "Veteran", "Rookie", *crew_rungs_of_alpha],
            players[BEN]: ["Veteran", "Rookie", *crew_rungs_of_alpha],
            players[EVE]: ["Rookie"],
            players[CAL]: ["Rookie", "Took the field"],
        },
    )
    r.check("the payout hands over twelve rungs to four players", got["first"], (12, 0, 4))

    after = got["after one"]
    r.check(
        "a player rung and a crew rung both land in the player's own wallet: 120 + 300 + 400",
        (after[ACE]["flakes"], after[ACE]["berries"]),
        ((820, 820), 8000),
    )
    r.check(
        "a second member of the winning crew is paid the crew rung in full, not a share of it",
        (after[BEN]["flakes"], after[BEN]["berries"]),
        ((520, 520), 8000),
    )
    r.check("the crew rung goes to no pot: the crews hold nothing", got["pots"], 0)
    r.check(
        "a member who brought no point gets neither the berries nor the currency of her crew's rung",
        after[DEE],
        {"berries": 0, "flakes": None, "shells": None, "cards": 0, "rungs": 0, "wallet lines": 0, "berry lines": 0},
    )
    r.check(
        "a player who left his crew keeps his player rung and gets no crew rung",
        (after[EVE]["berries"], after[EVE]["flakes"], after[EVE]["shells"], after[EVE]["rungs"]),
        (1000, None, None, 1),
    )
    r.check(
        "a rung paying berries, currency and a treasure pays the three",
        (got["summaries"][ACE]["Veteran"], got["nami"]),
        (f"{berries(2000)}, 120 {FLAKES}, 1x {NAMI}", 1),
    )
    r.check("a rung paying currency only says only that", got["summaries"][ACE]["Legend"], f"300 {FLAKES}")
    r.check(
        "a rung with no currency is paid and worded exactly as before, and opens no wallet",
        (got["summaries"][EVE], after[EVE]["wallet lines"], after[EVE]["berry lines"]),
        ({"Rookie": berries(1000)}, 0, 1),
    )
    r.check(
        "the wallet's ledger: one line per rung, naming the war and the rung, each with the balance it left",
        got["lines"][ACE],
        [
            (300, 300, "crew_war", f"{name}: Legend"),
            (120, 420, "crew_war", f"{name}: Veteran"),
            (400, 820, "crew_war", f"{name}: Winners"),
        ],
    )
    r.check(
        "the lines are filed under a reason of their own, never as a pass reward, a daily claim or an admin's hand",
        sorted({reason for _, _, reason, _ in got["lines"][ACE] + got["lines"][BEN] + got["shell lines"]}),
        [payouts.WALLET_REASON],
    )
    r.check(
        "the reason fits the column and the wallet knows it by name, so the panel can show and filter it",
        (
            len(payouts.WALLET_REASON) <= PassWalletEntry._meta.get_field("reason").max_length,
            payouts.WALLET_REASON in PassWalletEntry.Reason.values,
        ),
        (True, True),
    )
    r.check(
        "the berries of the same rungs sit in the berry ledger under the same label",
        got["berry lines"],
        sorted(
            [
                (1000, "crew_war", f"{name}: Rookie"),
                (2000, "crew_war", f"{name}: Veteran"),
                (5000, "crew_war", f"{name}: Winners"),
            ]
        ),
    )

    r.check("run again, the payout pays nothing: twelve rungs already paid", got["second"], (0, 12, 0))
    r.check("and nothing moved: berries, wallets, cards, ledgers", got["after two"], got["after one"])

    r.check(
        "a pass that ended and was archived is credited all the same",
        (after[CAL]["shells"], got["shell lines"], got["summaries"][CAL]["Took the field"]),
        ((25, 25), [(25, 25, "crew_war", f"{name}: Took the field")], f"25 {SHELLS}"),
    )
    over = world["passes"]["over"]
    r.check(
        "that pass is as closed as a pass gets: not running, nothing claimable",
        (over.running(), over.claimable(), over.status),
        (False, False, "archived"),
    )
    heard = sorted({str(event) for _, event, _, _ in w.events if event != str(Event.ECONOMY)})
    r.check("crediting the currency announces nothing on the bus: no quest can count it", heard, [])


def break_and_repair(world: dict, players: dict[int, int]) -> dict:
    war, player_id = world["breaking"], players[7]
    out = {"before": state(player_id, world)}

    def broken(*args, **kwargs):
        raise RuntimeError("the wallet is down")

    real_adjust, real_cards = wallet.adjust, payouts.give_cards
    wallet.adjust = broken
    try:
        payouts.hand_out(war)
        out["currency fails"] = "no error"
    except RuntimeError as error:
        out["currency fails"] = str(error)
    finally:
        wallet.adjust = real_adjust
    out["after the currency failed"] = state(player_id, world)

    # the other way round: the currency went through, and what comes after it in the same rung does not
    payouts.give_cards = broken
    try:
        payouts.hand_out(war)
        out["cards fail"] = "no error"
    except RuntimeError as error:
        out["cards fail"] = str(error)
    finally:
        payouts.give_cards = real_cards
    out["after the cards failed"] = state(player_id, world)

    out["repair"] = payouts.hand_out(war)
    out["repaired"] = state(player_id, world)
    out["again"] = payouts.hand_out(war)
    out["at the end"] = state(player_id, world)
    return out


async def failures(world: dict, players: dict[int, int], w: h.World):
    got = await h.sync_to_async(break_and_repair)(world, players)
    untouched = {
        "berries": 0,
        "flakes": None,
        "shells": None,
        "cards": 0,
        "rungs": 0,
        "wallet lines": 0,
        "berry lines": 0,
    }
    r.check("the player starts with nothing", got["before"], untouched)
    r.check(
        "the currency fails: the payout stops, and the berries of that rung are not paid either",
        (got["currency fails"], got["after the currency failed"]),
        ("the wallet is down", untouched),
    )
    r.check(
        "the card fails after the currency went through: the currency and the berries are taken back",
        (got["cards fail"], got["after the cards failed"]),
        ("the wallet is down", untouched),
    )
    paid = {
        "berries": 700,
        "flakes": (70, 70),
        "shells": None,
        "cards": 1,
        "rungs": 1,
        "wallet lines": 1,
        "berry lines": 1,
    }
    r.check("the next run pays the whole rung, once", (got["repair"], got["repaired"]), ((1, 0, 1), paid))
    r.check("and the run after that pays nothing", (got["again"], got["at the end"]), ((0, 1, 0), paid))


def plain_and_fading(world: dict, players: dict[int, int]) -> dict:
    out = {}
    lines_before = PassWalletEntry.objects.count()
    wallets_before = PassWallet.objects.count()
    out["plain"] = payouts.hand_out(world["plain"])
    out["plain state"] = state(players[6], world)
    out["plain summary"] = summaries(players[6], world["plain"])
    out["wallets moved"] = (PassWalletEntry.objects.count() - lines_before, PassWallet.objects.count() - wallets_before)

    fading = world["passes"]["fading"]
    EventPass.objects.filter(pk=fading.pk).update(currency_name="", currency_emoji="")
    out["fading"] = payouts.hand_out(world["fading"])
    out["fading holds"] = holds(players[8], fading)
    out["fading summary"] = summaries(players[8], world["fading"])
    return out


async def as_before(world: dict, players: dict[int, int], w: h.World):
    got = await h.sync_to_async(plain_and_fading)(world, players)
    r.check(
        "a war whose ladder pays no currency: berries and a card, as before",
        (got["plain"], got["plain state"]["berries"], got["plain state"]["cards"], got["plain summary"]),
        ((1, 0, 1), 900, 1, {"Only rung": f"{berries(900)}, 1x {NAMI}"}),
    )
    r.check("and it touches no wallet at all: no line, no wallet opened", got["wallets moved"], (0, 0))
    r.check(
        "a pass that dropped its currency after the ladder was written: credited, not lost, under a plain word",
        (got["fading"], got["fading holds"], got["fading summary"]),
        ((1, 0, 1), (40, 40), {"Only rung": "40 tokens"}),
    )


def refusals(world: dict) -> dict:
    war, passes = world["main"], world["passes"]
    staff = SimpleNamespace(has_perm=lambda *a, **k: True, is_active=True, is_staff=True, is_superuser=True, pk=0)
    request = SimpleNamespace(user=staff, GET={}, POST={}, method="POST")
    out = {}

    form_class = crew_admin.CrewWarRewardAdmin(CrewWarReward, admin.site).get_form(request)

    def on_the_rung(tokens, event_pass) -> dict:
        """What the page of a rung answers. Empty when it takes the rung."""
        form = form_class(
            data={
                "war": war.pk,
                "name": "A rung from the panel",
                "scope": Scope.PLAYER,
                "threshold": 7777,
                "money": 0,
                "tokens": tokens,
                "event_pass": event_pass.pk if event_pass else "",
                "cumulative": "on",
                "message": "",
            }
        )
        return {field: " ".join(errors) for field, errors in form.errors.items()}

    out["no pass"] = on_the_rung(50, None)
    out["no currency"] = on_the_rung(50, passes["bare"])
    out["negative"] = on_the_rung(-5, passes["flakes"])
    out["pass and no amount"] = on_the_rung(0, passes["flakes"])
    out["bare pass and no amount"] = on_the_rung(0, passes["bare"])
    out["fine"] = on_the_rung(50, passes["flakes"])
    out["fine, pass over"] = on_the_rung(50, passes["over"])
    out["nothing at all"] = on_the_rung(0, None)

    # the ladder is mostly written on the page of the war itself, one line per rung
    inline = crew_admin.CrewWarRewardInline(CrewWar, admin.site)
    formset_class = inline.get_formset(request, war)

    def on_the_war(tokens, event_pass) -> dict:
        data = {
            "rewards-TOTAL_FORMS": "1",
            "rewards-INITIAL_FORMS": "0",
            "rewards-MIN_NUM_FORMS": "0",
            "rewards-MAX_NUM_FORMS": "1000",
            "rewards-0-scope": Scope.CREW,
            "rewards-0-threshold": "9",
            "rewards-0-name": "A line of the ladder",
            "rewards-0-money": "0",
            "rewards-0-tokens": str(tokens),
            "rewards-0-event_pass": str(event_pass.pk) if event_pass else "",
            "rewards-0-cumulative": "on",
            "rewards-0-message": "",
        }
        formset = formset_class(data=data, instance=war, prefix="rewards", queryset=CrewWarReward.objects.none())
        formset.is_valid()
        return {field: " ".join(errors) for field, errors in formset.errors[0].items()}

    out["inline, no pass"] = sorted(on_the_war(50, None))
    out["inline, no currency"] = sorted(on_the_war(50, passes["bare"]))
    out["inline, negative"] = sorted(on_the_war(-1, passes["flakes"]))
    out["inline, fine"] = sorted(on_the_war(50, passes["flakes"]))
    out["inline fields"] = [name for name in ("tokens", "event_pass") if name not in inline.fields]

    def model(tokens, event_pass) -> list[str]:
        """The model's own check, which a script can call without any form."""
        try:
            CrewWarReward(
                war=war, name="Checked", scope=Scope.PLAYER, threshold=8888, tokens=tokens, event_pass=event_pass
            ).full_clean()
        except ValidationError as error:
            return sorted(error.message_dict)
        return []

    out["model"] = [
        model(50, None),
        model(50, passes["bare"]),
        model(-5, passes["flakes"]),
        model(50, passes["flakes"]),
    ]

    # a script that skips the checks is stopped by the table for the one case a payout could not survive
    try:
        with transaction.atomic():
            CrewWarReward.objects.create(war=war, name="Skipped", scope=Scope.PLAYER, threshold=9999, tokens=5)
        out["table"] = "taken"
    except IntegrityError as error:
        out["table"] = "crewwarreward_tokens_need_a_pass" in str(error)
    try:
        with transaction.atomic():
            passes["flakes"].delete()
        out["delete"] = "deleted"
    except ProtectedError:
        out["delete"] = "protected"
    out["left behind"] = CrewWarReward.objects.filter(war=war, threshold__in=(7777, 8888, 9999, 9)).count()
    return out


async def the_panel(world: dict, players: dict[int, int], w: h.World):
    got = await h.sync_to_async(refusals)(world)
    r.check("an amount with no pass is refused on the pass", sorted(got["no pass"]), ["event_pass"])
    r.ok(
        "and the message says what to do",
        "has to say which pass" in got["no pass"].get("event_pass", ""),
        got["no pass"],
    )
    r.check("a pass with no currency of its own is refused on the pass", sorted(got["no currency"]), ["event_pass"])
    r.ok(
        "and the message names the pass and says why",
        "has no currency of its own" in got["no currency"].get("event_pass", "")
        and world["passes"]["bare"].name in got["no currency"].get("event_pass", ""),
        got["no currency"],
    )
    r.check("a negative amount is refused on the amount", sorted(got["negative"]), ["tokens"])
    r.check(
        "and the message says that and nothing else",
        got["negative"].get("tokens"),
        "Ensure this value is greater than or equal to 0.",
    )
    r.check(
        "an amount with a pass is taken, with a pass that is over too, and so is a rung with neither",
        (got["fine"], got["fine, pass over"], got["nothing at all"]),
        ({}, {}, {}),
    )
    r.check(
        "a pass picked next to an amount of 0 is taken: it pays nothing, whatever the pass",
        (got["pass and no amount"], got["bare pass and no amount"]),
        ({}, {}),
    )
    r.check(
        "the same on the page of the war, line by line",
        (got["inline, no pass"], got["inline, no currency"], got["inline, negative"], got["inline, fine"]),
        (["event_pass"], ["event_pass"], ["tokens"], []),
    )
    r.check("both can be filled in on the page of the war", got["inline fields"], [])
    r.check(
        "the model refuses the same without any form", got["model"], [["event_pass"], ["event_pass"], ["tokens"], []]
    )
    r.check("the table refuses an amount with no pass, whoever writes it", got["table"], True)
    r.check("a pass a rung still pays in cannot be deleted from under it", got["delete"], "protected")
    r.check("none of these attempts left a rung behind", got["left behind"], 0)


async def what_players_read(world: dict, players: dict[int, int], w: h.World):
    war, rungs = world["main"], world["rungs"]
    crew_cog = CrewCog(w.bot)

    async def this_war():
        return war

    crew_cog.current_war = this_war

    interaction = h.FakeInteraction(w, w.user(ACE))
    await CrewCog.rewards.callback(crew_cog, interaction)
    embed = interaction.sent[-1].embed
    fields = {field.name.split(" — ")[0]: field.value.split("\n") for field in embed.fields}
    mine, theirs = fields["For your own points"], fields["For your crew's place"]

    def paid_by(lines: list[str], name: str) -> str:
        """The line under a rung's name: what it pays."""
        return next(lines[index + 1] for index, line in enumerate(lines) if f"**{name}**" in line)

    r.check(
        "/crew rewards: berries, then the currency with its emoji and its name, then the treasure",
        paid_by(mine, "Veteran"),
        f"-# {format_currency(2000, False, w.bot)} · 120 {FLAKES} · 1x {NAMI}",
    )
    r.check("/crew rewards: a rung paying only currency", paid_by(mine, "Legend"), f"-# 300 {FLAKES}")
    r.check(
        "/crew rewards: a rung with no currency reads as before",
        paid_by(mine, "Rookie"),
        f"-# {format_currency(1000, False, w.bot)}",
    )
    r.check(
        "/crew rewards: the crew rungs, each in the currency of its own pass",
        (paid_by(theirs, "Winners"), paid_by(theirs, "Took the field")),
        (f"-# {format_currency(5000, False, w.bot)} · 400 {FLAKES}", f"-# 25 {SHELLS}"),
    )

    # the direct message of the payout, built the way the bot's loop builds it
    received = []
    user = w.user(ACE)

    async def send(content=None, *, embed=None, **kwargs):
        received.append(embed)

    user.send = send
    rows = [
        row
        async for row in CrewWarPayout.objects.filter(player_id=players[ACE], reward__war=war)
        .select_related("player", "crew", "reward", "reward__war")
        .order_by("pk")
    ]
    await crew_cog.tell_player(rows)
    told = {field.name: field.value for field in received[0].fields} if received else {}
    r.check(
        "the direct message lists every rung with what it paid, the currency included",
        told,
        {
            "Legend (200 points)": f"300 {FLAKES}",
            "Veteran (50 points)": f"{berries(2000)}, 120 {FLAKES}, 1x {NAMI}",
            "Rookie (1 point)": berries(1000),
            "Winners (place 1)": f"{berries(5000)}, 400 {FLAKES}",
            "Took the field (every crew that scored)": f"25 {SHELLS}",
        },
    )

    def labels() -> dict:
        loaded = CrewWarReward.objects.select_related("event_pass").get(pk=rungs["veteran"].pk)
        bare = CrewWarReward.objects.get(pk=rungs["veteran"].pk)
        listing = crew_admin.CrewWarRewardAdmin(CrewWarReward, admin.site)
        return {
            "loaded": loaded.tokens_label,
            "not loaded": bare.tokens_label,
            "none": CrewWarReward.objects.get(pk=rungs["rookie"].pk).tokens_label,
            "label": loaded.label,
            "list": (listing.tokens_text(loaded), listing.tokens_text(rungs["rookie"])),
            "column": "tokens_text" in listing.list_display,
            "wallet": wallet.format_tokens(world["passes"]["flakes"], 120),
        }

    got = await h.sync_to_async(labels)()
    r.check(
        "the rung words its currency through the wallet's own formatting",
        (got["loaded"], got["wallet"], got["none"]),
        (f"120 {FLAKES}", f"120 {FLAKES}", ""),
    )
    r.check(
        "read without its pass, it says something true instead of querying or raising",
        got["not loaded"],
        "120 pass currency",
    )
    r.check("what a rung is called has not changed", got["label"], "Veteran (50 points)")
    r.check(
        "the list of rungs in the panel has a column for it",
        (got["column"], got["list"]),
        (True, (f"120 {FLAKES}", "—")),
    )


async def main(w: h.World):
    await h.sync_to_async(clean_up)()
    before = await h.sync_to_async(foreign)()
    try:
        players = {number: (await w.player(number, money=0)).pk for number in range(1, 9)}
        world = await h.sync_to_async(build)(players)
        await r.scenario("the payout: player rungs, crew rungs, paid once", paying, world, players, w)
        await r.scenario("a failure halfway through a rung", failures, world, players, w)
        await r.scenario("no currency on the ladder, and a currency that lost its name", as_before, world, players, w)
        await r.scenario("what the panel refuses", the_panel, world, players, w)
        await r.scenario("what players read", what_players_read, world, players, w)
    finally:
        await h.sync_to_async(clean_up)()
    r.check(
        "nothing of the test is left: no war, no pass, no crew",
        (
            await CrewWar.objects.filter(name__startswith=PREFIX).acount(),
            await EventPass.objects.filter(name__startswith=PREFIX).acount(),
            await Crew.objects.filter(name__startswith=PREFIX).acount(),
        ),
        (0, 0, 0),
    )
    r.check(
        "the rungs, passes, wallet lines and payouts that are not the test's did not move",
        await h.sync_to_async(foreign)(),
        before,
    )
    r.check("no callback raised along the way", [repr(e) for e in w.errors], [])


h.run(BLOCK, main)
r.finish()
