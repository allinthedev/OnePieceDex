"""
The hunt: everything a wrapped says about catching treasures on a spawn.

Player blocks: `player` (only `since`), `firstCatch`, `catches`, `rank`, `rarest`, `worldFirst`,
`mostCaught`, `fastest`, `slowest`, `rhythm`, `months` and `server`. `community()` adds the figures of
the whole bot.

Who caught a treasure
---------------------
`ballinstance.player_id` is who owns the treasure today, so a catch is credited to the giver of the
first move the treasure ever made (a trade or a gift, a sale to the Hotel, a sold listing, a sold
featured auction), and to its owner when it never moved. Rows soft-deleted since are still counted.
This is worked out once for every treasure, in a temporary table of the session that all the blocks
then read. It is the only thing this module creates, and it dies with the connection.

Type and rarity of a treasure
-----------------------------
The type is not a column: it comes from the four groups the dex and the battles already rely on
(`Characters`, `Devil fruits`, `Weapons`, `Ships`). A treasure in none of them (crew flags, a few
event cards) has no type: it counts in every total but in no line of `byType`.
The rarity shown is the one the bot prints everywhere, `T` followed by `ball.rarity` (`T12`, `T2.5`),
a lower number being a rarer treasure.

Times are UTC. A server has no name in the database: blocks give `server_id` (as a string, a
snowflake does not fit in a JavaScript number) next to a `name` left at None.
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import TYPE_CHECKING, Any

from django.db import connection

from .base import TREASURE_TYPES, treasure

if TYPE_CHECKING:
    from .base import Context

# every treasure with who had it first, all years together
ORIGIN = "wrapped_hunt_origin"
# the catches on a spawn of the period, one row each
CATCH = "wrapped_hunt_catch"
# type and rarity of each treasure of the dex
BALL = "wrapped_hunt_ball"

# group name (lowercase) to type, in the order a treasure sitting in two of them is settled
TYPE_GROUPS = (("characters", "character"), ("devil fruits", "fruit"), ("weapons", "weapon"), ("ships", "ship"))
TYPE_LABELS = {"character": "Characters", "fruit": "Devil fruits", "weapon": "Weapons", "ship": "Ships"}

DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)

# the moves that take a treasure away from the player who had it. The Hotel de Vente is an optional
# extension, so its tables are only read when they exist.
_TRADE_MOVES = """
    SELECT o.ballinstance_id AS bid, o.player_id AS giver, t.date AS at
      FROM tradeobject o JOIN trade t ON t.id = o.trade_id
