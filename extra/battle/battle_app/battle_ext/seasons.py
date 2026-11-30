"""
Battle seasons: which one is running, and what it changes in a fight.

A season adds three kinds of modifiers to the permanent rules, and never replaces any of them:

- a flat bonus for the cards of a special, added to the permanent one of `BattleSpecialBonus`;
- a flat bonus for everything in a group: its characters, and its weapons and devil fruits too, whose
  bonus reaches whoever holds them (see `item_bonus`);
- matchups between a character or a group and another character or group, whose multiplier is applied on
  top of what `Matchup` and `GroupMatchup` already say about the two fighters.

A battle belongs to the season running when its fight begins, and keeps it to its end. So the season is
not looked up turn after turn: what it changes is copied once into the battle's state (`snapshot`), as plain
values, and every turn reads that copy. A season that ends, is switched off or is edited in the panel while
a battle is being played changes nothing for that battle.

The two flat bonuses are part of a fighter's attack and health, which the Battle Plan shows while a deck is
being built. They are therefore given when a character enters a deck or an item is handed over, from the
season running at that moment, and settled again when the fight begins (`enter`) in case the season changed
in between: each fighter and each item remembers what it was given, so it can be taken back or replaced
exactly.
"""

from dataclasses import dataclass

from ..models import (
    BattleSeason,
    BattleSeasonGroupBonus,
    BattleSeasonMatchup,
    BattleSeasonSpecialBonus,
    group_ids_of,
    group_sizes,
)
from .engine import BattleBall
from .loadout import apply_equipment

# sorts after any real group when a rule names no group on that side
_NO_GROUP = 1_000_000


@dataclass(frozen=True)
class SeasonMatchupRule:
    """One matchup of a season. On each side, either the character or the group is set."""

    multiplier: float
    attacker_id: int | None = None
    attacker_group_id: int | None = None
    defender_id: int | None = None
    defender_group_id: int | None = None
    pk: int = 0


def season_matchup_multiplier(
    rules: list[SeasonMatchupRule],
    attacker_id: int,
    attacker_group_ids: list[int],
    defender_id: int,
    defender_group_ids: list[int],
    sizes: dict[int, int],
) -> float:
    """
    What the season's matchups do to a hit of this attacker on this defender.

    The same reading as the permanent tables: the most precise line applies alone, it is never blended with
    the others. A line naming both characters beats one naming a character and a group, which beats one
    naming two groups; between two lines of the same precision the smaller groups win, and a remaining tie
    goes to the line entered first. A mirror match is left alone, as it is by the permanent matchups: a
    line about a group says nothing of somebody fighting their own double.
    """
    if attacker_id == defender_id:
        return 1.0
    attacker_groups = set(attacker_group_ids)
    defender_groups = set(defender_group_ids)
    best: tuple[int, int, int] | None = None
    chosen = 1.0
    for rule in rules:
        if rule.attacker_id is not None:
            if rule.attacker_id != attacker_id:
                continue
        elif rule.attacker_group_id not in attacker_groups:
            continue
        if rule.defender_id is not None:
            if rule.defender_id != defender_id:
                continue
        elif rule.defender_group_id not in defender_groups:
            continue
        named = (0 if rule.attacker_id is not None else 1) + (0 if rule.defender_id is not None else 1)
        width = sum(
            sizes.get(group_id, _NO_GROUP)
            for group_id in (rule.attacker_group_id, rule.defender_group_id)
            if group_id is not None
        )
        key = (named, width, rule.pk)
        if best is None or key < best:
            best, chosen = key, rule.multiplier
    return chosen


async def snapshot(season: BattleSeason) -> dict:
    """
    Everything a season changes in a fight, as plain values that go into a battle's state as they are.

    Keys of the two bonus tables are strings because the state is JSON, which has no other kind of key.
    """
    specials = BattleSeasonSpecialBonus.objects.filter(season=season).values_list("special_id", "bonus")
    group_bonuses = BattleSeasonGroupBonus.objects.filter(season=season).values_list("group_id", "bonus")
    matchups = BattleSeasonMatchup.objects.filter(season=season).order_by("pk")
    return {
        "id": season.pk,
        "name": season.name,
        "special_bonuses": {str(special_id): bonus async for special_id, bonus in specials},
        "group_bonuses": {str(group_id): bonus async for group_id, bonus in group_bonuses},
        "matchups": [
            {
                "pk": row.pk,
                "attacker_id": row.attacker_id,
                "attacker_group_id": row.attacker_group_id,
                "defender_id": row.defender_id,
                "defender_group_id": row.defender_group_id,
                "multiplier": row.damage_multiplier,
            }
            async for row in matchups
        ],
    }


async def running_snapshot(at=None) -> dict | None:
    """The snapshot of the season running now, None when no season is."""
    season = await BattleSeason.arunning(at)
    return await snapshot(season) if season is not None else None


def stat_bonus(season: dict | None, ball_id: int, special_id: int | None) -> int:
    """
    The flat attack and health a season gives one card: what its special is worth this season, plus the
    bonus of every boosted group its character belongs to.
    """
    if not season:
        return 0
    bonus = 0
    if special_id is not None:
        bonus += season.get("special_bonuses", {}).get(str(special_id), 0)
    group_bonuses = season.get("group_bonuses", {})
    if group_bonuses:
        bonus += sum(group_bonuses.get(str(group_id), 0) for group_id in group_ids_of(ball_id))
    return bonus


