"""
Fights: 1v1 battles, crews and their wars, and the Royale matches.

Blocks of a player:

- `battles`: `{"wins", "losses", "bestStreak", "fighter", "since"}`. `fighter` is the treasure the
  player lined up most often (a treasure with one more key, `fights`), or None.
- `crew`: `{"name", "emoji", "image", "members", "current", "points", "pointsAllCrews", "warsFought",
  "warsWon", "ownWarsFought", "ownWarsWon", "specialty", "ship", "since"}`. See `_crews`.
- `royale`: `{"played", "wins", "kills", "bestPlace", "modes", "since"}` where `modes` maps a mode
  (`normal`, `hungrygames`, `crewwar`) to `{"played", "wins", "bestPlace", "kills"}`.
- `bosses`: `{"played", "wins", "since"}`, the boss fights a crew war scored for the player.

All of them are partial: their tables were born late in the year, so each block carries `since`, the
day (ISO, UTC) of the first line its table holds inside the period.

Every table read here belongs to an app that may not be migrated yet where this runs; a missing
table or column gives no block rather than an error.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .base import treasure

if TYPE_CHECKING:
    from .base import Context

# what a fighter is: only characters are lined up, weapons and fruits are worn by them
FIGHTER_TYPE = "character"


def _has_table(ctx: "Context", table: str) -> bool:
    return ctx.rows("SELECT to_regclass(%(name)s) IS NOT NULL", {"name": f"public.{table}"})[0][0]


def _has_column(ctx: "Context", table: str, column: str) -> bool:
    rows = ctx.rows(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = %(table)s AND column_name = %(column)s",
        {"table": table, "column": column},
    )
    return bool(rows)


def _since(ctx: "Context", table: str, column: str) -> str | None:
    """The day of the first line of this table inside the period, which is where its stats begin."""
    rows = ctx.rows(
        f"SELECT min({column}) AT TIME ZONE 'UTC' FROM {table} "  # noqa: S608
        f"WHERE {column} >= %(start)s AND {column} < %(freeze)s"
    )
    first = rows[0][0]
    return first.date().isoformat() if first else None


def _rarity(rarity: float | None) -> str | None:
    """A rarity as the bot prints it everywhere: T12, T2.5."""
    return f"T{rarity:g}" if rarity is not None else None


def _source_labels() -> dict[str, str]:
    try:
        from crew_app.models import CrewWarRule
    except Exception:
        return {}
    return {str(value): str(label) for value, label in CrewWarRule.Source.choices}


# ---------------------------------------------------------------------------------------------------
# battles
# ---------------------------------------------------------------------------------------------------

# One line per battle and per side, then the longest run of wins: two row numbers, one over all of a
# player's battles and one over those with the same outcome, differ by a constant inside a run.
BATTLES_SQL = """
WITH sides AS (
    SELECT id, created_at, player1_id AS pid, (winner_id = player1_id) AS won
    FROM battlerecord
    WHERE created_at >= %(start)s AND created_at < %(freeze)s
      AND winner_id IS NOT NULL AND player1_id <> player2_id
    UNION ALL
    SELECT id, created_at, player2_id AS pid, (winner_id = player2_id) AS won
    FROM battlerecord
    WHERE created_at >= %(start)s AND created_at < %(freeze)s
      AND winner_id IS NOT NULL AND player1_id <> player2_id
), runs AS (
    SELECT pid, won,
           row_number() OVER (PARTITION BY pid ORDER BY created_at, id)
           - row_number() OVER (PARTITION BY pid, won ORDER BY created_at, id) AS run
    FROM sides
), streaks AS (
    SELECT pid, max(length) AS best
    FROM (SELECT pid, count(*) AS length FROM runs WHERE won GROUP BY pid, run) lengths
    GROUP BY pid
)
SELECT s.pid,
       count(*) FILTER (WHERE s.won) AS wins,
       count(*) FILTER (WHERE NOT s.won) AS losses,
       coalesce(max(k.best), 0) AS best
