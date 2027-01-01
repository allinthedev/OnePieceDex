"""
`/battle info`: what a character gets in a battle, and the season running now.

Nothing here decides anything. Every figure shown is read from where the battle itself reads it (the
settings, the affinity, resistance and matchup tables, the treasure's Buff, the season), so that what a
player is told is what the fight will do. A boost that is not listed here does not exist: when one is added
to the engine or to the equipment rules, it has to be added here too.
"""

from typing import TYPE_CHECKING

import discord
from asgiref.sync import sync_to_async
from discord import app_commands
from discord.ext import commands
from discord.ui import Container, MediaGallery, Separator, TextDisplay
from django.db.models import Q
from django.utils import timezone

from ballsdex.core.discord import LayoutView
from ballsdex.core.utils.menus import ItemFormatter, ListSource, Menu
from bd_models.models import Ball, BallGroup, balls, groups
from settings.models import settings

from .. import abilities
from ..models import (
    BattleSeason,
    BattleSeasonAbility,
    BattleSeasonBallBonus,
    BattleSeasonDodge,
    BattleSeasonGroupBonus,
    BattleSeasonMatchup,
    BattleSeasonReward,
    BattleSeasonSpecialBonus,
    BattleSeasonSynergy,
    BattleSettings,
    BattleSpecialBonus,
    Buff,
    EquipAffinity,
    EquipPassive,
    EquipPassiveEffect,
    EquipResistance,
    GroupMatchup,
    Matchup,
    group_ids_of,
    role_group_ids,
    role_of,
)
from .arguments import MAX_CHOICES, MAX_LABEL, cached_settings
from .engine import DEFAULT_TIER_BOUNDS, tier_of
from .loadout import ROLE_CHARACTER, PassiveRule, passive_of, special_share
from .prizes import reward_text

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot

# an embed field holds 1024 characters, a text block of a layout a little under 4000 for the whole message
FIELD_LIMIT = 1024
PAGE_LIMIT = 2500
NOT_FOUND = "That character could not be found. Pick one from the list."


def number(value: float) -> str:
    """A figure as a player reads it: 1.5, 2, 0.925, never 2.0."""
    return f"{value:g}"


def percent(share: float) -> str:
    return f"{number(round(share * 100, 2))}%"


def clip(lines: list[str], limit: int = FIELD_LIMIT) -> str:
    """Lines joined into one block that fits, the ones left out being counted rather than cut mid-word."""
    kept: list[str] = []
    used = 0
    for index, line in enumerate(lines):
        if used + len(line) + 1 > limit - 24:
            kept.append(f"…and {len(lines) - index} more.")
            break
        kept.append(line)
        used += len(line) + 1
    return "\n".join(kept)


def media_url(field) -> str | None:
    """Where Discord can fetch a picture uploaded in the panel, None when there is none."""
    return f"{settings.site_base_url}/media/{field.name}" if field else None


def flat(bonus: int) -> str:
    return f"**+{bonus} ATK and +{bonus} HP**"


# -- the character argument -------------------------------------------------------------------------------


class DexCharacterTransformer(app_commands.Transformer):
    """
    A character of the dex, not one of the player's cards: `/battle info` answers for a treasure whether
    the player owns it or not.

    Lists the characters still in the dex, the rarest first, straight from the caches the bot keeps. What
    is picked is handed over as the treasure itself; a treasure that is no character still gets through, so
    that the command explains why in its own words instead of a "not found".
    """

    @staticmethod
    def _searchable(ball: Ball) -> str:
        # the dots go from both sides, as in the other battle arguments: "Monkey D. Luffy" typed in full
        # has to find Monkey D. Luffy
        text = f"{ball.country} {ball.catch_names or ''} {ball.translations or ''}"
        return text.casefold().replace(".", "")

    async def autocomplete(  # type: ignore[override]
        self, interaction: discord.Interaction["BallsDexBot"], value: str
    ) -> list[app_commands.Choice[str]]:
        battle_settings = await cached_settings(interaction)
        group_id = role_group_ids(battle_settings)[ROLE_CHARACTER]
        group = groups.get(group_id) if group_id else None
        if group is None:
            return []
        needle = value.casefold().replace(".", "").strip()
        characters = [balls[pk] for pk in group._ball_ids if pk in balls]
        characters.sort(key=lambda ball: (ball.rarity, ball.country))
        return [
            app_commands.Choice(name=ball.country[:MAX_LABEL], value=str(ball.pk))
            for ball in characters
            if needle in self._searchable(ball)
        ][:MAX_CHOICES]

    async def transform(self, interaction: discord.Interaction["BallsDexBot"], value: str) -> Ball:
        value = value.strip()
        if value.isdigit() and int(value) in balls:
            return balls[int(value)]
        # a name typed by hand past the list
        wanted = value.casefold()
        for ball in balls.values():
            if ball.country.casefold() == wanted:
                return ball
        raise commands.BadArgument(NOT_FOUND)


DexCharacterTransform = app_commands.Transform[Ball, DexCharacterTransformer]


