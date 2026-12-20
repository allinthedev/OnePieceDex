"""
`scripts/return_scammed_cards.py` and the admin `dropinv` command.

The script is run the way the owner runs it, piped into `python3 -m django shell` in a process of its own:
once as a dry run with a pot too small, which must leave the database as it was, then for real, then again
to see that a second run moves nothing. Three blacklisted players, two victims, one accomplice named in SKIP
and the staff account that inherits what is left.

The drop command is then called on the keeper: the real spawn view is used, with only the posting in a
channel stubbed, and a card is caught through it.
"""

import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, "/work/battle_tests")
import harness as h  # noqa: E402
from auction_house_app.models import AuctionListing, AuctionOffer, DirectSaleRecord  # noqa: E402
from currency_app.models import BerryTransaction  # noqa: E402
from django.utils import timezone  # noqa: E402
from eventpass_app.models import EventPass, PassWallet  # noqa: E402

from ballsdex.packages.admin import balls as admin_balls  # noqa: E402
from ballsdex.packages.admin.flags import DropInventoryFlags  # noqa: E402
from ballsdex.packages.countryballs.countryball import BallSpawnView  # noqa: E402
from bd_models.models import BallInstance, BlacklistedID, Player, Trade, TradeObject  # noqa: E402

BLOCK = 55
r = h.Report("t55_restitution")
PREFIX = "ZZTEST55 "
BASE = h.ID_ROOT + BLOCK * 1000
B1, B2, KEEPER, V1, V2, HEIR, SKIPPED, OTHER, CATCHER = (BASE + n for n in range(1, 10))
BAD = (B1, B2, KEEPER)
SCRIPT = next(
    (
        path
        for path in (Path("/work/scripts/return_scammed_cards.py"), Path(__file__).parent / "zz_return.py")
        if path.is_file()
    ),
    None,
)
BALL_ID = next(iter(h.BALL.values()))
SPECIAL_ID = next(iter(h.SPECIAL.values()))


def clean_up():
    BlacklistedID.objects.filter(discord_id__gte=BASE, discord_id__lt=BASE + 1000).delete()
    EventPass.objects.filter(name__startswith=PREFIX).delete()


def card(owner: Player, **more) -> BallInstance:
    return BallInstance.objects.create(ball_id=BALL_ID, player=owner, **more)


def gave(giver: Player, receiver: Player, *cards: BallInstance, berries: int = 0, back: int = 0) -> Trade:
    """A trade on record: `giver` hands the cards and `berries`, `receiver` hands `back` berries."""
    trade = Trade.objects.create(player1=giver, player2=receiver, player1_money=berries, player2_money=back)
    for one in cards:
        TradeObject.objects.create(trade=trade, ballinstance=one, player=giver)
        BallInstance.all_objects.filter(pk=one.pk).update(player=receiver, trade_player=giver)
    return trade