FROM sides s
LEFT JOIN streaks k ON k.pid = s.pid
GROUP BY s.pid
"""

# The decks of finished battles, as `serialize_ball` wrote them in the state: one object per fighter,
# with the `ball_id` of its treasure. A session is saved for the last time when it is closed, so
# `updated_at` is when the battle ended. Ties go to the rarer treasure.
FIGHTER_SQL = """
WITH decks AS (
    SELECT s.player1_id AS pid, fighter
    FROM battlesession s
    CROSS JOIN LATERAL jsonb_array_elements(
        CASE WHEN jsonb_typeof(s.state -> 'p1_balls') = 'array' THEN s.state -> 'p1_balls' ELSE '[]'::jsonb END
    ) AS fighter
    WHERE s.status = 'finished' AND s.updated_at >= %(start)s AND s.updated_at < %(freeze)s
    UNION ALL
    SELECT s.player2_id AS pid, fighter
    FROM battlesession s
    CROSS JOIN LATERAL jsonb_array_elements(
        CASE WHEN jsonb_typeof(s.state -> 'p2_balls') = 'array' THEN s.state -> 'p2_balls' ELSE '[]'::jsonb END
    ) AS fighter
    WHERE s.status = 'finished' AND s.updated_at >= %(start)s AND s.updated_at < %(freeze)s
), counts AS (
    SELECT pid, (fighter ->> 'ball_id')::bigint AS ball_id, count(*) AS fights
    FROM decks
    WHERE jsonb_typeof(fighter -> 'ball_id') = 'number'
    GROUP BY 1, 2
)
SELECT DISTINCT ON (c.pid) c.pid, b.id, b.country, b.rarity, b.wild_card, c.fights
FROM counts c
JOIN ball b ON b.id = c.ball_id
ORDER BY c.pid, c.fights DESC, b.rarity, b.id
"""


def _battles(ctx: "Context") -> dict[int, dict[str, Any]]:
    if not _has_table(ctx, "battlerecord"):
        return {}
    since = _since(ctx, "battlerecord", "created_at")
    blocks: dict[int, dict[str, Any]] = {}
    for pid, wins, losses, best in ctx.rows(BATTLES_SQL):
        blocks[pid] = {"wins": wins, "losses": losses, "bestStreak": best, "fighter": None, "since": since}
    if blocks and _has_table(ctx, "battlesession"):
        for pid, ball_id, name, rarity, image, fights in ctx.rows(FIGHTER_SQL):
            if pid in blocks:
                blocks[pid]["fighter"] = {
                    **treasure(ball_id, name, FIGHTER_TYPE, _rarity(rarity), image or None),
                    "fights": fights,
                }
    return blocks


# ---------------------------------------------------------------------------------------------------
# crews
# ---------------------------------------------------------------------------------------------------

# A war counts once it is decided: paid out, or past its end date at the freeze. Its winner is the
# crew with the most points, as in `crew_app.payouts.crew_places`; crews level at the top both win.
WAR_TABLE_SQL = """
WITH decided AS (
    SELECT w.id, w.name, w.starts_at, w.ends_at
    FROM crewwar w
    WHERE ({finished} OR (w.ends_at IS NOT NULL AND w.ends_at < %(freeze)s))
      AND EXISTS (
          SELECT 1 FROM crewwarentry e
          WHERE e.war_id = w.id AND e.created_at >= %(start)s AND e.created_at < %(freeze)s
      )
), totals AS (
    SELECT e.war_id, e.crew_id, sum(e.points) AS points
    FROM crewwarentry e
    JOIN decided d ON d.id = e.war_id
    WHERE e.created_at < %(freeze)s
    GROUP BY e.war_id, e.crew_id
)
SELECT d.id, d.name, d.starts_at, d.ends_at, t.crew_id, t.points,
       rank() OVER (PARTITION BY t.war_id ORDER BY t.points DESC) AS place
