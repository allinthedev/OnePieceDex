"""
The hold: what a wrapped says about the collection a player has built.

Player blocks: `specials`, `crafts`, `dex`, `twin` and `achievements`. `community()` adds the figures
of the whole bot.

Collector cards and crafts
--------------------------
Both are claims of a collector tier, one row of `collectorinstance` each, and nothing else tells them
apart than the recipe. A tier level whose recipes ask for plain copies of the very treasure they give
("30 Luffy" for the Luffy card: Tier 1, Tier 2, Awakened Fruit) hands out collector cards. A level
whose recipes mix other treasures or ask for specials (Craft, Elemental) is a craft. This is read
from the recipes as they stand today, so a new level needs no change here.

`collectorinstance.claimed_at` is only filled since 2026-09-18 and the table was born on 2026-03-09.
A claim without a date takes the date of its card when it is linked to one, and otherwise falls
between those two days. Collector cards are therefore counted as owned at the freeze, not as claimed
during the period, while crafts are the claims made during the period.

Specials
--------
A special card is a treasure wearing a special, created during the period (a catch, a pack, a
reward...), that is neither a collector card nor the card a craft gave. Like a catch, it is credited
to the player who had it first, even if it was traded, sold or used up since.

Dex and twin
------------
The dex is the enabled treasures, like the completion of the bot. What a player owns is read as it
stands when the wrapped is worked out: ownership has no history, so this has to run at the freeze.
The type of a treasure comes from the same four groups the hunt uses (`Characters`, `Devil fruits`,
`Weapons`, `Ships`); a treasure in none of them counts in the total but in no line of `byType`.
The twin of a player is the one whose set of owned dex treasures is the closest, by Jaccard index.
Both must own at least `TWIN_MIN_TREASURES` different treasures: under that, two collections look
alike by accident.

Achievements
------------
Only how many are unlocked is told: their dates were rewritten by two migrations and mean nothing.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from .base import TREASURE_TYPES, treasure

if TYPE_CHECKING:
    from .base import Context

# group name (lowercase) to type, in the order a treasure sitting in two of them is settled
TYPE_GROUPS = (("characters", "character"), ("devil fruits", "fruit"), ("weapons", "weapon"), ("ships", "ship"))
TYPE_LABELS = {"character": "Characters", "fruit": "Devil fruits", "weapon": "Weapons", "ship": "Ships"}

# claims made before the second day carry no date, and none exists before the first
COLLECTORS_BORN = datetime(2026, 3, 9, tzinfo=UTC)
CLAIM_DATES_SINCE = datetime(2026, 9, 18, tzinfo=UTC)

# how many different dex treasures a player must own to have a twin, or to be one
TWIN_MIN_TREASURES = 25

SPECIAL_HIGHLIGHTS = 4
COLLECTOR_HIGHLIGHTS = 2
ACHIEVEMENT_HIGHLIGHTS = 3
INGREDIENTS = 3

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

# the different dex treasures each player owns
_OWNED = """
    SELECT DISTINCT bi.player_id, bi.ball_id
      FROM ballinstance bi JOIN ball b ON b.id = bi.ball_id
     WHERE b.enabled AND NOT bi.deleted AND bi.catch_date < %(freeze)s