def build() -> dict:
    p = {discord_id: Player.objects.create(discord_id=discord_id) for discord_id in range(BASE + 1, BASE + 10)}
    for discord_id in BAD:
        BlacklistedID.objects.create(discord_id=discord_id, reason="t55")
    b1, b2, keeper, v1, v2, skipped, other = (p[i] for i in (B1, B2, KEEPER, V1, V2, SKIPPED, OTHER))
    c = {}
    # given by a victim, still there, favorite and up at the auction house
    c["given"] = card(v1, favorite=True)
    gave(v1, b1, c["given"])
    # given by a victim, then passed between them
    c["passed"] = card(v1, special_id=SPECIAL_ID)
    gave(v1, b1, c["passed"])
    gave(b1, b2, c["passed"])
    # a fair trade both ways: the victim gets the card back and keeps what came the other way
    c["swapped"], c["swap_price"] = card(v2), card(b2)
    gave(v2, b2, c["swapped"])
    gave(b2, v2, c["swap_price"])
    # their own
    c["own_special"] = card(b1, special_id=SPECIAL_ID, favorite=True)
    c["own_framed"] = card(b2, extra_data={"card": "frames/x.png", "name": "Some frame"})
    c["own_plain"] = card(b2)
    c["keeper_special"] = card(keeper, special_id=SPECIAL_ID)
    c["keeper_plain"] = card(keeper)
    # given, handed back, then back on their account without a trade (bought at the auction house): theirs
    c["bought"] = card(v2, special_id=SPECIAL_ID)
    gave(v2, b1, c["bought"])
    gave(b1, v2, c["bought"])
    BallInstance.all_objects.filter(pk=c["bought"].pk).update(player=b1)
    # already gone: passed on to somebody else, or deleted
    c["gone"] = card(v1)
    gave(v1, b1, c["gone"])
    gave(b1, other, c["gone"])
    c["deleted"] = card(v1, special_id=SPECIAL_ID)
    gave(v1, keeper, c["deleted"])
    BallInstance.all_objects.filter(pk=c["deleted"].pk).update(deleted=True)
    # deleted too, but sold to Buggy, or their own: those stay deleted
    c["sold"] = card(v1)
    gave(v1, b2, c["sold"])
    BallInstance.all_objects.filter(pk=c["sold"].pk).update(deleted=True)
    DirectSaleRecord.objects.create(player=b2, server_id=1, instance_id=c["sold"].pk, ball_name="x", price=5)
    c["own_deleted"] = card(b1, special_id=SPECIAL_ID, deleted=True)
    c["own_deleted_plain"] = card(b1, deleted=True)
    # from an accomplice named in SKIP: not handed back
    c["accomplice"] = card(skipped, special_id=SPECIAL_ID)
    gave(skipped, b1, c["accomplice"])

    # berries: v1 gave 1000, v2 gave 3000 and got 200 back, the accomplice gave 5000
    gave(v1, b1, berries=1000)
    gave(v2, b2, berries=3000, back=200)
    gave(skipped, b1, berries=5000)
    gave(b1, b2, berries=900)

    # the auction house: a listing of theirs with a victim's bid on it, and a bid of their own elsewhere
    now = timezone.now()
    c["given"].locked = now
    c["given"].save(update_fields=["locked"])
    listing = AuctionListing.objects.create(
        instance=c["given"],
        seller=b1,
        server_id=1,
        asking_price=100,
        duration_minutes=60,
        expires_at=now + timedelta(hours=1),
    )
    AuctionOffer.objects.create(listing=listing, buyer=v2, amount=700)
    c["elsewhere"] = card(other, locked=now)
    theirs = AuctionListing.objects.create(
        instance=c["elsewhere"],
        seller=other,
        server_id=1,
        asking_price=100,
        duration_minutes=60,
        expires_at=now + timedelta(hours=1),
    )
    AuctionOffer.objects.create(listing=theirs, buyer=keeper, amount=400)

    event_pass = EventPass.objects.create(
        name=PREFIX + "pass",
        status=EventPass.Status.ACTIVE,
        starts_at=now - timedelta(days=1),
        ends_at=now + timedelta(days=10),
        currency_name="Snowflakes",
    )
    PassWallet.objects.create(event_pass=event_pass, player=b1, balance=300, earned=900)
    PassWallet.objects.create(event_pass=event_pass, player=b2, balance=50, earned=50)
    return {"p": p, "c": c, "pass": event_pass, "listing": listing, "theirs": theirs}


def set_money(**amounts):
    for discord_id, amount in amounts.items():
        Player.objects.filter(discord_id=int(discord_id)).update(money=amount)


def snapshot() -> dict:
    players = Player.objects.filter(discord_id__gte=BASE, discord_id__lt=BASE + 1000)
    return {
        "money": dict(players.values_list("discord_id", "money")),
        "cards": {
            row[0]: row[1:]
            for row in BallInstance.all_objects.filter(player__in=players).values_list(
                "pk", "player__discord_id", "deleted", "favorite", "locked", "trade_player_id"
            )
        },
        "trades": Trade.objects.filter(player1__in=players).count(),
        "ledger": BerryTransaction.objects.filter(player__in=players).count(),
        "wallets": dict(PassWallet.objects.filter(player__in=players).values_list("player__discord_id", "balance")),
        "offers": dict(AuctionOffer.objects.filter(buyer__in=players).values_list("pk", "status")),
    }


