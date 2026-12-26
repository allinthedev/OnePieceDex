"""
Tests of `titles.assign` on made-up players. No database, no Django:

    cd admin_panel && python -m unittest wrapped_app.test_titles -v

`python -m wrapped_app.test_titles` prints how the titles spread over the made-up players.
"""

from __future__ import annotations

import random
import unittest
from collections import Counter
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

from wrapped_app import titles

PLAYERS = 800
YEAR = 2026
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October")
UNIQUE = ("King of the Pirates", "Joy Boy", "Flash of the Grand Line")


def make_ctx(excluded: frozenset[int] = frozenset()) -> Any:
    return SimpleNamespace(
        year=YEAR,
        start=datetime(YEAR, 1, 1, tzinfo=timezone.utc),
        freeze=datetime(YEAR, 12, 24, tzinfo=timezone.utc),
        excluded=excluded,
        names={},
    )


def _spread(rng: random.Random, total: int, weights: list[float]) -> list[int]:
    counts = [0] * len(weights)
    for slot in rng.choices(range(len(weights)), weights=weights, k=total):
        counts[slot] += 1
    return counts


def make_player(rng: random.Random) -> dict[str, Any]:
    """One believable player: most catch little, a few do everything, late features are often missing."""
    blocks: dict[str, Any] = {}
    new = rng.random() < 0.75
    blocks["player"] = {"since": f"{rng.choice(MONTHS)} {YEAR if new else rng.choice((2024, 2025))}"}
    # how much of a player this is: drives every other figure
    drive = rng.lognormvariate(0, 1.6)
    total = int(2 * drive * rng.uniform(0.3, 3))
    if rng.random() < 0.25:
        total = 0
    if total:
        type_weights = [
            56 * rng.uniform(0.6, 1.4),
            20 * rng.uniform(0.3, 2.2),
            14 * rng.uniform(0.3, 2.2),
            10 * rng.uniform(0.3, 2.2),
        ]
        by_type = _spread(rng, total, type_weights)
        blocks["catches"] = {
            "total": total,
            "perDay": round(total / 357, 1),
            "byType": [
                {"type": kind, "label": kind, "count": by_type[i]}
                for i, kind in enumerate(("character", "fruit", "weapon", "ship"))
            ],
        }
        peak = rng.randrange(24)
        flat = rng.random() < 0.15
        hour_weights = [
            1.0 if flat else 0.05 + max(0.0, 1 - min(abs(h - peak), 24 - abs(h - peak)) / rng.uniform(4, 12))
            for h in range(24)
        ]
        weekend = rng.choice((1, 1, 1.5, 4, 8))
        first_month = rng.randrange(12) if new else 0
        month_weights = [0.0 if m < first_month else rng.uniform(0.2, 1) for m in range(12)]
        hours = _spread(rng, total, hour_weights)
        days = _spread(rng, total, [1, 1, 1, 1, 1.2, weekend, weekend])
        blocks["rhythm"] = {"hours": hours, "days": days, "topHour": hours.index(max(hours)), "topDay": "Saturday"}
        blocks["months"] = {"counts": _spread(rng, total, month_weights), "best": 0}
        best = max(0.6, rng.lognormvariate(1.6, 0.5) / (1 + total / 400))
        blocks["fastest"] = {
            "seconds": round(best, 2),
            "average": round(best + rng.uniform(3, 25), 2),
            "treasure": {"name": "Wado Ichimonji"},
            "date": f"{YEAR}-{rng.randint(1, 12):02d}-{rng.randint(1, 23):02d}",
        }
        rate = round(max(0.002, rng.uniform(0.002, 2) / (1 + total / 30)), 3)
        blocks["rarest"] = {
            "treasure": {"name": f"Treasure {rate}"},
            "spawnRate": rate,
            "owners": rng.randint(1, 400),
            "date": f"{YEAR}-{rng.randint(1, 12):02d}-{rng.randint(1, 23):02d}",
        }
        blocks["server"] = {
            "name": None,
            "share": 60,
            "catches": total,
            "serversPlayed": 1 + int(rng.expovariate(1.2) * (1 + total / 300)),
        }
    owned = min(900, int(total * rng.uniform(0.2, 0.7)) + rng.randint(0, 5))
    if owned:
        blocks["dex"] = {"owned": owned, "total": 904, "byType": []}
    if rng.random() < min(0.9, 0.08 + drive / 10):
        blocks["specials"] = {
            "specials": int(rng.expovariate(0.3) * (1 + drive)),
            "collectors": rng.randint(0, 2),
            "highlights": [],
        }
    if rng.random() < min(0.8, 0.05 + drive / 15):
        blocks["crafts"] = {"total": 1 + int(rng.expovariate(0.4) * (1 + drive / 3))}
    if rng.random() < min(0.9, 0.25 + drive / 8):
        blocks["trades"] = {
            "total": int(rng.expovariate(0.5) * (1 + drive)) if rng.random() < 0.4 else 0,
            "giftsSent": int(rng.expovariate(0.3) * (1 + drive)),
            "treasuresMoved": 0,
        }
    # berries are only logged since the end of August
    if rng.random() < min(0.9, 0.3 + drive / 8):
        earned = int(rng.lognormvariate(10, 1.5) * (1 + drive))
        blocks["berries"] = {"earned": earned, "spent": int(earned * rng.uniform(0, 1.3)), "since": f"{YEAR}-08-29"}
    if rng.random() < min(0.6, 0.06 + drive / 15):
        bids = int(rng.expovariate(0.08))
        blocks["auctions"] = {
            "sold": int(rng.expovariate(0.2) * (1 + drive / 4)),
            "won": int(bids * rng.choice((0, 0.05, 0.3, 0.6))),
            "bids": bids,
        }
    # battles only exist since the end of November
    if rng.random() < min(0.5, 0.05 + drive / 20):
        fights = 1 + int(rng.expovariate(0.06))
        wins = sum(rng.random() < rng.uniform(0.3, 0.7) for _ in range(fights))
        blocks["battles"] = {
            "wins": wins,
            "losses": fights - wins,
            "bestStreak": min(wins, 5),
            "since": f"{YEAR}-11-28",
        }
    if rng.random() < min(0.3, 0.03 + drive / 30):
        blocks["royale"] = {"played": 1 + int(rng.expovariate(0.2)), "wins": 0, "kills": 0}
    if rng.random() < min(0.8, 0.15 + drive / 8):
        points = int(rng.expovariate(0.002) * (1 + drive / 3)) if rng.random() < 0.7 else 0
        blocks["crew"] = {
            "name": rng.choice(("Strawhats", "Heart Pirates", "Cross Guild")),
            "points": points,
            "pointsAllCrews": points,
        }
        if points and rng.random() < 0.5:
            played = 1 + int(rng.expovariate(0.15))
            blocks["bosses"] = {"played": played, "wins": int(played * rng.uniform(0, 0.8))}
    if rng.random() < min(0.6, 0.05 + drive / 12):
        blocks["passes"] = {
            "quests": int(rng.expovariate(0.02)),
            "list": [
                {"name": f"Pass {i}", "tier": 50 if rng.random() < 0.25 else rng.randint(1, 49), "maxTier": 50}
                for i in range(rng.randint(1, 3))
            ],
        }
    if rng.random() < 0.7:
        claimed = min(357, 1 + int(rng.expovariate(0.03) * rng.uniform(0.2, 1 + drive / 4)))
        blocks["daily"] = {"claimed": claimed, "bestStreak": max(1, int(claimed * rng.uniform(0.05, 0.7)))}
    return blocks