def not_a_character(ball: Ball, battle_settings: BattleSettings) -> str | None:
    """Why `/battle info` has nothing to say about this treasure, None when it is a character that fights."""
    role = role_of(ball.pk, battle_settings)
    if role in ("weapon", "fruit"):
        kind = "devil fruit" if role == "fruit" else "weapon"
        return (
            f"**{ball.country}** is a {kind}, not a character: it does not fight on its own. Hand it to a "
            "character with `/battle equip` and the Battle Plan shows what they get out of it."
        )
    if role != ROLE_CHARACTER:
        return "Only characters can fight: ships, crews and the like sit battles out for now."
    return None


# -- wording shared by the two forms ----------------------------------------------------------------------


def band_label(index: int, bounds: list) -> str:
    """The rarities of one band, as the settings describe them: T1 to T15, T16 to T35, past T180."""
    if index >= len(bounds):
        return f"past T{number(bounds[-1])}"
    low = 1 if index == 0 else bounds[index - 1] + 1
    return f"T{number(low)} to T{number(bounds[index])}"


def capacity_text(
    effect: str,
    value: float,
    battle_settings: BattleSettings,
    turns: int = 0,
    chance: float = 100,
    slots: str = abilities.SUPPRESS_BOTH,
) -> str:
    """What a Capacity does, from the catalogue the engine reads and the same numbers."""
    return abilities.describe(effect, value, turns, chance, battle_settings.default_capacity_multiplier, slots)


def uses(count: int) -> str:
    return "once" if count == 1 else f"{count} times"


def matchup_line(attacker: str, defender: str, multiplier: float) -> str:
    if multiplier > 1:
        return f"{attacker} hits {defender} harder: **x{number(multiplier)}** damage."
    return f"{attacker} holds back against {defender}: **x{number(multiplier)}** damage."


def side(ball: Ball | None, group: BallGroup | None, start: bool = False) -> str:
    """One side of a season matchup: a character by name, or a whole group."""
    if ball is not None:
        return f"**{ball.country}**"
    return f"{'The' if start else 'the'} **{group}** group"


def synergy_text(row: BattleSeasonSynergy) -> str:
    """A synergy of a season as a player reads it."""
    gain = f"**+{row.percent}%** ATK and HP"
    if not row.second_id and not row.second_group_id:
        return f"Two characters of the **{row.first_group}** group or more in the same deck: each gets {gain}."
    first, second = side(row.first, row.first_group, start=True), side(row.second, row.second_group)
    if row.first_id and row.second_id:
        return f"{first} and {second} in the same deck: both get {gain}."
    return f"{first} with {second} in the same deck: each of them gets {gain}."


def special_name(special) -> str:
    return f"{special.emoji} **{special.name}**" if special.emoji else f"**{special.name}**"


def item_special_note(battle_settings: BattleSettings) -> str:
    """What the special of a weapon or a devil fruit is worth, under a list of special bonuses. Empty at 0%."""
    if not battle_settings.item_special_percent:
        return ""
    return (
        f"-# A weapon or a devil fruit wearing one counts {battle_settings.item_special_percent}% of that bonus "
        "in its own stats: whoever holds it gets it at the percent they hold that item at."
    )


def group_holds(group_id: int, battle_settings: BattleSettings) -> tuple[bool, bool]:
    """
    Whether a group holds characters, and whether it holds weapons or devil fruits. A season's bonus for a
    group reaches both, and is worded for what the group really holds: nobody is told of items about a crew,
    nor of characters about the katanas.
    """
    group = groups.get(group_id)
    if group is None:
        return False, False
    roles = {role_of(pk, battle_settings) for pk in group._ball_ids if pk in balls}
    return ROLE_CHARACTER in roles, bool(roles & {"weapon", "fruit"})


# -- one character ----------------------------------------------------------------------------------------


def _rarity_field(ball: Ball, battle_settings: BattleSettings) -> str:
    bounds = sorted(battle_settings.tier_bounds or DEFAULT_TIER_BOUNDS)
    index = tier_of(ball.rarity, bounds)
    lines = [
        f"**T{number(ball.rarity)}**, in the band {band_label(index, bounds)} (band {index + 1} of "
        f"{len(bounds) + 1}, the rarest first). Its hits are scaled by the band of whoever takes them:",
        f"- same band: **x{number(battle_settings.tier_same_multiplier)}**",
    ]
    # a band that does not exist for this character is not listed: the rarest have nobody above them
    if index + 1 <= len(bounds):
        lines.append(f"- one band more common: **x{number(battle_settings.tier_enemy_1_lower_multiplier)}**")
    if index + 2 <= len(bounds):
        text = f"- two bands or more: **x{number(battle_settings.tier_enemy_2plus_lower_multiplier)}**"
        if battle_settings.tier_enemy_2plus_lower_bonus_crit_chance > 0:
            chance = percent(battle_settings.tier_enemy_2plus_lower_bonus_crit_chance)
            text += f", and {chance} more chance of a critical hit"
        lines.append(text)
    if index >= 1:
        lines.append(f"- one band rarer: **x{number(battle_settings.tier_enemy_1_higher_multiplier)}**")
    if index >= 2:
        lines.append(f"- two bands rarer or more: **x{number(battle_settings.tier_enemy_2plus_higher_multiplier)}**")
    return "\n".join(lines)