def run_script(apply: bool, **more) -> str:
    env = dict(
        os.environ,
        IDS=",".join(str(i) for i in BAD),
        KEEPER=str(KEEPER),
        HEIR=str(HEIR),
        SKIP=str(SKIPPED),
        APPLY="1" if apply else "",
        **more,
    )
    with SCRIPT.open("rb") as source:
        done = subprocess.run(
            [sys.executable, "-m", "django", "shell"], stdin=source, capture_output=True, timeout=600, env=env
        )
    out = done.stdout.decode()
    if done.returncode:
        print(out, done.stderr.decode())
    r.check("the script ends without an error", done.returncode, 0)
    return out


def owner(one: BallInstance) -> int:
    return BallInstance.all_objects.values_list("player__discord_id", flat=True).get(pk=one.pk)


def state(one: BallInstance) -> tuple:
    return BallInstance.all_objects.values_list("player__discord_id", "deleted", "favorite", "locked").get(pk=one.pk)


def money(discord_id: int) -> int:
    return Player.objects.values_list("money", flat=True).get(discord_id=discord_id)


def script_part():
    made = build()
    c = made["c"]

    r.section("a dry run, with a pot that does not cover what is owed")
    set_money(**{str(B1): 500, str(B2): 900, str(KEEPER): 200, str(V2): 10})
    before = snapshot()
    out = run_script(apply=False)
    r.check("it says it is a dry run", "DRY RUN" in out and "the database is as it was" in out, True)
    r.check("and nothing moved", snapshot(), before)
    # pot: 500 + 900 + 200 + the 400 of their own bid = 2000, owed 4000
    r.check("everybody gets the same share", "everybody gets 50.00%" in out, True)
    r.check("v1 would get half", f"{V1} is owed 1000, gets 500" in out, True)
    r.check("v2 would get half", f"{V2} is owed 3000, gets 1500" in out, True)
    r.check("nothing would be left for the heir", f"Given to {HEIR}: 0 berries" in out, True)

    r.section("a dry run that leaves the deleted cards alone")
    env_out = run_script(apply=False, KEEP_DELETED="1")
    r.check(
        "three cards would go back, none restored",
        "total: 3 card(s) to 2 player(s), 0 of them restored" in env_out,
        True,
    )

    r.section("a dry run that leaves their own deleted cards of one treasure deleted")
    from bd_models.models import Ball

    name = Ball.objects.get(pk=BALL_ID).country
    left_out = run_script(apply=False, LEAVE_DELETED=name.upper())
    r.check("their own deleted special is not restored", f"1 deleted card(s) of {name} left deleted" in left_out, True)
    r.check("so the keeper would have five", f"total: 5 card(s) on {KEEPER}, 0 of them restored" in left_out, True)
    r.check(
        "the victim's deleted one still goes back",
        "total: 4 card(s) to 2 player(s), 1 of them restored" in left_out,
        True,
    )

    r.section("for real, with enough in the pot")
    set_money(**{str(B1): 2500, str(B2): 2500, str(KEEPER): 0})
    out = run_script(apply=True)
    r.check("it says it wrote", "Done, written." in out, True)
    r.check("a given card is back, unlocked, no favorite", state(c["given"]), (V1, False, False, None))
    r.check("one passed between them goes to who gave it first", owner(c["passed"]), V1)
    r.check("a swapped card is back too", owner(c["swapped"]), V2)
    r.check("and the victim keeps what came the other way", owner(c["swap_price"]), V2)
    r.check("their own special goes to the keeper, no favorite", state(c["own_special"]), (KEEPER, False, False, None))
    r.check("a framed card counts as special", state(c["own_framed"])[:2], (KEEPER, False))
    r.check("the keeper's own special stays", state(c["keeper_special"])[:2], (KEEPER, False))
    r.check("one bought back is theirs, special: the keeper", state(c["bought"])[:2], (KEEPER, False))
    r.check("the accomplice gets nothing back", state(c["accomplice"])[:2], (KEEPER, False))
    r.check("a plain card of theirs is deleted", state(c["own_plain"])[:2], (B2, True))
    r.check("the keeper's plain card too", state(c["keeper_plain"])[:2], (KEEPER, True))
    r.check("a card passed on to somebody else is left alone", state(c["gone"])[:2], (OTHER, False))
    r.check("a deleted one is restored and goes back", state(c["deleted"])[:2], (V1, False))
    r.check("one sold to Buggy stays deleted", state(c["sold"])[:2], (B2, True))
    r.check("a deleted special of their own is restored for the keeper", state(c["own_deleted"])[:2], (KEEPER, False))
    r.check("a deleted plain card of theirs stays deleted", state(c["own_deleted_plain"])[:2], (B1, True))
    r.check("the script says which were restored", "(was marked deleted, restored)" in out, True)
    r.check("and what was sold", "1 deleted card(s) were sold to Buggy" in out, True)
    last = TradeObject.objects.filter(ballinstance=c["passed"]).order_by("-pk").first()
    r.check("the return is a trade on record", (last.player.discord_id, last.trade.player2.discord_id), (B2, V1))

    r.check("their listing is withdrawn", AuctionListing.objects.get(pk=made["listing"].pk).status, "cancelled")
    r.check("the bid on it is returned", AuctionOffer.objects.get(listing=made["listing"]).status, "refunded")
    r.check("their own bid is cancelled", AuctionOffer.objects.get(listing=made["theirs"]).status, "cancelled")
    r.check("somebody else's listing still runs", AuctionListing.objects.get(pk=made["theirs"].pk).status, "active")
    # pot: 2500 + 2500 + 0 + 400 = 5400, owed 4000
    r.check("v1 has their berries back", money(V1), 1000)
    r.check("v2 too, with the bid", money(V2), 10 + 700 + 3000)
    r.check("the accomplice has nothing", money(SKIPPED), 0)
    r.check("the heir has what was left", money(HEIR), 1400)
    r.check("they hold nothing", [money(i) for i in BAD], [0, 0, 0])
    heir_wallet = PassWallet.objects.get(player__discord_id=HEIR, event_pass=made["pass"])
    r.check("the event currency went to the heir", heir_wallet.balance, 350)
    r.check("without counting as earned", heir_wallet.earned, 0)
    r.check(
        "and left their wallets",
        list(PassWallet.objects.filter(player__discord_id__in=BAD).values_list("balance", flat=True)),
        [0, 0],
    )
    left = BallInstance.objects.filter(player__discord_id__in=BAD)
    r.check("all they still hold is the keeper's specials", {owner(one) for one in left}, {KEEPER})
    r.check("six of them", left.count(), 6)
    r.check(
        "the summary counts the cards returned", "Treasures returned to their owner: 4, to 2 player(s)" in out, True
    )
    r.check("how many of them were restored", "marked deleted and restored: 1" in out, True)
    r.check("the berries", "Berries returned: 4000 of 4000 owed, to 2 player(s)" in out, True)
    r.check("what the heir gets", f"Given to {HEIR}: 1400 berries, 350 of" in out, True)
    r.check(
        "and what is left on the keeper",
        f"Left in the inventory of {KEEPER}: 6 treasure(s), 1 of them restored" in out,
        True,
    )
    listed = out.split(f"== Inventory of {KEEPER} after this run ==")[1]
    r.check("the keeper's inventory is listed card by card", listed.count("#"), 6)
    r.check(
        "each with its bonuses, and the total", "ATK +0%  HP +0%" in listed and "total: 6 treasure(s)" in listed, True
    )
    r.check("nothing unexpected is reported", "!!" in out, False)

    r.section("a second run")
    before = snapshot()
    out = run_script(apply=True)
    after = snapshot()
    r.check("no card moves", after["cards"], before["cards"])
    r.check("no berry moves", after["money"], before["money"])
    r.check("no trade is written", after["trades"], before["trades"])
    r.check("it says so", "Treasures returned to their owner: 0" in out, True)
    return made