FROM totals t
JOIN decided d ON d.id = t.war_id
ORDER BY d.starts_at NULLS FIRST, d.id, place, t.crew_id
"""

PLAYER_POINTS_SQL = """
SELECT player_id, war_id, crew_id, source, sum(points) AS points, max(created_at) AS last_at
FROM crewwarentry
WHERE created_at >= %(start)s AND created_at < %(freeze)s
GROUP BY player_id, war_id, crew_id, source
"""


def _crew_rows(ctx: "Context") -> dict[int, dict[str, Any]]:
    """Every crew as the page shows it, by id, with how many sail under it at the freeze."""
    # `Crew.ship` is a treasure of the Ships group; older schemas do not have the column at all
    if _has_column(ctx, "crew", "ship_id"):
        ship_columns = "s.id, s.country, s.rarity, s.wild_card"
        ship_join = "LEFT JOIN ball s ON s.id = c.ship_id"
    else:
        ship_columns = "NULL, NULL, NULL, NULL"
        ship_join = ""
    rows = ctx.rows(
        f"SELECT c.id, c.name, c.emoji, c.image, "  # noqa: S608
        f"(SELECT count(*) FROM crewmembership m WHERE m.crew_id = c.id), {ship_columns} "
        f"FROM crew c {ship_join}"
    )
    crews = {}
    for crew_id, name, emoji, image, members, ship_id, ship_name, ship_rarity, ship_image in rows:
        crews[crew_id] = {
            "name": name,
            "emoji": emoji or "",
            "image": image or None,
            "members": members,
            "ship": treasure(ship_id, ship_name, "ship", _rarity(ship_rarity), ship_image or None) if ship_id else None,
        }
    return crews


def _war_table(ctx: "Context") -> list[dict[str, Any]]:
    """The decided wars of the period, oldest first, each with its crews from first to last."""
    finished = "w.finished_at IS NOT NULL" if _has_column(ctx, "crewwar", "finished_at") else "FALSE"
    wars: dict[int, dict[str, Any]] = {}
    for war_id, name, starts_at, ends_at, crew_id, points, place in ctx.rows(WAR_TABLE_SQL.format(finished=finished)):
        war = wars.setdefault(
            war_id, {"id": war_id, "name": name, "starts_at": starts_at, "ends_at": ends_at, "crews": []}
        )
        war["crews"].append({"crew_id": crew_id, "points": int(points), "place": place})
    return list(wars.values())


def _crews(ctx: "Context") -> dict[int, dict[str, Any]]:
    """
    The crew a player sails with and what they brought it.

    Memberships have no history: the crew is the one at the freeze. A war may empty every crew when it
    opens, so a player without a flag at the freeze is shown the crew they last scored for, with
    `current` False. `points` are those brought to the crew shown, `pointsAllCrews` to any crew.
    `warsFought` and `warsWon` are the crew's own; `ownWarsFought` and `ownWarsWon` count the wars
    the player scored in, for the crew they scored for at the time. Only decided wars are counted.
    `specialty` is the source most of the player's points came from.
    """
    if not (_has_table(ctx, "crew") and _has_table(ctx, "crewmembership")):
        return {}
    crews = _crew_rows(ctx)
    if not crews:
        return {}
    has_wars = _has_table(ctx, "crewwar") and _has_table(ctx, "crewwarentry")
    since = _since(ctx, "crewwarentry", "created_at") if has_wars else None
    labels = _source_labels()

    fought: dict[int, int] = {}
    won: dict[int, int] = {}
    winners: dict[int, set[int]] = {}
    if has_wars:
        for war in _war_table(ctx):
            winners[war["id"]] = {entry["crew_id"] for entry in war["crews"] if entry["place"] == 1}
            for entry in war["crews"]:
                fought[entry["crew_id"]] = fought.get(entry["crew_id"], 0) + 1
                if entry["place"] == 1:
                    won[entry["crew_id"]] = won.get(entry["crew_id"], 0) + 1

    # what each player brought, folded from one line per player, war, crew and source
    brought: dict[int, dict[str, Any]] = {}
    if has_wars:
        for pid, war_id, crew_id, source, points, last_at in ctx.rows(PLAYER_POINTS_SQL):
            mine = brought.setdefault(pid, {"by_crew": {}, "by_source": {}, "wars": {}, "last": (None, None)})
            mine["by_crew"][crew_id] = mine["by_crew"].get(crew_id, 0) + int(points)
            mine["by_source"][source] = mine["by_source"].get(source, 0) + int(points)
            # the crew of a war is the one the player last scored for in it
            if war_id not in mine["wars"] or last_at > mine["wars"][war_id][0]:
                mine["wars"][war_id] = (last_at, crew_id)
            if mine["last"][0] is None or last_at > mine["last"][0]:
                mine["last"] = (last_at, crew_id)

    membership = dict(ctx.rows("SELECT player_id, crew_id FROM crewmembership"))
    blocks: dict[int, dict[str, Any]] = {}
    for pid in membership.keys() | brought.keys():
        mine = brought.get(pid)
        crew_id = membership.get(pid)
        current = crew_id is not None
        if crew_id is None and mine:
            crew_id = mine["last"][1]
        crew = crews.get(crew_id)  # pyright: ignore[reportArgumentType]
        if crew is None:
            continue
        specialty = None
        if mine:
            source, points = max(mine["by_source"].items(), key=lambda item: (item[1], item[0]))
            if points > 0:
                specialty = {"source": source, "label": labels.get(source, source), "points": points}
        own_wars = [(war_id, at_crew) for war_id, (_, at_crew) in (mine["wars"] if mine else {}).items()]
        blocks[pid] = {
            **crew,
            "current": current,
            "points": mine["by_crew"].get(crew_id, 0) if mine else 0,
            "pointsAllCrews": sum(mine["by_crew"].values()) if mine else 0,
            "warsFought": fought.get(crew_id, 0),  # pyright: ignore[reportArgumentType, reportCallIssue]
            "warsWon": won.get(crew_id, 0),  # pyright: ignore[reportArgumentType, reportCallIssue]
            "ownWarsFought": sum(1 for war_id, _ in own_wars if war_id in winners),
            "ownWarsWon": sum(1 for war_id, at_crew in own_wars if at_crew in winners.get(war_id, ())),
            "specialty": specialty,
            "since": since,
        }
    return blocks


# ---------------------------------------------------------------------------------------------------
# bosses
# ---------------------------------------------------------------------------------------------------

# Nothing records a boss fight by itself, and damage is kept nowhere: the only trace is the line a
# crew war writes when it scores one. A fight outside a war, or in a war with no rule for bosses, or
# past the daily cap of its rule, or by a player without a crew, is not counted.
BOSSES_SQL = """
SELECT player_id,
       count(*) FILTER (WHERE source = 'boss_played') AS played,
       count(*) FILTER (WHERE source = 'boss_win') AS wins
