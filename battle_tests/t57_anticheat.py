"""
`anticheat_app`: the three rules that open a case, and what a new scan does to the cases already there.

Discord writes the day an account was made into its ID. The IDs of the test players all say 2083, so the
detection is handed a made-up birth date for each of them and the real one for everybody else. Trades and
ledger rows are dated by hand, since what matters is how old the account was when it gave and how long after
an income the berries left.

The scan reads the whole scratch database, real dump included: only the test players are looked at here.
"""

import sys
from datetime import timedelta

sys.path.insert(0, "/work/battle_tests")
import harness as h  # noqa: E402
from anticheat_app import detection, source  # noqa: E402
from anticheat_app.models import Case, ScanState, TrustedAccount  # noqa: E402
from asgiref.sync import sync_to_async  # noqa: E402
from currency_app.models import BerryTransaction  # noqa: E402
from django.utils import timezone  # noqa: E402

from bd_models.models import BallInstance, BlacklistedID, Player, Trade, TradeObject  # noqa: E402

BLOCK = 57
r = h.Report("t57_anticheat")
BASE = h.ID_ROOT + BLOCK * 1000
BALL_ID = next(iter(h.BALL.values()))
NOW = timezone.now()
BORN: dict[int, object] = {}
_ids = iter(range(BASE + 1, BASE + 1000))
_real_account_created = detection.account_created
detection.account_created = lambda discord_id: BORN.get(discord_id) or _real_account_created(discord_id)


def player(days_old: float = 900, minutes: float = 0) -> Player:
    """A player whose Discord account was made that long ago."""
    discord_id = next(_ids)
    BORN[discord_id] = NOW - timedelta(days=days_old, minutes=minutes)
    return Player.objects.create(discord_id=discord_id)


def gave(giver: Player, receiver: Player, berries: int = 0, cards: int = 0, back: int = 0, days_ago: float = 1):
    trade = Trade.objects.create(player1=giver, player2=receiver, player1_money=berries, player2_money=back)
    Trade.objects.filter(pk=trade.pk).update(date=NOW - timedelta(days=days_ago))
    for _ in range(cards):
        one = BallInstance.objects.create(ball_id=BALL_ID, player=receiver, trade_player=giver)
        TradeObject.objects.create(trade=trade, ballinstance=one, player=giver)


def handed_over(giver: Player, receiver: Player, times: int, amount: int = 1600, seconds: int = 20, left: int = 0):
    """`times` days in a row: a daily claim, then the balance given to `receiver` that many seconds later."""
    for day in range(times):
        at = NOW - timedelta(days=times - day)
        for reason, change, balance, when, text in (
            ("daily", amount, amount, at, "Day 1/7 streak"),
            ("give_sent", -(amount - left), left, at + timedelta(seconds=seconds), f"Gave to {receiver.discord_id}"),
        ):
            row = BerryTransaction.objects.create(
                player=giver, amount=change, balance_after=balance, reason=reason, description=text
            )
            BerryTransaction.objects.filter(pk=row.pk).update(created_at=when)


def cases(of: Player) -> dict[str, Case]:
    return {case.kind: case for case in Case.objects.filter(player=of)}


