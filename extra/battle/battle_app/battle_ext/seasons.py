"""
Battle seasons: which one is running, and what it changes in a fight.

A season adds modifiers to the permanent rules, and never replaces any of them:

- a flat bonus for the cards of a special, added to the permanent one of `BattleSpecialBonus`; a weapon or
  a devil fruit of that special gets a share of it (see `item_bonus`);
- a flat bonus for everything in a group: its characters, and its weapons and devil fruits too, whose
  bonus reaches whoever holds them (see `item_bonus`);
- matchups between a character or a group and another character or group, whose multiplier is applied on
  top of what `Matchup` and `GroupMatchup` already say about the two fighters;
- a flat bonus for one treasure, extra dodge for a character or a group, a synergy between two characters
  of the same deck, and an ability a character has for the season in place of its own;
- optionally, the one group whose characters may fight at all (`refusal`).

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

from bd_models.models import groups

from .. import abilities
from ..models import (
    BattleSeason,
    BattleSeasonAbility,
    BattleSeasonBallBonus,
    BattleSeasonDodge,
    BattleSeasonGroupBonus,
    BattleSeasonMatchup,
    BattleSeasonSpecialBonus,
    BattleSeasonSynergy,
    group_ids_of,
    group_sizes,
)
from .engine import BattleBall
from .loadout import apply_equipment, special_share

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
    ball_bonuses = BattleSeasonBallBonus.objects.filter(season=season).values_list("ball_id", "bonus")
    dodges = BattleSeasonDodge.objects.filter(season=season).order_by("pk")
    synergies = BattleSeasonSynergy.objects.filter(season=season).order_by("pk")
    season_abilities = BattleSeasonAbility.objects.filter(season=season)
    allowed = groups.get(season.allowed_group_id) if season.allowed_group_id else None
    return {
        "id": season.pk,
        "name": season.name,
        # the group whose characters alone may fight, and its name for the sentence that turns one away
        "allowed_group_id": season.allowed_group_id if allowed is not None else None,
        "allowed_group": allowed.name if allowed is not None else "",
        "ball_bonuses": {str(ball_id): bonus async for ball_id, bonus in ball_bonuses},
        "dodges": [
            {
                "ball_id": row.ball_id,
                "group_id": row.group_id,
                "chance": row.chance,
                "equipped_item_id": row.equipped_item_id,
            }
            async for row in dodges
        ],
        "synergies": [
            {
                "first": row.first_id,
                "first_group": row.first_group_id,
                "second": row.second_id,
                "second_group": row.second_group_id,
                "percent": row.percent,
            }
            async for row in synergies
        ],
        "abilities": {
            str(row.ball_id): {
                "name": row.name,
                "effect": row.effect,
                "value": row.value,
                "turns": row.turns,
                "chance": row.chance,
                "message": row.message,
                "slots": row.slots,
            }
            async for row in season_abilities
        },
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
    The flat attack and health a season gives one card: what its treasure and its special are worth this
    season, plus the bonus of every boosted group its character belongs to.
    """
    if not season:
        return 0
    bonus = season.get("ball_bonuses", {}).get(str(ball_id), 0)
    if special_id is not None:
        bonus += season.get("special_bonuses", {}).get(str(special_id), 0)
    group_bonuses = season.get("group_bonuses", {})
    if group_bonuses:
        bonus += sum(group_bonuses.get(str(group_id), 0) for group_id in group_ids_of(ball_id))
    return bonus


def dodge_bonus(season: dict | None, ball_id: int, worn_ids: set[int] | None = None) -> float:
    """
    What a season adds to a character's chance to dodge, as a share (0.2 for twenty points): its own line
    and the line of every group it belongs to, added up. A line naming an item only counts while the
    character wears it.
    """
    if not season or not season.get("dodges"):
        return 0.0
    mine = set(group_ids_of(ball_id))
    worn = worn_ids or set()
    points = sum(
        row["chance"]
        for row in season["dodges"]
        if (row.get("ball_id") == ball_id or row.get("group_id") in mine)
        and (row.get("equipped_item_id") is None or row["equipped_item_id"] in worn)
    )
    return points / 100


