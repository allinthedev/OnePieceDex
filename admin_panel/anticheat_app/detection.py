"""
Finds players fed by accounts they own, from the trades and the berry ledger already on record.

Cheating on this bot mostly looks the same: someone opens fresh Discord accounts, collects what a new account
gets for free (daily claim, first achievements, event pass, treasures sold to Buggy) and hands it to their main
account. Three things give that away, each one a kind of case:

Alt farming
    An account less than 60 days old when it first gave, that has given away 10,000 berries or more, 80% of
    them to one player. One such account is enough to open a case on the player who receives.

Accounts created together
    Three or more Discord accounts created within the same hour, all less than 60 days old when they first
    gave, all giving berries or treasures to the same player.

Instant hand-over
    An account that, five times or more, gave its whole balance to the same player within two minutes of
    earning it. Old accounts do this too, between friends, so on its own it is the weakest of the three.

What is deliberately not a rule: a trade where only one side gives. 97% of the trades of this bot look like
that, cheaters and honest players alike.

A case is a lead for staff, never a sanction. Nothing here blacklists, deletes or takes anything back.
"""

from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from django.db import connection, transaction
from django.utils import timezone

from bd_models.models import BlacklistedID

from .models import Case, ScanState, TrustedAccount

YOUNG_DAYS = 60  # how old an account may be at its first gift and still count as freshly made
FARM_MIN_BERRIES = 10_000  # what an account must have given away before it is looked at
FARM_SHARE = 0.8  # the part of it that must have gone to one player
BURST_WINDOW = timedelta(hours=1)
BURST_MIN_ACCOUNTS = 3
HANDOVER_WINDOW_SECONDS = 120
HANDOVER_MIN_TIMES = 5
HANDOVER_LEFTOVER = 0.05  # the balance left after the gift, as a part of the gift
MAX_ACCOUNTS_KEPT = 60  # a case keeps the biggest givers, the summary still counts them all
ADVISORY_LOCK = 0x0A27_1C4E  # one scan at a time, across every process of the panel

DISCORD_EPOCH_MS = 1_420_070_400_000

# every one-way transfer between two players, cards and berries, summed per pair
EDGES_SQL = """
WITH sides AS (
    SELECT t.id, t.date, t.player1_id AS p1, t.player2_id AS p2, t.player1_money AS m1, t.player2_money AS m2,
           count(o.id) FILTER (WHERE o.player_id = t.player1_id) AS n1,
           count(o.id) FILTER (WHERE o.player_id = t.player2_id) AS n2
    FROM trade t LEFT JOIN tradeobject o ON o.trade_id = t.id
    GROUP BY t.id
), gift AS (
    SELECT p1 AS giver, p2 AS receiver, n1 AS cards, m1 AS berries, date FROM sides
    WHERE (n1 > 0 OR m1 > 0) AND n2 = 0 AND m2 = 0
    UNION ALL
    SELECT p2, p1, n2, m2, date FROM sides
    WHERE (n2 > 0 OR m2 > 0) AND n1 = 0 AND m1 = 0
), edge AS (
    SELECT giver, receiver, sum(cards) AS cards, sum(berries) AS berries, min(date) AS first, max(date) AS last
    FROM gift WHERE giver <> receiver GROUP BY giver, receiver
)
SELECT e.giver, g.discord_id, e.receiver, e.cards, e.berries, e.first, e.last,
       sum(e.berries) OVER (PARTITION BY e.giver) AS given_away
FROM edge e JOIN player g ON g.id = e.giver
"""

# a gift of berries that empties the balance right after an income, counted per giver and receiver
HANDOVER_SQL = """
WITH ledger AS (
    SELECT player_id, created_at, amount, balance_after, reason, description,
           lag(created_at) OVER w AS previous_at, lag(amount) OVER w AS previous_amount
    FROM berrytransaction
    WINDOW w AS (PARTITION BY player_id ORDER BY created_at, id)
)
SELECT l.player_id, g.discord_id, r.id, count(*), sum(-l.amount), min(l.created_at), max(l.created_at)
FROM ledger l
JOIN player g ON g.id = l.player_id
JOIN player r ON r.discord_id = substring(l.description FROM '([0-9]{15,20})')::bigint
WHERE l.reason = 'give_sent' AND l.amount < 0 AND l.previous_amount > 0
  AND l.created_at - l.previous_at <= make_interval(secs => %s)
  AND l.balance_after <= %s * -l.amount
GROUP BY l.player_id, g.discord_id, r.id
HAVING count(*) >= %s
"""


@dataclass(slots=True)
class Result:
    open_cases: int = 0
    created: int = 0
    reopened: int = 0
    removed: int = 0
    closed: int = 0
    seconds: float = 0.0
    skipped: bool = False  # another scan was already running