def make_players(count: int = PLAYERS, seed: int = 2026) -> dict[int, dict[str, Any]]:
    rng = random.Random(seed)
    players = {player_id: make_player(rng) for player_id in range(1, count + 1)}
    # one player who does everything, to give the mythic rules something to find
    star = players[count]
    star["player"] = {"since": "March 2024"}
    star["catches"] = {"total": 9000, "byType": []}
    star["rhythm"] = {"hours": [300 + h for h in range(24)], "days": [1200] * 7}
    star["months"] = {"counts": [700] * 12}
    star.update(
        dex={"owned": 890, "total": 904},
        specials={"specials": 400, "collectors": 30},
        crafts={"total": 500},
        trades={"total": 900, "giftsSent": 800},
        berries={"earned": 10**10, "spent": 10**10},
        battles={"wins": 500, "losses": 20},
        daily={"claimed": 357, "bestStreak": 357},
    )
    return players


def spread(result: dict[int, dict[str, Any]]) -> str:
    by_rarity = Counter(title["rarity"] for title in result.values())
    by_name = Counter(title["name"] for title in result.values())
    lines = [f"{len(result)} players"]
    for rarity in titles.RARITIES:
        lines.append(f"{rarity:<10} {by_rarity[rarity]:>4}  {by_rarity[rarity] / len(result):6.1%}")
        for name in titles.TITLES[rarity]:
            lines.append(f"    {name:<30} {by_name[name]:>4}")
    return "\n".join(lines)


class AssignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.players = make_players()
        cls.excluded = frozenset(range(1, 41)) | {PLAYERS}
        cls.open = titles.assign(make_ctx(), cls.players)
        cls.result = titles.assign(make_ctx(cls.excluded), cls.players)

    def test_the_fifty_titles(self) -> None:
        self.assertEqual(
            {rarity: len(names) for rarity, names in titles.TITLES.items()},
            {"common": 15, "rare": 14, "epic": 10, "legendary": 7, "mythic": 4},
        )
        self.assertEqual(len({rule.name for rule in titles.RULES}), 50)

    def test_everyone_has_exactly_one_title(self) -> None:
        self.assertEqual(set(self.result), set(self.players))
        names = {rule.name: rule.rarity for rule in titles.RULES}
        for title in self.result.values():
            self.assertEqual(names[title["name"]], title["rarity"])
            self.assertTrue(title["reason"])
            self.assertNotIn("{", title["reason"])

    def test_title_block_shape(self) -> None:
        for title in self.result.values():
            self.assertEqual(set(title), {"name", "rarity", "reason", "share", "traits"})
            self.assertEqual(
                [trait["label"] for trait in title["traits"]], ["Collector", "Trader", "Fighter", "Regular"]
            )
            for trait in title["traits"]:
                self.assertIsInstance(trait["value"], int)
                self.assertTrue(0 <= trait["value"] <= 100)

    def test_share_is_the_real_share(self) -> None:
        holders = Counter(title["name"] for title in self.result.values())
        for title in self.result.values():
            self.assertEqual(title["share"], round(holders[title["name"]] / len(self.result) * 100, 2))
        self.assertAlmostEqual(sum(holders[n] / len(self.result) for n in holders), 1)

    def assert_rarest_wins(
        self, ctx: Any, players: dict[int, dict[str, Any]], result: dict[int, dict[str, Any]]
    ) -> None:
        """Nobody holds a title while qualifying for a rarer one, or for a better-ranked one of the same rarity."""
        facts, board = titles._prepare(ctx, players)
        for pid, f in facts.items():
            held = result[pid]
            ranks = {rule.name: rule.test(pid, f, board) for rule in titles.RULES}
            self.assertIsNotNone(ranks[held["name"]])
            for rule in titles.RULES:
                # the one title that can be taken back, to keep mythics fewer than legendaries
                if rule.name == titles.SEER and held["name"] != titles.SEER:
                    continue
                if ranks[rule.name] is None or (pid in ctx.excluded and rule.rarity in titles.RESERVED):
                    continue
                self.assertLessEqual(
                    titles.RARITIES.index(rule.rarity), titles.RARITIES.index(held["rarity"]), (pid, rule.name, held)
                )
                if rule.rarity == held["rarity"]:
                    self.assertGreaterEqual(ranks[rule.name], ranks[held["name"]], (pid, rule.name, held))  # pyright: ignore[reportArgumentType, reportCallIssue]

    def test_rarest_title_wins(self) -> None:
        self.assert_rarest_wins(make_ctx(self.excluded), self.players, self.result)

    def test_unique_mythics_have_one_holder_at_most(self) -> None:
        for result in (self.open, self.result):
            holders = Counter(title["name"] for title in result.values())
            for name in UNIQUE:
                self.assertLessEqual(holders[name], 1, name)
        # with nobody excluded, the player who does everything is the king
        self.assertEqual(self.open[PLAYERS]["name"], "King of the Pirates")
        self.assertGreaterEqual(sum(1 for title in self.open.values() if title["rarity"] == "mythic"), 2)

    def test_excluded_players_keep_a_page_but_no_crown(self) -> None:
        for pid in self.excluded:
            self.assertIn(pid, self.result)
            self.assertNotIn(self.result[pid]["rarity"], titles.RESERVED, pid)
        # and they do not weigh on the others: the star being excluded, the crown goes to someone else
        kings = [pid for pid, title in self.result.items() if title["name"] == "King of the Pirates"]
        self.assertEqual(len(kings), 1)
        self.assertNotIn(kings[0], self.excluded)

    def test_missing_blocks_never_break(self) -> None:
        players = {1: {}, 2: {"catches": None, "crew": None}, 3: {"player": {"since": None}, "rhythm": {"hours": []}}}
        result = titles.assign(make_ctx(), players)
        self.assertEqual(set(result), {1, 2, 3})
        for title in result.values():
            self.assertEqual(title["rarity"], "common")
        self.assertEqual(titles.assign(make_ctx(), {}), {})

    def test_titles_the_made_up_players_rarely_reach(self) -> None:
        players = {pid: {"catches": {"total": 10}, "player": {"since": "November 2026"}} for pid in range(1, 41)}
        for pid in range(1, 31):
            players[pid]["trades"] = {"total": pid}
            players[pid]["auctions"] = {"sold": pid}
            players[pid]["passes"] = {"quests": pid, "list": [{"tier": 50 if 3 <= pid <= 7 else 3, "maxTier": 50}] * 2}
        result = titles.assign(make_ctx(), players)
        # 30 leads everything in such a small world and holds a mythic title: the next trader in line
        # takes the legendary one, and is told their true place
        self.assertEqual(result[30]["rarity"], "mythic")
        self.assertEqual(result[29]["name"], "Emperor of Trade")
        self.assertEqual(result[29]["reason"], "29 trades this year: number 2 of all the seas.")
        self.assertEqual(result[28]["name"], "The Broker")
        self.assertEqual(result[7]["name"], "Event Champion")
        self.assertEqual(result[7]["reason"], "You finished all 2 event passes of the year.")
        self.assertEqual(result[40]["name"], "Rookie Pirate")

    def test_bosses_with_very_few_players(self) -> None:
        """As in production: a few dozen fights, a handful of wins, most players level with each other."""
        players = {pid: {"catches": {"total": pid}, "player": {"since": "May 2026"}} for pid in range(1, 61)}
        for pid in range(1, 31):
            players[pid]["bosses"] = {"played": 1 + (pid == 12), "wins": 0}
        # a win may come without its "played" line, or outnumber it
        players[5]["bosses"] = {"played": 0, "wins": 1}
        players[9]["bosses"] = {"played": 1, "wins": 2}
        players[12]["bosses"]["wins"] = 2
        players[20]["bosses"]["wins"] = 1
        result = titles.assign(make_ctx(), players)
        holders = Counter(title["name"] for title in result.values())
        # 9 and 12 both won twice: 12 was there more often
        self.assertEqual(result[12]["name"], "Boss Slayer")
        self.assertEqual(holders["Boss Slayer"], 1)
        self.assertEqual(result[9]["name"], "Fleet Admiral's Nightmare")
        self.assertEqual(result[20]["name"], "Fleet Admiral's Nightmare")
        self.assertEqual(holders["Fleet Admiral's Nightmare"], 2)
        # 30 players in the race: the top 20% is 6 of them, three of whom hold something rarer
        self.assertEqual(result[5]["name"], "Boss Hunter")
        self.assertEqual(result[5]["reason"], "Boss fights you showed up to: 1.")
        self.assertEqual(holders["Boss Hunter"], 3)
        # with nobody winning and everybody level, the titles still land on someone
        level = {pid: {"catches": {"total": pid}, "bosses": {"played": 1, "wins": 0}} for pid in range(1, 5)}
        self.assertGreaterEqual(Counter(t["name"] for t in titles.assign(make_ctx(), level).values())["Boss Hunter"], 1)

    def test_mythics_stay_a_handful(self) -> None:
        for result in (self.open, self.result):
            by_rarity = Counter(title["rarity"] for title in result.values())
            holders = Counter(title["name"] for title in result.values())
            self.assertLessEqual(holders[titles.SEER], titles.SEER_PLACES)
            self.assertLess(by_rarity["mythic"], by_rarity["legendary"])
        # twenty players at the top of everything: still no crowd of mythics
        players = make_players(300, seed=7)
        for pid in range(1, 21):
            players[pid].update(
                catches={"total": 5000 + pid, "byType": []},
                dex={"owned": 800 + pid, "total": 904},
                specials={"specials": 300 + pid},
                crafts={"total": 100 + pid},
                trades={"total": 200 + pid, "giftsSent": 300 + pid},
                berries={"earned": 10**8 + pid, "spent": 10**8 + pid},
            )
        result = titles.assign(make_ctx(), players)
        by_rarity = Counter(title["rarity"] for title in result.values())
        self.assertLessEqual(sum(1 for title in result.values() if title["name"] == titles.SEER), titles.SEER_PLACES)
        self.assertLess(by_rarity["mythic"], by_rarity["legendary"])

    def test_numbered_titles_go_to_the_next_in_line(self) -> None:
        players = make_players(400, seed=11)
        # 1 is the first of everything, 2 the second, and so on
        for pid in range(1, 13):
            players[pid].update(
                player={"since": "March 2024"},
                catches={"total": 9000 - pid, "byType": []},
                crafts={"total": 500 - pid},
                trades={"total": 900 - pid, "giftsSent": 0},
                berries={"earned": 10**9 - pid, "spent": 0},
                battles={"wins": 400 - pid, "losses": 10},
                fastest={"seconds": 1 + pid / 100, "average": 5, "date": "2026-05-01"},
                rarest={"treasure": {"name": "Rarest"}, "spawnRate": 0.001, "owners": 50, "date": f"2026-02-{pid:02d}"},
            )
        result = titles.assign(make_ctx(), players)
        holders = Counter(title["name"] for title in result.values())
        for seat in titles.SEATS:
            self.assertLessEqual(holders[seat.title], seat.places, seat.title)
        # the star of the made-up players leads every race and is the king; 1 comes second everywhere
        # and caught the rarest treasure first; the titles of a single leader go on down the line
        self.assertEqual(result[400]["name"], "King of the Pirates")
        self.assertEqual(result[1]["name"], "Joy Boy")
        self.assertEqual(result[2]["name"], "Emperor of Trade")
        self.assertEqual(result[2]["reason"], "898 trades this year: number 3 of all the seas.")
        self.assertEqual(result[3]["name"], "World's Strongest")
        self.assertEqual(result[4]["name"], "Richest in the Seas")
        # nobody is seated further down than the depth of the title
        self.assertEqual(holders["Legendary Shipwright"], 0)
        self.assertEqual(holders["Yonko"], 3)
        by_rarity = Counter(title["rarity"] for title in result.values())
        self.assertLess(by_rarity["mythic"], by_rarity["legendary"])

    def test_production_volumes(self) -> None:
        """
        Fights, crews, bosses, crafts and auctions belong to the most active players, who nearly all
        qualify for something rarer: the rarest title still wins, whatever it leaves without a holder.
        """
        rng = random.Random(5)
        players = make_players(3000, seed=5)
        for blocks in players.values():
            for name in ("battles", "royale", "crew", "bosses", "crafts", "auctions", "passes"):
                blocks.pop(name, None)
        busiest = sorted(players, key=lambda pid: -(players[pid].get("catches") or {}).get("total", 0))
        for pid in busiest[:140]:
            fights = rng.randint(1, 80)
            wins = rng.randint(0, fights)
            players[pid]["battles"] = {"wins": wins, "losses": fights - wins}
        for pid in busiest[:234]:
            points = rng.choice((0, 0, rng.randint(1, 5000)))
            players[pid]["crew"] = {"name": "Strawhats", "points": points, "pointsAllCrews": points}
        # six players beat one boss each, the busiest player of all among them
        fighters = [busiest[0], *rng.sample(busiest[1:234], 32)]
        for n, pid in enumerate(fighters):
            players[pid]["bosses"] = {"played": rng.randint(1, 4), "wins": 1 if n < 6 else 0}
        for pid in busiest[:175]:
            players[pid]["crafts"] = {"total": rng.randint(1, 90)}
        for pid in busiest[:400]:
            bids = rng.randint(0, 60)
            players[pid]["auctions"] = {"sold": rng.choice((0, 0, rng.randint(1, 40))), "won": bids // 20, "bids": bids}
        for n, pid in enumerate(busiest[:300]):
            # three passes are over; the fourth is still running at the freeze and four players rushed through it
            done = n % 20 == 0
            players[pid]["passes"] = {
                "quests": rng.randint(1, 90),
                "list": [
                    {"name": f"Pass {i}", "tier": 50 if done and (i < 3 or n < 80) else 4, "maxTier": 50}
                    for i in range(4)
                ],
            }
        ctx = make_ctx()
        result = titles.assign(ctx, players)
        self.assert_rarest_wins(ctx, players, result)
        holders = Counter(title["name"] for title in result.values())
        facts, board = titles._prepare(ctx, players)
        able = {}
        for rule in titles.RULES:
            able[rule.name] = sum(1 for pid, f in facts.items() if rule.test(pid, f, board) is not None)
            self.assertLessEqual(holders[rule.name], able[rule.name], rule.name)
        # the running pass does not count: finishing the three others is enough
        self.assertEqual(able["Event Champion"], 15)
        champions = [title for title in result.values() if title["name"] == "Event Champion"]
        for title in champions:
            self.assertEqual(title["reason"], "You finished all 3 event passes of the year.")
        # the first of the bosses holds a mythic title: one of the five others, all level with them
        # at one boss beaten, is the Boss Slayer, and is not told a place they do not have
        self.assertEqual(result[busiest[0]]["rarity"], "mythic")
        slayers = [pid for pid, title in result.items() if title["name"] == "Boss Slayer"]
        self.assertEqual(len(slayers), 1)
        self.assertIn(slayers[0], fighters[1:6])
        self.assertEqual(
            result[slayers[0]]["reason"], "Bosses beaten with you on the field: 1. Nobody was there for more."
        )
        self.assertEqual(holders["World's Strongest"], 1)
        by_rarity = Counter(title["rarity"] for title in result.values())
        self.assertLess(by_rarity["mythic"], by_rarity["legendary"])
        self.assertLessEqual(by_rarity["mythic"], 3 + titles.SEER_PLACES)

    def test_same_input_same_titles(self) -> None:
        self.assertEqual(titles.assign(make_ctx(self.excluded), make_players()), self.result)

    def test_commons_are_the_bulk(self) -> None:
        by_rarity = Counter(title["rarity"] for title in self.result.values())
        self.assertGreater(by_rarity["common"], by_rarity["rare"])
        self.assertGreater(by_rarity["rare"], by_rarity["epic"])
        self.assertGreater(by_rarity["epic"], by_rarity["legendary"])
        self.assertGreater(by_rarity["legendary"] + 1, by_rarity["mythic"])


if __name__ == "__main__":
    print(spread(titles.assign(make_ctx(), make_players())))
