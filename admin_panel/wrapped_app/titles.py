"""
The title of a wrapped: one name per player, out of fifty, the rarest one they qualify for.

    assign(ctx, blocks) -> {player.id: title}

`blocks` is `{player.id: {block name: block}}`, every stats module merged, and `title` is the
`title` block of the page: `name`, `rarity`, `reason`, `share` and `traits`. Nothing is read from
the database: the whole thing is worked out from `blocks`, so it runs without Postgres.

How a title is picked
---------------------
Each rule gives a player either nothing or a rank between 0 and 1: the share of all the real players
doing at least as well on what the rule measures, 0 being the very best. A player takes the rarest
title they have a rank for and, within one rarity, the one where their rank is the lowest, so a feat
few players attempt at all weighs more than a good place in what everybody does. A rule whose block
is missing gives nothing. `Cabin Hand` and `Deckhand` take whoever is left, so every page has a title.

Whether a player passes a "top x%" is measured on the real players only (`ctx.excluded` left out) who
have something to show for that figure, and a tie that straddles the line stays below it. Excluded
accounts are measured against the same field but can never be given a legendary or a mythic title.

The same few players lead most races, and each holds one title. So the titles with numbered places
(`SEATS`: every mythic one, "first of" and "top 4") are handed out first, one after the other, to the
best placed player who is still free, never further down the line than their depth; the sentence
then tells the true place. Nothing else moves a player: a title whose qualifying players all hold a
rarer one has no holder.

Mythic titles are a handful by construction: three of them have a single holder, the fourth has
`SEER_PLACES` at most, and it is taken back until mythics are fewer than legendaries.

The thresholds were set on the pages computed from the dump of 2026-11-18 (5 281 players).

Fields read beyond the ones of the mockup, all optional: `trades.giftsSent`, `auctions.bids`,
`crew.pointsAllCrews`, `royale.played`, and the `bosses` block `{"played", "wins"}`.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from datetime import date, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Callable, NamedTuple

if TYPE_CHECKING:
    from .stats.base import Context

RARITIES = ("common", "rare", "epic", "legendary", "mythic")
# never given to an account of `ctx.excluded`
RESERVED = frozenset({"legendary", "mythic"})

# --- thresholds: a "top" is the share of the ranked players at or above the player, 0.10 = top 10% ---

# common
LOW_ACTIVITY = 0.40  # share of players a "low activity" player catches more than, at most
ROOKIE_MONTHS = 5  # a rookie arrived in the last months of the period
ROOKIE_RANK = 0.60  # fixed ranks of the titles that measure nothing
FALLBACK_RANK = 0.80
CREW_MATE_RANK = 0.70
RHYTHM_MIN_CATCHES = 20  # catches needed before the clock of a player means anything
WEEKEND_MIN_SHARE = 0.50  # of the catches made on a Saturday or a Sunday (2 days of 7: 0.29 by chance)
NIGHT_HOURS = range(0, 6)  # UTC
NIGHT_MIN_SHARE = 0.40  # 6 hours of 24: 0.25 by chance
MORNING_HOURS = range(5, 11)  # UTC
MORNING_MIN_SHARE = 0.40
FRIENDLY_MIN_DEALS = 2  # trades and gifts sent
TAVERN_MIN_DAILIES = 3
TAVERN_MAX_CATCHES_PER_DAILY = 2.0
BEACHCOMBER_MIN_CATCHES = 5
BEACHCOMBER_TOP = 0.25  # players whose rarest catch is the least rare
WINDOW_SHOPPER_MIN_BIDS = 10
WINDOW_SHOPPER_MAX_WIN_RATE = 0.10
LUCKY_ROOKIE_TOP = 0.15  # rarest catch, among everyone

# rare
QUICK_DRAW_MIN_CATCHES = 20
QUICK_DRAW_TOP = 0.35
MERCHANT_TOP = 0.50
AUCTION_SHARK_TOP = 0.60
BERRY_BARON_TOP = 0.40
BIG_SPENDER_TOP = 0.50
MASTER_SHIPWRIGHT_TOP = 0.60
ARENA_VETERAN_TOP = 0.25  # number of fights; the record must also be positive
BOSS_HUNTER_TOP = 0.20  # boss fights taken part in
FLEET_NIGHTMARE_TOP = 0.08  # boss fights won
# boss fights only leave a trace during a crew war: with so few players in the race, a "top" still
# takes at least that many, level players being split by the other boss figure, then by their catches
BOSS_MIN_HOLDERS = 3
TYPE_MIN_CATCHES = 20
TYPE_TOP = 0.30  # share of one type in the catches, for the three "dominated by" titles
GLOBE_TROTTER_TOP = 0.20
DAILY_DEVOTEE_TOP = 0.30
DAILY_DEVOTEE_MIN_STREAK = 7  # days in a row, whatever the others did

# epic
SUPERNOVA_TOP = 0.08
WARLORD_TOP = 0.03
SPECIAL_COLLECTOR_TOP = 0.10
COMPLETIONIST_TOP = 0.06
LIGHTNING_HANDS_TOP = 0.05
WAR_HERO_TOP = 0.03
BROKER_TOP = 0.25  # in trades and in auction sales, both
GENEROUS_TOP = 0.08
EVENT_PASS_MIN_FINISHERS = 5  # players who finished a pass, for it to count among the passes of the year
OLD_GUARD_MIN_MONTHLY = 1  # catches needed in a month for it to count as active

# legendary
YONKO_PLACES = 4
LEADER_MIN_FIELD = 10  # a "first of" title needs that many players in the race
# A player holds one title, so the first of a race is often already taken by a rarer one. A numbered
# title then goes to the next in line, never further down than this, and its sentence tells the true
# place. With 1 everywhere, a title whose leader is taken has no holder at all.
LEADER_DEPTH = 5
YONKO_DEPTH = 8
STRONGEST_MIN_FIGHTS = 20
UNSLEEPING_MIN_MONTHS = 6  # months with catches, on top of having caught at each of the 24 hours
UNSLEEPING_TOP = 0.009  # of ALL ranked players: those with the busiest quietest hour, having caught at all 24 hours

# mythic
CROWN_TOP = 0.01
CROWNS_NEEDED = 4
# "The One Who Saw Everything" goes to the few players with the most top 1%, never to a crowd, and
# mythic titles as a whole always stay fewer than the legendary ones (see `_thin_out`)
SEER_PLACES = 3
SEER = "The One Who Saw Everything"


class Seat(NamedTuple):
    """A title with numbered places: the first `places` of a race, looked for among its first `depth`."""

    title: str
    key: str  # the figure of the race
    places: int
    depth: int
    race: str | None = None  # the figure that says how many players are in the race, when not `key`
    level: str | None = None  # depth is instead everyone level with the leader on this figure
    told: str | None = None  # the figure the sentence gives: the place told is the place on that figure


# In the order they are handed out: a player seated once is not seated again.
SEATS: tuple[Seat, ...] = (
    Seat("King of the Pirates", "combined", 1, 1),
    Seat("Flash of the Grand Line", "flash", 1, 1),
    # whoever caught the rarest treasure of the year, the first of them who is still free
    Seat("Joy Boy", "rarity", 1, 1, level="rarest_rate"),
    Seat(SEER, "seer", SEER_PLACES, SEER_PLACES),
    Seat("Emperor of Trade", "trades", 1, LEADER_DEPTH, told="trades"),
    Seat("World's Strongest", "net_wins", 1, LEADER_DEPTH, race="battles", told="net_wins"),
    Seat("Richest in the Seas", "earned", 1, LEADER_DEPTH, told="earned"),
    Seat("Boss Slayer", "boss_kills", 1, LEADER_DEPTH, race="boss_hunt", told="boss_wins"),
    Seat("Legendary Shipwright", "crafts", 1, LEADER_DEPTH, told="crafts"),
    # last, having the most places to give and the longest line to give them to
    Seat("Yonko", "catches", YONKO_PLACES, YONKO_DEPTH, told="catches"),
)
# the mythic seats are settled by a single fact and need no crowd behind them
SEATS_WITHOUT_FIELD = frozenset({"King of the Pirates", "Flash of the Grand Line", "Joy Boy", SEER})
# what the combined ranking adds up, and where "The One Who Saw Everything" looks for a top 1%
KING_CATEGORIES = ("catches", "completion", "specials", "crafts", "trades", "earned", "wins", "claimed")
CROWN_CATEGORIES = (
    "catches",
    "completion",
    "specials",
    "crafts",
    "trades",
    "gifts",
    "earned",
    "spent",
    "sold",
    "wins",
    "war_points",
    "streak",
    "servers",
)

# the four scales of the screen before the title: label, then the figures weighed
TRAITS = (
    ("Collector", ("catches", "completion", "specials")),
    ("Trader", ("dealings", "auctioned", "earned")),
    ("Fighter", ("fights", "wins", "war_points", "boss_played")),
    ("Regular", ("claimed", "streak", "months_active", "quests")),
)
# a scale is this much its best figure, the rest being the average of all of them
TRAIT_BEST_WEIGHT = 0.5

# figures where the smaller is the better
LOWER_IS_BETTER = frozenset({"pace", "fastest_seconds"})

MONTH_NAMES = (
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

Facts = dict[str, Any]


def _get(blocks: dict[str, Any], path: str) -> Any:
    node: Any = blocks
    for part in path.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node


def _num(blocks: dict[str, Any], path: str) -> float | None:
    value = _get(blocks, path)
    if isinstance(value, Decimal):
        # sums come out of Postgres as Decimal
        value = int(value) if value == value.to_integral_value() else float(value)
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _counts(blocks: dict[str, Any], path: str, size: int) -> list[float] | None:
    value = _get(blocks, path)
    if isinstance(value, list) and len(value) == size and all(isinstance(x, (int, float)) for x in value):
        return value
    return None


def _day(value: Any) -> int:
    """An ISO day as a number, 0 when there is none: only used to settle who came first."""
    try:
        return date.fromisoformat(str(value)[:10]).toordinal()
    except ValueError:
        return 0


def _pass_done(line: dict[str, Any]) -> bool:
    """A pass is finished when its final reward was claimed or, failing that flag, its last tier reached."""
    if line.get("completed"):
        return True
    return bool(line.get("maxTier")) and (line.get("tier") or 0) >= line["maxTier"]


def _months_of(ctx: "Context") -> list[int]:
    """Indexes (0 for January) of the months the period touches."""
    last = ctx.freeze - timedelta(microseconds=1)
    if last.year > ctx.start.year:
        return list(range(ctx.start.month - 1, 12))
    return list(range(ctx.start.month - 1, last.month))


def _facts(blocks: dict[str, Any], year: int, period_months: list[int]) -> Facts:
    """Everything the rules look at for one player, flat. A figure that is not known is None."""
    f: Facts = {}
    catches = _num(blocks, "catches.total") or 0
    f["catches"] = catches

    # player.since is "March 2025"
    found = re.search(r"\d{4}", str(_get(blocks, "player.since") or ""))
    since = int(found.group()) if found else None
    f["since"] = since
    f["since_text"] = str(_get(blocks, "player.since") or since or "")
    f["new"] = since is not None and since >= year
    # the month of arrival counted back from the last month of the period, 0 for that month itself
    month = next((i for i, name in enumerate(MONTH_NAMES) if name in str(_get(blocks, "player.since"))), None)
    if since is not None and month is not None:
        f["months_aboard"] = (year - since) * 12 + period_months[-1] - month
    f["veteran"] = since is not None and since < year

    f["fastest_seconds"] = _num(blocks, "fastest.seconds")
    if f["fastest_seconds"] is not None:
        f["flash"] = (-f["fastest_seconds"], -_day(_get(blocks, "fastest.date")))
    f["pace"] = _num(blocks, "fastest.average") if catches >= QUICK_DRAW_MIN_CATCHES else None

    hours = _counts(blocks, "rhythm.hours", 24)
    days = _counts(blocks, "rhythm.days", 7)
    months = _counts(blocks, "months.counts", 12)
    if hours and sum(hours) >= RHYTHM_MIN_CATCHES:
        f["night_share"] = sum(hours[h] for h in NIGHT_HOURS) / sum(hours)
        f["morning_share"] = sum(hours[h] for h in MORNING_HOURS) / sum(hours)
    if days and sum(days) >= RHYTHM_MIN_CATCHES:
        f["weekend_share"] = (days[5] + days[6]) / sum(days)
    if months:
        f["months_active"] = sum(1 for m in period_months if months[m] >= OLD_GUARD_MIN_MONTHLY)
        f["all_year"] = f["months_active"] == len(period_months)
    if hours and min(hours) > 0 and f.get("months_active", 0) >= min(UNSLEEPING_MIN_MONTHS, len(period_months)):
        f["quietest_hour"] = min(hours)

    rate = _num(blocks, "rarest.spawnRate")
    if rate is not None:
        f["rarest_rate"] = rate
        f["rarest_name"] = _get(blocks, "rarest.treasure.name") or "a treasure"
        # the rarer the better, then the fewer owners, then the earlier
        f["rarity"] = (-rate, -(_num(blocks, "rarest.owners") or 0), -_day(_get(blocks, "rarest.date")))
        if catches >= BEACHCOMBER_MIN_CATCHES:
            f["plainness"] = rate

    by_type = _get(blocks, "catches.byType")
    if isinstance(by_type, list) and catches >= TYPE_MIN_CATCHES:
        for line in by_type:
            if isinstance(line, dict) and isinstance(line.get("count"), (int, float)):
                f[f"{line.get('type')}_share"] = line["count"] / catches

    specials = _num(blocks, "specials.specials")
    collectors = _num(blocks, "specials.collectors")
    if specials is not None or collectors is not None:
        f["specials"] = (specials or 0) + (collectors or 0)
    f["crafts"] = _num(blocks, "crafts.total")
    owned, total = _num(blocks, "dex.owned"), _num(blocks, "dex.total")
    if owned is not None and total:
        f["completion"] = owned / total
        f["dex_owned"], f["dex_total"] = owned, total

    f["trades"] = _num(blocks, "trades.total")
    f["gifts"] = _num(blocks, "trades.giftsSent")
    if f["trades"] is not None or f["gifts"] is not None:
        f["dealings"] = (f["trades"] or 0) + (f["gifts"] or 0)
    f["earned"] = _num(blocks, "berries.earned")
    f["spent"] = _num(blocks, "berries.spent")
    f["sold"] = _num(blocks, "auctions.sold")
    f["won"] = _num(blocks, "auctions.won")
    f["bids"] = _num(blocks, "auctions.bids")
    if f["sold"] is not None or f["won"] is not None:
        f["auctioned"] = (f["sold"] or 0) + (f["won"] or 0)

    wins, losses = _num(blocks, "battles.wins"), _num(blocks, "battles.losses")
    if wins is not None or losses is not None:
        f["wins"], f["losses"] = wins or 0, losses or 0
        f["battles"] = f["wins"] + f["losses"]
        if f["battles"] >= STRONGEST_MIN_FIGHTS:
            f["net_wins"] = f["wins"] - f["losses"]
    royale = _num(blocks, "royale.played")
    if "battles" in f or royale is not None:
        f["fights"] = f.get("battles", 0) + (royale or 0)

    f["in_crew"] = isinstance(blocks.get("crew"), dict)
    f["crew_name"] = _get(blocks, "crew.name") or "your crew"
    points = _num(blocks, "crew.pointsAllCrews")
    f["war_points"] = points if points is not None else _num(blocks, "crew.points")
    # two separate lines of a crew war: a win may come without its "played", which it implies
    boss_wins = _num(blocks, "bosses.wins") or 0
    boss_played = max(_num(blocks, "bosses.played") or 0, boss_wins)
    if boss_played:
        f["boss_played"] = boss_played
        f["boss_hunt"] = (boss_played, boss_wins, catches)
    if boss_wins:
        f["boss_wins"] = boss_wins
        f["boss_kills"] = (boss_wins, boss_played, catches)

    passes = _get(blocks, "passes.list")
    if isinstance(passes, list):
        f["passes"] = len(passes)
        lines = [line for line in passes if isinstance(line, dict)]
        f["passes_finished"] = {line.get("name") or n for n, line in enumerate(lines) if _pass_done(line)}
        # a line may say its pass was still running at the freeze (`ended` False)
        f["passes_running"] = {line.get("name") or n for n, line in enumerate(lines) if line.get("ended") is False}
        f["passes_done"] = len(f["passes_finished"])
    f["quests"] = _num(blocks, "passes.quests")
    f["claimed"] = _num(blocks, "daily.claimed")
    f["streak"] = _num(blocks, "daily.bestStreak")
    f["servers"] = _num(blocks, "server.serversPlayed")
    return f


class _Board:
    """Where each player stands on each figure, among the players that count."""

    def __init__(self, facts: dict[int, Facts], excluded: frozenset[int]) -> None:
        self.facts = facts
        self.ranked = [player_id for player_id in facts if player_id not in excluded]
        self._fields: dict[str, list[Any]] = {}

    def score(self, player_id: int, key: str) -> Any:
        """The figure turned so that more is better; None when the player has nothing to show."""
        value = self.facts[player_id].get(key)
        if value is None or isinstance(value, tuple):
            return value
        if key in LOWER_IS_BETTER:
            return -value
        return value if value > 0 else None

    def field(self, key: str) -> list[Any]:
        if key not in self._fields:
            scores = (self.score(player_id, key) for player_id in self.ranked)
            self._fields[key] = sorted(score for score in scores if score is not None)
        return self._fields[key]

    def top(self, player_id: int, key: str) -> float | None:
        """Share of the field at or above the player: 0.01 is "top 1%". None when not in the race."""
        score, field = self.score(player_id, key), self.field(key)
        if score is None or not field:
            return None
        return max(len(field) - bisect_left(field, score), 1) / len(field)

    def top_of_all(self, player_id: int, key: str) -> float | None:
        """Like `top`, but as a share of every ranked player, in the race or not."""
        share = self.top(player_id, key)
        return share * len(self.field(key)) / len(self.ranked) if share is not None else None

    def position(self, player_id: int, key: str) -> int | None:
        """1 for the best, players level with each other sharing a place."""
        score, field = self.score(player_id, key), self.field(key)
        if score is None or not field:
            return None
        return len(field) - bisect_right(field, score) + 1

    def below(self, player_id: int, key: str) -> float:
        """Share of all the ranked players doing strictly less, having nothing counting as the least."""
        score, field = self.score(player_id, key), self.field(key)
        if score is None or not self.ranked:
            return 0.0
        return (len(self.ranked) - len(field) + bisect_left(field, score)) / len(self.ranked)


Test = Callable[[int, Facts, _Board], "float | None"]


class Rule(NamedTuple):
    name: str
    rarity: str
    test: Test
    # a sentence about the player, filled with their facts
    reason: str


def _top(key: str, limit: float) -> Test:
    def test(player_id: int, f: Facts, board: _Board) -> float | None:
        share = board.top(player_id, key)
        return board.top_of_all(player_id, key) if share is not None and share <= limit else None

    return test


def _front(key: str, limit: float, least: int) -> Test:
    """The top of a small race: `limit` of the field, but never fewer than `least` players."""

    def test(player_id: int, f: Facts, board: _Board) -> float | None:
        position, size = board.position(player_id, key), len(board.field(key))
        if position is None or position > max(least, int(limit * size)):
            return None
        return position / len(board.ranked)

    return test


def _seat(title: str) -> Test:
    """A numbered title: handed out before any rule runs, see `_seats`."""

    def test(player_id: int, f: Facts, board: _Board) -> float | None:
        # a numbered place comes before any title measured as a share
        return 0.0 if title in f["seats"] else None

    return test


def _top_of_all(key: str, limit: float) -> Test:
    def test(player_id: int, f: Facts, board: _Board) -> float | None:
        share = board.top_of_all(player_id, key)
        return share if share is not None and share <= limit else None

    return test


def _some(key: str, least: float = 0) -> Test:
    """Anyone with something to show, or with at least `least` of it; ranked by how much."""

    def test(player_id: int, f: Facts, board: _Board) -> float | None:
        return board.top_of_all(player_id, key) if (f.get(key) or 0) >= least else None

    return test


def _low_activity(player_id: int, board: _Board) -> bool:
    return board.below(player_id, "catches") < LOW_ACTIVITY


def _rookie(player_id: int, f: Facts, board: _Board) -> float | None:
    if not f["new"] or f.get("months_aboard", 0) >= ROOKIE_MONTHS or not _low_activity(player_id, board):
        return None
    return ROOKIE_RANK


def _cabin_hand(player_id: int, f: Facts, board: _Board) -> float | None:
    return FALLBACK_RANK if _low_activity(player_id, board) else None


def _deckhand(player_id: int, f: Facts, board: _Board) -> float | None:
    return None if _low_activity(player_id, board) else FALLBACK_RANK


def _treasure_hunter(player_id: int, f: Facts, board: _Board) -> float | None:
    # catching is what they do best, and they do it more than most
    scales = f["scales"]
    if board.below(player_id, "catches") < 0.5 or any(
        scales["Collector"] <= scales[k] for k in scales if k != "Collector"
    ):
        return None
    return board.top_of_all(player_id, "catches")


def _share_of(key: str, minimum: float) -> Test:
    def test(player_id: int, f: Facts, board: _Board) -> float | None:
        return board.top_of_all(player_id, key) if (f.get(key) or 0) >= minimum else None

    return test


def _tavern_regular(player_id: int, f: Facts, board: _Board) -> float | None:
    claimed = f["claimed"] or 0
    if claimed < TAVERN_MIN_DAILIES or f["catches"] > claimed * TAVERN_MAX_CATCHES_PER_DAILY:
        return None
    return board.top_of_all(player_id, "claimed")


def _crew_mate(player_id: int, f: Facts, board: _Board) -> float | None:
    if not f["in_crew"]:
        return None
    return min(board.top_of_all(player_id, "war_points") or CREW_MATE_RANK, CREW_MATE_RANK)


def _window_shopper(player_id: int, f: Facts, board: _Board) -> float | None:
    bids = f["bids"] or 0
    if bids < WINDOW_SHOPPER_MIN_BIDS or (f["won"] or 0) > bids * WINDOW_SHOPPER_MAX_WIN_RATE:
        return None
    return board.top_of_all(player_id, "bids")


def _lucky_rookie(player_id: int, f: Facts, board: _Board) -> float | None:
    return _top("rarity", LUCKY_ROOKIE_TOP)(player_id, f, board) if f["new"] else None


def _arena_veteran(player_id: int, f: Facts, board: _Board) -> float | None:
    if f.get("wins", 0) <= f.get("losses", 0):
        return None
    return _top("battles", ARENA_VETERAN_TOP)(player_id, f, board)


_fleet_nightmare = _front("boss_kills", FLEET_NIGHTMARE_TOP, BOSS_MIN_HOLDERS)


def _boss_hunter(player_id: int, f: Facts, board: _Board) -> float | None:
    # in races this small a rank says little: whoever wins enough bosses is named for that instead
    if _fleet_nightmare(player_id, f, board) is not None:
        return None
    return _front("boss_hunt", BOSS_HUNTER_TOP, BOSS_MIN_HOLDERS)(player_id, f, board)


def _daily_devotee(player_id: int, f: Facts, board: _Board) -> float | None:
    if (f["streak"] or 0) < DAILY_DEVOTEE_MIN_STREAK:
        return None
    return _top("streak", DAILY_DEVOTEE_TOP)(player_id, f, board)


def _supernova(player_id: int, f: Facts, board: _Board) -> float | None:
    return _top("catches", SUPERNOVA_TOP)(player_id, f, board) if f["new"] else None


def _broker(player_id: int, f: Facts, board: _Board) -> float | None:
    trades, sales = board.top(player_id, "trades"), board.top(player_id, "sold")
    if trades is None or sales is None or max(trades, sales) > BROKER_TOP:
        return None
    return max(board.top_of_all(player_id, "trades") or 1, board.top_of_all(player_id, "sold") or 1)


def _old_guard(player_id: int, f: Facts, board: _Board) -> float | None:
    return board.top_of_all(player_id, "catches") if f["veteran"] and f.get("all_year") else None


# In the order of the validated list. Within one rarity and at equal rank, the first one wins.
RULES: tuple[Rule, ...] = (
    # --- common ---
    Rule("Rookie Pirate", "common", _rookie, "You set sail in {since_text}. Treasures caught so far: {catches:,}."),
    Rule(
        "Cabin Hand",
        "common",
        _cabin_hand,
        "Treasures caught this year: {catches:,}. A quiet crossing, but you were aboard.",
    ),
    Rule(
        "Deckhand",
        "common",
        _deckhand,
        "Treasures caught this year: {catches:,}. A bit of everything, and the ship never stopped.",
    ),
    Rule(
        "Treasure Hunter",
        "common",
        _treasure_hunter,
        "{catches:,} treasures caught on the spot: the hunt is what you came for.",
    ),
    Rule(
        "Beachcomber",
        "common",
        _top("plainness", BEACHCOMBER_TOP),
        "{catches:,} treasures picked off the shore. Your rarest still shows up {rarest_rate:g}% of the time.",
    ),
    Rule(
        "Tavern Regular",
        "common",
        _tavern_regular,
        "You claimed your daily {claimed:,} times. The barkeep knows your order.",
    ),
    Rule(
        "Weekend Sailor",
        "common",
        _share_of("weekend_share", WEEKEND_MIN_SHARE),
        "{weekend_pct}% of your catches happened on a Saturday or a Sunday.",
    ),
    Rule(
        "Night Watch",
        "common",
        _share_of("night_share", NIGHT_MIN_SHARE),
        "{night_pct}% of your catches were made in the dead of night, while the crew slept.",
    ),
    Rule(
        "Early Bird of the East Blue",
        "common",
        _share_of("morning_share", MORNING_MIN_SHARE),
        "{morning_pct}% of your catches came with the sunrise.",
    ),
    Rule(
        "Friendly Trader",
        "common",
        _some("dealings", FRIENDLY_MIN_DEALS),
        "Trades and gifts this year: {dealings:,}. You never kept it all to yourself.",
    ),
    Rule(
        "Brawler", "common", _some("fights"), "Fights you stepped into this year: {fights:,}. Nobody had to ask twice."
    ),
    Rule(
        "Apprentice Shipwright",
        "common",
        _some("crafts"),
        "Treasures crafted with your own hands this year: {crafts:,}.",
    ),
    Rule(
        "Crew Mate",
        "common",
        _crew_mate,
        "You sailed under the flag of {crew_name}. War points to your name: {war_points:,}.",
    ),
    Rule("Window Shopper", "common", _window_shopper, "{bids:,} bids placed for {won:,} won. You do love to look."),
    Rule(
        "Lucky Rookie",
        "common",
        _lucky_rookie,
        "First year at sea and you already caught {rarest_name}, a {rarest_rate:g}% spawn.",
    ),
    # --- rare ---
    Rule(
        "Quick Draw",
        "rare",
        _top("pace", QUICK_DRAW_TOP),
        "Your catches take {pace:.1f} seconds on average. Most players are still reading the name.",
    ),
    Rule(
        "Merchant of the Grand Line",
        "rare",
        _top("trades", MERCHANT_TOP),
        "{trades:,} trades closed this year, more than {beaten_trades}% of the traders.",
    ),
    Rule(
        "Auction Shark",
        "rare",
        _top("sold", AUCTION_SHARK_TOP),
        "You sold {sold:,} treasures at auction. The hammer knows your name.",
    ),
    Rule("Berry Baron", "rare", _top("earned", BERRY_BARON_TOP), "{earned:,} berries earned this year."),
    Rule(
        "Big Spender",
        "rare",
        _top("spent", BIG_SPENDER_TOP),
        "{spent:,} berries spent this year. Money is made to sail.",
    ),
    Rule(
        "Master Shipwright",
        "rare",
        _top("crafts", MASTER_SHIPWRIGHT_TOP),
        "{crafts:,} treasures crafted this year: your workshop never cooled down.",
    ),
    Rule("Arena Veteran", "rare", _arena_veteran, "{battles:,} battles fought, {wins:,} of them won."),
    Rule("Boss Hunter", "rare", _boss_hunter, "Boss fights you showed up to: {boss_played:,}."),
    Rule(
        "Fleet Admiral's Nightmare",
        "rare",
        _fleet_nightmare,
        "Bosses that went down with you on the field: {boss_wins:,}.",
    ),
    Rule(
        "Devil Fruit Gourmet",
        "rare",
        _top("fruit_share", TYPE_TOP),
        "{fruit_pct}% of your catches were devil fruits, where most players stop around {fruit_usual}%.",
    ),
    Rule(
        "Swordsmith's Friend",
        "rare",
        _top("weapon_share", TYPE_TOP),
        "{weapon_pct}% of your catches were weapons, where most players stop around {weapon_usual}%.",
    ),
    Rule(
        "Shipyard Tycoon",
        "rare",
        _top("ship_share", TYPE_TOP),
        "{ship_pct}% of your catches were ships, where most players stop around {ship_usual}%.",
    ),
    Rule(
        "Globe Trotter",
        "rare",
        _top("servers", GLOBE_TROTTER_TOP),
        "You caught treasures on {servers:,} different servers.",
    ),
    Rule("Daily Devotee", "rare", _daily_devotee, "{streak:,} days in a row without missing your daily."),
    # --- epic ---
    Rule("Supernova", "epic", _supernova, "You arrived in {since_text} and already caught {catches:,} treasures."),
    Rule("Warlord of the Sea", "epic", _top("wins", WARLORD_TOP), "{wins:,} battles won this year."),
    Rule(
        "Special Collector",
        "epic",
        _top("specials", SPECIAL_COLLECTOR_TOP),
        "{specials:,} special treasures in your hold.",
    ),
    Rule(
        "The Completionist",
        "epic",
        _top("completion", COMPLETIONIST_TOP),
        "{dex_owned:,} of the {dex_total:,} treasures of the dex are yours: {completion_pct}% complete.",
    ),
    Rule(
        "Lightning Hands",
        "epic",
        _top("fastest_seconds", LIGHTNING_HANDS_TOP),
        "Your fastest catch took {fastest_seconds:.2f} seconds.",
    ),
    Rule("War Hero", "epic", _top("war_points", WAR_HERO_TOP), "You brought {war_points:,} points to the crew wars."),
    Rule("The Broker", "epic", _broker, "{trades:,} trades and {sold:,} auction sales: every deal went through you."),
    Rule(
        "Generous Captain",
        "epic",
        _top("gifts", GENEROUS_TOP),
        "You gave away {gifts:,} treasures and asked for nothing back.",
    ),
    Rule("Event Champion", "epic", _some("champion"), "You finished all {passes_done} event passes of the year."),
    Rule(
        "Old Guard",
        "epic",
        _old_guard,
        "Aboard since {since_text}, and you caught treasures in each of the {months_active} months of the year.",
    ),
    # --- legendary ---
    Rule("Yonko", "legendary", _seat("Yonko"), "{catches:,} treasures caught: number {catches_place} of all the seas."),
    Rule(
        "Emperor of Trade", "legendary", _seat("Emperor of Trade"), "{trades:,} trades this year. Nobody closed more."
    ),
    Rule(
        "World's Strongest",
        "legendary",
        _seat("World's Strongest"),
        "{wins:,} wins for {losses:,} losses: the best record of the year.",
    ),
    Rule(
        "Richest in the Seas",
        "legendary",
        _seat("Richest in the Seas"),
        "{earned:,} berries earned this year. Nobody earned more.",
    ),
    Rule(
        "Boss Slayer",
        "legendary",
        _seat("Boss Slayer"),
        "Bosses beaten with you on the field: {boss_wins:,}. Nobody was there for more.",
    ),
    Rule(
        "Legendary Shipwright",
        "legendary",
        _seat("Legendary Shipwright"),
        "{crafts:,} treasures crafted this year. Nobody built more.",
    ),
    Rule(
        "The Unsleeping",
        "legendary",
        _top_of_all("quietest_hour", UNSLEEPING_TOP),
        "Catches at every hour of the day, over {months_active} months. Your quietest hour still saw {quietest_hour:,}.",  # noqa: E501,
    ),
    # --- mythic ---
    Rule(
        "King of the Pirates",
        "mythic",
        _seat("King of the Pirates"),
        "{catches:,} catches, {trades:,} trades, {wins:,} wins, {earned:,} berries: add it up, nobody stands higher.",
    ),
    Rule(
        "Joy Boy",
        "mythic",
        _seat("Joy Boy"),
        "Rarest catch of the year: {rarest_name}, a {rarest_rate:g}% spawn. Nobody landed it before you.",
    ),
    Rule(
        "Flash of the Grand Line",
        "mythic",
        _seat("Flash of the Grand Line"),
        "{fastest_seconds:.2f} seconds: the fastest catch of the whole year, by anyone.",
    ),
    Rule(
        "The One Who Saw Everything",
        "mythic",
        _seat(SEER),
        "Top 1% of all players in {crowns} different things at once.",
    ),
)

TITLES = {rarity: tuple(rule.name for rule in RULES if rule.rarity == rarity) for rarity in RARITIES}


# for the players who caught nothing on a spawn: with treasures in the hold, then without
QUIET_REASONS = {
    "Rookie Pirate": (
        "You set sail in {since_text} and already hold {dex_owned:,} different treasures.",
        "You set sail in {since_text}. The sea is all yours.",
    ),
    "Cabin Hand": (
        "A quiet crossing: {dex_owned:,} different treasures in the hold, and you were aboard.",
        "A quiet crossing this year, but you were aboard.",
    ),
}


# for a numbered title held by someone who is not the first of its race
LATER_REASONS = {
    "Emperor of Trade": "{trades:,} trades this year: number {place} of all the seas.",
    "World's Strongest": "{wins:,} wins for {losses:,} losses: record number {place} of the year.",
    "Richest in the Seas": "{earned:,} berries earned this year: fortune number {place} of the seas.",
    "Boss Slayer": "Bosses beaten with you on the field: {boss_wins:,}. Number {place} of the year.",
    "Legendary Shipwright": "{crafts:,} treasures crafted this year: workshop number {place} of the seas.",
    "Joy Boy": "Rarest catch of the year: {rarest_name}, a {rarest_rate:g}% spawn. Very few ever landed it.",
}


class _Shown(dict):
    """The facts as a sentence prints them: a figure that is not known reads as zero."""

    def __missing__(self, key: str) -> int:
        return 0


def _reason(rule: Rule, player_id: int, f: Facts, board: _Board) -> str:
    shown = _Shown({key: value for key, value in f.items() if value is not None})
    for key in ("weekend", "night", "morning", "fruit", "weapon", "ship"):
        shown[f"{key}_pct"] = round(f.get(f"{key}_share", 0) * 100)
    for key in ("fruit", "weapon", "ship"):
        field = board.field(f"{key}_share")
        shown[f"{key}_usual"] = round(field[len(field) // 2] * 100) if field else 0
    shown["completion_pct"] = round(f.get("completion", 0) * 100)
    shown["beaten_trades"] = min(99, int((1 - (board.top(player_id, "trades") or 1)) * 100))
    shown["catches_place"] = f["seats"].get("Yonko") or board.position(player_id, "catches") or 0
    for key, value in list(shown.items()):
        # counts come from SQL as whole numbers, sometimes dressed as floats or Decimals
        if isinstance(value, float) and value.is_integer() and key not in ("pace", "fastest_seconds", "rarest_rate"):
            shown[key] = int(value)
    shown["place"] = f["seats"].get(rule.name, 1)
    if shown["place"] > 1 and rule.name in LATER_REASONS:
        return LATER_REASONS[rule.name].format_map(shown)
    if rule.name == "Crew Mate" and not shown["war_points"]:
        return "You sailed under the flag of {crew_name} this year.".format_map(shown)
    if rule.name in QUIET_REASONS and not shown["catches"]:
        # nothing caught on a spawn: tell what sits in the hold, or nothing at all
        return QUIET_REASONS[rule.name][0 if shown["dex_owned"] else 1].format_map(shown)
    if rule.name == "King of the Pirates":
        parts = [("catches", "catches"), ("trades", "trades"), ("wins", "wins"), ("earned", "berries earned")]
        told = ", ".join(f"{shown[key]:,} {label}" for key, label in parts if shown[key])
        return f"{told}: add it all up and nobody stands higher."
    return rule.reason.format_map(shown)


def _scales(player_id: int, board: _Board) -> dict[str, int]:
    scales = {}
    for label, keys in TRAITS:
        # a figure nobody has (its feature is younger than the period, its block is missing) weighs nothing
        marks = [board.below(player_id, key) for key in keys if board.field(key)]
        if not marks:
            scales[label] = 0
            continue
        value = TRAIT_BEST_WEIGHT * max(marks) + (1 - TRAIT_BEST_WEIGHT) * sum(marks) / len(marks)
        scales[label] = max(0, min(100, round(value * 100)))
    return scales


def _pick(player_id: int, f: Facts, board: _Board, excluded: Any, without: str | None = None) -> tuple[float, Rule]:
    """The rarest title the player has a rank for, then the one with the best rank; and that rank."""
    best: tuple[tuple[int, float, int], Rule] | None = None
    for order, rule in enumerate(RULES):
        if rule.name == without or (rule.rarity in RESERVED and player_id in excluded):
            continue
        rank = rule.test(player_id, f, board)
        if rank is None:
            continue
        entry = (-RARITIES.index(rule.rarity), rank, order)
        if best is None or entry < best[0]:
            best = (entry, rule)
    # Cabin Hand and Deckhand cover everyone between them
    assert best is not None
    return best[0][1], best[1]


def _thin_out(picked: dict[int, tuple[float, Rule]], facts: dict[int, Facts], board: _Board, excluded: Any) -> None:
    """
    Keep the mythic titles fewer than the legendary ones. The three titles that have a single holder
    stay; "The One Who Saw Everything" is taken back, last ranked first, until the count fits.
    """
    seers = sorted((rank, player_id) for player_id, (rank, rule) in picked.items() if rule.name == SEER)
    while seers:
        by_rarity = [rule.rarity for _, rule in picked.values()]
        if by_rarity.count("mythic") < by_rarity.count("legendary"):
            break
        _, player_id = seers.pop()
        picked[player_id] = _pick(player_id, facts[player_id], board, excluded, without=SEER)


def _seats(facts: dict[int, Facts], board: _Board) -> None:
    """
    Hand out the numbered titles, the rarest first: `f["seats"]` maps the title to the true place of
    the player in its race. Players level on the figure the sentence gives share a place: with six
    players at one boss beaten each, whoever is seated is told that nobody beat more, which is true.
    Excluded accounts are in no race.
    """
    seated: set[int] = set()
    for seat in SEATS:
        if seat.title not in SEATS_WITHOUT_FIELD and len(board.field(seat.race or seat.key)) < LEADER_MIN_FIELD:
            continue
        # level players are split by their catches, then by seniority
        line = sorted(
            (
                (score, facts[player_id]["catches"], -player_id)
                for player_id in board.ranked
                if (score := board.score(player_id, seat.key)) is not None
            ),
            reverse=True,
        )
        depth = seat.depth
        if seat.level and line:
            best = facts[-line[0][2]][seat.level]
            depth = sum(1 for entry in line if facts[-entry[2]][seat.level] == best)
        free = seat.places
        for place, entry in enumerate(line[:depth], start=1):
            player_id = -entry[2]
            if free and player_id not in seated:
                if seat.told:
                    place = board.position(player_id, seat.told) or place
                facts[player_id]["seats"][seat.title] = place
                seated.add(player_id)
                free -= 1


def _prepare(ctx: "Context", blocks: dict[int, dict[str, Any]]) -> tuple[dict[int, Facts], _Board]:
    """The facts of every player and the board they are ranked on, ready for the rules."""
    period_months = _months_of(ctx)
    facts = {player_id: _facts(mine or {}, ctx.year, period_months) for player_id, mine in blocks.items()}
    board = _Board(facts, frozenset(ctx.excluded))

    # The passes of the year are the ones enough players finished: the one still running at the freeze,
    # which a handful rushed through, is nobody's failure. A pass a line marks as running never counts.
    finished: dict[Any, int] = {}
    running: set[Any] = set()
    for f in facts.values():
        running |= f.get("passes_running", set())
        for name in f.get("passes_finished", ()):
            finished[name] = finished.get(name, 0) + 1
    finishable = {name for name, count in finished.items() if count >= EVENT_PASS_MIN_FINISHERS} - running
    for player_id, f in facts.items():
        f["seats"] = {}
        f["scales"] = _scales(player_id, board)
        f["combined"] = sum(board.below(player_id, key) for key in KING_CATEGORIES)
        f["crowns"] = sum(1 for key in CROWN_CATEGORIES if (board.top(player_id, key) or 1) <= CROWN_TOP)

    for f in facts.values():
        if finishable and f.get("passes_finished", set()) >= finishable:
            f["champion"] = (f["quests"] or 0) + 1
            f["passes_done"] = len(finishable)
        if f["crowns"] >= CROWNS_NEEDED:
            f["seer"] = (f["crowns"], f["combined"], f["catches"])
    _seats(facts, board)
    return facts, board


def assign(ctx: "Context", blocks: dict[int, dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """
    Give every player of `blocks` their title.

    Returns
    -------
    dict[int, dict[str, Any]]
        `player.id` to `{"name", "rarity", "reason", "share", "traits"}`. `share` is the percentage of
        the players of `blocks` holding the same title, `traits` the four scales, each from 0 to 100.
    """
    if not blocks:
        return {}
    facts, board = _prepare(ctx, blocks)
    picked = {player_id: _pick(player_id, f, board, ctx.excluded) for player_id, f in facts.items()}
    _thin_out(picked, facts, board, ctx.excluded)

    holders: dict[str, int] = {}
    for _, rule in picked.values():
        holders[rule.name] = holders.get(rule.name, 0) + 1
    return {
        player_id: {
            "name": rule.name,
            "rarity": rule.rarity,
            "reason": _reason(rule, player_id, facts[player_id], board),
            "share": round(holders[rule.name] / len(picked) * 100, 2),
            "traits": [{"label": label, "value": value} for label, value in facts[player_id]["scales"].items()],
        }
        for player_id, (_, rule) in picked.items()
    }