def _stats_field(ball: Ball, buff: Buff | None, battle_settings: BattleSettings) -> str:
    attack = ball.attack + (buff.attack if buff else 0)
    health = ball.health + (buff.health if buff else 0)
    lines = [f"**{ball.attack} ATK** and **{ball.health} HP** on its card."]
    if buff is not None and (buff.attack or buff.health):
        lines.append(f"Its battle buff adds **{buff.attack:+d} ATK** and **{buff.health:+d} HP**.")
    lines.append(
        f"Health counts **x{number(battle_settings.health_multiplier)}** in a battle: it enters the fight "
        f"with **{attack} ATK** and **{round(health * battle_settings.health_multiplier)} HP**."
    )
    lines.append("-# Before the % bonuses of your own card, its special and what it holds.")
    return "\n".join(lines)


def _capacity_field(buff: Buff | None, battle_settings: BattleSettings) -> str:
    effect = buff.capacity_effect if buff else ""
    value = buff.capacity_value if buff else 0.0
    turns = buff.capacity_turns if buff else 0
    chance = buff.capacity_chance if buff else 100
    slots = buff.capacity_slots if buff else abilities.SUPPRESS_BOTH
    text = capacity_text(effect, value, battle_settings, turns, chance, slots)
    return f"{text[0].upper()}{text[1:]}. Usable {uses(battle_settings.capacity_uses_per_battle)} per battle."


def _own_affinities(ball: Ball):
    """The equip affinities written for this character or for a group it belongs to, the best ones first."""
    mine = Q(character_id=ball.pk) | Q(character_group_id__in=group_ids_of(ball.pk))
    return EquipAffinity.objects.filter(mine).select_related("item", "item_group").order_by("-percent", "pk")


def _overruled(row: EquipAffinity, rows: list[EquipAffinity]) -> bool:
    """Whether the line of a group says nothing here, the character having its own about the same item."""
    same = (row.item_id, row.item_group_id)
    return row.character_id is None and any(r.character_id and (r.item_id, r.item_group_id) == same for r in rows)


async def _equipment_field(ball: Ball, battle_settings: BattleSettings) -> str:
    default = battle_settings.default_equip_percent
    # the rules of a season are told with the season, further down: here, what holds all year
    rows = [row async for row in _own_affinities(ball).filter(season__isnull=True)]
    own: list[tuple[int, str]] = []
    mastered: list[tuple[int, str]] = []
    poor: list[tuple[int, str]] = []
    harmful: list[tuple[int, str]] = []
    for row in rows:
        if _overruled(row, rows):
            continue
        if row.item_id is not None:
            if not row.item.enabled:  # pyright: ignore[reportOptionalMemberAccess]
                continue
            name = f"**{row.item.country}**"  # pyright: ignore[reportOptionalMemberAccess]
        else:
            name = f"any of **{row.item_group}**"
        entry = (row.percent, f"- {name}: **{row.percent}%**")
        if row.percent < 0:
            harmful.append(entry)
        elif row.percent < default:
            poor.append(entry)
        elif row.item_id is not None:
            own.append(entry)
        else:
            mastered.append(entry)

    lines: list[str] = []
    for title, entries in (
        ("Its own items", own),
        ("Kinds it masters", mastered),
        ("What it cannot really use", poor),
        ("What weakens it: that share of the item's stats is taken away", harmful),
    ):
        if entries:
            lines.append(f"**{title}**")
            lines += [text for _, text in entries]
    if not lines:
        lines.append("No item of its own and no kind it masters.")
    closing = f"-# Anything else: {default}% of the item's stats, unless that kind of item has a rate of its own."
    if battle_settings.full_set_bonus_percent:
        closing += f" A weapon and a devil fruit together: +{battle_settings.full_set_bonus_percent}% on top."
    return clip(lines, FIELD_LIMIT - len(closing) - 1) + "\n" + closing


async def _resistance_lines(ball: Ball, battle_settings: BattleSettings) -> list[str]:
    """
    What equipment does to the damage this character takes: the lines written for it, and the ones that
    hold for anybody wearing one of its own items, since those are the items it is meant to wear.
    """
    own_items = EquipAffinity.objects.filter(
        character_id=ball.pk, item__isnull=False, percent__gte=battle_settings.default_equip_percent
    ).values_list("item_id", flat=True)
    rows = EquipResistance.objects.filter(
        Q(character_id=ball.pk) | Q(character__isnull=True, equipped_item_id__in=[pk async for pk in own_items]),
        season__isnull=True,
    ).select_related(*RESISTANCE_SIDES)
    lines = []
    async for row in rows.order_by("multiplier", "pk"):
        if row.multiplier == 1:
            continue
        worn, against = resistance_sides(row)
        lines.append(f"- {worn[0].upper()}{worn[1:]}: takes **x{number(row.multiplier)}** damage from {against}")
    return lines


