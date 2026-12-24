"""
The market and the routine: what a wrapped says about trades, berries, the Hotel de Vente, `/daily`
and the event passes.

Player blocks: `trades`, `berries`, `peakBerries`, `auctions`, `daily` and `passes`. `community()`
adds the economy of the whole bot.

What a trade is
---------------
The `trade` table holds far more than trades: gifts, treasures caught back from a drop, berries
given away and account transfers made by the staff all leave a row there. So a row is read by what
each side put in:

- both sides gave something (treasures or berries, with a treasure on at least one side): a trade;
- one side gave treasures and got nothing back: a gift, counted apart;
- no treasure at all: berries given away, which the berry ledger already tells (`berries.given`).

Rows with the house account on one side, and the account transfers the ledger knows about (an
`admin_adjust` line "Account transfer to ..." written in the same minute), are left out. A staff
transfer that moved no berries, or a single treasure handed over by an admin command, cannot be told
from a gift and is counted as one.

Reading the berry ledger
------------------------
`berrytransaction` has one signed row per movement. `admin_adjust` rows are never summed. Berries
that are only held are not spent: a bid is taken when placed (`auction_bid_hold`,
`featured_bid_hold`) and handed back when it loses (`..._refund`), so only what never came back
counts, and the same goes for a battle wager, where the winner's payout carries their own stake
back. Refunds written under the reason of the purchase (a pack that failed to open) lower what that
purchase cost. Berries given to or received from another player are neither earned nor spent: they
go to `given` and `received`.

The ledger, the Hotel and the passes all started during the year: those blocks carry a `since` date.
Times are UTC.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import UTC, date
from typing import TYPE_CHECKING, Any

from .base import treasure

if TYPE_CHECKING:
    from datetime import datetime

    from .base import Context

# first day each source of data has anything to say
LEDGER_SINCE = date(2026, 8, 29)
AUCTIONS_SINCE = date(2026, 8, 23)
PASSES_SINCE = date(2026, 9, 23)

# No balance ever came near this by playing: the ones above it were typed by mistake in an admin
# command (thousands of billions), and stay in `balance_after` until someone notices.
ABERRANT_BALANCE = 1_000_000_000

# same reading of a treasure's type as the hunt: the four groups the dex relies on, in this order
TYPE_GROUPS = (("characters", "character"), ("devil fruits", "fruit"), ("weapons", "weapon"), ("ships", "ship"))

# where berries come from: ledger reason to source
EARNING = {
    "daily": "daily",
    "spawn_catch": "spawns",
    "achievement": "rewards",
    "event_pass": "rewards",
    "crew_war": "rewards",
    "bounty": "rewards",
    "auction_sell": "sales",
    "auction_sale_payout": "sales",
    "featured_payout": "sales",
    "merchant_token": "tokens",
    "battle_payout": "battles",
}
# where they go: ledger reason to kind of expense
SPENDING = {
    "pack_buy": "packs",
    "merchant_buy": "merchant",
    "auction_shop_buy": "auctions",
    "collectible_buy": "collection",
    "collector_claim": "collection",
    "augment_buy": "collection",
    "battle_item_buy": "battles",
    "advent_catch_up": "events",
    "event_shop": "events",
}
LABELS = {
    "daily": "Daily rewards",
    "spawns": "Berry spawns",
    "rewards": "Quests and rewards",
    "sales": "Sales",
    "tokens": "Merchant tokens",
    "battles": "Battles",
    "trades": "Trades",
    "packs": "Packs",
    "merchant": "The merchant",
    "auctions": "Auctions",
    "collection": "Collectibles and upgrades",
    "events": "Events",
    "other": "Other",
}
# reasons read on their own: never summed as they are
GIFTS = ("give_sent", "give_received")
HOLDS = ("auction_bid_hold", "featured_bid_hold", "battle_wager_hold")
ESCROW = (*HOLDS, "auction_bid_refund", "featured_bid_refund", "battle_wager_refund", "battle_wager_payout")
# a single line of the ledger that can be called an expense
NOT_A_PURCHASE = ("admin_adjust", *GIFTS, *HOLDS)

# The winner of a wagered battle is paid both stakes in one line, apart from the reward of the battle.
LEDGER_REASON = """
    CASE WHEN reason = 'battle_payout' AND description LIKE 'Wager of battle #%%'
         THEN 'battle_wager_payout' ELSE reason END