"""
_HOTEL_MOVES = {
    "auctiondirectsalerecord": "SELECT instance_id, player_id, sold_at FROM auctiondirectsalerecord",
    "auctionlisting": "SELECT instance_id, seller_id, created_at FROM auctionlisting WHERE status = 'sold'",
    "auctionfeatureditem": """
        SELECT i.instance_id, a.creator_id, a.created_at
          FROM auctionfeatureditem i JOIN auctionfeatured a ON a.id = i.auction_id
         WHERE a.status = 'sold'
    """,
}

# what the tables were last built for, so `compute` and `community` share one build
_built: tuple[Any, ...] | None = None


def _run(sql: str, params: dict[str, Any] | None = None) -> None:
    """Run a statement that returns nothing. Only ever used on the temporary tables of this module."""
    with connection.cursor() as cursor:
        cursor.execute(sql, params)


def _prepare(ctx: "Context") -> None:
    """
    Build the three temporary tables, once per connection and period.
    """
    global _built
    key = (id(connection.connection), ctx.start, ctx.freeze)
    if _built == key and ctx.rows(f"SELECT to_regclass('pg_temp.{CATCH}') IS NOT NULL")[0][0]:
        return
    _built = None

    present = {
        name
        for name, found in ctx.rows(
            "SELECT name, to_regclass('public.' || name) IS NOT NULL FROM unnest(%(names)s::text[]) AS name",
            {"names": list(_HOTEL_MOVES)},
        )
        if found
    }
    moves = " UNION ALL ".join([_TRADE_MOVES, *(sql for name, sql in _HOTEL_MOVES.items() if name in present)])

    for table in (ORIGIN, CATCH, BALL):
        _run(f"DROP TABLE IF EXISTS pg_temp.{table}")
    _run(
        f"""
        CREATE TEMP TABLE {ORIGIN} AS
        WITH moves (bid, giver, at) AS ({moves}),
        first_move AS (
            SELECT DISTINCT ON (bid) bid, giver FROM moves WHERE giver IS NOT NULL ORDER BY bid, at
        )
        SELECT bi.id, COALESCE(f.giver, bi.player_id) AS owner0, bi.ball_id, bi.server_id,
               bi.catch_date, bi.spawned_time
          FROM ballinstance bi LEFT JOIN first_move f ON f.bid = bi.id
        """
    )
    _run(
        f"""
        CREATE TEMP TABLE {CATCH} AS
        SELECT id, owner0, ball_id, server_id, catch_date,
               extract(epoch FROM catch_date - spawned_time)::float8 AS secs,
               extract(hour FROM catch_date AT TIME ZONE 'UTC')::int AS hour,
               extract(isodow FROM catch_date AT TIME ZONE 'UTC')::int AS dow,
               extract(month FROM catch_date AT TIME ZONE 'UTC')::int AS month
          FROM {ORIGIN}
         WHERE spawned_time IS NOT NULL AND catch_date >= %(start)s AND catch_date < %(freeze)s
        """,
        {"start": ctx.start, "freeze": ctx.freeze},
    )
    kinds = " ".join(f"WHEN '{group}' THEN '{kind}'" for group, kind in TYPE_GROUPS)
    order = " ".join(f"WHEN '{group}' THEN {i}" for i, (group, _) in enumerate(TYPE_GROUPS))
    _run(
        f"""
        CREATE TEMP TABLE {BALL} AS
        SELECT b.id, b.rarity, b.enabled,
               (SELECT CASE lower(g.name) {kinds} END
                  FROM ballgroup_countryballs gc JOIN ballgroup g ON g.id = gc.ballgroup_id
                 WHERE gc.ball_id = b.id AND lower(g.name) = ANY(%(groups)s::text[])
                 ORDER BY CASE lower(g.name) {order} END
                 LIMIT 1) AS kind
          FROM ball b
        """,
        {"groups": [group for group, _ in TYPE_GROUPS]},
    )
    for table in (ORIGIN, CATCH, BALL):
        _run(f"ANALYZE {table}")
    _built = key


def rarity_label(rarity: float | None) -> str | None:
    """A rarity as the bot prints it: T12, T2.5."""
    return f"T{rarity:g}" if rarity is not None else None


class _Dex:
    """The treasures of the dex, as the page wants them, and how likely each is to spawn."""

    def __init__(self, ctx: "Context") -> None:
        self.treasures: dict[int, dict[str, Any]] = {}
        self.rarity: dict[int, float] = {}
        spawnable: dict[int, float] = {}
        for ball_id, name, rarity, image, enabled, kind in ctx.rows(
            f"SELECT b.id, b.country, b.rarity, b.wild_card, b.enabled, t.kind FROM ball b JOIN {BALL} t ON t.id = b.id"
        ):
            self.treasures[ball_id] = treasure(ball_id, name, kind, rarity_label(rarity), image or None)
            self.rarity[ball_id] = rarity
            if enabled and rarity > 0:
                spawnable[ball_id] = rarity
        weight = sum(spawnable.values())
        # percent of chance to be the treasure of a spawn, with today's weights and no boost
        self.spawn_rate = {ball_id: round(rarity / weight * 100, 3) for ball_id, rarity in spawnable.items()}

    def get(self, ball_id: int) -> dict[str, Any] | None:
        found = self.treasures.get(ball_id)
        return dict(found) if found else None


def _buckets(column: str, values: range) -> str:
    return ", ".join(f"count(*) FILTER (WHERE {column} = {value})" for value in values)


def _best(counts: list[int]) -> int:
    """Index of the highest value, the first one when two tie."""
    return max(range(len(counts)), key=lambda i: (counts[i], -i))


def _seconds(value: float) -> float:
    return round(value, 2)


def _first_note(elapsed: float) -> str:
    """One line on how old the period was when the first treasure was caught."""
    minutes = int(elapsed // 60)
    if minutes < 1:
        return "The year was less than a minute old."
    if minutes < 60:
        return f"The year was {minutes} minute{'s' if minutes > 1 else ''} old."
    hours = minutes // 60
    if hours < 24:
        return f"The year was {hours} hour{'s' if hours > 1 else ''} old."
    return f"Day {hours // 24 + 1} of the year."


def _server_id(value: int | None) -> str | None:
    return str(value) if value is not None else None


def compute(ctx: "Context") -> dict[int, dict[str, Any]]:
    _prepare(ctx)
    dex = _Dex(ctx)
    excluded = {"excluded": sorted(ctx.excluded)}
    days_in_period = max(1.0, (ctx.freeze - ctx.start).total_seconds() / 86400)
    out: dict[int, dict[str, Any]] = defaultdict(dict)

    # player.since: the month of the first treasure the player ever had first-hand
    for player_id, year, month in ctx.rows(
        f"""
        SELECT owner0, extract(year FROM first)::int, extract(month FROM first)::int
          FROM (SELECT owner0, min(catch_date) AT TIME ZONE 'UTC' AS first
                  FROM {ORIGIN} WHERE catch_date < %(freeze)s GROUP BY owner0) t
        """
    ):
        out[player_id]["player"] = {"since": f"{MONTHS[month - 1]} {year}"}

    # one pass for the totals and the three clocks
    totals: dict[int, int] = {}
    servers_played: dict[int, int] = {}
    averages: dict[int, float | None] = {}
    for row in ctx.rows(
        f"""
        SELECT owner0, count(*), count(DISTINCT server_id), avg(secs) FILTER (WHERE secs > 0),
               {_buckets("hour", range(24))}, {_buckets("dow", range(1, 8))}, {_buckets("month", range(1, 13))}
          FROM {CATCH} GROUP BY owner0
        """
    ):
        player_id, total, servers, average = row[:4]
        hours, days, months = list(row[4:28]), list(row[28:35]), list(row[35:47])
        totals[player_id] = total
        servers_played[player_id] = servers
        averages[player_id] = _seconds(average) if average is not None else None
        blocks = out[player_id]
        blocks["catches"] = {"total": total, "perDay": round(total / days_in_period, 2), "byType": []}
        top_day = _best(days)
        blocks["rhythm"] = {"hours": hours, "days": days, "topHour": _best(hours), "topDay": DAYS[top_day]}
        blocks["months"] = {"counts": months, "best": _best(months)}

    by_type: dict[int, dict[str, int]] = defaultdict(dict)
    for player_id, kind, count in ctx.rows(
        f"""
        SELECT c.owner0, b.kind, count(*)
          FROM {CATCH} c JOIN {BALL} b ON b.id = c.ball_id
         WHERE b.kind IS NOT NULL GROUP BY 1, 2
        """
    ):
        by_type[player_id][kind] = count
    for player_id in totals:
        counts = by_type.get(player_id, {})
        lines = [{"type": kind, "label": TYPE_LABELS[kind], "count": counts.get(kind, 0)} for kind in TREASURE_TYPES]
        out[player_id]["catches"]["byType"] = sorted(lines, key=lambda line: -line["count"])

    # rank: among the players who caught something, the excluded accounts left out
    ranked = sorted(
        ((total, player_id) for player_id, total in totals.items() if player_id not in ctx.excluded), reverse=True
    )
    position = 0
    previous = None
    for index, (total, player_id) in enumerate(ranked, start=1):
        if total != previous:
            position, previous = index, total
        out[player_id]["rank"] = {
            "percentile": max(1, math.ceil(position / len(ranked) * 100)),
            "position": position,
            "outOf": len(ranked),
        }

    for player_id, ball_id, date, time, server_id, elapsed in ctx.rows(
        f"""
        SELECT DISTINCT ON (owner0) owner0, ball_id,
               to_char(catch_date AT TIME ZONE 'UTC', 'YYYY-MM-DD'), to_char(catch_date AT TIME ZONE 'UTC', 'HH24:MI'),
               server_id, extract(epoch FROM catch_date - %(start)s)::float8
          FROM {CATCH} ORDER BY owner0, catch_date, id
        """
    ):
        out[player_id]["firstCatch"] = {
            "treasure": dex.get(ball_id),
            "date": date,
            "time": time,
            "server": None,
            "server_id": _server_id(server_id),
            "note": _first_note(elapsed),
        }

    # rarest: the lowest rarity caught, and the first time it was. A treasure that still spawns comes first:
    # its chance to appear is today's, and one retired since has none to show.
    owners = dict(
        ctx.rows(
            """
            SELECT ball_id, count(DISTINCT player_id) FROM ballinstance
             WHERE NOT deleted AND player_id <> ALL(%(excluded)s::bigint[]) GROUP BY ball_id
            """,
            excluded,
        )
    )
    for player_id, ball_id, date in ctx.rows(
        f"""
        SELECT DISTINCT ON (c.owner0) c.owner0, c.ball_id, to_char(c.catch_date AT TIME ZONE 'UTC', 'YYYY-MM-DD')
          FROM {CATCH} c JOIN {BALL} b ON b.id = c.ball_id
         WHERE b.rarity > 0 ORDER BY c.owner0, b.enabled DESC, b.rarity, c.catch_date, c.id
        """
    ):
        out[player_id]["rarest"] = {
            "treasure": dex.get(ball_id),
            "spawnRate": dex.spawn_rate.get(ball_id),
            "owners": owners.get(ball_id, 0),
            "date": date,
        }

    # worldFirst: the first catch a treasure ever had, when it happened in the period
    firsts: dict[int, list[tuple[float, str, int]]] = defaultdict(list)
    for player_id, ball_id, date in ctx.rows(
        f"""
        SELECT owner0, ball_id, to_char(catch_date AT TIME ZONE 'UTC', 'YYYY-MM-DD')
          FROM (SELECT DISTINCT ON (ball_id) ball_id, owner0, catch_date
                  FROM {ORIGIN}
                 WHERE spawned_time IS NOT NULL AND catch_date < %(freeze)s
                   AND owner0 <> ALL(%(excluded)s::bigint[])
                 ORDER BY ball_id, catch_date, id) t
         WHERE catch_date >= %(start)s
        """,
        excluded,
    ):
        rarity = dex.rarity.get(ball_id) or 0
        firsts[player_id].append((rarity if rarity > 0 else math.inf, date, ball_id))
    for player_id, found in firsts.items():
        _, date, ball_id = min(found)
        out[player_id]["worldFirst"] = {"treasure": dex.get(ball_id), "date": date, "count": len(found)}

    most: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for player_id, ball_id, count in ctx.rows(
        f"""
        SELECT owner0, ball_id, n
          FROM (SELECT owner0, ball_id, count(*) AS n,
                       row_number() OVER (PARTITION BY owner0 ORDER BY count(*) DESC, min(catch_date)) AS place
                  FROM {CATCH} GROUP BY owner0, ball_id) t
         WHERE place <= 3 ORDER BY owner0, place
        """
    ):
        most[player_id].append({"treasure": dex.get(ball_id), "count": count})
    for player_id, top in most.items():
        out[player_id]["mostCaught"] = {"top": top}

    # fastest and slowest: how long the treasure stayed free. A clock gap can make it negative: left out.
    fastest_catch: dict[int, int] = {}
    for block, direction in (("fastest", "ASC"), ("slowest", "DESC")):
        for player_id, catch_id, ball_id, secs, date in ctx.rows(
            f"""
            SELECT DISTINCT ON (owner0) owner0, id, ball_id, secs, to_char(catch_date AT TIME ZONE 'UTC', 'YYYY-MM-DD')
              FROM {CATCH} WHERE secs > 0 ORDER BY owner0, secs {direction}, catch_date, id
            """
        ):
            if block == "fastest":
                fastest_catch[player_id] = catch_id
            elif fastest_catch.get(player_id) == catch_id:
                # a single timed catch cannot be both the fastest and the slowest
                continue
            out[player_id][block] = {
                "seconds": _seconds(secs),
                "average": averages.get(player_id),
                "treasure": dex.get(ball_id),
                "date": date,
            }

    for player_id, server_id, count in ctx.rows(
        f"""
        SELECT DISTINCT ON (owner0) owner0, server_id, n
          FROM (SELECT owner0, server_id, count(*) AS n FROM {CATCH}
                 WHERE server_id IS NOT NULL GROUP BY owner0, server_id) t
         ORDER BY owner0, n DESC, server_id
        """
    ):
        out[player_id]["server"] = {
            "name": None,
            "server_id": _server_id(server_id),
            "share": round(count / totals[player_id] * 100),
            "catches": count,
            "serversPlayed": servers_played[player_id],
        }

    return dict(out)


def community(ctx: "Context") -> dict[str, Any]:
    _prepare(ctx)
    dex = _Dex(ctx)
    excluded = {"excluded": sorted(ctx.excluded)}

    created, new_players = ctx.rows(
        f"""
        SELECT (SELECT count(*) FROM {ORIGIN} WHERE catch_date >= %(start)s AND catch_date < %(freeze)s),
               (SELECT count(*)
                  FROM (SELECT o.owner0 FROM {ORIGIN} o JOIN player p ON p.id = o.owner0
                         WHERE p.discord_id <> 0 AND o.catch_date < %(freeze)s
                         GROUP BY o.owner0 HAVING min(o.catch_date) >= %(start)s) t)
        """
    )[0]
    row = ctx.rows(f"SELECT count(*), count(DISTINCT server_id), {_buckets('month', range(1, 13))} FROM {CATCH}")[0]
    caught, servers, months = row[0], row[1], list(row[2:14])
    result: dict[str, Any] = {
        "treasuresCreated": created,
        "caughtOnSpawn": caught,
        "newPlayers": new_players,
        "totalPlayers": ctx.rows("SELECT count(*) FROM player WHERE discord_id <> 0")[0][0],
        "servers": servers,
        "months": {"counts": months, "best": _best(months)},
        "fastest": None,
        "mostCaught": None,
        "rarest": None,
    }

    # the records leave the excluded accounts out, and name nobody
    for ball_id, secs, date in ctx.rows(
        f"""
        SELECT ball_id, secs, to_char(catch_date AT TIME ZONE 'UTC', 'YYYY-MM-DD') FROM {CATCH}
         WHERE secs > 0 AND owner0 <> ALL(%(excluded)s::bigint[]) ORDER BY secs, catch_date, id LIMIT 1
        """,
        excluded,
    ):
        result["fastest"] = {"seconds": _seconds(secs), "treasure": dex.get(ball_id), "date": date}
    for ball_id, count in ctx.rows(
        f"SELECT ball_id, count(*) FROM {CATCH} GROUP BY ball_id ORDER BY count(*) DESC, ball_id LIMIT 1"
    ):
        result["mostCaught"] = {"treasure": dex.get(ball_id), "count": count}
    for ball_id, count in ctx.rows(
        f"""
        SELECT c.ball_id, count(*) FROM {CATCH} c JOIN {BALL} b ON b.id = c.ball_id
         WHERE b.rarity > 0 AND c.owner0 <> ALL(%(excluded)s::bigint[])
         GROUP BY c.ball_id, b.rarity, b.enabled ORDER BY b.enabled DESC, b.rarity, count(*), c.ball_id LIMIT 1
        """,
        excluded,
    ):
        result["rarest"] = {"treasure": dex.get(ball_id), "count": count, "spawnRate": dex.spawn_rate.get(ball_id)}
    return result