FROM crewwarentry
WHERE source IN ('boss_played', 'boss_win')
  AND created_at >= %(start)s AND created_at < %(freeze)s
GROUP BY player_id
"""


def _bosses(ctx: "Context") -> dict[int, dict[str, Any]]:
    if not _has_table(ctx, "crewwarentry"):
        return {}
    since = _since(ctx, "crewwarentry", "created_at")
    return {pid: {"played": played, "wins": wins, "since": since} for pid, played, wins in ctx.rows(BOSSES_SQL)}


# ---------------------------------------------------------------------------------------------------
# Royale
# ---------------------------------------------------------------------------------------------------

# One line per player of each report. `discord_id`, `place`, `kills` and `winner` are always there;
# they are still read defensively, a report being kept exactly as it arrived.
ROYALE_SQL = """
WITH played AS (
    SELECT coalesce(nullif(m.mode, ''), nullif(m.report ->> 'mode', ''), 'normal') AS mode,
           p ->> 'discord_id' AS discord_id,
           CASE WHEN jsonb_typeof(p -> 'place') = 'number' THEN (p ->> 'place')::numeric END AS place,
           CASE WHEN jsonb_typeof(p -> 'kills') = 'number' THEN (p ->> 'kills')::numeric ELSE 0 END AS kills,
           (p ->> 'winner') = 'true' AS winner
    FROM royalematch m
    CROSS JOIN LATERAL jsonb_array_elements(
        CASE WHEN jsonb_typeof(m.report -> 'players') = 'array' THEN m.report -> 'players' ELSE '[]'::jsonb END
    ) AS p
    WHERE m.received_at >= %(start)s AND m.received_at < %(freeze)s
)
SELECT pl.id, d.mode,
       count(*) AS played,
       count(*) FILTER (WHERE d.winner) AS wins,
       min(d.place) FILTER (WHERE d.place >= 1) AS best_place,
       sum(d.kills) AS kills