async def _passive_lines(ball: Ball, battle_settings: BattleSettings) -> list[str]:
    """What the items this character is meant to wear, or has a line of its own for, do by themselves."""
    own_items = EquipAffinity.objects.filter(
        character_id=ball.pk, item__isnull=False, percent__gte=battle_settings.default_equip_percent
    ).values_list("item_id", flat=True)
    rows = [
        row
        async for row in EquipPassive.objects.filter(
            Q(character_id=ball.pk) | Q(character__isnull=True, item_id__in=[pk async for pk in own_items])
        )
        .select_related("item")
        .order_by("item__country", "pk")
    ]
    rules = [PassiveRule(row.effect, row.item_id, row.percent, row.character_id, pk=row.pk) for row in rows]
    lines = []
    for row in rows:
        used = passive_of(rules, row.effect, ball.pk, [row.item_id])
        if used is None or used.pk != row.pk:
            continue
        if row.effect == EquipPassiveEffect.RECOVER:
            does = f"recovers **{number(row.percent)}%** of the damage each hit deals to it"
        else:
            does = (
                f"each hit it lands has a **{number(row.percent)}%** chance to shut off the opponent's "
                f"{abilities.slots_text(row.slots)} for {abilities.span(row.turns)}"
            )
        lines.append(f"- Holding **{row.item.country}**: {does}")
    return lines


RESISTANCE_SIDES = (
    "equipped_item",
    "equipped_group",
    "against_item",
    "against_group",
    "against_character_group",
    "against_character",
)


def resistance_sides(row: EquipResistance) -> tuple[str, str]:
    """What the defender has to hold, and who the rule is against, as two pieces of a sentence."""
    if row.equipped_item_id:
        worn = f"holding **{row.equipped_item.country}**"  # pyright: ignore[reportOptionalMemberAccess]
    elif row.equipped_group_id:
        worn = f"holding any of **{row.equipped_group}**"
    else:
        worn = "whatever it holds"
    if row.against_item_id:
        what = f"**{row.against_item.country}**"  # pyright: ignore[reportOptionalMemberAccess]
    else:
        what = f"any of **{row.against_group}**" if row.against_group_id else ""
    if row.against_character_id:
        attacker = f"**{row.against_character.country}**"  # pyright: ignore[reportOptionalMemberAccess]
    elif row.against_character_group_id:
        attacker = f"the characters of **{row.against_character_group}**"
    else:
        attacker = ""
    if attacker and what:
        return worn, f"{attacker} wielding {what}"
    return worn, attacker or f"whoever wields {what}"


async def _matchup_field(ball: Ball) -> str:
    harder: list[str] = []
    softer: list[str] = []
    hit_by: list[str] = []
    spared_by: list[str] = []
    rows = Matchup.objects.filter(Q(attacker_id=ball.pk) | Q(defender_id=ball.pk)).select_related(
        "attacker", "defender"
    )
    async for row in rows.order_by("-damage_multiplier", "pk"):
        if row.damage_multiplier == 1:
            continue
        mine = row.attacker_id == ball.pk
        other = row.defender if mine else row.attacker
        entry = f"**{other.country}** (x{number(row.damage_multiplier)})"
        if mine:
            (harder if row.damage_multiplier > 1 else softer).append(entry)
        else:
            (hit_by if row.damage_multiplier > 1 else spared_by).append(entry)

    lines = []
    for title, entries in (
        ("Hits harder", harder),
        ("Holds back against", softer),
        ("Is hit harder by", hit_by),
        ("Is spared by", spared_by),
    ):
        if entries:
            lines.append(f"**{title}:** {', '.join(entries)}")
    bonds = GroupMatchup.objects.filter(group_id__in=group_ids_of(ball.pk)).select_related("group")
    async for bond in bonds.order_by("pk"):
        if bond.damage_multiplier == 1:
            continue
        how = "they hold back" if bond.damage_multiplier < 1 else "they go at each other harder"
        lines.append(
            f"**Among the {bond.group}:** {how}, x{number(bond.damage_multiplier)} both ways "
            "(a line naming the exact pair wins over this)"
        )
    if not lines:
        lines.append("None on record: it fights everybody as they come.")
    return clip(lines)


async def _special_lines(buff: Buff | None, battle_settings: BattleSettings) -> list[str]:
    """What a card of this character gets for the special it wears, all year."""
    bonuses = {row.special_id: row async for row in BattleSpecialBonus.objects.select_related("special").order_by("pk")}
    special_buffs: dict[int, Buff] = {}
    if buff is None:
        # a Buff on a special only reaches the treasures that have no Buff of their own
        rows = Buff.objects.filter(special__isnull=False).select_related("special")
        special_buffs = {row.special_id: row async for row in rows}  # pyright: ignore[reportAssignmentType]

    entries: list[tuple[int, str]] = []
    for special_id in bonuses.keys() | special_buffs.keys():
        bonus = bonuses.get(special_id)
        extra = special_buffs.get(special_id)
        special = bonus.special if bonus else extra.special  # pyright: ignore[reportOptionalMemberAccess]
        if special.hidden:  # pyright: ignore[reportOptionalMemberAccess]
            continue
        attack = (bonus.bonus if bonus else 0) + (extra.attack if extra else 0)
        health = (bonus.bonus if bonus else 0) + (extra.health if extra else 0)
        parts = []
        if attack or health:
            parts.append(f"**{attack:+d} ATK and {health:+d} HP**")
        if extra is not None and extra.capacity_effect:
            effect = capacity_text(
                extra.capacity_effect,
                extra.capacity_value,
                battle_settings,
                extra.capacity_turns,
                extra.capacity_chance,
                extra.capacity_slots,
            )
            parts.append(f"a Capacity of its own ({effect})")
        if parts:
            entries.append((attack + health, f"- {special_name(special)}: {' and '.join(parts)}"))
    entries.sort(key=lambda entry: -entry[0])
    return [text for _, text in entries]