def item_dodges(raw: dict, season: dict | None, dodge: float) -> None:
    """
    Write on each item of a fighter the points of dodge that hang on it this season: what the fighter
    would lose without it. The dodge of a fighter is settled once, as the fight begins, and this is what
    lets a turn take back the share of an item a Suppress has shut off (`engine.dodge_chance`) without
    reading the season again. An item nothing hangs on carries no figure.
    """
    equipment = raw.get("equipment") or []
    worn = {entry["ball_id"] for entry in equipment}
    for entry in equipment:
        without = dodge_bonus(season, raw["ball_id"], worn - {entry["ball_id"]}) if dodge else 0.0
        points = round((dodge - without) * 100)
        if points > 0:
            entry["dodge"] = points
        else:
            entry.pop("dodge", None)


def synergy_percent(season: dict | None, ball_id: int, deck_ball_ids: set[int]) -> int:
    """What the season's synergies are worth to this character in this deck, in percent of its own stats."""
    if not season:
        return 0
    total = 0
    for row in season.get("synergies", []):
        first = _side(row.get("first"), row.get("first_group"))
        # a group on its own is in synergy with itself: two of its members or more
        alone = not row.get("second") and not row.get("second_group")
        second = first if alone else _side(row.get("second"), row.get("second_group"))
        if ball_id not in first and ball_id not in second:
            continue
        # somebody of one side and somebody else of the other, both in this deck
        if any(a != b for a in first & deck_ball_ids for b in second & deck_ball_ids):
            total += row["percent"]
    return total


def _side(ball_id: int | None, group_id: int | None) -> set[int]:
    """The characters one side of a synergy stands for: the one named, or everybody of the group."""
    if ball_id:
        return {ball_id}
    group = groups.get(group_id) if group_id else None
    return set(group._ball_ids) if group is not None else set()


def refusal(season: dict | None, ball_id: int, name: str) -> str | None:
    """
    Why this character may not fight this season, None when it may: the season is played with the
    characters of one group and this is not one of them.
    """
    if not season or not season.get("allowed_group_id"):
        return None
    group = groups.get(season["allowed_group_id"])
    if group is None or ball_id in group._ball_ids:
        return None
    return (
        f"**{name}** sits **{season['name']}** out: this season is played with the characters of "
        f"**{season.get('allowed_group') or group.name}** only."
    )


def restriction_note(season: dict | None) -> str:
    """One sentence, with its trailing space, on who this season is played with. Empty when with anybody."""
    if not season or not season.get("allowed_group_id"):
        return ""
    group = groups.get(season["allowed_group_id"])
    if group is None:
        return ""
    name = season.get("allowed_group") or group.name
    return f"**{season['name']}** is played with the characters of **{name}** only. "


def _settle_ability(fighter: BattleBall, ability: dict | None) -> None:
    """
    Give a fighter the ability the season has for it, or its own back. Its own is remembered the first
    time it is replaced, so that a season ending between the deck and the fight leaves nothing behind.
    """
    if fighter.own_capacity:
        (
            fighter.capacity_name,
            fighter.capacity_effect,
            fighter.capacity_value,
            fighter.capacity_turns,
            fighter.capacity_chance,
            fighter.capacity_message,
        ) = fighter.own_capacity[:6]
        # a deck built before Suppress kept six values aside: its own ability then had no slots to speak of
        fighter.capacity_slots = (list(fighter.own_capacity[6:]) or [abilities.SUPPRESS_BOTH])[0]
        fighter.own_capacity = []
    if not ability:
        return
    fighter.own_capacity = [
        fighter.capacity_name,
        fighter.capacity_effect,
        fighter.capacity_value,
        fighter.capacity_turns,
        fighter.capacity_chance,
        fighter.capacity_message,
        fighter.capacity_slots,
    ]
    fighter.capacity_name = ability.get("name") or fighter.capacity_name
    fighter.capacity_effect = ability.get("effect", "")
    fighter.capacity_value = ability.get("value", 0.0)
    fighter.capacity_turns = ability.get("turns", 0)
    fighter.capacity_chance = ability.get("chance", 100.0)
    fighter.capacity_message = ability.get("message", "")
    fighter.capacity_slots = ability.get("slots") or abilities.SUPPRESS_BOTH