FROM played d
JOIN player pl ON pl.discord_id::text = d.discord_id
GROUP BY pl.id, d.mode
"""


def _royale(ctx: "Context") -> dict[int, dict[str, Any]]:
    if not _has_table(ctx, "royalematch"):
        return {}
    since = _since(ctx, "royalematch", "received_at")
    blocks: dict[int, dict[str, Any]] = {}
    for pid, mode, played, wins, best_place, kills in ctx.rows(ROYALE_SQL):
        block = blocks.setdefault(
            pid, {"played": 0, "wins": 0, "kills": 0, "bestPlace": None, "modes": {}, "since": since}
        )
        best = int(best_place) if best_place is not None else None
        block["modes"][mode] = {"played": played, "wins": wins, "bestPlace": best, "kills": int(kills)}
        block["played"] += played
        block["wins"] += wins
        block["kills"] += int(kills)
        if best is not None and (block["bestPlace"] is None or best < block["bestPlace"]):
            block["bestPlace"] = best
    return blocks


# ---------------------------------------------------------------------------------------------------


def compute(ctx: "Context") -> dict[int, dict[str, Any]]:
    result: dict[int, dict[str, Any]] = {}
    for name, blocks in (
        ("battles", _battles(ctx)),
        ("crew", _crews(ctx)),
        ("royale", _royale(ctx)),
        ("bosses", _bosses(ctx)),
    ):
        for pid, block in blocks.items():
            result.setdefault(pid, {})[name] = block
    return result


def community(ctx: "Context") -> dict[str, Any]:
    """
    `battles`: `{"fought", "since"}`. `royale`: `{"matches", "kills", "modes": {mode: {"matches",
    "kills"}}, "since"}`. `crewWars`: the decided wars, oldest first, `{"name", "startsAt", "endsAt",
    "winner"}` where `winner` is `{"name", "emoji", "image", "points"}` (the first of them when crews
    finish level). `biggestCrew`: `{"name", "emoji", "image", "members"}`. Each is None, or empty,
    when its table has nothing in the period.
    """
    result: dict[str, Any] = {"battles": None, "royale": None, "crewWars": [], "biggestCrew": None}

    if _has_table(ctx, "battlerecord"):
        fought = ctx.rows(
            "SELECT count(*) FROM battlerecord WHERE created_at >= %(start)s AND created_at < %(freeze)s"
        )[0][0]
        if fought:
            result["battles"] = {"fought": fought, "since": _since(ctx, "battlerecord", "created_at")}

    if _has_table(ctx, "royalematch"):
        # the kills of a match are those of its players, counted when the report arrived
        rows = ctx.rows(
            "SELECT coalesce(nullif(mode, ''), nullif(report ->> 'mode', ''), 'normal'), count(*), "
            "coalesce(sum(kills_reported), 0) FROM royalematch "
            "WHERE received_at >= %(start)s AND received_at < %(freeze)s GROUP BY 1"
        )
        if rows:
            modes = {mode: {"matches": matches, "kills": int(kills)} for mode, matches, kills in rows}
            result["royale"] = {
                "matches": sum(mode["matches"] for mode in modes.values()),
                "kills": sum(mode["kills"] for mode in modes.values()),
                "modes": modes,
                "since": _since(ctx, "royalematch", "received_at"),
            }

    if _has_table(ctx, "crew") and _has_table(ctx, "crewmembership"):
        crews = _crew_rows(ctx)
        if _has_table(ctx, "crewwar") and _has_table(ctx, "crewwarentry"):
            for war in _war_table(ctx):
                first = war["crews"][0]
                crew = crews.get(first["crew_id"])
                result["crewWars"].append(
                    {
                        "name": war["name"],
                        "startsAt": war["starts_at"].date().isoformat() if war["starts_at"] else None,
                        "endsAt": war["ends_at"].date().isoformat() if war["ends_at"] else None,
                        "winner": {
                            "name": crew["name"],
                            "emoji": crew["emoji"],
                            "image": crew["image"],
                            "points": first["points"],
                        }
                        if crew
                        else None,
                    }
                )
        biggest = max(crews.values(), key=lambda crew: (crew["members"], crew["name"]), default=None)
        if biggest and biggest["members"]:
            result["biggestCrew"] = {key: biggest[key] for key in ("name", "emoji", "image", "members")}

    return result