async def _season_field(ball: Ball, season: BattleSeason, battle_settings: BattleSettings) -> str:
    """Every modifier of the running season that touches this character."""
    mine = group_ids_of(ball.pk)
    lines: list[str] = []
    held: list[str] = []
    if season.allowed_group_id and season.allowed_group_id not in mine and season.allowed_group_id in groups:
        lines.append(
            f"- **Sits this season out**: it is played with the characters of "
            f"**{groups[season.allowed_group_id].name}** only."
        )
    own_bonus = await BattleSeasonBallBonus.objects.filter(season=season, ball_id=ball.pk).afirst()
    if own_bonus is not None and own_bonus.bonus:
        lines.append(f"- On its own: {flat(own_bonus.bonus)}.")
    ability = await BattleSeasonAbility.objects.filter(season=season, ball_id=ball.pk).afirst()
    if ability is not None:
        told = capacity_text(
            ability.effect, ability.value, battle_settings, ability.turns, ability.chance, ability.slots
        )
        named = f"**{ability.name}**: " if ability.name else ""
        lines.append(f"- Its Capacity this season, in place of its own: {named}{told}.")
    dodge = 0
    dodging = BattleSeasonDodge.objects.filter(Q(ball_id=ball.pk) | Q(group_id__in=mine), season=season)
    async for row in dodging.select_related("equipped_item").order_by("pk"):
        if row.equipped_item_id:
            lines.append(
                f"- Holding **{row.equipped_item.country}**: dodges more, **+{row.chance}%** on top of the usual "  # pyright: ignore[reportOptionalMemberAccess]
                "chance."
            )
        else:
            dodge += row.chance
    if dodge:
        lines.append(f"- Dodges more: **+{dodge}%** on top of the usual chance.")
    synergies = BattleSeasonSynergy.objects.filter(
        Q(first_id=ball.pk) | Q(second_id=ball.pk) | Q(first_group_id__in=mine) | Q(second_group_id__in=mine),
        season=season,
    )
    async for row in synergies.select_related("first", "second", "first_group", "second_group").order_by("pk"):
        lines.append(f"- {synergy_text(row)}")
    seasonal = [row async for row in _own_affinities(ball).filter(season=season)]
    for row in seasonal:
        if _overruled(row, seasonal):
            continue
        what = f"**{row.item.country}**" if row.item_id else f"any of **{row.item_group}**"  # pyright: ignore[reportOptionalMemberAccess]
        weakens = ", taken away from it" if row.percent < 0 else ""
        lines.append(f"- Holding {what}: **{row.percent}%** of the item's stats this season{weakens}.")
    resisting = EquipResistance.objects.filter(character_id=ball.pk, season=season).select_related(*RESISTANCE_SIDES)
    async for row in resisting.order_by("multiplier", "pk"):
        worn, against = resistance_sides(row)
        lines.append(f"- This season, {worn}: takes **x{number(row.multiplier)}** damage from {against}.")
    striking = EquipResistance.objects.filter(
        Q(against_character_group_id__in=mine) | Q(against_character_id=ball.pk), season=season
    )
    async for row in striking.select_related("character", *RESISTANCE_SIDES).order_by("-multiplier", "pk"):
        if row.multiplier == 1:
            continue
        worn, _ = resistance_sides(row)
        target = f"**{row.character.country}**" if row.character_id else "anybody"  # pyright: ignore[reportOptionalMemberAccess]
        worn = "" if worn == "whatever it holds" else f" {worn}"
        # what it takes on this character's side: being of a group, wielding something, or both
        needs = [f"as one of the **{row.against_character_group}**"] if row.against_character_group_id else []
        if row.against_item_id:
            needs.append(f"holding **{row.against_item.country}**")  # pyright: ignore[reportOptionalMemberAccess]
        elif row.against_group_id:
            needs.append(f"holding any of **{row.against_group}**")
        opening = f"This season, {', '.join(needs)}" if needs else "This season"
        lines.append(f"- {opening}: deals **x{number(row.multiplier)}** damage to {target}{worn}.")
    group_rows = BattleSeasonGroupBonus.objects.filter(season=season).select_related("group")
    async for row in group_rows.order_by("pk"):
        if not row.bonus:
            continue
        if row.group_id in mine:
            lines.append(f"- As one of the **{row.group}**: {flat(row.bonus)}.")
        # true of any character: the bonus of a group of items goes to whoever holds one of them
        if group_holds(row.group_id, battle_settings)[1]:
            held.append(
                f"- Holding an item of **{row.group}**: the item counts {flat(row.bonus)} more, which it "
                "gets at the percent it holds that item at."
            )
    lines += held
    special_rows = BattleSeasonSpecialBonus.objects.filter(season=season).select_related("special")
    async for row in special_rows.order_by("-bonus", "pk"):
        if not row.bonus or row.special.hidden:
            continue
        lines.append(f"- A card of this character wearing {special_name(row.special)}: {flat(row.bonus)} more.")
        if share := special_share(row.bonus, battle_settings.item_special_percent):
            lines.append(
                f"- Holding an item wearing {special_name(row.special)}: the item counts {flat(share)} more, "
                "which it gets at the percent it holds that item at."
            )
    touching = (
        Q(attacker_id=ball.pk) | Q(defender_id=ball.pk) | Q(attacker_group_id__in=mine) | Q(defender_group_id__in=mine)
    )
    matchups = BattleSeasonMatchup.objects.filter(touching, season=season).select_related(
        "attacker", "attacker_group", "defender", "defender_group"
    )
    async for row in matchups.order_by("pk"):
        if row.damage_multiplier == 1:
            continue
        attacking = row.attacker_id == ball.pk or row.attacker_group_id in mine
        defending = row.defender_id == ball.pk or row.defender_group_id in mine
        if attacking:
            who = side(row.defender, row.defender_group)
            verb = "Hits" if row.damage_multiplier > 1 else "Holds back against"
            tail = " harder" if row.damage_multiplier > 1 else ""
            lines.append(f"- {verb} {who}{tail}: **x{number(row.damage_multiplier)}** damage.")
        if defending:
            who = side(row.attacker, row.attacker_group, start=True)
            verb = "hits it harder" if row.damage_multiplier > 1 else "holds back against it"
            lines.append(f"- {who} {verb}: **x{number(row.damage_multiplier)}** damage.")
    if not lines:
        lines.append("Nothing in this season touches this character.")
    closing = "-# On top of everything above, for battles started while the season runs."
    return clip(lines, FIELD_LIMIT - len(closing) - 1) + "\n" + closing


