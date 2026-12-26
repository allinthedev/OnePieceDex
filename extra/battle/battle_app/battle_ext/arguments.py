"""
The treasure arguments of the battle commands, each narrowed to what its command can take.

Left as they were, every one of them listed the whole collection of the player: `/battle equip` offered
ships to equip and characters that were not in the deck, and the right card had to be found by typing its
name. Only the list offered while typing changes here. What is picked, or typed by hand, is read and
checked by the commands exactly as before, so a card that has no business there still gets the command's
own explanation rather than a "not found".
"""

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from django.db.models import Q
from django.db.models.expressions import RawSQL
from django.db.models.functions import Lower

from ballsdex.core.utils.transformers import BallInstanceTransformer
from bd_models.models import BallInstance, groups, special_filter, specials

from ..models import BattlePreset, BattleSeason, BattleSession, BattleSessionStatus, BattleSettings, role_group_ids
from . import battle_rules, presets

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot

# Discord takes 25 choices at most, each of 100 characters at most
MAX_CHOICES = 25
MAX_LABEL = 100


async def cached_settings(interaction: discord.Interaction["BallsDexBot"]) -> BattleSettings:
    cog = interaction.client.get_cog("Battle")
    # the cog's own copy is enough to know which group plays which part, and costs no query
    return await cog.get_settings(refresh=False) if cog else await BattleSettings.aload()  # type: ignore


async def plan_rules(user_id: int) -> dict:
    """The rules of the battle this player is putting a deck together for. Empty when there is none."""
    state = (
        await BattleSession.objects.filter(
            Q(player1__discord_id=user_id) | Q(player2__discord_id=user_id), status=BattleSessionStatus.PROPOSED
        )
        .values_list("state", flat=True)
        .afirst()
    )
    return battle_rules.of(state) if state else {}


class RoleTransformer(BallInstanceTransformer):
    """
    Lists the treasures of the player that play one of `roles` in a battle, the rarest first. Being in the
    group of the role is the only condition: a treasure that never spawns is listed like any other.

    With `for_deck`, the list is for something about to go into a deck, and also leaves out what the rules
    of the player's battle plan forbid. The arguments of `/battle preset save` are not: a preset belongs to
    no battle, and saving one while a plan with rules is open must still offer the whole collection.
    """

    roles: tuple[str, ...] = ()

    def __init__(self, for_deck: bool = False, **filters):
        super().__init__(**filters)
        self.for_deck = for_deck

    async def get_options(
        self, interaction: discord.Interaction["BallsDexBot"], value: str
    ) -> list[app_commands.Choice[int]]:
        battle_settings = await cached_settings(interaction)
        wanted: set[int] = set()
        for role, group_id in role_group_ids(battle_settings).items():
            group = groups.get(group_id) if group_id else None
            if role in self.roles and group is not None:
                wanted |= group._ball_ids

        queryset = (
            self.get_queryset()
            .filter(player__discord_id=interaction.user.id, ball_id__in=wanted)
            .select_related("ball")
        )
        if (special := getattr(interaction.namespace, "special", None)) and str(special).isdigit():
            # the special picked next to it, as the other card arguments of the bot read it
            picked = specials.get(int(special))
            queryset = queryset.filter(special_filter(picked) if picked is not None else Q(special_id=int(special)))
        if self.for_deck:
            # nothing to narrow without a plan, or with a plan that has no rules: the filters are empty
            queryset = queryset.filter(**battle_rules.lookups(await plan_rules(interaction.user.id)))
            if "character" in self.roles:
                # a season played with one group of characters lists no other; `/battle add` says why
                # for one typed by hand
                season = await BattleSeason.arunning()
                allowed = groups.get(season.allowed_group_id) if season and season.allowed_group_id else None
                if allowed is not None:
                    queryset = queryset.filter(ball_id__in=allowed._ball_ids)
        if value.startswith("="):
            queryset = queryset.filter(ball__country__iexact=value[1:])
        else:
            # the same search as everywhere else in the bot: the card's id, its name and its other names.
            # With one difference: the dots go from both sides. Elsewhere they are dropped from what is
            # typed only, so "Monkey D. Luffy" typed in full finds nobody
            queryset = queryset.annotate(
                searchable=RawSQL(
                    "REPLACE(to_hex(ballinstance.id) || ' ' || ball.country || ' ' || "
                    "COALESCE(ball.catch_names, '') || ' ' || "
                    "COALESCE(ball.translations, ''), '.', '')",
                    (),
                )
            ).filter(searchable__icontains=value.replace(".", ""))
        queryset = queryset.order_by("ball__rarity", "-attack_bonus", "pk")[:MAX_CHOICES]
        return [  # pyright: ignore[reportReturnType]
            app_commands.Choice(name=card.description(bot=interaction.client), value=f"{card.pk:X}")
            async for card in queryset
        ]