"""

# Every row of `trade` of the period that moved a treasure between two players, seen from each side.
TRADE_SIDES = """
    WITH deal AS (
        SELECT t.id, t.date, t.player1_id AS p1, t.player2_id AS p2,
               t.player1_money AS m1, t.player2_money AS m2,
               count(o.id) FILTER (WHERE o.player_id = t.player1_id) AS c1,
               count(o.id) FILTER (WHERE o.player_id = t.player2_id) AS c2
          FROM trade t LEFT JOIN tradeobject o ON o.trade_id = t.id
         WHERE t.date >= %(start)s AND t.date < %(freeze)s AND t.player1_id <> t.player2_id
         GROUP BY t.id
    ), kept AS (
        SELECT d.id, d.p1, d.p2, d.c1, d.c2, d.m1, d.m2,
               (d.c1 > 0 OR d.m1 > 0) AND (d.c2 > 0 OR d.m2 > 0) AS swap
          FROM deal d
         WHERE d.c1 + d.c2 > 0
           AND NOT EXISTS (SELECT 1 FROM player h WHERE h.discord_id = 0 AND h.id IN (d.p1, d.p2))
           AND NOT EXISTS (
               SELECT 1 FROM berrytransaction b
                WHERE b.player_id = d.p1 AND b.reason = 'admin_adjust'
                  AND b.description LIKE 'Account transfer to %%'
                  AND b.created_at BETWEEN d.date - interval '1 minute' AND d.date + interval '1 minute')
    ), side AS (
        SELECT id, p1 AS me, p2 AS other, c1 AS gave, c2 AS got, swap FROM kept
        UNION ALL
        SELECT id, p2, p1, c2, c1, swap FROM kept
    )