def item_bonus(season: dict | None, ball_id: int, special_id: int | None = None, special_percent: int = 0) -> int:
    """
    The flat attack and health a season adds to a weapon or a devil fruit: its own bonus, the one of every
    boosted group it belongs to, and `special_percent` of what the season gives the special it wears.

    It is added to the item's OWN stats, before the percent at which its bearer holds it. So +100 on the
    katanas is worth +200 to Zoro with his own blade at 200% and +50 to somebody holding one at the default
    50%. Added after the percent, the same figure would go to whoever picks up any item of the group, and
    a boosted group of items would be a second bonus for characters that ignores affinity, the one rule
    equipment is built on. Inside the item's stats it behaves like the rest of the item everywhere they are
    read: the percent, the full set bonus, what `/battle equip` announces.

    A special counts for a share only, the one of the settings that also holds all year: two items come on
    top of the character's own special, and at 200% each in full they would be worth four times as much.
    """
    bonus = stat_bonus(season, ball_id, None)
    if season and special_id is not None:
        bonus += special_share(season.get("special_bonuses", {}).get(str(special_id), 0), special_percent)
    return bonus


def settle_item(entry: dict, season: dict | None, health_multiplier: float) -> bool:
    """
    Bring an item of a deck to what this season gives it, in place. True when its figures moved.

    The item remembers what it was given, like a fighter does, so that it is taken back to the figure. An
    item written before seasons reached equipment remembers nothing and is read as having been given
    nothing, which is what happened. One written before its special counted remembers no special, and keeps
    getting nothing for it.
    """
    wanted = item_bonus(season, entry["ball_id"], entry.get("special_id"), entry.get("special_percent", 0))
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
        if fighter.get("season_bonus", 0) > 0 or fighter.get("synergy_attack", 0) > 0:
            return True
        if fighter.get("dodge_bonus", 0) > 0 or fighter.get("own_capacity"):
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
    season_abilities = (season or {}).get("abilities", {})
    for side in ("p1", "p2"):
        raws = state.get(f"{side}_balls", [])
        # a synergy holds between the characters of one deck, as it stands when the fight begins
        deck = {raw["ball_id"] for raw in raws}
        settled = []
        for raw in raws:
            wanted = stat_bonus(season, raw["ball_id"], raw.get("special_id"))
            # every item is settled, none skipped once one has moved: hence the list, not a generator
            moved = [settle_item(entry, season, health_multiplier) for entry in raw.get("equipment") or []]
            worn = {entry["ball_id"] for entry in raw.get("equipment") or []}
            dodge = dodge_bonus(season, raw["ball_id"], worn)
            item_dodges(raw, season, dodge)
            synergy = synergy_percent(season, raw["ball_id"], deck)
            ability = season_abilities.get(str(raw["ball_id"]))
            untouched = (
                wanted == raw.get("season_bonus", 0)
                and not any(moved)
                and dodge == raw.get("dodge_bonus", 0)
                and not synergy
                and not raw.get("synergy_attack")
                and not raw.get("synergy_health")
                and not ability
                and not raw.get("own_capacity")
            )
            if untouched:
                settled.append(raw)
                continue
            fighter = BattleBall.from_dict(raw)
            if not fighter.base_attack and not fighter.base_health:
                # a fighter written before equipment existed: what it has now is what it brought
                fighter.base_attack, fighter.base_health = fighter.attack, fighter.max_health
            # the synergy is a share of everything else the fighter brings: taken back first, counted last
            fighter.base_attack -= fighter.synergy_attack
            fighter.base_health -= fighter.synergy_health
            health = round(wanted * health_multiplier)
            fighter.base_attack += wanted - fighter.season_bonus
            fighter.base_health += health - fighter.season_health
            fighter.season_bonus, fighter.season_health = wanted, health
            fighter.synergy_attack = round(fighter.base_attack * synergy / 100)
            fighter.synergy_health = round(fighter.base_health * synergy / 100)
            fighter.base_attack += fighter.synergy_attack
            fighter.base_health += fighter.synergy_health
            fighter.dodge_bonus = dodge
            _settle_ability(fighter, ability)
            apply_equipment(fighter, full_set_percent)
            settled.append(fighter.to_dict())
        state[f"{side}_balls"] = settled