async def character_embed(bot: "BallsDexBot", ball: Ball, battle_settings: BattleSettings) -> discord.Embed:
    """Everything a character brings to a battle, on one card."""
    emoji = bot.get_emoji(ball.emoji_id)
    buff = await Buff.objects.filter(ball_id=ball.pk).afirst()
    embed = discord.Embed(
        title=f"{emoji} {ball.country}" if emoji else ball.country,
        description="What this character gets in a battle, whoever plays it.",
        color=settings.embed_colour,
    )
    embed.add_field(name="Rarity", value=_rarity_field(ball, battle_settings), inline=False)
    embed.add_field(name="Attack and health", value=_stats_field(ball, buff, battle_settings), inline=False)
    embed.add_field(
        name=f"Capacity: {ball.capacity_name or 'Capacity'}"[:256],
        value=_capacity_field(buff, battle_settings),
        inline=False,
    )
    embed.add_field(name="Equipment", value=await _equipment_field(ball, battle_settings), inline=False)
    resistances = await _passive_lines(ball, battle_settings) + await _resistance_lines(ball, battle_settings)
    if resistances:
        embed.add_field(name="What its equipment changes", value=clip(resistances), inline=False)
    embed.add_field(name="Matchups", value=await _matchup_field(ball), inline=False)
    specials = await _special_lines(buff, battle_settings)
    if specials:
        intro = "A card of this character wearing a special gets, on its attack and its health:"
        note = item_special_note(battle_settings) if await permanent_special_lines() else ""
        value = clip([intro, *specials], FIELD_LIMIT - len(note) - 1) + (f"\n{note}" if note else "")
        embed.add_field(name="Special cards", value=value, inline=False)

    season = await BattleSeason.arunning()
    if season is not None:
        field = await _season_field(ball, season, battle_settings)
        embed.add_field(name=f"Season: {season.name}"[:256], value=field, inline=False)
        embed.set_footer(text="/battle info with no character tells about the season.")
    else:
        embed.set_footer(text="No battle season is running right now.")
    return embed


# -- the season -------------------------------------------------------------------------------------------


def group_bonus_line(group: BallGroup, bonus: int, battle_settings: BattleSettings) -> str:
    """A season's bonus for a group, said of what the group holds: its characters, its items, or both."""
    characters, items = group_holds(group.pk, battle_settings)
    if items and characters:
        return f"- Everything in **{group}**, characters and items: {flat(bonus)}."
    if items:
        return f"- Every item of **{group}**: {flat(bonus)}, for whoever holds it."
    return f"- Every character of **{group}**: {flat(bonus)}."