"""

# when a claim was made: its own date, or the date of the card it gave
_CLAIMED = "COALESCE(ci.claimed_at, bi.catch_date)"


def rarity_label(rarity: float | None) -> str | None:
    """A rarity as the bot prints it: T12, T2.5."""
    return f"T{rarity:g}" if rarity is not None else None


def _percent(part: int, whole: int, digits: int = 1) -> float:
    return round(part / whole * 100, digits) if whole else 0.0


def _share(holders: int, players: int) -> float:
    """Percent of players, with one more digit under 1% so that a rare feat does not read as 0."""
    value = holders / players * 100 if players else 0.0
    return round(value, 1) if value >= 1 else round(value, 2)


class _Dex:
    """Every treasure as the page wants it, and which ones make the dex."""

    def __init__(self, ctx: "Context") -> None:
        kinds = " ".join(f"WHEN '{group}' THEN '{kind}'" for group, kind in TYPE_GROUPS)
        order = " ".join(f"WHEN '{group}' THEN {i}" for i, (group, _) in enumerate(TYPE_GROUPS))
        self.treasures: dict[int, dict[str, Any]] = {}
        self.kind: dict[int, str | None] = {}
        self.enabled: set[int] = set()
        for ball_id, name, rarity, image, enabled, kind in ctx.rows(
            f"""
            SELECT b.id, b.country, b.rarity, b.wild_card, b.enabled,
                   (SELECT CASE lower(g.name) {kinds} END
                      FROM ballgroup_countryballs gc JOIN ballgroup g ON g.id = gc.ballgroup_id
                     WHERE gc.ball_id = b.id AND lower(g.name) = ANY(%(groups)s::text[])
                     ORDER BY CASE lower(g.name) {order} END
                     LIMIT 1) AS kind
              FROM ball b
            """,
            {"groups": [group for group, _ in TYPE_GROUPS]},
        ):
            self.treasures[ball_id] = treasure(ball_id, name, kind, rarity_label(rarity), image or None)
            self.kind[ball_id] = kind
            if enabled:
                self.enabled.add(ball_id)
        self.total = len(self.enabled)
        self.by_type = {
            kind: sum(1 for ball_id in self.enabled if self.kind[ball_id] == kind) for kind in TREASURE_TYPES
        }

    def get(self, ball_id: int | None, wearing: str | None = None) -> dict[str, Any] | None:
        """
        The treasure, or None when it is gone. `wearing` is the special the card wears: the page has
        one line under the name, and on such a card the special says more than the rarity.
        """
        found = self.treasures.get(ball_id) if ball_id is not None else None
        if found is None:
            return None
        return {**found, "rarity": wearing} if wearing else dict(found)


def _levels(ctx: "Context") -> tuple[list[int], list[int]]:
    """
    The tier levels giving collector cards, then the ones that are crafts.

    A recipe is plain when all it asks for is copies of the treasure it gives, wearing nothing. A level
    is a craft when most of its recipes are not plain, and a level without any recipe gives collector
    cards.
    """
    crafts = {
        level_id
        for (level_id,) in ctx.rows(
            """
            WITH recipe AS (
                SELECT r.collector_id, r.level_id,
                       count(*) = 1 AND COALESCE(bool_and(
                           r.ball_id = c.ball_id AND r.special_id IS NULL AND r.frame_key = ''
                       ), false) AS plain
                  FROM collectorrequirement r JOIN collector c ON c.id = r.collector_id
                 GROUP BY r.collector_id, r.level_id
            )
            SELECT level_id FROM recipe GROUP BY level_id HAVING count(*) FILTER (WHERE NOT plain) * 2 > count(*)
            """
        )
    }
    levels = [level_id for (level_id,) in ctx.rows("SELECT id FROM collectortierlevel ORDER BY id")]
    return [x for x in levels if x not in crafts], [x for x in levels if x in crafts]


def _undated_in_period(ctx: "Context") -> bool:
    """Whether the claims nothing dates, made between the two days above, belong to the period."""
    return ctx.start < CLAIM_DATES_SINCE and ctx.freeze > COLLECTORS_BORN


def _special_cards(ctx: "Context", collector_levels: list[int]) -> str:
    """
    The CTE `cards (id, owner0, ball_id, special_id)`: the special cards of the period with who had
    each of them first.
    """
    present = {
        name
        for name, found in ctx.rows(
            "SELECT name, to_regclass('public.' || name) IS NOT NULL FROM unnest(%(names)s::text[]) AS name",
            {"names": list(_HOTEL_MOVES)},
        )
        if found
    }
    moves = " UNION ALL ".join([_TRADE_MOVES, *(sql for name, sql in _HOTEL_MOVES.items() if name in present)])
    levels = ", ".join(str(int(x)) for x in collector_levels) or "NULL"
    return f"""
        collector_special AS (
            SELECT special_id FROM collectortierlevel WHERE id IN ({levels}) AND special_id IS NOT NULL
            UNION
            SELECT special_id FROM collectortier WHERE level_id IN ({levels}) AND special_id IS NOT NULL
        ),
        made AS MATERIALIZED (
            SELECT bi.id, bi.player_id, bi.ball_id, bi.special_id
              FROM ballinstance bi
             WHERE bi.special_id IS NOT NULL
               AND bi.catch_date >= %(start)s AND bi.catch_date < %(freeze)s
               AND bi.special_id NOT IN (SELECT special_id FROM collector_special)
               AND NOT EXISTS (SELECT 1 FROM collectorinstance ci WHERE ci.ball_instance_id = bi.id)
        ),
        moves (bid, giver, at) AS ({moves}),
        first_move AS (
            SELECT DISTINCT ON (m.bid) m.bid, m.giver
              FROM moves m JOIN made ON made.id = m.bid
             WHERE m.giver IS NOT NULL
             ORDER BY m.bid, m.at
        ),
        cards AS MATERIALIZED (
            SELECT made.id, COALESCE(f.giver, made.player_id) AS owner0, made.ball_id, made.special_id
              FROM made LEFT JOIN first_move f ON f.bid = made.id
        )
    """


def _specials(ctx: "Context", dex: _Dex, collector_levels: list[int]) -> dict[int, dict[str, Any]]:
    cards = _special_cards(ctx, collector_levels)
    counts = dict(ctx.rows(f"WITH {cards} SELECT owner0, count(*) FROM cards GROUP BY owner0"))

    # the collector cards still held at the freeze. A card that can be traded only counts while its
    # claimer keeps it; the oldest ones are not linked to their card and are trusted.
    held = """
        FROM collectorinstance ci
        LEFT JOIN ballinstance bi ON bi.id = ci.ball_instance_id
       WHERE ci.level_id = ANY(%(levels)s::bigint[])
         AND (ci.revoked_at IS NULL OR ci.revoked_at >= %(freeze)s)
         AND (ci.claimed_at IS NULL OR ci.claimed_at < %(freeze)s)
         AND (bi.id IS NULL OR (NOT bi.deleted AND bi.player_id = ci.player_id))
    """
    params = {"levels": collector_levels}
    collectors = dict(ctx.rows(f"SELECT ci.player_id, count(*) {held} GROUP BY ci.player_id", params))

    # the highest tiers first, then the latest claims
    best_collectors: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for player_id, ball_id, special in ctx.rows(
        f"""
        SELECT player_id, ball_id, special FROM (
            SELECT ci.player_id, c.ball_id,
                   CASE WHEN t.no_special THEN NULL ELSE COALESCE(ts.name, ls.name) END AS special,
                   row_number() OVER (
                       PARTITION BY ci.player_id ORDER BY l.position DESC, {_CLAIMED} DESC NULLS LAST, ci.id DESC
                   ) AS place
              FROM collectorinstance ci
              JOIN collector c ON c.id = ci.collector_id
              JOIN collectortierlevel l ON l.id = ci.level_id
              LEFT JOIN collectortier t ON t.collector_id = ci.collector_id AND t.level_id = ci.level_id
              LEFT JOIN special ts ON ts.id = t.special_id
              LEFT JOIN special ls ON ls.id = l.special_id
              LEFT JOIN ballinstance bi ON bi.id = ci.ball_instance_id
             WHERE ci.level_id = ANY(%(levels)s::bigint[])
               AND (ci.revoked_at IS NULL OR ci.revoked_at >= %(freeze)s)
               AND (ci.claimed_at IS NULL OR ci.claimed_at < %(freeze)s)
               AND (bi.id IS NULL OR (NOT bi.deleted AND bi.player_id = ci.player_id))
               AND c.ball_id IS NOT NULL
        ) ranked
         WHERE place <= %(keep)s
         ORDER BY player_id, place
        """,
        {**params, "keep": COLLECTOR_HIGHLIGHTS},
    ):
        if card := dex.get(ball_id, special or "Collector"):
            best_collectors[player_id].append(card)

    # one card for each of the player's rarest specials: the fewer cards a special has, the rarer.
    # Hidden specials are counted but never shown.
    best_specials: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for player_id, ball_id, special in ctx.rows(
        f"""
        WITH {cards},
        spread AS (SELECT special_id, count(*) AS n FROM cards GROUP BY special_id),
        one AS (
            SELECT DISTINCT ON (k.owner0, k.special_id) k.owner0, k.special_id, k.ball_id, s.name, spread.n
              FROM cards k
              JOIN special s ON s.id = k.special_id AND NOT s.hidden
              JOIN spread ON spread.special_id = k.special_id
              JOIN ball b ON b.id = k.ball_id
             ORDER BY k.owner0, k.special_id, (b.rarity <= 0), b.rarity, k.id
        )
        SELECT owner0, ball_id, name FROM (
            SELECT one.*, row_number() OVER (PARTITION BY owner0 ORDER BY n, special_id) AS place FROM one
        ) ranked
         WHERE place <= %(keep)s
         ORDER BY owner0, place
        """,
        {"keep": SPECIAL_HIGHLIGHTS},
    ):
        if card := dex.get(ball_id, special):
            best_specials[player_id].append(card)

    blocks: dict[int, dict[str, Any]] = {}
    for player_id in counts.keys() | collectors.keys():
        shown = best_collectors.get(player_id, [])
        specials = best_specials.get(player_id, [])
        # specials first, like on the page, and no more collector cards than what leaves them room
        highlights = specials[: SPECIAL_HIGHLIGHTS - len(shown)] + shown
        blocks[player_id] = {
            "specials": counts.get(player_id, 0),
            "collectors": collectors.get(player_id, 0),
            "highlights": highlights,
        }
    return blocks


def _crafts_where(ctx: "Context") -> str:
    undated = "TRUE" if _undated_in_period(ctx) else "FALSE"
    return f"""
        ci.level_id = ANY(%(levels)s::bigint[])
        AND CASE WHEN {_CLAIMED} IS NULL THEN {undated}
                 ELSE {_CLAIMED} >= %(start)s AND {_CLAIMED} < %(freeze)s END
    """


def _crafts(ctx: "Context", dex: _Dex, craft_levels: list[int]) -> dict[int, dict[str, Any]]:
    if not craft_levels:
        return {}
    params = {"levels": craft_levels}
    crafted = f"""
        crafted AS MATERIALIZED (
            SELECT ci.id, ci.player_id, ci.collector_id, ci.level_id
              FROM collectorinstance ci LEFT JOIN ballinstance bi ON bi.id = ci.ball_instance_id
             WHERE {_crafts_where(ctx)}
        )
    """
    totals = dict(ctx.rows(f"WITH {crafted} SELECT player_id, count(*) FROM crafted GROUP BY player_id", params))

    # the recipe a player made the most. Most recipes can only be made once, so a tie goes to the
    # recipe the fewest players made.
    favorites = ctx.rows(
        f"""
        WITH {crafted},
        spread AS (SELECT collector_id, level_id, count(*) AS n FROM crafted GROUP BY collector_id, level_id),
        mine AS (
            SELECT player_id, collector_id, level_id, count(*) AS times, max(id) AS latest
              FROM crafted GROUP BY player_id, collector_id, level_id
        )
        SELECT DISTINCT ON (m.player_id) m.player_id, m.collector_id, m.level_id, m.times
          FROM mine m JOIN spread s ON s.collector_id = m.collector_id AND s.level_id = m.level_id
         ORDER BY m.player_id, m.times DESC, s.n, m.latest DESC
        """,
        params,
    )

    # what each recipe gives and asks for, as it stands today
    results: dict[tuple[int, int], dict[str, Any] | None] = {}
    for collector_id, level_id, ball_id, special in ctx.rows(
        """
        SELECT t.collector_id, t.level_id, c.ball_id,
               CASE WHEN t.no_special THEN NULL ELSE COALESCE(ts.name, ls.name) END
          FROM collectortier t
          JOIN collector c ON c.id = t.collector_id
          JOIN collectortierlevel l ON l.id = t.level_id
          LEFT JOIN special ts ON ts.id = t.special_id
          LEFT JOIN special ls ON ls.id = l.special_id
         WHERE t.level_id = ANY(%(levels)s::bigint[])
        """,
        params,
    ):
        results[collector_id, level_id] = dex.get(ball_id, special)
    ingredients: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    for collector_id, level_id, ball_id, special in ctx.rows(
        """
        SELECT r.collector_id, r.level_id, r.ball_id, s.name
          FROM collectorrequirement r LEFT JOIN special s ON s.id = r.special_id
         WHERE r.level_id = ANY(%(levels)s::bigint[]) AND r.ball_id IS NOT NULL
         ORDER BY r.collector_id, r.level_id, r.amount DESC, r.id
        """,
        params,
    ):
        if card := dex.get(ball_id, special):
            ingredients[collector_id, level_id].append(card)

    blocks: dict[int, dict[str, Any]] = {
        player_id: {"total": total, "favorite": None} for player_id, total in totals.items()
    }
    for player_id, collector_id, level_id, times in favorites:
        result = results.get((collector_id, level_id))
        if result is None:
            # the recipe or its treasure was removed since: the count stays, the screen shows no forge
            continue
        blocks[player_id]["favorite"] = {
            "times": times,
            "result": result,
            "ingredients": ingredients.get((collector_id, level_id), [])[:INGREDIENTS],
        }
    return blocks


def _dex(ctx: "Context", dex: _Dex) -> dict[int, dict[str, Any]]:
    if not dex.total:
        return {}
    kinds = " ".join(f"WHEN '{group}' THEN '{kind}'" for group, kind in TYPE_GROUPS)
    order = " ".join(f"WHEN '{group}' THEN {i}" for i, (group, _) in enumerate(TYPE_GROUPS))
    owned: dict[int, dict[str | None, int]] = defaultdict(dict)
    for player_id, kind, count in ctx.rows(
        f"""
        WITH owned AS ({_OWNED})
        SELECT o.player_id, k.kind, count(*)
          FROM owned o
          LEFT JOIN LATERAL (
              SELECT CASE lower(g.name) {kinds} END AS kind
                FROM ballgroup_countryballs gc JOIN ballgroup g ON g.id = gc.ballgroup_id
               WHERE gc.ball_id = o.ball_id AND lower(g.name) = ANY(%(groups)s::text[])
               ORDER BY CASE lower(g.name) {order} END
               LIMIT 1
          ) k ON TRUE
         GROUP BY o.player_id, k.kind
        """,
        {"groups": [group for group, _ in TYPE_GROUPS]},
    ):
        owned[player_id][kind] = count

    blocks: dict[int, dict[str, Any]] = {}
    for player_id, by_kind in owned.items():
        blocks[player_id] = {
            "owned": sum(by_kind.values()),
            "total": dex.total,
            "byType": [
                {"type": kind, "label": TYPE_LABELS[kind], "owned": by_kind.get(kind, 0), "total": dex.by_type[kind]}
                for kind in sorted(TREASURE_TYPES, key=lambda kind: -dex.by_type[kind])
                if dex.by_type[kind]
            ],
        }
    return blocks


def _twins(ctx: "Context") -> dict[int, dict[str, Any]]:
    """
    Every pair of players owning a treasure in common is weighed once, in SQL, on the distinct
    (player, treasure) couples of the players above the floor. An excluded account still gets its twin
    but is never the twin of anyone.
    """
    blocks: dict[int, dict[str, Any]] = {}
    for player_id, twin_id, shared, similarity in ctx.rows(
        f"""
        WITH owned AS MATERIALIZED ({_OWNED}),
        sizes AS MATERIALIZED (
            SELECT player_id, count(*) AS n FROM owned GROUP BY player_id HAVING count(*) >= %(floor)s
        ),
        kept AS MATERIALIZED (SELECT o.player_id, o.ball_id FROM owned o JOIN sizes s ON s.player_id = o.player_id),
        pairs AS MATERIALIZED (
            SELECT a.player_id AS p, b.player_id AS q, count(*) AS shared
              FROM kept a JOIN kept b ON b.ball_id = a.ball_id AND a.player_id < b.player_id
             GROUP BY a.player_id, b.player_id
        ),
        sides AS (SELECT p, q, shared FROM pairs UNION ALL SELECT q, p, shared FROM pairs)
        SELECT DISTINCT ON (x.p) x.p, x.q, x.shared, x.shared::float8 / (sp.n + sq.n - x.shared) AS similarity
          FROM sides x
          JOIN sizes sp ON sp.player_id = x.p
          JOIN sizes sq ON sq.player_id = x.q
         WHERE x.q <> ALL(%(excluded)s::bigint[])
         ORDER BY x.p, similarity DESC, x.shared DESC, x.q
        """,
        {"floor": TWIN_MIN_TREASURES, "excluded": sorted(ctx.excluded)},
    ):
        blocks[player_id] = {"name": ctx.name_of(twin_id), "similarity": round(similarity * 100), "shared": shared}
    return blocks


def _achievements(ctx: "Context") -> dict[int, dict[str, Any]]:
    total = ctx.rows("SELECT count(*) FROM achievement WHERE status = 'active'")[0][0]
    if not total:
        return {}
    params = {"excluded": sorted(ctx.excluded)}
    players = ctx.rows("SELECT count(*) FROM player WHERE id <> ALL(%(excluded)s::bigint[])", params)[0][0]
    unlocked = """
        SELECT ua.player_id, ua.achievement_id
          FROM userachievement ua JOIN achievement a ON a.id = ua.achievement_id
         WHERE ua.completed AND a.status = 'active'
    """
    counts = dict(ctx.rows(f"WITH unlocked AS ({unlocked}) SELECT player_id, count(*) FROM unlocked GROUP BY 1"))

    blocks: dict[int, dict[str, Any]] = {
        player_id: {"unlocked": count, "total": total, "highlights": []} for player_id, count in counts.items()
    }
    # the ones the fewest players have. Excluded accounts do not weigh on how rare one is.
    # the icon is the thumbnail of the achievement; the emoji is the one of its category, an achievement has none
    for player_id, name, description, holders, image, emoji in ctx.rows(
        f"""
        WITH unlocked AS ({unlocked}),
        spread AS (
            SELECT achievement_id, count(*) FILTER (WHERE player_id <> ALL(%(excluded)s::bigint[])) AS holders
              FROM unlocked GROUP BY achievement_id
        )
        SELECT player_id, name, description, holders, thumbnail, emoji FROM (
            SELECT u.player_id, a.name, a.description, s.holders, a.thumbnail, c.emoji,
                   row_number() OVER (PARTITION BY u.player_id ORDER BY s.holders, a.position, a.id) AS place
              FROM unlocked u
              JOIN spread s ON s.achievement_id = u.achievement_id
              JOIN achievement a ON a.id = u.achievement_id
              LEFT JOIN achievementcategory c ON c.id = a.category_id
        ) ranked
         WHERE place <= %(keep)s
         ORDER BY player_id, place
        """,
        {**params, "keep": ACHIEVEMENT_HIGHLIGHTS},
    ):
        blocks[player_id]["highlights"].append(
            {
                "name": name,
                "desc": description or "",
                "share": _share(max(holders, 1), players),
                "image": image or None,
                "emoji": emoji or None,
            }
        )
    return blocks


def compute(ctx: "Context") -> dict[int, dict[str, Any]]:
    dex = _Dex(ctx)
    collector_levels, craft_levels = _levels(ctx)
    out: dict[int, dict[str, Any]] = defaultdict(dict)
    for name, blocks in (
        ("specials", _specials(ctx, dex, collector_levels)),
        ("crafts", _crafts(ctx, dex, craft_levels)),
        ("dex", _dex(ctx, dex)),
        ("twin", _twins(ctx)),
        ("achievements", _achievements(ctx)),
    ):
        for player_id, block in blocks.items():
            out[player_id][name] = block
    return dict(out)


def community(ctx: "Context") -> dict[str, Any]:
    """
    `specials`: special cards created during the period, `topSpecial`: the special the most cards
    wear, `crafts`: crafts made during the period, `dexAverage` and `dexBest`: completion of the dex
    in percent, among the players owning at least one of its treasures.
    """
    dex = _Dex(ctx)
    collector_levels, craft_levels = _levels(ctx)
    cards = _special_cards(ctx, collector_levels)
    out: dict[str, Any] = {}

    out["specials"] = ctx.rows(f"WITH {cards} SELECT count(*) FROM cards")[0][0]
    top = ctx.rows(
        f"""
        WITH {cards}
        SELECT s.name, count(*) FROM cards k JOIN special s ON s.id = k.special_id AND NOT s.hidden
         GROUP BY s.id, s.name ORDER BY count(*) DESC, s.id LIMIT 1
        """
    )
    out["topSpecial"] = {"name": top[0][0], "count": top[0][1]} if top else None

    out["crafts"] = (
        ctx.rows(
            f"""
            SELECT count(*) FROM collectorinstance ci LEFT JOIN ballinstance bi ON bi.id = ci.ball_instance_id
             WHERE {_crafts_where(ctx)}
            """,
            {"levels": craft_levels},
        )[0][0]
        if craft_levels
        else 0
    )

    average, best = ctx.rows(
        f"""
        WITH owned AS ({_OWNED}),
        sizes AS (
            SELECT player_id, count(*) AS n FROM owned
             WHERE player_id <> ALL(%(excluded)s::bigint[]) GROUP BY player_id
        )
        SELECT avg(n)::float8, max(n) FROM sizes
        """,
        {"excluded": sorted(ctx.excluded)},
    )[0]
    out["dexAverage"] = round(average / dex.total * 100, 1) if average and dex.total else None
    out["dexBest"] = _percent(best, dex.total) if best and dex.total else None
    return out