def scenarios():
    FARM, TOGETHER, HANDOVER = Case.Kind.ALT_FARM, Case.Kind.CREATED_TOGETHER, Case.Kind.INSTANT_HANDOVER

    # -- what must stay quiet
    friend, old = player(), player(days_old=700)
    gave(old, friend, berries=50_000)
    split_a, split_b, spreader = player(), player(), player(days_old=5)
    gave(spreader, split_a, berries=10_000)
    gave(spreader, split_b, berries=10_000)
    poor_main, poor = player(), player(days_old=5)
    gave(poor, poor_main, berries=5_000)
    buyer, seller = player(), player(days_old=5)
    gave(seller, buyer, berries=40_000, back=1)  # something came back: a deal, not a gift
    aged_main, aged = player(), player(days_old=200)
    gave(aged, aged_main, berries=30_000, days_ago=100)  # the account was 100 days old when it gave
    pair_main = player()
    for minutes in (0, 30):
        gave(player(days_old=10, minutes=minutes), pair_main, cards=1)
    gave(player(days_old=10, minutes=200), pair_main, cards=1)
    few_main, few = player(), player()
    handed_over(few, few_main, times=4)
    slow_main, slow = player(), player()
    handed_over(slow, slow_main, times=6, seconds=600)
    keeps_main, keeps = player(), player()
    handed_over(keeps, keeps_main, times=6, left=800)

    # -- what must open a case
    one_main, one = player(), player(days_old=3)
    gave(one, one_main, berries=12_000, cards=2)
    gave(one, friend, berries=1_000)
    farm_main = player()
    farm = [player(days_old=20 + 5 * n) for n in range(3)]
    for account in farm:
        gave(account, farm_main, berries=40_000)
    burst_main = player()
    burst = [player(days_old=10, minutes=15 * n) for n in range(3)]
    for account in burst:
        gave(account, burst_main, cards=1)
    sweep_main, sweeper = player(), player()
    handed_over(sweeper, sweep_main, times=5)
    young_sweep_main, young_sweeper = player(), player(days_old=30)
    handed_over(young_sweeper, young_sweep_main, times=6)
    listed_main, listed = player(), player(days_old=3)
    gave(listed, listed_main, berries=20_000)
    BlacklistedID.objects.create(discord_id=listed_main.discord_id, reason="t57")
    trusted_main, trusted_feeder = player(), player(days_old=3)
    gave(trusted_feeder, trusted_main, berries=20_000)
    TrustedAccount.objects.create(player=trusted_main, note="staff test account")
    bank, bank_client = player(days_old=3), player()
    gave(bank, bank_client, berries=20_000)
    TrustedAccount.objects.create(player=bank, note="gives prizes away")

    r.section("the first scan")
    result = detection.scan()
    r.check("the scan ran", result.skipped, False)
    quiet = {
        "an old account giving to a friend": friend,
        "a young account giving to two players alike": split_a,
        "a young account giving 5,000 berries": poor_main,
        "berries given for a berry back": buyer,
        "an account 100 days old when it gave": aged_main,
        "two accounts made together and a third later": pair_main,
        "four hand-overs": few_main,
        "hand-overs ten minutes after the income": slow_main,
        "gifts that leave half the balance": keeps_main,
        "a trusted player": trusted_main,
        "a player given to by a trusted account": bank_client,
    }
    for label, who in quiet.items():
        r.check(f"no case for {label}", sorted(cases(who)), [])

    case = cases(one_main).get(FARM)
    r.ok("one young account giving 12,000 berries opens a case", case is not None)
    if case:
        r.check("  a single account is medium", case.severity, Case.Severity.MEDIUM)
        r.check("  it is to review", case.status, Case.Status.OPEN)
        r.check("  the berries are counted", (case.berries, case.cards), (12_000, 2))
        r.check("  the account is listed", [a["discord_id"] for a in case.accounts], [str(one.discord_id)])
        r.check("  with its age at the first gift", case.accounts[0]["age_days"], 2)
        r.ok("  the sentence says why", "An account created on" in case.summary, case.summary)
    case = cases(farm_main).get(FARM)
    r.ok("three young accounts open a case", case is not None)
    if case:
        r.check("  three accounts are high", case.severity, Case.Severity.HIGH)
        r.check("  all three are listed", len(case.accounts), 3)
        r.ok("  the sentence counts them", case.summary.startswith("3 accounts under 60 days old"), case.summary)
    r.check("  made days apart, they are not 'created together'", TOGETHER in cases(farm_main), False)
    case = cases(burst_main).get(TOGETHER)
    r.ok("three accounts made within the hour open a case", case is not None)
    if case:
        r.check("  treasures only, three accounts: medium", case.severity, Case.Severity.MEDIUM)
        r.ok("  the sentence says so", "created within the same hour" in case.summary, case.summary)
    r.check("  without berries it is not alt farming", FARM in cases(burst_main), False)
    case = cases(sweep_main).get(HANDOVER)
    r.ok("five hand-overs open a case", case is not None)
    if case:
        r.check("  from an old account: low", case.severity, Case.Severity.LOW)
        r.check("  counted", (case.accounts[0]["times"], case.berries), (5, 8_000))
    case = cases(young_sweep_main).get(HANDOVER)
    r.check("hand-overs from a young account: medium", case.severity if case else None, Case.Severity.MEDIUM)
    case = cases(listed_main).get(FARM)
    r.check("a blacklisted player's case is closed as confirmed", case.status if case else None, "confirmed")

    r.section("the next scans")
    Case.objects.filter(player=one_main).update(status=Case.Status.DISMISSED, note="a brother")
    Case.objects.filter(player=farm_main).update(status=Case.Status.CONFIRMED)
    gave(farm[0], farm_main, berries=5_000)
    detection.scan()
    case = cases(one_main)[FARM]
    r.check("a dismissed case stays dismissed", (case.status, case.note), (Case.Status.DISMISSED, "a brother"))
    case = cases(farm_main)[FARM]
    r.check("a confirmed case stays confirmed, figures updated", (case.status, case.berries), ("confirmed", 125_000))
    r.check("no case is written twice", Case.objects.filter(player=farm_main, kind=FARM).count(), 1)
    gave(player(days_old=2), one_main, berries=15_000)
    result = detection.scan()
    case = cases(one_main)[FARM]
    r.check("a dismissed case comes back when one more account gives", case.status, Case.Status.OPEN)
    r.ok("  and says so in its notes", "a brother" in case.note and "Reopened" in case.note, case.note)
    r.check("  two accounts now", len(case.accounts), 2)
    TrustedAccount.objects.create(player=burst_main)
    detection.scan()
    r.check("trusting a player removes their open case", sorted(cases(burst_main)), [])
    BlacklistedID.objects.create(discord_id=sweep_main.discord_id, reason="t57")
    detection.scan()
    r.check("blacklisting a player closes their open case", cases(sweep_main)[HANDOVER].status, "confirmed")

    r.section("what the Suspicions page reads")
    ScanState.objects.filter(pk=1).update(started_at=NOW - timedelta(minutes=2), finished_at=timezone.now(), error="")
    started = []
    source._scan_in_thread = lambda: started.append(1)
    r.check("a recent scan is not run again", source.refresh_if_stale(), False)
    shown = {case.discord_id: case for case in source.open_cases()}
    r.check("no scan was started by reading", started, [])
    mine = shown.get(one_main.discord_id)
    r.ok("an open case is shown", mine is not None)
    if mine:
        r.check("  as its kind in words", mine.kind, "Alt farming")
        r.check("  linked to the player", mine.player_pk, one_main.pk)
        r.check("  with the accounts involved", len(mine.related_discord_ids), 2)
        r.ok("  and a link to the case", any("/anticheat_app/case/" in e.url for e in mine.evidence), mine.evidence)
    r.check("a confirmed case is not shown", farm_main.discord_id in shown, False)
    r.check("a blacklisted player is not shown", listed_main.discord_id in shown, False)
    ScanState.objects.filter(pk=1).update(finished_at=NOW - timedelta(hours=2), started_at=NOW - timedelta(hours=2))
    r.check("an old scan is run again on the side", source.refresh_if_stale(), True)
    source._starting.acquire(timeout=5)
    source._starting.release()
    r.check("  once", source.refresh_if_stale(), False)

    BlacklistedID.objects.filter(discord_id__gte=BASE, discord_id__lt=BASE + 1000).delete()


async def main(world):
    await sync_to_async(scenarios)()


BlacklistedID.objects.filter(discord_id__gte=BASE, discord_id__lt=BASE + 1000).delete()
try:
    h.run(BLOCK, main)
finally:
    BlacklistedID.objects.filter(discord_id__gte=BASE, discord_id__lt=BASE + 1000).delete()
r.finish()