"""


def _since(ctx: "Context", first_day: date) -> str | None:
    """The day a partial source starts, when that is after the start of the period."""
    return first_day.isoformat() if first_day > _day(ctx.start) else None


def _day(moment: "datetime") -> date:
    return moment.astimezone(UTC).date() if moment.tzinfo else moment.date()


def _excluded(ctx: "Context") -> dict[str, Any]:
    return {"excluded": sorted(ctx.excluded)}


def _treasures(ctx: "Context", ball_ids: set[int]) -> dict[int, dict[str, Any]]:
    """The treasures of the dex asked for, as the page wants them."""
    found: dict[int, dict[str, Any]] = {}
    if not ball_ids:
        return found
    for ball_id, name, rarity, image, groups in ctx.rows(
        """
        SELECT b.id, b.country, b.rarity, b.wild_card,
               ARRAY(SELECT lower(g.name)
                       FROM ballgroup_countryballs gc JOIN ballgroup g ON g.id = gc.ballgroup_id
                      WHERE gc.ball_id = b.id AND lower(g.name) = ANY(%(groups)s::text[]))
          FROM ball b WHERE b.id = ANY(%(ids)s::bigint[])
        """,
        {"groups": [group for group, _ in TYPE_GROUPS], "ids": sorted(ball_ids)},
    ):
        kind = next((kind for group, kind in TYPE_GROUPS if group in groups), None)
        # the rarity as the bot prints it everywhere: T12, T2.5
        label = f"T{rarity:g}" if rarity is not None else None
        found[ball_id] = treasure(ball_id, name, kind, label, image or None)
    return found


# trades and gifts


def _trades(ctx: "Context") -> dict[int, dict[str, Any]]:
    blocks: dict[int, dict[str, Any]] = {}
    for player_id, swaps, moved, sent, received, given, taken, partners in ctx.rows(
        TRADE_SIDES
        + """
        SELECT me,
               count(*) FILTER (WHERE swap),
               coalesce(sum(gave + got) FILTER (WHERE swap), 0),
               count(*) FILTER (WHERE NOT swap AND gave > 0),
               count(*) FILTER (WHERE NOT swap AND got > 0),
               coalesce(sum(gave) FILTER (WHERE NOT swap), 0),
               coalesce(sum(got) FILTER (WHERE NOT swap), 0),
               count(DISTINCT other)
          FROM side GROUP BY me
        """
    ):
        blocks[player_id] = {
            "total": swaps,
            "treasuresMoved": int(moved),
            "giftsSent": sent,
            "giftsReceived": received,
            "treasuresGiven": int(given),
            "treasuresReceived": int(taken),
            "partners": partners,
            "partner": None,
        }

    # who they dealt with most, trades and gifts both ways together
    for player_id, other, deals, swaps in ctx.rows(
        TRADE_SIDES
        + """
        SELECT DISTINCT ON (me) me, other, count(*), count(*) FILTER (WHERE swap)
          FROM side WHERE other <> ALL(%(excluded)s::bigint[])
         GROUP BY me, other
         ORDER BY me, count(*) DESC, count(*) FILTER (WHERE swap) DESC, other
        """,
        _excluded(ctx),
    ):
        blocks[player_id]["partner"] = {
            "name": ctx.name_of(other),
            "trades": deals,
            "swaps": swaps,
            "gifts": deals - swaps,
        }
    return blocks


# berries


def _pack_label(description: str) -> str | None:
    found = re.fullmatch(r"Bought (?:(\d+)x )?pack (.+)", description)
    if not found:
        return None
    count, name = found.groups()
    if count:
        return f"{count} packs ({name})"
    return name if "pack" in name.lower() else f"a pack ({name})"


def _spend_label(reason: str, description: str) -> str:
    """What a line of the ledger was spent on, for a sentence ending in "on <label>"."""
    if reason == "pack_buy":
        return _pack_label(description) or "a pack"
    if reason == "merchant_buy":
        found = re.fullmatch(r"Bought (.+) from the merchant", description)
        return f"{found.group(1)} at the merchant" if found else "the merchant"
    if reason == "collectible_buy":
        found = re.fullmatch(r"Bought collectible (.+)", description)
        return f"the collectible {found.group(1)}" if found else "a collectible"
    return {
        "auction_shop_buy": "a treasure from Buggy's shop",
        "collector_claim": "a collector card",
        "augment_buy": "an augment",
        "battle_item_buy": "a battle item",
        "advent_catch_up": "an Advent door",
        "event_shop": "the event shop",
        "trade": "a trade",
    }.get(reason, reason.replace("_", " "))


def _biggest_spends(ctx: "Context") -> dict[int, tuple[int, str]]:
    """The largest single expense of each player: the amount, and what it went on."""
    best: dict[int, tuple[int, str]] = {}

    def offer(player_id: int, amount: int, label: str) -> None:
        if amount > best.get(player_id, (0, ""))[0]:
            best[player_id] = (amount, label)

    for player_id, reason, description, amount in ctx.rows(
        """
        SELECT DISTINCT ON (player_id) player_id, reason, description, -amount
          FROM berrytransaction
         WHERE created_at >= %(start)s AND created_at < %(freeze)s
           AND amount < 0 AND reason <> ALL(%(skipped)s::text[])
         ORDER BY player_id, amount, id
        """,
        {"skipped": list(NOT_A_PURCHASE)},
    ):
        offer(player_id, amount, _spend_label(reason, description))

    # a bid is held in several lines (placed, then raised): the price paid is on the accepted offer
    for player_id, amount, name in ctx.rows(
        """
        SELECT DISTINCT ON (o.buyer_id) o.buyer_id, o.amount, b.country
          FROM auctionoffer o
          JOIN auctionlisting l ON l.id = o.listing_id
          JOIN ballinstance i ON i.id = l.instance_id
          JOIN ball b ON b.id = i.ball_id
         WHERE o.status = 'accepted' AND o.created_at >= %(start)s AND o.created_at < %(freeze)s
         ORDER BY o.buyer_id, o.amount DESC, o.id
        """
    ):
        offer(player_id, amount, f"a winning bid for {name}")
    for player_id, amount, title in ctx.rows(
        """
        SELECT DISTINCT ON (current_bidder_id) current_bidder_id, current_bid, title
          FROM auctionfeatured
         WHERE status = 'sold' AND current_bidder_id IS NOT NULL AND current_bid IS NOT NULL
           AND created_at >= %(start)s AND created_at < %(freeze)s
         ORDER BY current_bidder_id, current_bid DESC, id
        """
    ):
        offer(player_id, amount, f"the featured auction {title}")

    # a wager is lost when its battle neither was called off nor paid this player back
    for player_id, amount in ctx.rows(
        """
        SELECT DISTINCT ON (h.player_id) h.player_id, -h.amount
          FROM berrytransaction h
         WHERE h.reason = 'battle_wager_hold'
           AND h.created_at >= %(start)s AND h.created_at < %(freeze)s
           AND NOT EXISTS (
               SELECT 1 FROM berrytransaction r
                WHERE r.player_id = h.player_id AND r.id > h.id
                  AND ((r.reason = 'battle_wager_refund' AND r.description = h.description || ' called off')
                    OR (r.reason = 'battle_payout'
                        AND r.description = 'Wager of battle ' || substring(h.description from '#[0-9]+$'))))
         ORDER BY h.player_id, h.amount, h.id
        """
    ):
        offer(player_id, amount, "a lost battle wager")
    return best


def _split(moves: dict[str, tuple[int, int]]) -> tuple[dict[str, int], dict[str, int], int, int]:
    """
    One player's ledger, as `{reason: (credited, debited)}`, sorted into what was earned by source,
    what was spent by kind of expense, and the berries given to and received from other players.
    """
    earned: dict[str, int] = defaultdict(int)
    spent: dict[str, int] = defaultdict(int)

    def net(*reasons: str) -> int:
        return sum(moves.get(reason, (0, 0))[0] - moves.get(reason, (0, 0))[1] for reason in reasons)

    for reason, (credited, debited) in moves.items():
        if reason in GIFTS or reason in ESCROW:
            continue
        if reason in EARNING:
            earned[EARNING[reason]] += credited - debited
        elif reason in SPENDING:
            spent[SPENDING[reason]] += debited - credited
        else:
            # berries slipped into a trade, and anything the ledger could not name
            group = "trades" if reason == "trade" else "other"
            earned[group] += credited
            spent[group] += debited

    # bids: what was held and never handed back
    spent["auctions"] += max(0, -net("auction_bid_hold", "auction_bid_refund"))
    spent["auctions"] += max(0, -net("featured_bid_hold", "featured_bid_refund"))
    # wagers: a payout is twice the stake, half of it being the winner's own
    won = moves.get("battle_wager_payout", (0, 0))[0] // 2
    earned["battles"] += won
    spent["battles"] += max(0, -net("battle_wager_hold", "battle_wager_refund") - won)

    given = max(0, -net("give_sent"))
    received = max(0, net("give_received"))
    return (
        {key: amount for key, amount in earned.items() if amount > 0},
        {key: amount for key, amount in spent.items() if amount > 0},
        given,
        received,
    )


def _lines(amounts: dict[str, int]) -> list[dict[str, Any]]:
    ordered = sorted(amounts.items(), key=lambda item: (-item[1], item[0]))
    return [{"key": key, "label": LABELS[key], "amount": amount} for key, amount in ordered]


def _ledger(ctx: "Context") -> dict[int, dict[str, tuple[int, int]]]:
    """What each player was credited and debited over the period, reason by reason."""
    ledger: dict[int, dict[str, tuple[int, int]]] = defaultdict(dict)
    for player_id, reason, credited, debited in ctx.rows(
        f"""
        SELECT player_id, {LEDGER_REASON} AS kind,
               coalesce(sum(amount) FILTER (WHERE amount > 0), 0),
               coalesce(-sum(amount) FILTER (WHERE amount < 0), 0)
          FROM berrytransaction
         WHERE created_at >= %(start)s AND created_at < %(freeze)s AND reason <> 'admin_adjust'
         GROUP BY player_id, kind
        """
    ):
        ledger[player_id][reason] = (int(credited), int(debited))
    return ledger


def _berries(ctx: "Context") -> dict[int, dict[str, Any]]:
    biggest = _biggest_spends(ctx)
    since = _since(ctx, LEDGER_SINCE)
    blocks: dict[int, dict[str, Any]] = {}
    for player_id, moves in _ledger(ctx).items():
        earned, spent, given, received = _split(moves)
        if not (earned or spent or given or received):
            continue
        splurge = biggest.get(player_id)
        blocks[player_id] = {
            "earned": sum(earned.values()),
            "spent": sum(spent.values()),
            "biggestSpend": {"label": splurge[1], "amount": splurge[0]} if splurge else None,
            "sources": _lines(earned),
            "spending": _lines(spent),
            "given": given,
            "received": received,
            "since": since,
        }
    return blocks


def _peaks(ctx: "Context") -> dict[int, dict[str, Any]]:
    """
    The highest balance of the period. What the player held before their first line counts too:
    someone who only spent peaked on the day the ledger opened.
    """
    since = _since(ctx, LEDGER_SINCE)
    blocks: dict[int, dict[str, Any]] = {}
    for player_id, amount, reached in ctx.rows(
        """
        WITH line AS (
            SELECT player_id, id, created_at, amount, balance_after,
                   row_number() OVER (PARTITION BY player_id ORDER BY created_at, id) AS position
              FROM berrytransaction
             WHERE created_at >= %(start)s AND created_at < %(freeze)s
        ), balance AS (
            SELECT player_id, balance_after AS amount, created_at, id FROM line
            UNION ALL
            SELECT player_id, balance_after - amount, created_at, 0 FROM line WHERE position = 1
        )
        SELECT DISTINCT ON (player_id) player_id, amount, created_at
          FROM balance WHERE amount > 0 AND amount < %(aberrant)s
         ORDER BY player_id, amount DESC, created_at, id
        """,
        {"aberrant": ABERRANT_BALANCE},
    ):
        blocks[player_id] = {"amount": int(amount), "date": _day(reached).isoformat(), "since": since}
    return blocks


# the Hotel de Vente


def _auctions(ctx: "Context") -> dict[int, dict[str, Any]]:
    since = _since(ctx, AUCTIONS_SINCE)
    blocks: dict[int, dict[str, Any]] = {}

    def block(player_id: int) -> dict[str, Any]:
        if player_id not in blocks:
            blocks[player_id] = {
                "sold": 0,
                "won": 0,
                "bids": 0,
                "listingBids": 0,
                "featuredBids": 0,
                "biggestSale": None,
                "soldToBuggy": 0,
                "buggyEarned": 0,
                "since": since,
            }
        return blocks[player_id]

    for player_id, count in ctx.rows(
        """
        SELECT seller_id, count(*) FROM auctionlisting
         WHERE status = 'sold' AND created_at >= %(start)s AND created_at < %(freeze)s
         GROUP BY seller_id
        """
    ):
        block(player_id)["sold"] = count
    # won: a listing whose seller took the bid, or a featured auction closed on it
    for player_id, count in ctx.rows(
        """
        SELECT winner, count(*)
          FROM (SELECT buyer_id AS winner FROM auctionoffer
                 WHERE status = 'accepted' AND created_at >= %(start)s AND created_at < %(freeze)s
                UNION ALL
                SELECT current_bidder_id FROM auctionfeatured
                 WHERE status = 'sold' AND current_bidder_id IS NOT NULL
                   AND created_at >= %(start)s AND created_at < %(freeze)s) w
         GROUP BY winner
        """
    ):
        block(player_id)["won"] = count
    # bids placed: an offer on a listing is one row however often it was raised, a featured auction
    # keeps a row for every bid
    for player_id, offers, featured in ctx.rows(
        """
        SELECT bidder, count(*) FILTER (WHERE NOT featured), count(*) FILTER (WHERE featured)
          FROM (SELECT buyer_id AS bidder, false AS featured FROM auctionoffer
                 WHERE created_at >= %(start)s AND created_at < %(freeze)s
                UNION ALL
                SELECT bidder_id, true FROM auctionfeaturedbid
                 WHERE created_at >= %(start)s AND created_at < %(freeze)s) b
         GROUP BY bidder
        """
    ):
        block(player_id).update(bids=offers + featured, listingBids=offers, featuredBids=featured)
    for player_id, count, total in ctx.rows(
        """
        SELECT player_id, count(*), sum(price) FROM auctiondirectsalerecord
         WHERE sold_at >= %(start)s AND sold_at < %(freeze)s
         GROUP BY player_id
        """
    ):
        block(player_id).update(soldToBuggy=count, buggyEarned=int(total))

    sales = ctx.rows(
        """
        SELECT DISTINCT ON (l.seller_id) l.seller_id, o.amount, i.ball_id,
               (SELECT count(*) FROM auctionoffer x WHERE x.listing_id = l.id)
          FROM auctionlisting l
          JOIN auctionoffer o ON o.listing_id = l.id AND o.status = 'accepted'
          JOIN ballinstance i ON i.id = l.instance_id
         WHERE l.status = 'sold' AND l.created_at >= %(start)s AND l.created_at < %(freeze)s
         ORDER BY l.seller_id, o.amount DESC, l.id
        """
    )
    dex = _treasures(ctx, {ball_id for _, _, ball_id, _ in sales})
    for player_id, price, ball_id, bids in sales:
        if ball_id in dex:
            block(player_id)["biggestSale"] = {"treasure": dict(dex[ball_id]), "price": int(price), "bids": bids}
    return blocks


# /daily


def _grace_hours(ctx: "Context") -> int:
    rows = ctx.rows("SELECT streak_grace_hours FROM currencysettings ORDER BY id LIMIT 1")
    return rows[0][0] if rows else 48


def _daily(ctx: "Context") -> dict[int, dict[str, Any]]:
    """
    Claims are read from the ledger, where each one is a `daily` line. A streak is counted the way
    the game counts it: it goes on as long as each claim comes within the grace delay of the one
    before, so it may step over a calendar day. `streakStart` is the day of its first claim and
    `streakSpan` the number of days from its first claim to its last.
    """
    first_day = _day(ctx.start)
    year_days = (date(first_day.year + 1, 1, 1) - first_day).days
    since = _since(ctx, LEDGER_SINCE)
    blocks: dict[int, dict[str, Any]] = {}
    for player_id, claimed, days in ctx.rows(
        """
        SELECT player_id, count(*),
               array_agg(DISTINCT ((created_at AT TIME ZONE 'UTC')::date - %(first_day)s::date))
          FROM berrytransaction
         WHERE reason = 'daily' AND created_at >= %(start)s AND created_at < %(freeze)s
         GROUP BY player_id
        """,
        {"first_day": first_day},
    ):
        marks = ["0"] * year_days
        for day in days:
            if 0 <= day < year_days:
                marks[day] = "1"
        blocks[player_id] = {
            "claimed": claimed,
            "bestStreak": 0,
            "streakStart": 0,
            "streakSpan": 0,
            "days": "".join(marks),
            "since": since,
        }

    for player_id, length, first, last in ctx.rows(
        """
        WITH claim AS (
            SELECT player_id, id, created_at,
                   CASE WHEN created_at - lag(created_at) OVER by_player <= %(grace)s * interval '1 hour'
                        THEN 0 ELSE 1 END AS broke
              FROM berrytransaction
             WHERE reason = 'daily' AND created_at >= %(start)s AND created_at < %(freeze)s
            WINDOW by_player AS (PARTITION BY player_id ORDER BY created_at, id)
        ), numbered AS (
            SELECT player_id, created_at,
                   sum(broke) OVER (PARTITION BY player_id ORDER BY created_at, id
                                    ROWS UNBOUNDED PRECEDING) AS streak
              FROM claim
        ), streaks AS (
            SELECT player_id, count(*) AS length, min(created_at) AS first, max(created_at) AS last
              FROM numbered GROUP BY player_id, streak
        )
        SELECT DISTINCT ON (player_id) player_id, length, first, last
          FROM streaks ORDER BY player_id, length DESC, first
        """,
        {"grace": _grace_hours(ctx)},
    ):
        blocks[player_id].update(
            bestStreak=length,
            streakStart=(_day(first) - first_day).days,
            streakSpan=(_day(last) - _day(first)).days + 1,
        )
    return blocks


# event passes

# A tier is finished the way the pass engine says: every mandatory quest of it completed, or every
# visible one when none is mandatory. A tier asking for nothing can never be finished and is not counted.
PASS_TIERS = """
    WITH quest AS (
        SELECT id, tier_id, mandatory, hidden FROM eventpassquest WHERE enabled AND tier_id IS NOT NULL
    ), strict AS (
        SELECT tier_id, bool_or(mandatory) AS strict FROM quest GROUP BY tier_id
    ), required AS (
        SELECT q.tier_id, q.id AS quest_id
          FROM quest q JOIN strict s ON s.tier_id = q.tier_id
         WHERE CASE WHEN s.strict THEN q.mandatory ELSE NOT q.hidden END
    ), need AS (
        SELECT r.tier_id, t.event_pass_id, count(*) AS quests
          FROM required r JOIN eventpasstier t ON t.id = r.tier_id
         GROUP BY r.tier_id, t.event_pass_id
    ), done AS (
        SELECT DISTINCT player_id, quest_id FROM eventpassplayerquest
         WHERE completed_at IS NOT NULL AND completed_at < %(freeze)s
    ), finished AS (
        SELECT d.player_id, r.tier_id
          FROM done d JOIN required r ON r.quest_id = d.quest_id
         GROUP BY d.player_id, r.tier_id
        HAVING count(*) = (SELECT n.quests FROM need n WHERE n.tier_id = r.tier_id)
    ), reached AS (
        SELECT f.player_id, n.event_pass_id, count(*) AS tiers
          FROM finished f JOIN need n ON n.tier_id = f.tier_id
         GROUP BY f.player_id, n.event_pass_id
    )