@dataclass(slots=True)
class Gift:
    """What one account gave to one player, over all their one-way transfers."""

    giver: int
    discord_id: int
    receiver: int
    cards: int
    berries: int
    first: datetime
    last: datetime
    given_away: int = 0  # berries this account gave to everyone
    times: int = 0  # for hand-overs: how many times

    @property
    def created(self) -> datetime:
        return account_created(self.discord_id)

    @property
    def age_days(self) -> float:
        return (self.first - self.created).total_seconds() / 86400

    @property
    def young(self) -> bool:
        return self.age_days < YOUNG_DAYS


@dataclass(slots=True)
class Finding:
    kind: str
    severity: str
    score: int
    summary: str
    gifts: list[Gift]


def account_created(discord_id: int) -> datetime:
    """When Discord created the account: the date is written in the ID itself."""
    return datetime.fromtimestamp(((discord_id >> 22) + DISCORD_EPOCH_MS) / 1000, tz=UTC)


def plural(count: int, word: str) -> str:
    return f"{count:,} {word}{'' if count == 1 else 's'}"


def alt_farm(gifts: list[Gift]) -> Finding | None:
    feeders = [
        gift
        for gift in gifts
        if gift.young and gift.given_away >= FARM_MIN_BERRIES and gift.berries >= FARM_SHARE * gift.given_away
    ]
    if not feeders:
        return None
    berries = sum(gift.berries for gift in feeders)
    cards = sum(gift.cards for gift in feeders)
    if len(feeders) == 1:
        only = feeders[0]
        who = (
            f"An account created on {only.created:%d %b %Y}, {max(0, round(only.age_days))} day(s) before its "
            f"first gift, sent {plural(berries, 'berry').replace('berrys', 'berries')}"
        )
    else:
        who = (
            f"{len(feeders)} accounts under {YOUNG_DAYS} days old sent "
            f"{plural(berries, 'berry').replace('berrys', 'berries')}"
        )
    summary = (
        f"{who} and {plural(cards, 'treasure')} to this player, at least {FARM_SHARE:.0%} of all the berries "
        f"{'it' if len(feeders) == 1 else 'each'} ever gave away."
    )
    high = len(feeders) >= 3 or berries >= 100_000
    return Finding(
        Case.Kind.ALT_FARM,
        Case.Severity.HIGH if high else Case.Severity.MEDIUM,
        min(100, 45 + 5 * min(len(feeders), 6) + min(25, berries // 20_000)),
        summary,
        feeders,
    )


def created_together(gifts: list[Gift]) -> Finding | None:
    young = sorted((gift for gift in gifts if gift.young), key=lambda gift: gift.created)
    grouped: set[int] = set()
    bursts = 0
    end = 0
    last_marked = -1
    for start, gift in enumerate(young):
        end = max(end, start)
        while end + 1 < len(young) and young[end + 1].created - gift.created <= BURST_WINDOW:
            end += 1
        if end - start + 1 >= BURST_MIN_ACCOUNTS:
            if start > last_marked:
                bursts += 1
            grouped.update(range(start, end + 1))
            last_marked = end
    if not grouped:
        return None
    together = [young[index] for index in sorted(grouped)]
    berries = sum(gift.berries for gift in together)
    cards = sum(gift.cards for gift in together)
    days = sorted({gift.created.date() for gift in together})
    when = f"on {days[0]:%d %b %Y}" if len(days) == 1 else f"between {days[0]:%d %b %Y} and {days[-1]:%d %b %Y}"
    groups = "within the same hour" if bursts == 1 else f"in {bursts} groups, each within one hour"
    summary = (
        f"{len(together)} Discord accounts created {groups} ({when}) all gave to this player: "
        f"{plural(berries, 'berry').replace('berrys', 'berries')} and {plural(cards, 'treasure')}."
    )
    high = len(together) >= 5 or berries >= FARM_MIN_BERRIES
    return Finding(
        Case.Kind.CREATED_TOGETHER,
        Case.Severity.HIGH if high else Case.Severity.MEDIUM,
        min(100, 50 + 4 * min(len(together), 10) + min(10, berries // 50_000)),
        summary,
        together,
    )


def instant_handover(handovers: list[Gift]) -> Finding | None:
    if not handovers:
        return None
    berries = sum(gift.berries for gift in handovers)
    times = sum(gift.times for gift in handovers)
    young = sum(1 for gift in handovers if gift.young)
    accounts = "An account" if len(handovers) == 1 else f"{len(handovers)} accounts"
    summary = (
        f"{accounts} gave this player {'its' if len(handovers) == 1 else 'their'} whole balance within "
        f"{HANDOVER_WINDOW_SECONDS // 60} minutes of earning it, {times} times in all "
        f"({plural(berries, 'berry').replace('berrys', 'berries')})."
    )
    if young:
        summary += f" {young} of them {'was' if young == 1 else 'were'} under {YOUNG_DAYS} days old when it started."
    return Finding(
        Case.Kind.INSTANT_HANDOVER,
        Case.Severity.MEDIUM if young else Case.Severity.LOW,
        min(100, 20 + 5 * min(len(handovers), 6) + (15 if young else 0) + min(20, times // 10)),
        summary,
        handovers,
    )


def find() -> dict[int, list[Finding]]:
    """Every finding, by the primary key of the player who receives. Reads only."""
    trusted = set(TrustedAccount.objects.values_list("player_id", flat=True))
    received: dict[int, list[Gift]] = defaultdict(list)
    handed: dict[int, list[Gift]] = defaultdict(list)
    with connection.cursor() as cursor:
        cursor.execute(EDGES_SQL)
        for giver, discord_id, receiver, cards, berries, first, last, given_away in cursor.fetchall():
            if giver in trusted or receiver in trusted:
                continue
            received[receiver].append(
                Gift(giver, discord_id, receiver, int(cards), int(berries), first, last, int(given_away))
            )
        cursor.execute(HANDOVER_SQL, [HANDOVER_WINDOW_SECONDS, HANDOVER_LEFTOVER, HANDOVER_MIN_TIMES])
        for giver, discord_id, receiver, times, berries, first, last in cursor.fetchall():
            if giver in trusted or receiver in trusted or giver == receiver:
                continue
            handed[receiver].append(Gift(giver, discord_id, receiver, 0, int(berries), first, last, times=times))

    findings: dict[int, list[Finding]] = defaultdict(list)
    for receiver, gifts in received.items():
        for rule in (alt_farm, created_together):
            if finding := rule(gifts):
                findings[receiver].append(finding)
    for receiver, handovers in handed.items():
        if finding := instant_handover(handovers):
            findings[receiver].append(finding)
    return findings


def account_rows(gifts: list[Gift], blacklisted: set[int]) -> list[dict[str, Any]]:
    kept = sorted(gifts, key=lambda gift: (-gift.berries, -gift.cards))[:MAX_ACCOUNTS_KEPT]
    return [
        {
            "discord_id": str(gift.discord_id),  # a string: these IDs are too long for JavaScript numbers
            "created": gift.created.isoformat(timespec="minutes"),
            "age_days": max(0, round(gift.age_days)),
            "berries": gift.berries,
            "cards": gift.cards,
            "times": gift.times,
            "first": gift.first.isoformat(timespec="minutes"),
            "last": gift.last.isoformat(timespec="minutes"),
            "blacklisted": gift.discord_id in blacklisted,
        }
        for gift in kept
    ]


def scan() -> Result:
    """
    Run the detection and bring the cases up to date.

    A case found again has its figures rewritten and keeps the decision staff took. A dismissed case comes back
    to review only when more accounts give than when it was dismissed. An open case that is no longer found is
    removed, and an open case on a player who has since been blacklisted is closed as confirmed.
    """
    started = time.monotonic()
    now = timezone.now()
    result = Result()
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_xact_lock(%s)", [ADVISORY_LOCK])
            if not cursor.fetchone()[0]:  # pyright: ignore[reportOptionalSubscript]
                result.skipped = True
                return result
        state = ScanState.load()
        state.started_at = now
        state.error = ""
        state.save(update_fields=("started_at", "error"))

        findings = find()
        blacklisted = set(BlacklistedID.objects.values_list("discord_id", flat=True))
        existing = {(case.player_id, case.kind): case for case in Case.objects.select_related("player")}
        seen: set[tuple[int, str]] = set()

        for player_id, player_findings in findings.items():
            for finding in player_findings:
                key = (player_id, finding.kind)
                seen.add(key)
                values = {
                    "severity": finding.severity,
                    "score": finding.score,
                    "summary": finding.summary,
                    "accounts": account_rows(finding.gifts, blacklisted),
                    "berries": sum(gift.berries for gift in finding.gifts),
                    "cards": sum(gift.cards for gift in finding.gifts),
                    "last_seen": now,
                    "last_activity": max(gift.last for gift in finding.gifts),
                }
                case = existing.get(key)
                if case is None:
                    case = Case.objects.create(player_id=player_id, kind=finding.kind, **values)
                    existing[key] = case
                    result.created += 1
                    continue
                grew = len(values["accounts"]) > len(case.accounts or [])
                for name, value in values.items():
                    setattr(case, name, value)
                if case.status == Case.Status.DISMISSED and grew:
                    case.status = Case.Status.OPEN
                    case.note = f"{case.note}\nReopened by the scan of {now:%Y-%m-%d}: more accounts give.".strip()
                    result.reopened += 1
                case.save()

        for key, case in existing.items():
            if case.status != Case.Status.OPEN:
                continue
            if case.player.discord_id in blacklisted:
                case.status = Case.Status.CONFIRMED
                case.note = f"{case.note}\nClosed by the scan of {now:%Y-%m-%d}: the player is blacklisted.".strip()
                case.save(update_fields=("status", "note"))
                result.closed += 1
            elif key not in seen:
                case.delete()
                result.removed += 1

        result.open_cases = Case.objects.filter(status=Case.Status.OPEN).count()
        result.seconds = time.monotonic() - started
        state.finished_at = timezone.now()
        state.seconds = result.seconds
        state.open_cases = result.open_cases
        state.save(update_fields=("finished_at", "seconds", "open_cases"))
    return result