class CharacterTransformer(RoleTransformer):
    roles = ("character",)


class ItemTransformer(RoleTransformer):
    roles = ("weapon", "fruit")


class WeaponTransformer(RoleTransformer):
    roles = ("weapon",)


class FruitTransformer(RoleTransformer):
    roles = ("fruit",)


class DeckTransformer(BallInstanceTransformer):
    """
    Lists what the deck the player is putting together holds: its characters, or with `worn` what those
    characters have been handed. Read from the battle itself, so the list is the deck and nothing else.
    """

    worn: bool = False

    async def get_options(
        self, interaction: discord.Interaction["BallsDexBot"], value: str
    ) -> list[app_commands.Choice[int]]:
        user_id = interaction.user.id
        session = (
            await BattleSession.objects.select_related("player1", "player2")
            .filter(
                Q(player1__discord_id=user_id) | Q(player2__discord_id=user_id), status=BattleSessionStatus.PROPOSED
            )
            .afirst()
        )
        if session is None:
            return []
        side = "p1" if session.player1.discord_id == user_id else "p2"
        needle = value.casefold().strip()
        choices: list[app_commands.Choice] = []
        for ball in session.state.get(f"{side}_balls", []):
            equipment = ball.get("equipment") or []
            if self.worn:
                listed = [
                    (entry["instance_id"], f"{entry['name']} — held by {ball['name']} ({entry['percent']}%)")
                    for entry in equipment
                ]
            else:
                label = f"{ball['name']} — {ball['attack']} ATK / {ball['max_health']} HP"
                if equipment:
                    label += " — holds " + ", ".join(entry["name"] for entry in equipment)
                listed = [(ball["instance_id"], label)]
            for instance_id, label in listed:
                if needle in label.casefold() or needle == f"{instance_id:x}":
                    choices.append(app_commands.Choice(name=label[:MAX_LABEL], value=f"{instance_id:X}"))
        return choices[:MAX_CHOICES]


class DeckCharacterTransformer(DeckTransformer):
    worn = False


class DeckItemTransformer(DeckTransformer):
    worn = True


class PresetTransformer(app_commands.Transformer):
    """
    Lists the presets of the player: the name of each, its character and what it holds, or what is wrong
    with it when one of its cards can no longer be used.

    The value handed to the command is the name itself, so a name typed by hand past the list works the
    same; whether there is such a preset is for the command to say, in its own words.
    """

    async def autocomplete(  # type: ignore[override]
        self, interaction: discord.Interaction["BallsDexBot"], value: str
    ) -> list[app_commands.Choice[str]]:
        battle_settings = await cached_settings(interaction)
        # only ever the presets of whoever is typing: a preset is nobody else's to see
        rows = BattlePreset.objects.filter(player__discord_id=interaction.user.id).order_by(Lower("name"), "pk")
        needle = value.casefold().strip()
        choices: list[app_commands.Choice[str]] = []
        for loaded in await presets.load([row async for row in rows], battle_settings):
            label = loaded.label()
            if needle in label.casefold():
                choices.append(app_commands.Choice(name=label[:MAX_LABEL], value=loaded.preset.name))
        return choices[:MAX_CHOICES]

    async def transform(self, interaction: discord.Interaction["BallsDexBot"], value: str) -> str:
        return presets.clean_name(value)


# the two that put something into a deck (`/battle add`, `/battle equip`) follow the rules of the plan
CharacterTransform = app_commands.Transform[BallInstance, CharacterTransformer(for_deck=True)]
ItemTransform = app_commands.Transform[BallInstance, ItemTransformer(for_deck=True)]
# the character of `/battle preset save`: the same list, whatever battle is being set up
SavedCharacterTransform = app_commands.Transform[BallInstance, CharacterTransformer()]
DeckCharacterTransform = app_commands.Transform[BallInstance, DeckCharacterTransformer]
DeckItemTransform = app_commands.Transform[BallInstance, DeckItemTransformer]
WeaponTransform = app_commands.Transform[BallInstance, WeaponTransformer]
FruitTransform = app_commands.Transform[BallInstance, FruitTransformer]
PresetTransform = app_commands.Transform[str, PresetTransformer]