"""


def _passes(ctx: "Context") -> dict[int, dict[str, Any]]:
    since = _since(ctx, PASSES_SINCE)
    blocks: dict[int, dict[str, Any]] = {}
    for player_id, name, tier, max_tier, completed, started in ctx.rows(
        PASS_TIERS
        + """
        SELECT pp.player_id, p.name, coalesce(r.tiers, 0),
               (SELECT count(*) FROM need n WHERE n.event_pass_id = p.id),
               pp.final_claimed_at IS NOT NULL, p.starts_at
          FROM eventpassplayer pp
          JOIN eventpass p ON p.id = pp.event_pass_id
          LEFT JOIN reached r ON r.player_id = pp.player_id AND r.event_pass_id = p.id
         WHERE pp.joined_at >= %(start)s AND pp.joined_at < %(freeze)s
        """
    ):
        block = blocks.setdefault(player_id, {"quests": 0, "list": [], "since": since})
        block["list"].append(
            {"name": name, "tier": tier, "maxTier": max_tier, "completed": completed, "_started": started}
        )
    for block in blocks.values():
        # the page shows the first three: the furthest along, then the latest
        block["list"].sort(key=lambda line: line["_started"], reverse=True)
        block["list"].sort(key=lambda line: line["tier"] / line["maxTier"] if line["maxTier"] else 0, reverse=True)
        for line in block["list"]:
            del line["_started"]

    # a quest that comes back every day counts once per day it was completed
    for player_id, quests in ctx.rows(
        """
        SELECT player_id, count(*) FROM eventpassplayerquest
         WHERE completed_at >= %(start)s AND completed_at < %(freeze)s
         GROUP BY player_id
        """
    ):
        if player_id in blocks:
            blocks[player_id]["quests"] = quests
    return blocks


def compute(ctx: "Context") -> dict[int, dict[str, Any]]:
    result: dict[int, dict[str, Any]] = defaultdict(dict)
    for name, build in (
        ("trades", _trades),
        ("berries", _berries),
        ("peakBerries", _peaks),
        ("auctions", _auctions),
        ("daily", _daily),
        ("passes", _passes),
    ):
        for player_id, block in build(ctx).items():
            result[player_id][name] = block
    return dict(result)


# the whole bot

# berries that only change hands: each group nets out to zero, less what the house kept or still holds
CIRCUITS = (
    GIFTS,
    ("trade",),
    ("auction_bid_hold", "auction_bid_refund", "auction_sale_payout"),
    ("featured_bid_hold", "featured_bid_refund", "featured_payout"),
    ("battle_wager_hold", "battle_wager_refund", "battle_wager_payout"),
)


def _minted(ctx: "Context") -> tuple[int, int, int]:
    """Berries created and destroyed over the period, and how many were given from player to player."""
    net: dict[str, int] = {}
    given = 0
    for reason, credited, debited in ctx.rows(
        f"""
        SELECT {LEDGER_REASON} AS kind,
               coalesce(sum(amount) FILTER (WHERE amount > 0), 0),
               coalesce(-sum(amount) FILTER (WHERE amount < 0), 0)
          FROM berrytransaction
         WHERE created_at >= %(start)s AND created_at < %(freeze)s AND reason <> 'admin_adjust'
         GROUP BY kind
        """
    ):
        net[reason] = int(credited) - int(debited)
        if reason == "give_sent":
            given = int(debited) - int(credited)
    flows = [sum(net.pop(reason, 0) for reason in circuit) for circuit in CIRCUITS]
    flows.extend(net.values())
    return sum(flow for flow in flows if flow > 0), -sum(flow for flow in flows if flow < 0), given


def community(ctx: "Context") -> dict[str, Any]:
    created, destroyed, given = _minted(ctx)
    excluded = _excluded(ctx)

    # what players hold at the freeze: the last line of their ledger before it, or their purse when
    # the ledger never saw them
    supply = ctx.rows(
        """
        SELECT coalesce(sum(held.amount), 0)
          FROM player p
          LEFT JOIN LATERAL (
               SELECT b.balance_after FROM berrytransaction b
                WHERE b.player_id = p.id AND b.created_at < %(freeze)s
                ORDER BY b.created_at DESC, b.id DESC LIMIT 1) last ON true
         CROSS JOIN LATERAL (SELECT coalesce(last.balance_after, p.money) AS amount) held
         WHERE p.discord_id <> 0 AND p.id <> ALL(%(excluded)s::bigint[]) AND held.amount < %(aberrant)s
        """,
        {**excluded, "aberrant": ABERRANT_BALANCE},
    )[0][0]

    swaps, swapped, gifts, gifted = ctx.rows(
        TRADE_SIDES
        + """
        SELECT count(*) FILTER (WHERE swap), coalesce(sum(c1 + c2) FILTER (WHERE swap), 0),
               count(*) FILTER (WHERE NOT swap), coalesce(sum(c1 + c2) FILTER (WHERE NOT swap), 0)
          FROM kept
        """
    )[0]

    listings, buggy_sales, buggy_paid, featured, bids, claims = ctx.rows(
        """
        SELECT (SELECT count(*) FROM auctionlisting
                 WHERE status = 'sold' AND created_at >= %(start)s AND created_at < %(freeze)s),
               (SELECT count(*) FROM auctiondirectsalerecord
                 WHERE sold_at >= %(start)s AND sold_at < %(freeze)s),
               (SELECT coalesce(sum(price), 0) FROM auctiondirectsalerecord
                 WHERE sold_at >= %(start)s AND sold_at < %(freeze)s),
               (SELECT count(*) FROM auctionfeatured
                 WHERE status = 'sold' AND created_at >= %(start)s AND created_at < %(freeze)s),
               (SELECT count(*) FROM auctionoffer
                 WHERE created_at >= %(start)s AND created_at < %(freeze)s)
               + (SELECT count(*) FROM auctionfeaturedbid
                   WHERE created_at >= %(start)s AND created_at < %(freeze)s),
               (SELECT count(*) FROM berrytransaction
                 WHERE reason = 'daily' AND created_at >= %(start)s AND created_at < %(freeze)s)
        """
    )[0]

    # the largest sale between two players, with nobody named
    biggest = None
    sale = ctx.rows(
        """
        SELECT o.amount, i.ball_id, (SELECT count(*) FROM auctionoffer x WHERE x.listing_id = l.id)
          FROM auctionlisting l
          JOIN auctionoffer o ON o.listing_id = l.id AND o.status = 'accepted'
          JOIN ballinstance i ON i.id = l.instance_id
         WHERE l.status = 'sold' AND l.created_at >= %(start)s AND l.created_at < %(freeze)s
           AND l.seller_id <> ALL(%(excluded)s::bigint[]) AND o.buyer_id <> ALL(%(excluded)s::bigint[])
         ORDER BY o.amount DESC, l.id LIMIT 1
        """,
        excluded,
    )
    if sale:
        price, ball_id, sale_bids = sale[0]
        found = _treasures(ctx, {ball_id}).get(ball_id)
        if found:
            biggest = {"treasure": found, "price": int(price), "bids": sale_bids}

    return {
        "berriesCreated": created,
        "berriesDestroyed": destroyed,
        "berriesSince": _since(ctx, LEDGER_SINCE),
        "berriesGiven": given,
        "moneySupply": int(supply),
        "dailyClaims": claims,
        "biggestSale": biggest,
        "listingsSold": listings,
        "featuredSold": featured,
        "bidsPlaced": bids,
        "buggySales": buggy_sales,
        "buggyPaid": int(buggy_paid),
        "auctionsSince": _since(ctx, AUCTIONS_SINCE),
        "trades": swaps,
        "treasuresTraded": int(swapped),
        "gifts": gifts,
        "treasuresGifted": int(gifted),
    }