async def season_extras(season: BattleSeason, battle_settings: BattleSettings) -> list[str]:
    """The rest of what a season changes: single treasures, dodge, synergies, abilities, who may fight."""
    blocks: list[str] = []
    if season.allowed_group_id and season.allowed_group_id in groups:
        blocks.insert(
            0,
            "**Who can fight**\n- Only the characters of "
            f"**{groups[season.allowed_group_id].name}** can be put in a deck this season.",
        )
    rows = BattleSeasonBallBonus.objects.filter(season=season).select_related("ball")
    rows = rows.order_by("-bonus", "pk")
    lines = [f"- **{row.ball.country}**: {flat(row.bonus)}." async for row in rows if row.bonus]
    if lines:
        blocks.append("**Treasures**\n" + "\n".join(lines))
    dodges = BattleSeasonDodge.objects.filter(season=season).select_related("ball", "group", "equipped_item")
    lines = [
        f"- {side(row.ball, row.group, start=True)}"
        + (f", holding **{row.equipped_item.country}**" if row.equipped_item_id else "")  # pyright: ignore[reportOptionalMemberAccess]
        + f": **+{row.chance}%** chance to dodge."
        async for row in dodges.order_by("-chance", "pk")
    ]
    if lines:
        blocks.append("**Dodge**\n" + "\n".join(lines))
    synergies = BattleSeasonSynergy.objects.filter(season=season).select_related(
        "first", "second", "first_group", "second_group"
    )
    lines = [f"- {synergy_text(row)}" async for row in synergies.order_by("pk")]
    if lines:
        blocks.append("**Synergies**\n" + "\n".join(lines))
    season_abilities = BattleSeasonAbility.objects.filter(season=season).select_related("ball")
    lines = []
    async for row in season_abilities.order_by("ball__country"):
        told = capacity_text(row.effect, row.value, battle_settings, row.turns, row.chance, row.slots)
        named = f" (**{row.name}**)" if row.name else ""
        lines.append(f"- **{row.ball.country}**{named}: {told}.")
    if lines:
        blocks.append("**Abilities this season**\n" + "\n".join(lines))
    affinities = await EquipAffinity.objects.filter(season=season).acount()
    resistances = await EquipResistance.objects.filter(season=season).acount()
    if affinities or resistances:
        blocks.append(
            "**Equipment**\n- Some items are held better or resisted differently this season: "
            "`/battle info character:` says which for a character."
        )
    return blocks


async def season_modifiers(season: BattleSeason, battle_settings: BattleSettings) -> str:
    """What a season changes, in plain words: the text of the last page of `/battle info`."""
    blocks: list[str] = []
    special_rows = BattleSeasonSpecialBonus.objects.filter(season=season).select_related("special")
    lines = [
        f"- {special_name(row.special)} cards: {flat(row.bonus)}, on top of what that special gives all year."
        async for row in special_rows.order_by("-bonus", "pk")
        if row.bonus
    ]
    if lines:
        if note := item_special_note(battle_settings):
            lines.append(note)
        blocks.append("**Special cards**\n" + "\n".join(lines))
    group_rows = BattleSeasonGroupBonus.objects.filter(season=season).select_related("group")
    boosted = [row async for row in group_rows.order_by("-bonus", "pk") if row.bonus]
    lines = [group_bonus_line(row.group, row.bonus, battle_settings) for row in boosted]
    if any(group_holds(row.group_id, battle_settings)[1] for row in boosted):
        lines.append(
            "-# An item's bonus is added to its own stats: whoever holds it gets it at the percent they "
            "hold that item at."
        )
    if lines:
        blocks.append("**Groups**\n" + "\n".join(lines))
    matchups = BattleSeasonMatchup.objects.filter(season=season).select_related(
        "attacker", "attacker_group", "defender", "defender_group"
    )
    lines = [
        "- "
        + matchup_line(
            side(row.attacker, row.attacker_group, start=True),
            side(row.defender, row.defender_group),
            row.damage_multiplier,
        )
        async for row in matchups.order_by("pk")
        if row.damage_multiplier != 1
    ]
    if lines:
        blocks.append("**Matchups**\n" + "\n".join(lines))
    blocks += await season_extras(season, battle_settings)

    if not blocks:
        return "This season changes nothing in the fights themselves: battles are played by the usual rules."
    closing = (
        "-# All of it comes on top of the usual rules. A battle keeps the season it started in until it is over.\n"
        "-# `/battle info character:` shows what touches one character."
    )
    return clip("\n\n".join(blocks).split("\n"), PAGE_LIMIT - len(closing)) + "\n" + closing


async def season_prizes(bot: "BallsDexBot", season: BattleSeason) -> str:
    """What the top of the season's leaderboard is given at its end. Empty when nothing is."""
    event_pass = await sync_to_async(lambda: season.event_pass)()
    currency = settings.currency_display_plural(bot)
    rows = BattleSeasonReward.objects.filter(season=season).select_related("ball", "special")
    lines = [f"- **{row.places}**: {told}" async for row in rows if (told := reward_text(row, event_pass, currency))]
    if not lines:
        return ""
    closing = "-# Given when the season ends, to the top of `/battle leaderboard`."
    return clip(lines, PAGE_LIMIT - len(closing)) + "\n" + closing