def item_bonus(season: dict | None, ball_id: int) -> int:
    """
    The flat attack and health a season adds to a weapon or a devil fruit: the bonus of every boosted group
    it belongs to.

    It is added to the item's OWN stats, before the percent at which its bearer holds it. So +100 on the
    katanas is worth +200 to Zoro with his own blade at 200% and +50 to somebody holding one at the default
    50%. Added after the percent, the same figure would go to whoever picks up any item of the group, and
    a boosted group of items would be a second bonus for characters that ignores affinity, the one rule
    equipment is built on. Inside the item's stats it behaves like the rest of the item everywhere they are
    read: the percent, the full set bonus, what `/battle equip` announces.

    The special an item wears is left out, as it is all year: only its bearer's own special counts.
    """
    return stat_bonus(season, ball_id, None)


def settle_item(entry: dict, season: dict | None, health_multiplier: float) -> bool:
    """
    Bring an item of a deck to what this season gives it, in place. True when its figures moved.

    The item remembers what it was given, like a fighter does, so that it is taken back to the figure. An
    item written before seasons reached equipment remembers nothing and is read as having been given
    nothing, which is what happened.
    """
    wanted = item_bonus(season, entry["ball_id"])
    given = entry.get("season_bonus", 0)
    if wanted == given:
        return False
    health = round(wanted * health_multiplier)
    entry["attack"] += wanted - given
    entry["health"] += health - entry.get("season_health", 0)
    entry["season_bonus"], entry["season_health"] = wanted, health
    return True


def boosted(season: dict | None, own: list[dict], opposing: list[dict]) -> bool:
    """
    Whether this season touched one side of a battle, for the events sent when it ends.

    True when a character of the deck or an item it holds was given a flat bonus by the season (read from
    what each remembers, so it is what the fight was really played with), or when a character of the deck
    is on the favoured side of a season matchup against a character of the opposing deck: it hits that
    one harder, or that one holds back against it. The matchup is read the way a turn reads it, the most
    precise line alone, and over the two decks as they were built rather than over the hits that were
    thrown: a bonus counts for a character that never stepped in, and so does a matchup.
    """
    if not season:
        return False
    for fighter in own:
        if fighter.get("season_bonus", 0) > 0:
            return True
        if any(entry.get("season_bonus", 0) > 0 for entry in fighter.get("equipment") or []):
            return True
    if not season.get("matchups"):
        return False
    for fighter in own:
        for opponent in opposing:
            if matchup_multiplier(season, fighter["ball_id"], opponent["ball_id"]) > 1.0:
                return True
            if matchup_multiplier(season, opponent["ball_id"], fighter["ball_id"]) < 1.0:
                return True
    return False


def matchup_multiplier(season: dict | None, attacker_ball_id: int, defender_ball_id: int) -> float:
    """What the season a battle was started in does to a hit, read from the copy kept in its state."""
    if not season or not season.get("matchups"):
        return 1.0
    rules = [
        SeasonMatchupRule(
            multiplier=row["multiplier"],
            attacker_id=row.get("attacker_id"),
            attacker_group_id=row.get("attacker_group_id"),
            defender_id=row.get("defender_id"),
            defender_group_id=row.get("defender_group_id"),
            pk=row.get("pk", 0),
        )
        for row in season["matchups"]
    ]
    return season_matchup_multiplier(
        rules,
        attacker_ball_id,
        group_ids_of(attacker_ball_id),
        defender_ball_id,
        group_ids_of(defender_ball_id),
        group_sizes(),
    )


def enter(state: dict, season: dict | None, health_multiplier: float, full_set_percent: int) -> None:
    """
    Tie a battle to the season running as its fight begins, and settle every fighter's season bonus on it.

    Most of the time nothing moves: a character was given the bonus of that same season when it entered
    the deck. It does when the season started, ended or was edited between the two: what the fighter was
    given is taken back and what the season of the fight gives is put in its place, health multiplier
    included, before its equipment is counted again on the new figures. What it holds is settled the same
    way first: an item of a boosted group was handed over with the bonus of the season running then.
    """
    state["season"] = season
    for side in ("p1", "p2"):
        settled = []
        for raw in state.get(f"{side}_balls", []):
            wanted = stat_bonus(season, raw["ball_id"], raw.get("special_id"))
            # every item is settled, none skipped once one has moved: hence the list, not a generator
            moved = [settle_item(entry, season, health_multiplier) for entry in raw.get("equipment") or []]
            if wanted == raw.get("season_bonus", 0) and not any(moved):
                settled.append(raw)
                continue
            fighter = BattleBall.from_dict(raw)
            if not fighter.base_attack and not fighter.base_health:
                # a fighter written before equipment existed: what it has now is what it brought
                fighter.base_attack, fighter.base_health = fighter.attack, fighter.max_health
            health = round(wanted * health_multiplier)
            fighter.base_attack += wanted - fighter.season_bonus
            fighter.base_health += health - fighter.season_health
            fighter.season_bonus, fighter.season_health = wanted, health
            apply_equipment(fighter, full_set_percent)
            settled.append(fighter.to_dict())
        state[f"{side}_balls"] = settled