class Answer:
    says = True

    def __init__(self, *args, **kwargs):
        self.value = None

    async def wait(self):
        self.value = Answer.says


class Spawned(BallSpawnView):
    """The real spawn view, posting nowhere."""

    made: list = []
    works = True

    async def spawn(self, channel) -> bool:
        if not Spawned.works:
            return False
        self.message = SimpleNamespace(id=1, created_at=timezone.now(), channel=channel)
        Spawned.made.append(self)
        return True


class Ctx:
    def __init__(self, bot):
        self.bot = bot
        self.author = h.FakeUser(BASE + 500, "admin")
        self.sent: list[str] = []

    async def send(self, content=None, **kwargs):
        self.sent.append(content or "")


async def drop_part(w: h.World, made: dict):
    w.bot.cogs["CountryBallsSpawner"] = SimpleNamespace(countryball_cls=Spawned)
    keeper_user = h.FakeUser(KEEPER, "keeper")
    channel = SimpleNamespace(id=BASE + 901, mention="#drops", name="drops")
    flags = DropInventoryFlags()
    flags.special, flags.n, flags.minutes = None, 3, 90
    real_confirm, real_pause = admin_balls.ConfirmChoiceView, admin_balls.DROP_INVENTORY_PAUSE
    admin_balls.ConfirmChoiceView, admin_balls.DROP_INVENTORY_PAUSE = Answer, 0
    held = BallInstance.objects.filter(player__discord_id=KEEPER)
    try:
        r.section("refused")
        Answer.says = False
        ctx = Ctx(w.bot)
        await admin_balls.balls_dropinv.callback(ctx, keeper_user, channel, flags=flags)
        r.check("nothing is dropped", len(Spawned.made), 0)
        r.check("the question says how many", "drop 3 of the 6" in ctx.sent[0], True)

        r.section("the first three")
        Answer.says = True
        ctx = Ctx(w.bot)
        await admin_balls.balls_dropinv.callback(ctx, keeper_user, channel, flags=flags)
        r.check("three are out", len(Spawned.made), 3)
        r.check("each for the time asked", {view.timeout for view in Spawned.made}, {90 * 60})
        r.check("they still belong to the keeper", await held.acount(), 6)
        r.check("the admin is told", "3 " in ctx.sent[-1] and "3 more to go" in ctx.sent[-1], True)

        r.section("again, while those wait")
        flags.n = 500
        ctx = Ctx(w.bot)
        await admin_balls.balls_dropinv.callback(ctx, keeper_user, channel, flags=flags)
        r.check("only the three others go out", len(Spawned.made), 6)
        r.check("the three waiting are skipped", "3 skipped" in ctx.sent[-1], True)

        r.section("caught")
        view = Spawned.made[0]
        caught = view.ballinstance
        catcher = h.FakeUser(CATCHER, "catcher")
        got, _ = await view.catch_ball(catcher, player=None, guild=None)
        fresh = await BallInstance.objects.select_related("player", "trade_player").aget(pk=caught.pk)
        r.check("it is the same card", got.pk, caught.pk)
        r.check("it changed hands", fresh.player.discord_id, CATCHER)
        r.check("with what it carried", (fresh.special_id, fresh.extra_data), (caught.special_id, caught.extra_data))
        r.check("unlocked", fresh.locked, None)
        r.check("the keeper has five left", await held.acount(), 5)

        r.section("a channel the bot cannot post in")
        for view in Spawned.made[1:]:
            await view.ballinstance.unlock()
        Spawned.works = False
        ctx = Ctx(w.bot)
        await admin_balls.balls_dropinv.callback(ctx, keeper_user, channel, flags=flags)
        r.check("it stops and says so", "could not post" in ctx.sent[-1], True)
        r.check("and leaves no card locked", await held.filter(locked__isnull=False).acount(), 0)

        r.section("nobody")
        ctx = Ctx(w.bot)
        await admin_balls.balls_dropinv.callback(ctx, h.FakeUser(BASE + 777, "ghost"), channel, flags=flags)
        r.check("a user without a profile is refused", "does not have a player profile" in ctx.sent[-1], True)
    finally:
        admin_balls.ConfirmChoiceView, admin_balls.DROP_INVENTORY_PAUSE = real_confirm, real_pause
        for view in Spawned.made:
            view.stop()


async def main(w: h.World):
    await h.sync_to_async(clean_up)()
    try:
        if SCRIPT is None:
            r.check("the script is found", False, True)
            return
        made = await h.sync_to_async(script_part)()
        await drop_part(w, made)
    finally:
        await h.sync_to_async(clean_up)()
    r.check(
        "no blacklist entry of the test is left", await BlacklistedID.objects.filter(discord_id__gte=BASE).acount(), 0
    )
    r.check("no callback raised along the way", [repr(e) for e in w.errors], [])
    r.finish()


h.run(BLOCK, main)