async def season_view(
    bot: "BallsDexBot", season: BattleSeason, author_id: int, battle_settings: BattleSettings
) -> LayoutView:
    """The season's card: its name, dates and banner, then its pages, the modifiers and the rewards."""
    header = f"# {season.name}"
    if season.description:
        header += f"\n{season.description[:1000]}"
    header += (
        f"\n-# From {discord.utils.format_dt(season.starts_at, 'D')} to "
        f"{discord.utils.format_dt(season.ends_at, 'D')} · ends {discord.utils.format_dt(season.ends_at, 'R')}"
    )
    view = LayoutView()
    view.restrict_author(author_id)
    container = Container(TextDisplay(header))
    if url := media_url(season.image):
        container.add_item(MediaGallery(discord.MediaGalleryItem(url)))
    container.add_item(Separator())
    view.add_item(container)

    pages: list[list[discord.ui.Item]] = []
    async for page in season.pages.all():
        items: list[discord.ui.Item] = [TextDisplay(f"## {page.title}\n{page.text[:PAGE_LIMIT]}")]
        if url := media_url(page.image):
            items.append(MediaGallery(discord.MediaGalleryItem(url)))
        pages.append(items)
    changes = await season_modifiers(season, battle_settings)
    pages.append([TextDisplay(f"## What this season changes\n{changes}")])
    if prizes := await season_prizes(bot, season):
        pages.append([TextDisplay(f"## Season rewards\n{prizes}")])

    # the separator is the last thing every page keeps: the formatter clears whatever comes after it
    menu = Menu(bot, view, ListSource(pages), ItemFormatter(container, len(container.children) - 1))
    await menu.init()
    return view


async def permanent_special_lines() -> list[str]:
    rows = BattleSpecialBonus.objects.select_related("special").order_by("-bonus", "pk")
    return [
        f"- {special_name(row.special)} cards: {flat(row.bonus)}."
        async for row in rows
        if row.bonus and not row.special.hidden
    ]


async def general_rules(battle_settings: BattleSettings) -> list[str]:
    """The rules every battle is played by, with the figures of the settings as they are now."""
    s = battle_settings
    bounds = sorted(s.tier_bounds or DEFAULT_TIER_BOUNDS)
    bands = ", ".join(band_label(index, bounds) for index in range(len(bounds) + 1))
    lines = [
        f"- Health counts **x{number(s.health_multiplier)}** in a battle, what a character holds included.",
        f"- A hit deals **{percent(s.attack_variance_min)} to {percent(s.attack_variance_max)}** of the attack, "
        f"and is dodged {percent(s.dodge_chance)} of the time.",
        f"- 🎲 Crit Gamble: {percent(s.crit_chance)} of the time **x{number(s.crit_multiplier)}**, otherwise "
        f"x{number(s.crit_fail_multiplier)}.",
        f"- ❤ Heal: {number(s.heal_percent_min)}% to {number(s.heal_percent_max)}% of max health, "
        f"{uses(s.heal_uses_per_battle)} per character.",
        f"- Capacity: {uses(s.capacity_uses_per_battle)} per character, a special attack at "
        f"x{number(s.default_capacity_multiplier)} unless the character has an effect of its own.",
        f"- Rarity bands: {bands}. A hit on the same band counts x{number(s.tier_same_multiplier)}, on a more "
        f"common band x{number(s.tier_enemy_1_lower_multiplier)} to x{number(s.tier_enemy_2plus_lower_multiplier)}, "
        f"on a rarer one x{number(s.tier_enemy_1_higher_multiplier)} to "
        f"x{number(s.tier_enemy_2plus_higher_multiplier)}.",
        f"- Equipment: one weapon and one devil fruit each. A character gets {s.default_equip_percent}% of an "
        "item's stats, more when the item is theirs or of a kind they master, less when they cannot use it"
        + (f"; both together add +{s.full_set_bonus_percent}%." if s.full_set_bonus_percent else "."),
    ]
    rivalries = await Matchup.objects.acount()
    bonds = await GroupMatchup.objects.acount()
    if rivalries or bonds:
        lines.append(
            f"- Who fights whom: {rivalries} rivalries and {bonds} group bonds change the damage between "
            "the characters they name."
        )
    lines.append(f"- A turn lasts {s.turn_timeout_seconds} seconds, after which it is played as a plain attack.")
    return lines


async def no_season_view(battle_settings: BattleSettings) -> LayoutView:
    """What `/battle info` shows between two seasons: that none is running, and what always applies."""
    intro = "# Battles\nNo battle season is running right now: battles are played by the usual rules."
    upcoming = (
        await BattleSeason.objects.filter(enabled=True, starts_at__gt=timezone.now()).order_by("starts_at").afirst()
    )
    if upcoming is not None:
        intro += f"\n-# Next: **{upcoming.name}**, starting {discord.utils.format_dt(upcoming.starts_at, 'R')}."
    specials = await permanent_special_lines()
    special_text = "## Special cards\n" + (
        clip(specials, 1500) if specials else "No special gives a bonus in battle right now."
    )
    if specials and (note := item_special_note(battle_settings)):
        special_text += f"\n{note}"
    rules = "## The rules\n" + "\n".join(await general_rules(battle_settings))
    rules += "\n-# `/battle info character:` shows what one character gets."
    view = LayoutView()
    view.add_item(Container(TextDisplay(intro), Separator(), TextDisplay(special_text), TextDisplay(rules)))
    return view
