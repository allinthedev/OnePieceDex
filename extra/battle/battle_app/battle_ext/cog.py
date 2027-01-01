import asyncio
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, AsyncIterator, Optional

import discord
from currency_app import battle_coins
from currency_app.models import BattleWallet, BattleWalletEntry
from discord import app_commands
from discord.ext import commands
from discord.ui import Container, Section, Separator, TextDisplay, Thumbnail
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone

from ballsdex.core.discord import LayoutView, View
from ballsdex.core.game_events import Event, EventContext, bus
from ballsdex.core.utils.menus import ChunkedListSource, ItemFormatter, Menu
from ballsdex.core.utils.short_numbers import ShortAmount
from ballsdex.core.utils.transformers import SpecialEnabledTransform
from bd_models.models import BallInstance, Player
from bd_models.models import balls as dex_balls
from settings.models import settings

from .. import abilities
from ..models import (
    BattleItem,
    BattlePreset,
    BattleRecord,
    BattleSeason,
    BattleSession,
    BattleSessionStatus,
    BattleSettings,
    BattleSpecialBonus,
    Buff,
    EquipAffinity,
    EquipPassive,
    EquipPassiveEffect,
    EquipResistance,
    GroupMatchup,
    Matchup,
    PlayerBattleItem,
    group_ids_of,
    group_sizes,
    role_of,
)
from . import battle_rules, presets, seasons, sessions, standings, tournaments
from . import info as battle_info
from .arguments import (
    CharacterTransform,
    DeckCharacterTransform,
    DeckItemTransform,
    FruitTransform,
    ItemTransform,
    PresetTransform,
    SavedCharacterTransform,
    WeaponTransform,
)
from .engine import (
    BattleAction,
    BattleBall,
    end_of_turn,
    hp_bar,
    passive_recover,
    passive_suppress,
    release,
    resolve_action,
    shut_off,
    skips_turn,
    status_icons,
    worn,
)
from .info import DexCharacterTransform
from .loadout import (
    ROLE_CHARACTER,
    SLOTS,
    AffinityRule,
    PassiveRule,
    ResistanceRule,
    affinity_percent,
    apply_equipment,
    contribution,
    equipment_line,
    has_full_set,
    passive_of,
    relation_multiplier,
    resistance_multiplier,
    special_share,
)

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot

log = logging.getLogger("ballsdex.packages.battle")

MAX_LOG_LINES = 5
# the most characters a deck can be asked to hold with /battle start, unless the default set in the panel
# is higher still. A battle is played one character at a time: past this it never ends
MAX_DECK_SIZE = 10
# what a click is told when its battle is finished or was called off
BATTLE_OVER = "This battle is over."
# the movements /battle coins lists: an embed field holds 1024 characters
COIN_MOVEMENTS = 6
# the two rankings /battle leaderboard can show
LEADERBOARD_SEASON = "season"
LEADERBOARD_ALL_TIME = "all"
ITEM_ACTION_FOR_EFFECT = {
    "extra_heal": BattleAction.HEAL,
    "attack_boost": BattleAction.ATTACK,
    "guaranteed_crit": BattleAction.CRIT,
    # the ones that leave a status: using them is an attack, with the status put on first
    **{effect: BattleAction.ATTACK for effect in abilities.ITEM_STATUSES},
}


async def special_bonus(countryball: BallInstance) -> int:
    """
    The flat attack and health a card gets all year for the special it wears, from the table of the panel.
    A character gets all of it, an item only a share (`BattleSettings.item_special_percent`).

    One row per special, whatever its emoji or its name: a special without a row is worth nothing. A
    season can add to this for as long as it runs, see `seasons.stat_bonus`.
    """
    if countryball.special_id is None:
        return 0
    row = BattleSpecialBonus.objects.filter(special_id=countryball.special_id)
    return await row.values_list("bonus", flat=True).afirst() or 0


async def serialize_ball(
    countryball: BallInstance, owner_id: int, bot: "BallsDexBot", battle_settings: BattleSettings
) -> BattleBall:
    buff = await Buff.aget_buff(countryball)
    ball = countryball.countryball
    emoji = bot.get_emoji(ball.emoji_id)
    bonus = await special_bonus(countryball)
    # what the season running now adds, so that the Battle Plan shows the figures the fight will be played
    # with. It is kept apart and settled again when the fight begins: the season may have changed by then
    season_bonus = seasons.stat_bonus(await seasons.running_snapshot(), ball.pk, countryball.special_id)
    season_health = round(season_bonus * battle_settings.health_multiplier)
    # multiplied here, once, with everything the card brings: attack and health are about the same number
    # on every treasure, and without this a hit takes most of an equal opponent's health
    health = round((countryball.health + (buff.health if buff else 0) + bonus) * battle_settings.health_multiplier)
    health += season_health
    attack = countryball.attack + (buff.attack if buff else 0) + bonus + season_bonus
    return BattleBall(
        instance_id=countryball.pk,
        ball_id=ball.pk,
        name=ball.country,
        owner_id=owner_id,
        health=health,
        max_health=health,
        attack=attack,
        # kept apart from the two above, which also carry whatever the fighter is given to wear
        base_attack=attack,
        base_health=health,
        rarity=ball.rarity,
        emoji=str(emoji) if emoji else "",
        capacity_name=ball.capacity_name or "",
        # the effect comes from the buff, never from ball.capacity_logic: that column holds the treasure's
        # frames, and reading it here is what used to make every Capacity a plain 1.5x attack
        capacity_effect=(buff.capacity_effect if buff else ""),
        capacity_value=(buff.capacity_value if buff else 0.0),
        capacity_turns=(buff.capacity_turns if buff else 0),
        capacity_chance=(buff.capacity_chance if buff else 100.0),
        capacity_slots=(buff.capacity_slots if buff else abilities.SUPPRESS_BOTH),
        capacity_message=(buff.capacity_message if buff else ""),
        special_id=countryball.special_id,
        season_bonus=season_bonus,
        season_health=season_health,
    )


def serialize_item(
    countryball: BallInstance,
    slot: str,
    percent: int,
    bot: "BallsDexBot",
    health_multiplier: float = 1.0,
    season_bonus: int = 0,
    special_bonus: int = 0,
    special_percent: int = 0,
) -> dict:
    """
    A weapon or a devil fruit as it sits on a fighter: its own stats, already worked out for this very card,
    and the share of them its bearer gets. Plain values only, so it goes into the battle state as it is.

    `season_bonus` is what the season running now gives the item (`seasons.item_bonus`), and `special_bonus`
    what the special it wears gives it all year, already cut down to the `special_percent` of the settings.
    Both go into the item's own stats, so its bearer gets them at the percent the item is held at.
    """
    ball = countryball.countryball
    emoji = bot.get_emoji(ball.emoji_id)
    season_health = round(season_bonus * health_multiplier)
    return {
        "slot": slot,
        "instance_id": countryball.pk,
        "ball_id": ball.pk,
        "name": ball.country,
        "emoji": str(emoji) if emoji else "",
        "attack": countryball.attack + special_bonus + season_bonus,
        # an item's health is multiplied like its bearer's own, or equipment would weigh on attack alone
        "health": round((countryball.health + special_bonus) * health_multiplier) + season_health,
        "percent": percent,
        # kept with the item so a resistance about "any blunt weapon" needs no lookup in the middle of a turn
        "group_ids": group_ids_of(ball.pk),
        # what the season gave, already inside the two stats above and kept apart like a fighter's: it is
        # settled again when the fight begins, the season may have changed by then (see `seasons.enter`)
        "season_bonus": season_bonus,
        "season_health": season_health,
        # what a season's bonus for its special is settled with when the fight begins
        "special_id": countryball.special_id,
        "special_percent": special_percent,
    }


def in_season(season_id: int | None) -> Q:
    """The rules that hold all year, and the ones of this season when there is one."""
    return Q(season__isnull=True) | Q(season_id=season_id) if season_id else Q(season__isnull=True)


async def equip_percent(
    character_ball_id: int, item_ball_id: int, battle_settings: BattleSettings, season_id: int | None = None
) -> int:
    """
    The share of this item's stats this character gets, from the affinity table: their own line for it,
    their line for its kind, the lines of a group they belong to, the line of its kind for anybody, or the
    default in the settings. A line of the season running wins over a year-round one as precise.
    """
    item_groups = group_ids_of(item_ball_id)
    character_groups = group_ids_of(character_ball_id)
    rows = (
        EquipAffinity.objects.filter(Q(character_id=character_ball_id) | Q(character__isnull=True))
        .filter(Q(character_group__isnull=True) | Q(character_group_id__in=character_groups))
        .filter(Q(item_id=item_ball_id) | Q(item_group_id__in=item_groups))
        .filter(in_season(season_id))
    )
    rules = [
        AffinityRule(
            percent=row.percent,
            character_id=row.character_id,
            item_id=row.item_id,
            group_id=row.item_group_id,
            pk=row.pk,
            seasonal=row.season_id is not None,
            character_group_id=row.character_group_id,
        )
        async for row in rows
    ]
    return affinity_percent(
        rules,
        character_ball_id,
        item_ball_id,
        item_groups,
        group_sizes(),
        battle_settings.default_equip_percent,
        character_groups,
    )


async def get_equipment_multiplier(
    attacker: BattleBall, defender: BattleBall, battle_settings: BattleSettings, season_id: int | None = None
) -> float:
    """
    What the defender's equipment does to this hit, given what the attacker wears or the group of characters
    the attacker belongs to. `Matchup` is the one about who the fighters are whatever they wear.

    Read at every hit from what each fighter wears that counts right now (`engine.worn`): an item a
    Suppress has shut off is not worn, on either side, for as long as it is.
    """
    rows = EquipResistance.objects.filter(Q(character_id=defender.ball_id) | Q(character__isnull=True)).filter(
        in_season(season_id)
    )
    rules = [
        ResistanceRule(
            multiplier=row.multiplier,
            character_id=row.character_id,
            equipped_item_id=row.equipped_item_id,
            against_item_id=row.against_item_id,
            against_group_id=row.against_group_id,
            pk=row.pk,
            seasonal=row.season_id is not None,
            equipped_group_id=row.equipped_group_id,
            against_character_group_id=row.against_character_group_id,
            against_character_id=row.against_character_id,
        )
        async for row in rows
    ]
    if not rules:
        return 1.0
    defended_with, attacked_with = worn(defender), worn(attacker)
    worn_groups = [group for entry in defended_with for group in entry.get("group_ids", [])]
    return resistance_multiplier(
        rules,
        defender.ball_id,
        [entry["ball_id"] for entry in defended_with],
        [(entry["ball_id"], entry.get("group_ids", [])) for entry in attacked_with],
        group_sizes(),
        floor=battle_settings.resistance_floor,
        ceiling=battle_settings.resistance_ceiling,
        attacker_group_ids=group_ids_of(attacker.ball_id),
        defender_equipped_group_ids=worn_groups,
        attacker_id=attacker.ball_id,
    )


async def get_passives(*fighters: BattleBall) -> list[PassiveRule]:
    """What the items of these fighters do by themselves, suppressed ones included: `item_passives` leaves those out."""
    item_ids = {entry["ball_id"] for fighter in fighters for entry in fighter.equipment}
    if not item_ids:
        return []
    return [
        PassiveRule(
            effect=row.effect,
            item_id=row.item_id,
            percent=row.percent,
            character_id=row.character_id,
            turns=row.turns,
            slots=row.slots,
            pk=row.pk,
        )
        async for row in EquipPassive.objects.filter(item_id__in=item_ids)
    ]


def item_passives(
    attacker: BattleBall, defender: BattleBall, damage: int, rules: list[PassiveRule], full_set_percent: int
) -> list[str]:
    """
    What the items of both fighters do by themselves once a hit has landed. Returns what to say about it.

    The attacker's goes first, and only what is worn right now counts: a Phoenix the Yami Yami has just shut
    off closes no wound.
    """

    def passive(fighter: BattleBall, effect: str) -> PassiveRule | None:
        return passive_of(rules, effect, fighter.ball_id, [entry["ball_id"] for entry in worn(fighter)])

    notes: list[str | None] = []
    if rule := passive(attacker, EquipPassiveEffect.SUPPRESS):
        notes.append(passive_suppress(attacker, defender, rule, full_set_percent))
    if rule := passive(defender, EquipPassiveEffect.RECOVER):
        notes.append(passive_recover(defender, damage, rule))
    return [note for note in notes if note]


def side_balls(state: dict, side: str) -> list[dict]:
    return state[f"{side}_balls"]


def current_ball(state: dict, side: str) -> Optional[dict]:
    return next((b for b in side_balls(state, side) if not b["dead"]), None)


def other_side(side: str) -> str:
    return "p2" if side == "p1" else "p1"


def unsuppressed(raw: dict) -> dict:
    """A fighter of a battle's state with what a Suppress took from it given back; itself when none did."""
    if "suppressed" not in (raw.get("effects") or {}):
        return raw
    fighter = BattleBall.from_dict(raw)
    release(fighter)
    return fighter.to_dict()


def total_power(balls: list[dict]) -> int:
    return sum(b["attack"] + b["max_health"] for b in balls)


async def get_matchup_multiplier(attacker_ball_id: int, defender_ball_id: int) -> float:
    """
    What who the two fighters are does to a hit: the line about this exact pair, or failing that the bond
    of a group they both belong to.
    """
    if attacker_ball_id == defender_ball_id:
        # a mirror match, the same character on both sides: a bond between crewmates says nothing about
        # somebody fighting their own double, and no pair can name it either
        return 1.0
    row = await Matchup.objects.filter(attacker_id=attacker_ball_id, defender_id=defender_ball_id).afirst()
    if row is not None:
        return row.damage_multiplier
    attacker_groups = group_ids_of(attacker_ball_id)
    defender_groups = group_ids_of(defender_ball_id)
    shared = set(attacker_groups) & set(defender_groups)
    if not shared:
        return 1.0
    bonds = [(bond.group_id, bond.damage_multiplier) async for bond in GroupMatchup.objects.filter(group_id__in=shared)]
    return relation_multiplier(None, bonds, attacker_groups, defender_groups, group_sizes())


def deck_lines(balls: list[dict], season: dict | None = None, planning: bool = False) -> str:
    """
    A deck as both players see it. With a season, a character whose synergy holds in this deck says so: the
    bonus is only counted as the fight begins, so while `planning` the health shown is still without it.
    """
    if not balls:
        return "Empty"
    deck = {b["ball_id"] for b in balls} if season else set()
    lines = []
    for b in balls:
        if b["dead"]:
            lines.append(f"~~{b['emoji']} {b['name']}~~ 💀")
        else:
            bar = hp_bar(b["health"], b["max_health"])
            icons = status_icons(b.get("effects"))
            lines.append(
                f"{b['emoji']} {b['name']} `{bar}` {b['health']}/{b['max_health']}" + (f" {icons}" if icons else "")
            )
            quiet = shut_off(BattleBall.from_dict(b)) if "suppressed" in (b.get("effects") or {}) else []
            held = equipment_line(b.get("equipment") or [], quiet)
            if held:
                lines.append(f"-# ┗ {held}")
            if season and (synergy := seasons.synergy_percent(season, b["ball_id"], deck)):
                lines.append(f"-# ┗ 🤝 Synergy **+{synergy}%**" + (" once the fight begins" if planning else ""))
    text = "\n".join(lines)
    # an embed field holds 1024 characters, and a big deck in full gear can get close
    return text if len(text) <= 1024 else text[:1020].rsplit("\n", 1)[0] + "\n…"


async def player_name(bot: "BallsDexBot", discord_id: int) -> str:
    user = bot.get_user(discord_id)
    if user is None:
        try:
            user = await bot.fetch_user(discord_id)
        except discord.HTTPException:
            return f"Player {discord_id}"
    return user.display_name


class BattleShopSelect(discord.ui.Select):
    def __init__(self, items: list[BattleItem]):
        options = [
            discord.SelectOption(
                label=f"{item.name} — {item.price} {settings.currency_plural}",
                description=(item.description or "")[:100],
                value=str(item.pk),
            )
            for item in items
        ]
        super().__init__(placeholder="Buy an item...", options=options)

    async def callback(self, interaction: discord.Interaction["BallsDexBot"]):
        item_id = int(self.values[0])
        player, _ = await Player.objects.aget_or_create(discord_id=interaction.user.id)
        try:
            item, quantity, balance = await sessions.abuy(player.pk, item_id)
        except sessions.ItemGone:
            await interaction.response.send_message("That item is no longer available.", ephemeral=True)
            return
        except ValueError:
            # the ledger's way of saying the purse is too light
            item = await BattleItem.objects.filter(pk=item_id).afirst()
            name = f"**{item.name}**" if item else "that"
            await interaction.response.send_message(
                f"You don't have enough {settings.currency_display_plural(interaction.client)} for {name}.",
                ephemeral=True,
            )
            return

        await interaction.response.edit_message(
            content=(
                f"Bought **{item.name}**! You now have **{quantity}**.\n"
                f"Balance: {balance} {settings.currency_display_plural(interaction.client)}"
            )
        )


class BattleShopView(View):
    def __init__(self, items: list[BattleItem]):
        super().__init__(timeout=120)
        if items:
            self.add_item(BattleShopSelect(items))


class BattleProposalView(View):
    def __init__(self, session_id: int, player1_id: int, player2_id: int):
        super().__init__(timeout=None)
        self.session_id = session_id
        self.player1_id = player1_id
        self.player2_id = player2_id

    async def interaction_check(self, interaction: discord.Interaction["BallsDexBot"]) -> bool:
        if not await super().interaction_check(interaction):
            return False
        if interaction.user.id not in (self.player1_id, self.player2_id):
            await interaction.response.send_message("You aren't a part of this battle.", ephemeral=True)
            return False
        return True

    @discord.ui.button(style=discord.ButtonStyle.success, emoji="✔", label="Ready")
    async def ready(self, interaction: discord.Interaction["BallsDexBot"], button: discord.ui.Button):
        cog: "Battle" = interaction.client.get_cog("Battle")  # type: ignore
        await cog.on_ready_click(interaction, self)

    @discord.ui.button(style=discord.ButtonStyle.danger, emoji="✖", label="Cancel")
    async def cancel(self, interaction: discord.Interaction["BallsDexBot"], button: discord.ui.Button):
        cog: "Battle" = interaction.client.get_cog("Battle")  # type: ignore
        await cog.on_cancel_click(interaction, self)

    @discord.ui.button(style=discord.ButtonStyle.secondary, emoji="🛒", label="Shop")
    async def shop(self, interaction: discord.Interaction["BallsDexBot"], button: discord.ui.Button):
        cog: "Battle" = interaction.client.get_cog("Battle")  # type: ignore
        await cog.open_shop(interaction)


class BattleTurnView(View):
    """
    The buttons of one turn of one battle.

    It remembers the turn it was made for. A click that arrives once that turn has been played, from these
    buttons or from an item menu opened under them, is turned away by the cog, whoever it comes from.

    It has no timeout of its own. discord.py pushes a view's timeout back on every click it accepts, so a
    player could hold their turn open for as long as they kept pressing Item: the cog keeps the clock.
    """

    def __init__(self, session_id: int, turn: int, active_user_id: int, other_user_id: int, capacity_label: str):
        super().__init__(timeout=None)
        self.session_id = session_id
        self.turn = turn
        self.active_user_id = active_user_id
        self.other_user_id = other_user_id
        self.capacity.label = capacity_label[:80] or "Capacity"

    async def interaction_check(self, interaction: discord.Interaction["BallsDexBot"]) -> bool:
        if not await super().interaction_check(interaction):
            return False
        # both players get through: whose turn it is is the cog's to say, on the state as it is once the
        # click is being dealt with, and the one kept waiting has to be able to forfeit
        if interaction.user.id not in (self.active_user_id, self.other_user_id):
            await interaction.response.send_message("You aren't a part of this battle.", ephemeral=True)
            return False
        return True

    @discord.ui.button(style=discord.ButtonStyle.primary, emoji="⚔", label="Attack")
    async def attack(self, interaction: discord.Interaction["BallsDexBot"], button: discord.ui.Button):
        cog: "Battle" = interaction.client.get_cog("Battle")  # type: ignore
        await cog.on_turn_action(interaction, self, BattleAction.ATTACK)

    @discord.ui.button(style=discord.ButtonStyle.success, emoji="❤", label="Heal")
    async def heal(self, interaction: discord.Interaction["BallsDexBot"], button: discord.ui.Button):
        cog: "Battle" = interaction.client.get_cog("Battle")  # type: ignore
        await cog.on_turn_action(interaction, self, BattleAction.HEAL)

    @discord.ui.button(style=discord.ButtonStyle.danger, emoji="🎲", label="Crit Gamble")
    async def crit(self, interaction: discord.Interaction["BallsDexBot"], button: discord.ui.Button):
        cog: "Battle" = interaction.client.get_cog("Battle")  # type: ignore
        await cog.on_turn_action(interaction, self, BattleAction.CRIT)

    @discord.ui.button(style=discord.ButtonStyle.secondary, label="Capacity")
    async def capacity(self, interaction: discord.Interaction["BallsDexBot"], button: discord.ui.Button):
        cog: "Battle" = interaction.client.get_cog("Battle")  # type: ignore
        await cog.on_turn_action(interaction, self, BattleAction.CAPACITY)

    @discord.ui.button(style=discord.ButtonStyle.secondary, emoji="🎒", label="Item")
    async def item(self, interaction: discord.Interaction["BallsDexBot"], button: discord.ui.Button):
        cog: "Battle" = interaction.client.get_cog("Battle")  # type: ignore
        await cog.on_item_click(interaction, self)

    @discord.ui.button(style=discord.ButtonStyle.danger, label="Forfeit", row=1)
    async def forfeit(self, interaction: discord.Interaction["BallsDexBot"], button: discord.ui.Button):
        cog: "Battle" = interaction.client.get_cog("Battle")  # type: ignore
        await cog.on_forfeit_click(interaction, self)


@dataclass
class LiveTurn:
    """The turn being played in one battle: its buttons, and the message they sit on."""

    view: BattleTurnView
    message: discord.Message | discord.PartialMessage


class Battle(commands.GroupCog):
    """
    Brawl with your treasures!
    """

    def __init__(self, bot: "BallsDexBot"):
        self.bot = bot
        self._settings: BattleSettings | None = None
        # One lock per battle. Whatever reads a battle's state and writes it back holds it, so two clicks
        # landing together are dealt with one after the other, the second on what the first left behind.
        self._locks: dict[int, asyncio.Lock] = {}
        # A player is checked for being free and then given a battle: two /battle start at the same moment
        # must not both get past the check.
        self._starting = asyncio.Lock()
        self._proposals: dict[int, BattleProposalView] = {}
        self._turns: dict[int, LiveTurn] = {}
        self._timers: dict[int, asyncio.Task] = {}

    async def cog_unload(self):
        for timer in self._timers.values():
            timer.cancel()
        self._timers.clear()

    async def get_settings(self, refresh: bool = True) -> BattleSettings:
        if not self._settings:
            self._settings = await BattleSettings.aload()
        if refresh:
            await self._settings.arefresh_from_db()
        return self._settings

    # -- What is kept in memory about a battle ------------------------------------------------

    def _lock(self, session_id: int) -> asyncio.Lock:
        return self._locks.setdefault(session_id, asyncio.Lock())

    @staticmethod
    async def _fetch(session_id: int) -> BattleSession | None:
        return await BattleSession.objects.select_related("player1", "player2").filter(pk=session_id).afirst()

    @staticmethod
    async def _save(session: BattleSession):
        # updated_at is named because Django only refreshes it when it is: it is what tells a battle being
        # played from one that was abandoned
        await session.asave(update_fields=("state", "updated_at"))

    def _forget(self, session_id: int):
        """Let go of a battle that is over: its buttons stop listening and its clock stops."""
        timer = self._timers.pop(session_id, None)
        # the clock is what ends a battle when it plays the last blow itself: it must not cancel itself
        # halfway through doing so
        if timer is not None and timer is not asyncio.current_task():
            timer.cancel()
        live = self._turns.pop(session_id, None)
        if live is not None:
            live.view.stop()
        proposal = self._proposals.pop(session_id, None)
        if proposal is not None:
            proposal.stop()
        self._locks.pop(session_id, None)

    async def resume_timers(self):
        """
        Give every battle being played its clock back, after a reload of the package.

        The boards posted before the reload still answer, but the clocks belonged to the cog that was
        unloaded: without this, a turn nobody plays would wait for ever.
        """
        battle_settings = await self.get_settings()
        async for session in BattleSession.objects.filter(status=BattleSessionStatus.ACTIVE):
            self._arm_timer(session.pk, session.state.get("turn", 0), battle_settings.turn_timeout_seconds)

    # -- Proposal phase -----------------------------------------------------------------

    @app_commands.command()
    async def start(
        self,
        interaction: discord.Interaction["BallsDexBot"],
        opponent: discord.Member,
        max_size: Optional[int] = None,
        wager: app_commands.Transform[int, ShortAmount()] = 0,
        min_rarity: Optional[app_commands.Range[int, 0]] = None,
        max_rarity: Optional[app_commands.Range[int, 0]] = None,
    ):
        """
        Start a new battle with a chosen user.

        Parameters
        ----------
        opponent: discord.Member
            The player you want to battle.
        max_size: int
            Optional. How many characters each deck can hold.
        wager: int
            Optional. Berries both players stake — winner takes all. Leave it out to play for nothing.
        min_rarity: int
            Optional rule. The RAREST rarity allowed, items included. 1 is the rarest: lower = rarer.
        max_rarity: int
            Optional rule. The MOST COMMON rarity allowed, items included. Higher = more common.
        """
        if opponent.bot or opponent.id == interaction.user.id:
            await interaction.response.send_message("You must pick another player.", ephemeral=True)
            return
        # the rules of the battle, set here once and for both players: see battle_rules
        rules = battle_rules.make(min_rarity, max_rarity)
        if contradiction := battle_rules.contradiction(rules):
            await interaction.response.send_message(contradiction, ephemeral=True)
            return

        battle_settings = await self.get_settings()
        deck_size = max_size or battle_settings.max_deck_size
        if deck_size < 1:
            await interaction.response.send_message(
                f"You must allow at least 1 {settings.collectible_name} in the deck!", ephemeral=True
            )
            return
        largest = max(MAX_DECK_SIZE, battle_settings.max_deck_size)
        if deck_size > largest:
            await interaction.response.send_message(f"A deck holds {largest} characters at most.", ephemeral=True)
            return

        player1, _ = await Player.objects.aget_or_create(discord_id=interaction.user.id)
        player2, _ = await Player.objects.aget_or_create(discord_id=opponent.id)
        if wager and not player1.can_afford(wager):
            await interaction.response.send_message(
                f"You don't have enough {settings.currency_display_plural(self.bot)} to stake **{wager}**.",
                ephemeral=True,
            )
            return

        session = None
        async with self._starting:
            refusal, closing = await self._in_the_way(player1, player2, opponent.mention)
            closed = []
            for old, text in closing:
                if await sessions.acancel(old.pk, only=(BattleSessionStatus.PROPOSED,)) is not None:
                    closed.append((old, text))
                elif refusal is None:
                    # it stopped being a plan between the check and now: started, or closed from elsewhere.
                    # Whether its players are free is no longer known, so nothing is opened on a guess
                    refusal = "A battle you were part of changed just now. Try again."
            if refusal is None:
                session = await BattleSession.objects.acreate(
                    channel_id=interaction.channel_id,
                    player1=player1,
                    player2=player2,
                    wager_amount=wager,
                    status=BattleSessionStatus.PROPOSED,
                    state={
                        "deck_size": deck_size,
                        # in the state rather than in a column: they follow the battle through a reload
                        # as they are, and a rule added later needs no migration
                        "rules": rules,
                        "p1_balls": [],
                        "p2_balls": [],
                        "p1_ready": False,
                        "p2_ready": False,
                    },
                )
        if session is None:
            await interaction.response.send_message(refusal, ephemeral=True)
        else:
            embed = self.proposal_embed(session, interaction.user.display_name, opponent.display_name)
            view = BattleProposalView(session.pk, interaction.user.id, opponent.id)
            self._proposals[session.pk] = view
            wager_text = f" for **{wager}** {settings.currency_display_plural(self.bot)}" if wager else ""
            await interaction.response.send_message(
                f"Hey {opponent.mention}, {interaction.user.mention} is proposing a battle{wager_text}!",
                embed=embed,
                view=view,
            )
            sent = await interaction.original_response()
            async with self._lock(session.pk):
                # read again: a deck command can have got in while the message was on its way
                session = await self._fetch(session.pk)
                if session is not None:
                    session.state["message_id"] = sent.id
                    await self._save(session)
        for old, text in closed:
            await self._strike_plan(old, text)

    async def open_tournament_plan(
        self, player1: Player, player2: Player, channel, deck_size: int, match_id: int
    ) -> tuple[BattleSession | None, list[int]]:
        """
        Open the plan of a tournament match where `channel` is, with no command behind it.

        Returns the plan, or None and the players who cannot be put in one: they are in a battle that has
        started, which is theirs to finish. A plan they had open and had not started is closed for them.
        """
        both = (player1.pk, player2.pk)
        closed: list[BattleSession] = []
        busy: list[int] = []
        session = None
        async with self._starting:
            open_sessions = BattleSession.objects.filter(
                Q(player1__in=both) | Q(player2__in=both), status__in=sessions.OPEN
            )
            async for old in open_sessions:
                mine = [pk for pk in both if pk in (old.player1_id, old.player2_id)]
                casual_plan = old.status == BattleSessionStatus.PROPOSED and not old.state.get("tournament_match")
                if casual_plan and await sessions.acancel(old.pk, only=(BattleSessionStatus.PROPOSED,)) is not None:
                    closed.append(old)
                else:
                    busy += mine
            if not busy:
                session = await BattleSession.objects.acreate(
                    channel_id=channel.id,
                    player1=player1,
                    player2=player2,
                    wager_amount=0,
                    status=BattleSessionStatus.PROPOSED,
                    state={
                        "deck_size": deck_size,
                        "rules": {},
                        "p1_balls": [],
                        "p2_balls": [],
                        "p1_ready": False,
                        "p2_ready": False,
                        "tournament_match": match_id,
                    },
                )
        for old in closed:
            await self._strike_plan(old, "Closed: a tournament match of one of its players is starting.")
        if session is None:
            return None, sorted(set(busy))
        name1 = await player_name(self.bot, player1.discord_id)
        name2 = await player_name(self.bot, player2.discord_id)
        view = BattleProposalView(session.pk, player1.discord_id, player2.discord_id)
        self._proposals[session.pk] = view
        sent = await channel.send(
            f"<@{player1.discord_id}> <@{player2.discord_id}> your match is open: build your deck with "
            "`/battle add` and press **Ready**.",
            embed=self.proposal_embed(session, name1, name2),
            view=view,
        )
        async with self._lock(session.pk):
            fresh = await self._fetch(session.pk)
            if fresh is not None:
                fresh.state["message_id"] = sent.id
                await self._save(fresh)
                session = fresh
        return session, []

    async def close_tournament_plan(self, session_id: int) -> None:
        """Close the plan of a tournament match nobody will play: its tournament has settled it."""
        await self._cancel_plan(session_id, by_tournament=True)

    async def _in_the_way(
        self, author: Player, opponent: Player, opponent_mention: str
    ) -> tuple[str | None, list[tuple[BattleSession, str]]]:
        """
        Why these two cannot open a battle right now, and the plans to close along the way.

        Two kinds of plan close by themselves. One nobody touched for half an hour: its players have left
        it. And one the author was only invited to and never took up: adding a character or pressing Ready
        is what accepts a battle, so somebody who has done neither is free to start one of their own, and
        doing so turns the invitation down. Without that, proposing a battle to somebody would lock them
        out of battles for as long as the proposal was left standing.
        """
        stale_before = timezone.now() - sessions.STALE_AFTER
        closing: list[tuple[BattleSession, str]] = []
        standing: list[BattleSession] = []
        open_sessions = BattleSession.objects.filter(
            Q(player1__in=(author, opponent)) | Q(player2__in=(author, opponent)), status__in=sessions.OPEN
        )
        async for session in open_sessions:
            state = session.state
            # the plan of a tournament match is nobody's to close: its tournament does, in its own time
            proposed = session.status == BattleSessionStatus.PROPOSED and not state.get("tournament_match")
            if proposed and session.updated_at < stale_before:
                closing.append((session, "This battle plan sat untouched for too long and was closed."))
            elif (
                proposed and session.player2_id == author.pk and not state.get("p2_balls") and not state.get("p2_ready")
            ):
                closing.append((session, "The invitation was turned down: this battle plan is closed."))
            else:
                standing.append(session)

        if any(author.pk in (session.player1_id, session.player2_id) for session in standing):
            refusal = "You're already in another battle right now."
        elif standing:
            refusal = f"{opponent_mention} is already in another battle right now."
        else:
            return None, closing
        # refused: nothing is turned down on the author's behalf, only what was abandoned goes
        return refusal, [(session, text) for session, text in closing if session.updated_at < stale_before]

    async def _strike_plan(self, session: BattleSession, text: str):
        """Show a plan that has been closed as closed, where it was posted."""
        self._forget(session.pk)
        message_id = session.state.get("message_id")
        channel = self.bot.get_channel(session.channel_id)
        if not message_id or channel is None:
            return
        embed = discord.Embed(title="Battle Plan", description=text, color=settings.embed_colour)
        try:
            message = await channel.fetch_message(message_id)  # type: ignore
            await message.edit(embed=embed, view=None)
        except discord.HTTPException:
            pass

    def proposal_embed(
        self, session: BattleSession, author_name: str, opponent_name: str, season: dict | None = None
    ) -> discord.Embed:
        state = session.state
        author_ready = "✅ " if state["p1_ready"] else ""
        opponent_ready = "✅ " if state["p2_ready"] else ""
        embed = discord.Embed(
            title="Battle Plan",
            description=(
                f"Add characters with `/battle add` (and `/battle remove`), up to **{state['deck_size']}** per "
                f"deck, then arm them with `/battle equip`: one weapon and one devil fruit each. "
                f"Click ✔ once ready — 🛒 opens the shop anytime."
            ),
            color=settings.embed_colour,
        )
        if session.wager_amount:
            embed.description += f"\n**Wager:** {session.wager_amount} {settings.currency_display_plural(self.bot)}"  # pyright: ignore[reportOperatorIssue]
        # shown for as long as the plan stands: pressing Ready is agreeing to them
        for rule in battle_rules.summary(battle_rules.of(state)):
            embed.description += f"\n**Rules:** {rule}"  # pyright: ignore[reportOperatorIssue]
        embed.add_field(
            name=f"{author_ready}{author_name}'s deck",
            value=deck_lines(state["p1_balls"], season, planning=True),
            inline=True,
        )
        embed.add_field(
            name=f"{opponent_ready}{opponent_name}'s deck",
            value=deck_lines(state["p2_balls"], season, planning=True),
            inline=True,
        )
        return embed

    async def get_active_session(self, interaction: discord.Interaction["BallsDexBot"]) -> BattleSession | None:
        """The battle `interaction.user` is currently a part of, if any — not scoped to a channel,
        since multiple battles can now run at once as long as they don't share a player."""
        return (
            await BattleSession.objects.select_related("player1", "player2")
            .filter(
                Q(player1__discord_id=interaction.user.id) | Q(player2__discord_id=interaction.user.id),
                status__in=sessions.OPEN,
            )
            .afirst()
        )

    @asynccontextmanager
    async def _building(
        self, interaction: discord.Interaction["BallsDexBot"]
    ) -> AsyncIterator[tuple[BattleSession, str] | None]:
        """
        The battle this player is still putting a deck together for and their side of it, held for the
        time of one change.

        A deck lives in the battle's state, which is read, changed and written back whole. Both players
        fill theirs at the same time, so each change is made under the battle's lock and on a state read
        once the lock is held: otherwise the second of two changes writes back a state that never saw the
        first, and a card is lost with both players told it was added.

        Answers the interaction itself and yields None when there is nothing to change.
        """
        found = await self.get_active_session(interaction)
        if not found or found.status != BattleSessionStatus.PROPOSED:
            await interaction.response.send_message("You don't have a battle being set up right now!", ephemeral=True)
            yield None
            return
        async with self._lock(found.pk):
            session = await self._fetch(found.pk)
            if not session or session.status != BattleSessionStatus.PROPOSED:
                await interaction.response.send_message(
                    "You don't have a battle being set up right now!", ephemeral=True
                )
                yield None
                return
            side = self._side_for(session, interaction.user.id)
            if side is None:
                await interaction.response.send_message("You aren't a part of this battle!", ephemeral=True)
                yield None
                return
            if session.state[f"{side}_ready"]:
                await interaction.response.send_message(
                    "You cannot change your deck, you're already ready.", ephemeral=True
                )
                yield None
                return
            yield session, side

    @staticmethod
    def _not_a_fighter(role: str | None) -> str:
        """What somebody is told who puts forward, as a character, a treasure that is not one."""
        if role in SLOTS:
            return (
                f"A {'devil fruit' if role == 'fruit' else role} does not fight on its own. Add a "
                "character with `/battle add`, then hand it over with `/battle equip`."
            )
        return "Only characters can fight: ships, crews and the like sit battles out for now."

    async def _add_character(
        self, state: dict, side: str, countryball: BallInstance, owner_id: int, battle_settings: BattleSettings
    ) -> tuple[bool, str]:
        """
        Put a character into a deck: whether it went in, and what to tell its player either way.

        The one way into a deck, for `/battle add` with a character and with a preset alike, so both are
        held to the same rules and answer in the same words. Only the state in memory is changed: saving it
        is left to the caller, who holds the battle's lock.
        """
        role = role_of(countryball.ball_id, battle_settings)
        if role != ROLE_CHARACTER:
            return False, self._not_a_fighter(role)
        if reason := battle_rules.refusal(battle_rules.of(state), countryball.countryball):  # pyright: ignore[reportArgumentType]
            return False, reason
        ball = countryball.countryball
        if reason := seasons.refusal(await seasons.running_snapshot(), ball.pk, ball.country):
            return False, reason

        balls = side_balls(state, side)
        if len(balls) >= state["deck_size"]:
            return False, f"You cannot add more than {state['deck_size']} {settings.plural_collectible_name}!"
        if any(b["instance_id"] == countryball.pk for b in balls):
            return False, f"You cannot add the same {settings.collectible_name} twice!"

        ball = await serialize_ball(countryball, owner_id, self.bot, battle_settings)
        balls.append(ball.to_dict())
        return True, f"Added `{countryball.description(short=True)}`!"

    async def _hand_over(
        self, state: dict, side: str, item: BallInstance, character_id: int, battle_settings: BattleSettings
    ) -> tuple[bool, str]:
        """
        Give a weapon or a devil fruit to a character of a deck: whether it was done, and what to tell.

        The one way an item gets onto a character, for `/battle equip` and for a preset alike. As above,
        only the state in memory is changed.
        """
        slot = role_of(item.ball_id, battle_settings)
        if slot not in SLOTS:
            return False, "Only a weapon or a devil fruit can be equipped."
        # the rules of a battle are about everything in a deck, what a character holds included
        if reason := battle_rules.refusal(battle_rules.of(state), item.countryball):  # pyright: ignore[reportArgumentType]
            return False, reason
        balls = side_balls(state, side)
        bearer = next((b for b in balls if b["instance_id"] == character_id), None)
        if bearer is None:
            return False, "That character is not in your deck: add them with `/battle add` first."
        for other in balls:
            if any(entry["instance_id"] == item.pk for entry in other.get("equipment") or []):
                where = "this character" if other is bearer else f"**{other['name']}**"
                return False, f"That one is already on {where}. Take it off with `/battle unequip` to move it."

        running = await seasons.running_snapshot()
        percent = await equip_percent(
            bearer["ball_id"], item.ball_id, battle_settings, running["id"] if running else None
        )
        # the season running now, as for a character entering the deck: the Battle Plan shows the figures
        # the fight will be played with
        season = running
        special_percent = battle_settings.item_special_percent
        season_bonus = seasons.item_bonus(season, item.ball_id, item.special_id, special_percent)
        item_special = special_share(await special_bonus(item), special_percent)
        entry = serialize_item(
            item,
            slot,
            percent,
            self.bot,
            battle_settings.health_multiplier,
            season_bonus,
            item_special,
            special_percent,
        )
        fighter = BattleBall.from_dict(bearer)
        replaced = next((old for old in fighter.equipment if old.get("slot") == slot), None)
        # one weapon and one fruit each: a second one of a kind takes the place of the first
        fighter.equipment = [old for old in fighter.equipment if old.get("slot") != slot] + [entry]
        apply_equipment(fighter, battle_settings.full_set_bonus_percent)
        state[f"{side}_balls"] = [fighter.to_dict() if b["instance_id"] == fighter.instance_id else b for b in balls]

        gained = (
            f"{contribution(entry['attack'], percent):+} ATK, {contribution(entry['health'], percent):+} HP "
            f"({percent}% of its stats)"
        )
        text = f"**{fighter.name}** now holds **{entry['name']}**: {gained}."
        if percent < 0:
            text += "\n⚠️ This item **weakens** them. Take it off with `/battle unequip`."
        special = item.specialcard
        if item_special and special and not special.hidden:
            text += (
                f"\n-# {battle_info.special_name(special)}: this item counts +{item_special} ATK and "
                f"+{round(item_special * battle_settings.health_multiplier)} HP more for its special, before "
                "that percent."
            )
        if season_bonus and season:
            text += (
                f"\n-# 🏆 {season['name']}: this item counts +{season_bonus} ATK and "
                f"+{entry['season_health']} HP more this season, before that percent."
            )
        if replaced is not None:
            text += f"\n-# {replaced['name']} was put back."
        if battle_settings.full_set_bonus_percent and has_full_set(fighter.equipment):
            text += f"\n-# Weapon and fruit together: +{battle_settings.full_set_bonus_percent}% on top."
        return True, text

    async def _add_preset(
        self, state: dict, side: str, player: Player, name: str, owner_id: int, battle_settings: BattleSettings
    ) -> tuple[bool, str]:
        """
        Put a preset into a deck: its character, then each item saved with it, through the two steps above.

        Without its character a preset is nothing, so whatever keeps the character out keeps the whole
        preset out. An item that cannot follow (traded away since, out of its group, outside the rules of this
        battle, already in the hands of another character of the deck) is left out on its own and named
        with the reason: the character still goes in, as it would have had the player typed `/battle add`
        and then `/battle equip`.
        """
        name = presets.clean_name(name)
        saved = await presets.named(player.pk, name).afirst()
        if saved is None:
            return False, f"You have no preset named **{name}**. See yours with `/battle preset list`."
        loaded = (await presets.load([saved], battle_settings))[0]
        character = loaded.character
        if character.card is None or character.problem:
            return False, (
                f"Preset **{saved.name}** cannot be added: {character.problem}\n"
                "-# Save it again with `/battle preset save`, or delete it with `/battle preset delete`."
            )
        added, text = await self._add_character(state, side, character.card, owner_id, battle_settings)
        if not added:
            return False, text

        lines = [text]
        for slot in SLOTS:
            item = loaded.cards.get(slot)
            if item is None:
                continue
            reason = item.problem
            if item.card is not None and reason is None:
                handed, reason = await self._hand_over(state, side, item.card, character.card.pk, battle_settings)
                if handed:
                    lines.append(reason)
                    continue
            lines.append(f"⚠️ The {presets.ROLE_NAMES[slot]} of **{saved.name}** was left out: {reason}")
        return True, "\n".join(lines)

    @app_commands.command()
    async def add(
        self,
        interaction: discord.Interaction["BallsDexBot"],
        countryball: Optional[CharacterTransform] = None,
        preset: Optional[PresetTransform] = None,
        special: Optional[SpecialEnabledTransform] = None,
    ):
        """
        Add a character to your battle deck, or one of your presets.

        Parameters
        ----------
        countryball: BallInstance
            The character to add. Leave it out to add a preset instead.
        preset: str
            One of your presets: its character, with the weapon and the devil fruit saved with it.
        special: Special
            Only list the characters wearing this special. Pick it before typing the character.
        """
        if countryball is not None and preset is not None:
            await interaction.response.send_message(
                "Give either a character or a preset, not both: a preset already comes with its character.",
                ephemeral=True,
            )
            return
        if countryball is None and preset is None:
            await interaction.response.send_message(
                "Pick a character to add, or one of your presets with `preset:`.", ephemeral=True
            )
            return

        async with self._building(interaction) as found:
            if found is None:
                return
            session, side = found
            battle_settings = await self.get_settings()
            if countryball is not None:
                changed, text = await self._add_character(
                    session.state, side, countryball, interaction.user.id, battle_settings
                )
            else:
                player = session.player1 if side == "p1" else session.player2
                changed, text = await self._add_preset(
                    session.state, side, player, preset or "", interaction.user.id, battle_settings
                )
            if changed:
                # once, with the character and everything it was handed: a preset is in the deck whole
                # or not at all, never caught half-way by another change
                await self._save(session)
            await interaction.response.send_message(text, ephemeral=True)
            if changed:
                await self._refresh_proposal_message(interaction, session)

    @app_commands.command()
    async def remove(self, interaction: discord.Interaction["BallsDexBot"], countryball: DeckCharacterTransform):
        """
        Remove a character from your battle deck.
        """
        async with self._building(interaction) as found:
            if found is None:
                return
            session, side = found
            state = session.state

            balls = side_balls(state, side)
            before = len(balls)
            state[f"{side}_balls"] = [b for b in balls if b["instance_id"] != countryball.pk]
            if len(state[f"{side}_balls"]) == before:
                await interaction.response.send_message(
                    f"That {settings.collectible_name} is not in your deck!", ephemeral=True
                )
                return

            await self._save(session)
            await interaction.response.send_message(f"Removed `{countryball.description(short=True)}`!", ephemeral=True)
            await self._refresh_proposal_message(interaction, session)

    @app_commands.command()
    async def equip(
        self, interaction: discord.Interaction["BallsDexBot"], item: ItemTransform, character: DeckCharacterTransform
    ):
        """
        Give a weapon or a devil fruit to a character of your battle deck.

        Parameters
        ----------
        item: BallInstance
            The weapon or devil fruit to hand over.
        character: BallInstance
            The character of your deck who gets it.
        """
        async with self._building(interaction) as found:
            if found is None:
                return
            session, side = found
            battle_settings = await self.get_settings()
            handed, text = await self._hand_over(session.state, side, item, character.pk, battle_settings)
            if handed:
                await self._save(session)
            await interaction.response.send_message(text, ephemeral=True)
            if handed:
                await self._refresh_proposal_message(interaction, session)

    @app_commands.command()
    async def unequip(self, interaction: discord.Interaction["BallsDexBot"], item: DeckItemTransform):
        """
        Take a weapon or a devil fruit back from the character holding it.

        Parameters
        ----------
        item: BallInstance
            The weapon or devil fruit to take back.
        """
        async with self._building(interaction) as found:
            if found is None:
                return
            session, side = found
            state = session.state
            balls = side_balls(state, side)
            bearer = next(
                (b for b in balls if any(entry["instance_id"] == item.pk for entry in b.get("equipment") or [])), None
            )
            if bearer is None:
                await interaction.response.send_message("Nobody in your deck is holding that.", ephemeral=True)
                return

            battle_settings = await self.get_settings()
            fighter = BattleBall.from_dict(bearer)
            fighter.equipment = [entry for entry in fighter.equipment if entry["instance_id"] != item.pk]
            apply_equipment(fighter, battle_settings.full_set_bonus_percent)
            state[f"{side}_balls"] = [
                fighter.to_dict() if b["instance_id"] == fighter.instance_id else b for b in balls
            ]
            await self._save(session)
            await interaction.response.send_message(
                f"Took `{item.description(short=True)}` back from **{fighter.name}**.", ephemeral=True
            )
            await self._refresh_proposal_message(interaction, session)

    @app_commands.command()
    async def leave(self, interaction: discord.Interaction["BallsDexBot"]):
        """
        Leave your current battle: cancel it before it starts, forfeit it once it has.
        """
        session = await self.get_active_session(interaction)
        if session is None:
            await interaction.response.send_message("You aren't in a battle right now.", ephemeral=True)
            return
        # the way out that needs no button: the message of a battle can be deleted, or out of reach in a
        # channel its player cannot see
        await interaction.response.defer(ephemeral=True)
        if session.status == BattleSessionStatus.PROPOSED:
            refused = await self._cancel_plan(session.pk)
            done = "The battle has been cancelled."
            await interaction.followup.send(refused or done, ephemeral=True)
            return
        else:
            refused = await self._forfeit(session.pk, interaction.user.id)
            done = "You forfeited the battle."
        await interaction.followup.send(refused or done, ephemeral=True)

    @staticmethod
    def _side_for(session: BattleSession, discord_id: int) -> str | None:
        if discord_id == session.player1.discord_id:
            return "p1"
        if discord_id == session.player2.discord_id:
            return "p2"
        return None

    async def _refresh_proposal_message(
        self,
        interaction: discord.Interaction["BallsDexBot"],
        session: BattleSession,
        message: discord.Message | None = None,
    ):
        message_id = session.state.get("message_id")
        if message is None and not message_id:
            return
        channel = self.bot.get_channel(session.channel_id) or interaction.channel
        if message is None and channel is None:
            return
        author_name = await player_name(self.bot, session.player1.discord_id)
        opponent_name = await player_name(self.bot, session.player2.discord_id)
        embed = self.proposal_embed(session, author_name, opponent_name, await seasons.running_snapshot())
        try:
            if message is None:
                message = await channel.fetch_message(message_id)  # type: ignore
            await message.edit(embed=embed)
        except discord.HTTPException:
            pass

    # -- Presets --------------------------------------------------------------------------

    preset = app_commands.Group(name="preset", description="Characters saved with their weapon and devil fruit.")

    @preset.command(name="save")
    async def preset_save(
        self,
        interaction: discord.Interaction["BallsDexBot"],
        name: app_commands.Range[str, 1, 32],
        character: SavedCharacterTransform,
        weapon: Optional[WeaponTransform] = None,
        fruit: Optional[FruitTransform] = None,
    ):
        """
        Save a character with a weapon and a devil fruit, to add them to a deck in one go.

        Parameters
        ----------
        name: str
            What to call it. Reusing the name of one of your presets replaces that preset.
        character: BallInstance
            The character.
        weapon: BallInstance
            Optional. The weapon they hold.
        fruit: BallInstance
            Optional. The devil fruit they hold.
        """
        name = presets.clean_name(name)
        if not name:
            await interaction.response.send_message("A preset needs a name.", ephemeral=True)
            return
        battle_settings = await self.get_settings()
        # what is saved is what `/battle add` will take: a card it would turn away today is refused here,
        # in the same words, rather than saved to be found broken at the next battle
        refusal = None
        if (role := role_of(character.ball_id, battle_settings)) != ROLE_CHARACTER:
            refusal = self._not_a_fighter(role)
        for slot, item in (("weapon", weapon), ("fruit", fruit)):
            if refusal is not None or item is None:
                continue
            if role_of(item.ball_id, battle_settings) != slot:
                refusal = f"`{item.description(short=True)}` is not a {presets.ROLE_NAMES[slot]}."
        if refusal is not None:
            await interaction.response.send_message(refusal, ephemeral=True)
            return

        player, _ = await Player.objects.aget_or_create(discord_id=interaction.user.id)
        try:
            saved, replaced = await sessions.asave_preset(
                player.pk,
                name,
                character.pk,
                weapon.pk if weapon else None,
                fruit.pk if fruit else None,
                battle_settings.max_presets,
            )
        except sessions.PresetLimit:
            await interaction.response.send_message(
                f"You already keep {battle_settings.max_presets} presets, the most there is room for. Delete "
                "one with `/battle preset delete`, or save over one by reusing its name.",
                ephemeral=True,
            )
            return
        held = [f"`{item.description(short=True)}`" for item in (weapon, fruit) if item is not None]
        text = f"`{character.description(short=True)}`" + (f" with {' and '.join(held)}" if held else "")
        await interaction.response.send_message(
            f"{'Replaced' if replaced else 'Saved'} preset **{saved.name}**: {text}.\n"
            f"-# Drop it into a deck with `/battle add preset:{saved.name}`.",
            ephemeral=True,
        )

    @preset.command(name="list")
    async def preset_list(self, interaction: discord.Interaction["BallsDexBot"]):
        """
        Show your presets, and whether each of them can still be used.
        """
        battle_settings = await self.get_settings()
        # by the Discord id of whoever asks, and nothing else: a preset is nobody else's to read
        rows = BattlePreset.objects.filter(player__discord_id=interaction.user.id).order_by(Lower("name"), "pk")
        loaded = await presets.load([row async for row in rows], battle_settings)
        if not loaded:
            await interaction.response.send_message(
                "You have no preset yet. Save one with `/battle preset save`: a character, and the weapon and "
                "devil fruit they hold.",
                ephemeral=True,
            )
            return
        lines: list[str] = []
        for number, entry in enumerate(loaded):
            block = entry.lines()
            # an embed description holds 4096 characters, and a full page of broken presets can get close
            if sum(len(line) + 1 for line in lines + block) > 3900:
                lines.append(f"…and {len(loaded) - number} more.")
                break
            lines += block
        embed = discord.Embed(
            title=f"Your presets ({len(loaded)}/{battle_settings.max_presets})",
            description="\n".join(lines),
            color=settings.embed_colour,
        )
        embed.set_footer(text="/battle add preset:<name> drops one into your deck.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @preset.command(name="delete")
    async def preset_delete(self, interaction: discord.Interaction["BallsDexBot"], name: PresetTransform):
        """
        Delete one of your presets. The cards themselves are not touched.

        Parameters
        ----------
        name: str
            The preset to delete.
        """
        name = presets.clean_name(name)
        player = await Player.objects.filter(discord_id=interaction.user.id).afirst()
        deleted = await sessions.adelete_preset(player.pk, name) if player else None
        if deleted is None:
            await interaction.response.send_message(
                f"You have no preset named **{name}**. See yours with `/battle preset list`.", ephemeral=True
            )
            return
        await interaction.response.send_message(f"Deleted preset **{deleted}**.", ephemeral=True)

    # -- Shop -----------------------------------------------------------------------------

    async def open_shop(self, interaction: discord.Interaction["BallsDexBot"]):
        player, _ = await Player.objects.aget_or_create(discord_id=interaction.user.id)
        season = await BattleSeason.arunning()
        # an item tied to a season is only on the shelves while that season runs
        on_sale = Q(season__isnull=True) | Q(season=season) if season else Q(season__isnull=True)
        items = [x async for x in BattleItem.objects.filter(on_sale, enabled=True).order_by("price")]
        owned = {x.item_id: x.quantity async for x in PlayerBattleItem.objects.filter(player=player, quantity__gt=0)}

        if not items:
            await interaction.response.send_message("The battle shop is empty right now.", ephemeral=True)
            return

        lines = []
        for item in items:
            have = owned.get(item.pk, 0)
            lines.append(f"**{item.name}** — {item.price} {settings.currency_display_plural(self.bot)} (own: {have})")
            does = abilities.describe_item(item.effect_type, item.effect_value, item.turns)
            if does:
                seasonal = f" · {season.name} only" if season and item.season_id == season.pk else ""
                lines.append(f"-# ┗ {does[0].upper()}{does[1:]}{seasonal}")
        content = (
            f"**Battle Shop**\nBalance: {player.money} {settings.currency_display_plural(self.bot)}\n\n"
            + "\n".join(lines)
        )
        await interaction.response.send_message(content, view=BattleShopView(items), ephemeral=True)

    # -- Proposal button handlers -----------------------------------------------------------

    async def _drop_lost_cards(self, session: BattleSession, side: str, battle_settings: BattleSettings) -> list[str]:
        """
        Take out of a deck what its player no longer owns, and return the names of what went.

        A deck is a copy taken when each card was added. Between then and Ready a card can be traded,
        given away or sold, and it would otherwise still fight for the player who no longer has it.
        """
        state = session.state
        balls = side_balls(state, side)
        player = session.player1 if side == "p1" else session.player2
        wanted = {ball["instance_id"] for ball in balls}
        wanted |= {entry["instance_id"] for ball in balls for entry in ball.get("equipment") or []}
        owned = {
            pk async for pk in BallInstance.objects.filter(pk__in=wanted, player=player).values_list("pk", flat=True)
        }
        if owned >= wanted:
            return []

        gone: list[str] = []
        kept: list[dict] = []
        for ball in balls:
            if ball["instance_id"] not in owned:
                gone.append(ball["name"])
                continue
            worn = ball.get("equipment") or []
            lost = [entry for entry in worn if entry["instance_id"] not in owned]
            if lost:
                gone.extend(entry["name"] for entry in lost)
                fighter = BattleBall.from_dict(ball)
                fighter.equipment = [entry for entry in worn if entry["instance_id"] in owned]
                apply_equipment(fighter, battle_settings.full_set_bonus_percent)
                ball = fighter.to_dict()
            kept.append(ball)
        state[f"{side}_balls"] = kept
        return gone

    async def _settle_equip_percents(self, state: dict, battle_settings: BattleSettings, season: dict | None):
        """
        Bring the share each fighter gets of what it holds to the season of the fight.

        The share was read when the item was handed over, with the season running then. An affinity tied
        to a season that began or ended since is counted here, like everything else a season gives.
        """
        season_id = season["id"] if season else None
        for side in ("p1", "p2"):
            settled = []
            for raw in side_balls(state, side):
                moved = False
                for entry in raw.get("equipment") or []:
                    percent = await equip_percent(raw["ball_id"], entry["ball_id"], battle_settings, season_id)
                    if percent != entry.get("percent"):
                        entry["percent"], moved = percent, True
                if moved:
                    fighter = BattleBall.from_dict(raw)
                    apply_equipment(fighter, battle_settings.full_set_bonus_percent)
                    raw = fighter.to_dict()
                settled.append(raw)
            state[f"{side}_balls"] = settled

    def _drop_outside_rules(
        self, session: BattleSession, side: str, battle_settings: BattleSettings, season: dict | None = None
    ) -> list[str]:
        """
        Take out of a deck what the rules of the battle do not allow, and return the names of what went.

        `/battle add` and `/battle equip` already turn such a treasure away, so this finds nothing unless
        something changed behind a deck: a rarity edited in the panel after the card went in, a state
        written by an older version. It is the last look before a deck is called ready, so that a battle
        never starts on a deck its own rules forbid. Read from the dex as it is now, not from the copy
        in the deck: an item's copy does not carry its rarity.
        """
        state = session.state
        rules = battle_rules.of(state)
        # the season running now may be played with one group of characters only: one that came in before
        # it began goes out here, like what the rules of the battle forbid
        restricted = bool(season and season.get("allowed_group_id"))
        if not rules and not restricted:
            return []

        def outside(ball_id: int) -> bool:
            treasure = dex_balls.get(ball_id)
            return treasure is not None and battle_rules.refusal(rules, treasure) is not None  # pyright: ignore[reportArgumentType]

        gone: list[str] = []
        kept: list[dict] = []
        for ball in side_balls(state, side):
            if outside(ball["ball_id"]) or seasons.refusal(season, ball["ball_id"], ball["name"]):
                gone.append(ball["name"])
                continue
            worn = ball.get("equipment") or []
            refused = [entry for entry in worn if outside(entry["ball_id"])]
            if refused:
                gone.extend(entry["name"] for entry in refused)
                fighter = BattleBall.from_dict(ball)
                fighter.equipment = [entry for entry in worn if not outside(entry["ball_id"])]
                apply_equipment(fighter, battle_settings.full_set_bonus_percent)
                ball = fighter.to_dict()
            kept.append(ball)
        if gone:
            state[f"{side}_balls"] = kept
        return gone

    async def on_ready_click(self, interaction: discord.Interaction["BallsDexBot"], view: BattleProposalView):
        async with self._lock(view.session_id):
            session = await self._fetch(view.session_id)
            if not session or session.status != BattleSessionStatus.PROPOSED:
                await interaction.response.send_message("This battle is no longer available.", ephemeral=True)
                return

            state = session.state
            side = self._side_for(session, interaction.user.id)
            if side is None:
                await interaction.response.send_message("You aren't a part of this battle.", ephemeral=True)
                return
            if state[f"{side}_ready"]:
                await interaction.response.send_message(
                    "You're already ready: waiting for the other player.", ephemeral=True
                )
                return
            if not side_balls(state, side):
                # refused on the spot. Taken, it left this player ready with nothing to fight with and no
                # way to add anything, a ready deck being closed to changes
                await interaction.response.send_message(
                    "Add at least one character with `/battle add` before pressing Ready.", ephemeral=True
                )
                return

            battle_settings = await self.get_settings()
            gone = await self._drop_lost_cards(session, side, battle_settings)
            if gone:
                await self._save(session)
                await interaction.response.send_message(
                    f"No longer yours, so taken out of your deck: {', '.join(gone)}. "
                    "Press Ready again once your deck is set.",
                    ephemeral=True,
                )
                await self._refresh_proposal_message(interaction, session, interaction.message)
                return
            season_now = await seasons.running_snapshot()
            gone = self._drop_outside_rules(session, side, battle_settings, season_now)
            if gone:
                await self._save(session)
                await interaction.response.send_message(
                    f"Outside the rules of this battle, so taken out of your deck: {', '.join(gone)}. "
                    f"{seasons.restriction_note(season_now)}Press Ready again once your deck is set.",
                    ephemeral=True,
                )
                await self._refresh_proposal_message(interaction, session, interaction.message)
                return

            other = other_side(side)
            state[f"{side}_ready"] = True
            if not state[f"{other}_ready"]:
                await self._save(session)
                await interaction.response.send_message("Waiting for the other player to press Ready.", ephemeral=True)
                await self._refresh_proposal_message(interaction, session, interaction.message)
                return

            # the other deck was checked when its player pressed Ready, which can be a while ago
            gone = await self._drop_lost_cards(session, other, battle_settings)
            if gone:
                state[f"{other}_ready"] = False
                await self._save(session)
                await interaction.response.send_message(
                    f"The other player no longer owns {', '.join(gone)}: it was taken out of their deck, and "
                    "they have to press Ready again.",
                    ephemeral=True,
                )
                await self._refresh_proposal_message(interaction, session, interaction.message)
                return
            gone = self._drop_outside_rules(session, other, battle_settings, season_now)
            if gone:
                state[f"{other}_ready"] = False
                await self._save(session)
                await interaction.response.send_message(
                    f"The other player's deck broke the rules of this battle: {', '.join(gone)} was taken out "
                    f"of it, and they have to press Ready again. {seasons.restriction_note(season_now)}".strip(),
                    ephemeral=True,
                )
                await self._refresh_proposal_message(interaction, session, interaction.message)
                return

            await interaction.response.defer()
            state.update(turn=0, active="p1", log=[])
            await self._settle_equip_percents(state, battle_settings, season_now)
            # the fight begins here, and so this is where the battle takes its season: the one running now,
            # copied into the state so that nothing done to it in the panel reaches this fight
            seasons.enter(state, season_now, battle_settings.health_multiplier, battle_settings.full_set_bonus_percent)
            # the wager leaves both wallets and the plan becomes a battle in one transaction: a second
            # click landing here finds a battle already started, and charges nobody
            outcome = await sessions.astart(session.pk, state)
            if outcome == sessions.BROKE:
                # the season goes too: the fight has not begun, and it is taken again when it does
                for key in ("turn", "active", "log", "season"):
                    del state[key]
                state["p1_ready"] = state["p2_ready"] = False
                await self._save(session)
                await self._refresh_proposal_message(interaction, session, interaction.message)
                await interaction.followup.send(
                    "One of you can no longer afford the wager. Battle not started.", ephemeral=True
                )
                return
            if outcome != sessions.STARTED:
                await interaction.followup.send("This battle is no longer available.", ephemeral=True)
                return

            session.status = BattleSessionStatus.ACTIVE
            self._proposals.pop(session.pk, None)
            view.stop()
            try:
                await interaction.edit_original_response(
                    embed=discord.Embed(
                        title="Battle Plan",
                        description="Battle started! Scroll down for the fight.",
                        color=settings.embed_colour,
                    ),
                    view=None,
                )
            except discord.HTTPException:
                pass
            await self._show_turn(session, battle_settings, None, interaction)

    async def _cancel_plan(
        self,
        session_id: int,
        interaction: discord.Interaction["BallsDexBot"] | None = None,
        *,
        by_tournament: bool = False,
    ) -> str | None:
        """
        Close a battle that has not started. `interaction` is the click on its Cancel button, when that is
        where this comes from. Returns None once closed, or why it was not.
        """
        async with self._lock(session_id):
            session = await self._fetch(session_id)
            if session is not None and session.state.get("tournament_match") and not by_tournament:
                return (
                    "This is a tournament match: it cannot be cancelled. A player who is not ready in time forfeits it."
                )
            if session is None or await sessions.acancel(session_id, only=(BattleSessionStatus.PROPOSED,)) is None:
                return "This battle is no longer available."
            self._forget(session_id)
            embed = discord.Embed(
                title="Battle Plan", description="The battle has been cancelled.", color=settings.embed_colour
            )
            if interaction is None:
                await self._strike_plan(session, embed.description)  # pyright: ignore[reportArgumentType]
                return None
            try:
                await interaction.response.edit_message(embed=embed, view=None)
            except discord.HTTPException:
                pass
            return None

    async def on_cancel_click(self, interaction: discord.Interaction["BallsDexBot"], view: BattleProposalView):
        refused = await self._cancel_plan(view.session_id, interaction)
        if refused is not None:
            await interaction.response.send_message(refused, ephemeral=True)
            return
        view.stop()

    # -- Active battle --------------------------------------------------------------------

    def build_turn_view(self, session: BattleSession, battle_settings: BattleSettings) -> BattleTurnView:
        state = session.state
        active = state["active"]
        active_id = session.player1.discord_id if active == "p1" else session.player2.discord_id
        other_id = session.player2.discord_id if active == "p1" else session.player1.discord_id
        ball = current_ball(state, active)
        label = (ball["capacity_name"] if ball else "") or "Capacity"
        view = BattleTurnView(session.pk, state.get("turn", 0), active_id, other_id, label)
        if ball:
            # greyed out once used up, rather than left there to be wasted. A click that still gets
            # through (it was on its way) falls back on a plain attack, as the engine says it does
            view.heal.disabled = ball.get("heal_uses", 0) >= battle_settings.heal_uses_per_battle
            view.capacity.disabled = ball.get("capacity_uses", 0) >= battle_settings.capacity_uses_per_battle or (
                "sealed" in (ball.get("effects") or {})
            )
        return view

    def battle_embed(self, session: BattleSession, p1_name: str, p2_name: str) -> discord.Embed:
        state = session.state
        active_name = p1_name if state["active"] == "p1" else p2_name
        log_text = "\n".join(state.get("log", []))
        embed = discord.Embed(
            title="Battle in progress",
            description=f"**{active_name}**'s turn — Turn {state.get('turn', 0)}\n\n{log_text}",
            color=settings.embed_colour,
        )
        season = state.get("season")
        embed.add_field(name=f"{p1_name}'s deck", value=deck_lines(state["p1_balls"], season), inline=True)
        embed.add_field(name=f"{p2_name}'s deck", value=deck_lines(state["p2_balls"], season), inline=True)
        if season:
            embed.set_footer(text=f"Season: {season['name']}")
        return embed

    async def _board(self, session: BattleSession) -> discord.Message | None:
        """
        The message a battle is being played on: the one kept in memory, or failing that (after a reload
        of the package) the one its state remembers.
        """
        live = self._turns.get(session.pk)
        if live is not None:
            return live.message  # pyright: ignore[reportReturnType]
        board_id = session.state.get("board_id")
        channel = self.bot.get_channel(session.channel_id)
        if not board_id or channel is None:
            return None
        try:
            return await channel.fetch_message(board_id)  # type: ignore
        except discord.HTTPException:
            return None

    async def _send_new(
        self, session: BattleSession, interaction: discord.Interaction["BallsDexBot"] | None, **content
    ) -> discord.Message | None:
        """Post a new message for a battle whose own message is gone. None when there is nowhere to post."""
        if interaction is not None:
            try:
                return await interaction.followup.send(wait=True, **content)
            except discord.HTTPException:
                pass
        channel = self.bot.get_channel(session.channel_id)
        if channel is None:
            return None
        try:
            return await channel.send(**content)  # type: ignore
        except discord.HTTPException:
            log.warning("Battle #%s has nowhere left to be shown", session.pk, exc_info=True)
            return None

    async def _show_turn(
        self,
        session: BattleSession,
        battle_settings: BattleSettings,
        board: discord.Message | None,
        interaction: discord.Interaction["BallsDexBot"] | None,
    ) -> bool:
        """
        Put the turn to play in front of the players: the board, its buttons and its clock.

        The board is edited in place. When it is gone (a moderator, a purge) the battle moves to a new
        message rather than staying where nobody can reach it; and when even that cannot be posted, the
        battle is called off and the wager given back. False in that last case.
        """
        p1_name = await player_name(self.bot, session.player1.discord_id)
        p2_name = await player_name(self.bot, session.player2.discord_id)
        embed = self.battle_embed(session, p1_name, p2_name)
        view = self.build_turn_view(session, battle_settings)
        previous = self._turns.pop(session.pk, None)
        if previous is not None:
            previous.view.stop()

        message = None
        if board is not None:
            try:
                message = await board.edit(embed=embed, view=view)
            except discord.HTTPException:
                message = None
        if message is None:
            message = await self._send_new(session, interaction, embed=embed, view=view)
        if message is None:
            view.stop()
            await sessions.acancel(session.pk)
            self._forget(session.pk)
            return False

        channel = self.bot.get_channel(session.channel_id)
        if isinstance(message, discord.WebhookMessage) and channel is not None:
            # a board posted as the follow-up of a click is edited with that click's token, which dies
            # after fifteen minutes. A battle left to its clock lasts longer than that: from here on
            # the board is reached as a plain message of its channel
            message = channel.get_partial_message(message.id)  # type: ignore
        self._turns[session.pk] = LiveTurn(view, message)
        if session.state.get("board_id") != message.id:
            session.state["board_id"] = message.id
            await self._save(session)
        self._arm_timer(session.pk, session.state.get("turn", 0), battle_settings.turn_timeout_seconds)
        return True

    def _arm_timer(self, session_id: int, turn: int, seconds: int):
        """
        Start the clock of a turn: when it runs out, the turn is played as a plain attack.

        One clock per battle, started over at every turn and by nothing else. A clock still running for a
        turn that has been played does no harm, the turn number it carries no longer being the one to play.
        """
        previous = self._timers.pop(session_id, None)
        if previous is not None and previous is not asyncio.current_task():
            previous.cancel()
        self._timers[session_id] = asyncio.create_task(self._run_out(session_id, turn, max(1, seconds)))

    async def _run_out(self, session_id: int, turn: int, seconds: int):
        await asyncio.sleep(seconds)
        try:
            await self._play(session_id, turn, None, BattleAction.ATTACK)
        except Exception:
            log.exception("The turn clock of battle #%s failed", session_id)

    async def _retire_board(self, interaction: discord.Interaction["BallsDexBot"], view: BattleTurnView):
        """Take the buttons off the board of a battle that is over, so nobody presses them again."""
        view.stop()
        try:
            await interaction.edit_original_response(view=None)
        except discord.HTTPException:
            pass

    async def on_turn_action(
        self, interaction: discord.Interaction["BallsDexBot"], view: BattleTurnView, action: BattleAction
    ):
        # acknowledged before anything else: the click may have to wait its turn behind another one
        await interaction.response.defer()
        refused = await self._play(
            view.session_id, view.turn, interaction.user.id, action, board=interaction.message, interaction=interaction
        )
        if refused is None:
            # these buttons have done their job. The cog stops the ones it posted itself; the ones
            # posted before a reload of the package are only known through the click they just got
            view.stop()
            return
        await interaction.followup.send(refused, ephemeral=True)
        if refused == BATTLE_OVER:
            await self._retire_board(interaction, view)

    async def on_item_click(self, interaction: discord.Interaction["BallsDexBot"], view: BattleTurnView):
        if interaction.user.id != view.active_user_id:
            await interaction.response.send_message("It's not your turn.", ephemeral=True)
            return
        player, _ = await Player.objects.aget_or_create(discord_id=interaction.user.id)
        owned = [x async for x in PlayerBattleItem.objects.filter(player=player, quantity__gt=0).select_related("item")]
        if not owned:
            await interaction.response.send_message("You don't have any battle items.", ephemeral=True)
            return

        usable = [x for x in owned if x.item.effect_type in ITEM_ACTION_FOR_EFFECT]
        if not usable:
            await interaction.response.send_message("None of your items can be used right now.", ephemeral=True)
            return

        names = {x.item_id: x.item.name for x in usable}
        options = [discord.SelectOption(label=f"{x.item.name} (x{x.quantity})", value=str(x.item_id)) for x in usable]
        select = discord.ui.Select(placeholder="Use an item...", options=options)

        async def use_item(select_interaction: discord.Interaction["BallsDexBot"]):
            item_id = int(select.values[0])
            await select_interaction.response.defer()
            # the menu stays open for a minute, and the turn it was opened in can be long gone by the time
            # something is picked: it is played as that turn or not at all, and the item is only used up
            # once it is certain to be played
            refused = await self._play(
                view.session_id,
                view.turn,
                select_interaction.user.id,
                None,
                item_id=item_id,
                board=interaction.message,
                interaction=interaction,
            )
            if refused is None:
                view.stop()
            try:
                await select_interaction.edit_original_response(
                    content=refused or f"Used **{names.get(item_id, 'the item')}**.", view=None
                )
            except discord.HTTPException:
                pass

        select.callback = use_item  # pyright: ignore[reportAttributeAccessIssue]
        item_view = View(timeout=60)
        item_view.add_item(select)
        await interaction.response.send_message(view=item_view, ephemeral=True)

    async def on_forfeit_click(self, interaction: discord.Interaction["BallsDexBot"], view: BattleTurnView):
        await interaction.response.defer()
        refused = await self._forfeit(
            view.session_id, interaction.user.id, board=interaction.message, interaction=interaction
        )
        if refused is None:
            # these buttons have done their job. The cog stops the ones it posted itself; the ones
            # posted before a reload of the package are only known through the click they just got
            view.stop()
            return
        await interaction.followup.send(refused, ephemeral=True)
        if refused == BATTLE_OVER:
            await self._retire_board(interaction, view)

    async def _forfeit(
        self,
        session_id: int,
        user_id: int,
        *,
        board: discord.Message | None = None,
        interaction: discord.Interaction["BallsDexBot"] | None = None,
    ) -> str | None:
        """
        Give a battle up, whoever's turn it is: the other player wins. Returns None once done, or why not.

        Not tied to the turn on purpose. A player kept waiting by an opponent who has walked away, or who
        is playing the clock, has to have a way out that does not depend on that opponent.
        """
        async with self._lock(session_id):
            session = await self._fetch(session_id)
            if session is None or session.status != BattleSessionStatus.ACTIVE:
                return BATTLE_OVER
            side = self._side_for(session, user_id)
            if side is None:
                return "You aren't a part of this battle."
            await self._finish(session, other_side(side), forfeited=True, board=board, interaction=interaction)
            return None

    async def _play(
        self,
        session_id: int,
        turn: int,
        actor_id: int | None,
        action: BattleAction | None,
        *,
        item_id: int | None = None,
        board: discord.Message | None = None,
        interaction: discord.Interaction["BallsDexBot"] | None = None,
    ) -> str | None:
        """
        Play one turn of a battle, once.

        `turn` is the turn the caller believes it is playing and `actor_id` who is asking, None for the
        clock. With `item_id`, the action is the one that item goes with. Returns None when the turn was
        played, and otherwise what to tell whoever asked, nothing having changed.

        Everything that can ask for a turn comes through here: a button, an item menu, the clock, each of
        them possibly late, twice, or from the wrong player. So the battle is read once its lock is held,
        and the turn is only played if it is still running, still at that turn, and asked for by the
        player whose turn it is.
        """
        async with self._lock(session_id):
            session = await self._fetch(session_id)
            if session is None or session.status != BattleSessionStatus.ACTIVE:
                return BATTLE_OVER
            state = session.state
            if state.get("turn", 0) != turn:
                return "That turn has already been played."
            active = state["active"]
            defending = other_side(active)
            player = session.player1 if active == "p1" else session.player2
            if actor_id is not None and actor_id != player.discord_id:
                return "It's not your turn."
            attacker_ball = current_ball(state, active)
            defender_ball = current_ball(state, defending)
            if attacker_ball is None or defender_ball is None:
                return BATTLE_OVER

            attacker = BattleBall.from_dict(attacker_ball)
            defender = BattleBall.from_dict(defender_ball)
            battle_settings = await self.get_settings()

            item_effect = None
            if item_id is not None:
                item = await BattleItem.objects.filter(pk=item_id).afirst()
                action = ITEM_ACTION_FOR_EFFECT.get(item.effect_type) if item else None
                if item is None or action is None:
                    return "That item cannot be used in a battle."
                if action is BattleAction.HEAL and attacker.heal_uses >= battle_settings.heal_uses_per_battle:
                    return f"**{attacker.name}** has no heals left this battle: **{item.name}** would be wasted."
                if not await sessions.aspend_item(player.pk, item.pk):
                    return f"You have no **{item.name}** left."
                item_effect = (item.effect_type, item.effect_value, item.turns)
            if action is None:
                return "That turn could not be played."

            matchup = await get_matchup_multiplier(attacker.ball_id, defender.ball_id)
            # then the season this battle began in, read from the copy in its state: it comes on top of
            # the permanent matchups, and a season that ended since still counts for this fight
            season = state.get("season")
            # who the fighters are, then what they wear: the two multiply into the one figure the engine takes
            gear = await get_equipment_multiplier(
                attacker, defender, battle_settings, season.get("id") if season else None
            )
            seasonal = seasons.matchup_multiplier(season, attacker.ball_id, defender.ball_id)
            # the rest of the attacker's deck, for the abilities that reach the crew
            allies = [
                BattleBall.from_dict(b)
                for b in side_balls(state, active)
                if b["instance_id"] != attacker.instance_id and not b["dead"]
            ]
            result = resolve_action(
                action,
                attacker,
                defender,
                battle_settings,
                matchup * gear * seasonal,
                item_effect,
                lore=matchup > 1.0,
                allies=allies,
            )
            if result.damage and gear != 1.0:
                hint = "🛡️ Resisted" if gear < 1.0 else "💢 Weak point"
                result = result._replace(text=f"{result.text}\n-# {hint}: what they wear changed this hit (x{gear:g}).")
            if result.damage and seasonal != 1.0 and season:
                result = result._replace(
                    text=f"{result.text}\n-# 🏆 {season['name']}: this matchup counts x{seasonal:g} this season."
                )

            if result.damage:
                rules = await get_passives(attacker, defender)
                notes = item_passives(attacker, defender, result.damage, rules, battle_settings.full_set_bonus_percent)
                result = result._replace(text="\n".join([result.text, *notes]))

            # its turn is over: it burns, it regenerates, and what is on it loses a turn
            aftermath = end_of_turn(attacker)

            # write mutated dataclasses back into the raw dict lists
            changed = {fighter.instance_id: fighter for fighter in (attacker, *allies)}
            state[f"{active}_balls"] = [
                changed[b["instance_id"]].to_dict() if b["instance_id"] in changed else b
                for b in side_balls(state, active)
            ]
            state[f"{defending}_balls"] = [
                defender.to_dict() if b["instance_id"] == defender.instance_id else b
                for b in side_balls(state, defending)
            ]
            if item_effect is not None:
                # counted in the state for the events sent when the battle ends, so that it outlives a
                # restart. Heals and Capacities need no counter of their own: each fighter keeps its own
                # (`heal_uses`, `capacity_uses`), and those only move when the action really happened
                state[f"{active}_items_used"] = state.get(f"{active}_items_used", 0) + 1
            state["turn"] = turn + 1
            log_lines = state.setdefault("log", [])
            log_lines.append(f"Turn {state['turn']}: {result.text}")
            log_lines.extend(aftermath)

            # a stunned fighter loses the turn that was coming to it: said, counted against its statuses
            # like a turn it played, and the hand goes straight back
            next_side = defending
            stunned = current_ball(state, defending)
            if stunned is not None and any(not b["dead"] for b in side_balls(state, active)):
                skipped = BattleBall.from_dict(stunned)
                if skips_turn(skipped):
                    log_lines.append(f"💫 **{skipped.name}** cannot move and loses its turn!")
                    log_lines.extend(end_of_turn(skipped))
                    state[f"{defending}_balls"] = [
                        skipped.to_dict() if b["instance_id"] == skipped.instance_id else b
                        for b in side_balls(state, defending)
                    ]
                    next_side = active
            state["log"] = log_lines[-MAX_LOG_LINES:]

            winner_side = None
            if all(b["dead"] for b in side_balls(state, defending)):
                winner_side = active
            elif all(b["dead"] for b in side_balls(state, active)):
                winner_side = defending

            board = board or await self._board(session)
            if winner_side:
                await self._finish(session, winner_side, forfeited=False, board=board, interaction=interaction)
                return None

            state["active"] = next_side
            if not await sessions.aadvance(session.pk, turn, state):
                return "That turn has already been played."
            await self._show_turn(session, battle_settings, board, interaction)
            return None

    async def _finish(
        self,
        session: BattleSession,
        winner_side: str,
        *,
        forfeited: bool,
        board: discord.Message | None = None,
        interaction: discord.Interaction["BallsDexBot"] | None = None,
    ) -> bool:
        """
        End a battle and pay its winner. False when it had already been ended, nothing then being paid.
        Called with the battle's lock held.
        """
        state = session.state
        # a fighter the battle ends on while suppressed, standing or fallen, has its items back: what is
        # weighed and kept from here on is the deck as it was built
        for side in ("p1", "p2"):
            state[f"{side}_balls"] = [unsuppressed(raw) for raw in side_balls(state, side)]
        loser_side = other_side(winner_side)
        winner_player = session.player1 if winner_side == "p1" else session.player2
        loser_player = session.player2 if winner_side == "p1" else session.player1

        earnings = await self._compute_earnings(
            winner_player, loser_player, side_balls(state, winner_side), side_balls(state, loser_side)
        )
        # the status, the pot, the reward and the record in one transaction, and only if the battle was
        # still running: the second of two final blows finds it finished and stops here
        if not await sessions.aclose(session.pk, state, winner_player.pk, earnings):
            return False
        if state.get("tournament_match"):
            try:
                await tournaments.record_result(state["tournament_match"], winner_player.pk)
            except Exception:
                # the tournament reads the record of the battle on its next round of checks
                log.exception("Could not tell its tournament that battle %s is over", session.pk)
        session.status = BattleSessionStatus.FINISHED
        board = board or await self._board(session)
        self._forget(session.pk)

        p1_name = await player_name(self.bot, session.player1.discord_id)
        p2_name = await player_name(self.bot, session.player2.discord_id)
        winner_name = p1_name if winner_side == "p1" else p2_name

        embed = discord.Embed(title="Battle: Complete!", color=settings.embed_colour)
        forfeit_suffix = " (forfeit)" if forfeited else ""
        summary = f"**Winner: {winner_name}**{forfeit_suffix}\nTurns: {state.get('turn', 0)}"
        if session.wager_amount:
            summary += f"\nWager won: {session.wager_amount * 2} {settings.currency_display_plural(self.bot)}"
        if earnings:
            summary += f"\nBattle reward: {earnings} {settings.currency_display_plural(self.bot)}"
        embed.description = summary
        embed.add_field(name=f"{p1_name}'s final deck", value=deck_lines(state["p1_balls"]), inline=True)
        embed.add_field(name=f"{p2_name}'s final deck", value=deck_lines(state["p2_balls"]), inline=True)
        if season := state.get("season"):
            embed.set_footer(text=f"Season: {season['name']}")

        shown = False
        if board is not None:
            try:
                await board.edit(embed=embed, view=None)
                shown = True
            except discord.HTTPException:
                pass
        if not shown:
            # the board is gone: the result is still owed to the two players
            await self._send_new(session, interaction, embed=embed)

        channel_id = session.channel_id
        # how much of their own deck each side lost, so a quest can ask for a win without a casualty.
        # A forfeit is not a flawless win: the fight never reached its end, so it is counted as one loss.
        # That holds for both players and for both events: a quest asking for battles played without a
        # loss would otherwise be filled by starting battles and giving them up at once.
        lost = {
            side: sum(1 for ball in side_balls(state, side) if ball["dead"]) or (1 if forfeited else 0)
            for side in (winner_side, loser_side)
        }
        # the cards themselves, for listeners asking about a rarity or a special. One query for both
        # decks, and only the characters: what they hold fought through them. A card deleted since it
        # entered the deck is not found, and is simply not in the list
        wanted = [ball["instance_id"] for side in (winner_side, loser_side) for ball in side_balls(state, side)]
        cards = {
            card.pk: card async for card in BallInstance.objects.filter(pk__in=wanted).select_related("ball", "special")
        }
        season = state.get("season")

        def told(side: str) -> EventContext:
            """What happened in this fight, from one player's side. A new one each time: listeners keep it."""
            own = side_balls(state, side)
            opposing = side_balls(state, other_side(side))
            opponent = loser_player if side == winner_side else winner_player
            return EventContext(
                instances=[cards[ball["instance_id"]] for ball in own if ball["instance_id"] in cards],
                partner_discord_id=opponent.discord_id,
                lost_count=lost[side],
                deck_size=len(own),
                opponent_ball_ids=tuple(ball["ball_id"] for ball in opposing),
                wager=session.wager_amount or 0,
                # a turn played by the clock is a plain attack and moves none of the three
                heals_used=sum(ball.get("heal_uses", 0) for ball in own),
                items_used=state.get(f"{side}_items_used", 0),
                capacities_used=sum(ball.get("capacity_uses", 0) for ball in own),
                season_id=season.get("id") if season else None,
                season_boosted=seasons.boosted(season, own, opposing),
            )

        await bus.dispatch(winner_player, Event.BATTLE_WIN, context=told(winner_side), channel_id=channel_id)
        # both sides get a participation event: a war scored on taking part should not only ever
        # reward the player who won
        for participant, side in ((winner_player, winner_side), (loser_player, loser_side)):
            await bus.dispatch(participant, Event.BATTLE_PLAYED, context=told(side), channel_id=channel_id)
        return True

    async def _compute_earnings(
        self, winner: Player, loser: Player, winner_balls: list[dict], loser_balls: list[dict]
    ) -> int:
        battle_settings = await self.get_settings()
        since = timezone.now() - timedelta(hours=24)
        wins_today = await BattleRecord.objects.filter(winner=winner, created_at__gte=since).acount()
        same_opponent_wins = (
            await BattleRecord.objects.filter(winner=winner, created_at__gte=since)
            .filter(Q(player1=loser) | Q(player2=loser))
            .acount()
        )

        if same_opponent_wins >= battle_settings.max_rewarded_wins_per_opponent_per_day:
            return 0

        if wins_today < battle_settings.guaranteed_daily_wins:
            return battle_settings.guaranteed_win_reward

        winner_power = max(1, total_power(winner_balls))
        loser_power = total_power(loser_balls)
        scale = min(
            battle_settings.performance_scale_max,
            max(battle_settings.performance_scale_min, loser_power / winner_power),
        )
        return round(battle_settings.performance_base_reward * scale)

    # -- Leaderboard ------------------------------------------------------------------------

    @app_commands.command()
    async def leaderboard(self, interaction: discord.Interaction["BallsDexBot"], scope: Optional[str] = None):
        """
        Show the top 10 players by battle wins, with their win-loss record.

        Parameters
        ----------
        scope: str
            Optional. A season, past ones included, or all time. Left out: the season when one is running.
        """
        season = None
        if scope is not None and scope not in (LEADERBOARD_SEASON, LEADERBOARD_ALL_TIME):
            season = await standings.find_season(scope)
            if season is None:
                await interaction.response.send_message(
                    "There is no such battle season. Pick one from the list that `scope` offers.", ephemeral=True
                )
                return
        elif scope != LEADERBOARD_ALL_TIME:
            season = await BattleSeason.arunning()
            if season is None and scope == LEADERBOARD_SEASON:
                await interaction.response.send_message(
                    "No battle season is running right now. `/battle leaderboard scope:All time` shows the "
                    "ranking since the beginning.",
                    ephemeral=True,
                )
                return
        await interaction.response.defer(thinking=True)

        # the same table the rewards of a season are given from
        top = (await standings.aranking(season))[:10]
        if not top:
            if season is not None:
                await interaction.followup.send(
                    f"No battles have been recorded in **{season.name}** yet. "
                    "`/battle leaderboard scope:All time` shows the ranking since the beginning.",
                    ephemeral=True,
                )
                return
            await interaction.followup.send("No battles have been recorded yet.", ephemeral=True)
            return

        players = {p.pk: p async for p in Player.objects.filter(id__in=[row.player_id for row in top])}

        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        entries = []
        for rank, (player_id, wins, losses) in enumerate(top, start=1):
            player = players.get(player_id)
            if not player:
                continue
            win_rate = round(wins / (wins + losses) * 100, 1)
            try:
                user = await self.bot.fetch_user(player.discord_id)
            except (discord.NotFound, discord.HTTPException):
                continue
            entries.append(
                Section(
                    TextDisplay(
                        f"### {medals.get(rank, rank)}\n"
                        f"> {user.display_name}\n> **{wins}W - {losses}L** • Win rate: {win_rate}%"
                    ),
                    accessory=Thumbnail(media=user.display_avatar.url),
                )
            )

        view = LayoutView()
        view.restrict_author(interaction.user.id)
        heading = f"# {settings.bot_name} Battle Leaderboard"
        if season is not None:
            # in the heading itself, not in a block of its own: the position below counts the blocks
            heading += (
                f"\n-# Season: **{season.name}** · {'ended' if season.ends_at <= timezone.now() else 'ends'} "
                f"{discord.utils.format_dt(season.ends_at, 'R')} · "
                "`scope:All time` for the ranking since the beginning"
            )
        elif scope == LEADERBOARD_ALL_TIME:
            heading += "\n-# All time"
        container = Container(TextDisplay(heading), Separator())
        # 1 is the separator: the formatter clears whatever comes after that position before writing a
        # page, so a higher number leaves the first entry of the previous page on every page
        view.add_item(container)
        menu = Menu(interaction.client, view, ChunkedListSource(entries, 3), ItemFormatter(container, 1))
        await menu.init()
        await interaction.followup.send(view=view, allowed_mentions=discord.AllowedMentions(users=False))

    @leaderboard.autocomplete("scope")
    async def leaderboard_scope(
        self, interaction: discord.Interaction["BallsDexBot"], current: str
    ) -> list[app_commands.Choice[str]]:
        """The two rankings that always exist, then the seasons, the latest first."""
        choices = [
            app_commands.Choice(name="Current season", value=LEADERBOARD_SEASON),
            app_commands.Choice(name="All time", value=LEADERBOARD_ALL_TIME),
        ]
        choices += [
            app_commands.Choice(name=season.name, value=str(season.pk)) async for season in standings.started_seasons()
        ]
        # Discord takes 25 at most
        return [choice for choice in choices if current.lower() in choice.name.lower()][:25]

    # -- Coins ------------------------------------------------------------------------------

    @app_commands.command()
    async def coins(self, interaction: discord.Interaction["BallsDexBot"]):
        """
        What you hold of the coins won in the battle seasons, and your last movements.
        """
        await interaction.response.defer(thinking=True, ephemeral=True)
        mine = {"player__discord_id": interaction.user.id}
        wallet = await BattleWallet.objects.filter(**mine).afirst()
        embed = discord.Embed(
            title=f"{settings.battle_coin_emoji} {battle_coins.coin_name(2)}".strip(),
            colour=settings.embed_colour,
            description=f"You hold **{battle_coins.format_coins(wallet.balance if wallet else 0)}**.\n"
            "-# Won with the rewards of a battle season, listed in `/battle info` while one runs. Spent on the "
            "items priced in them, in `/merchant global shop`.",
        )
        # who of the staff moved some is for the panel, not for the player
        staff = BattleWalletEntry.Reason.ADMIN
        rows = BattleWalletEntry.objects.filter(wallet=wallet).order_by("-created_at", "-pk")[:COIN_MOVEMENTS]
        lines = [
            f"{discord.utils.format_dt(row.created_at, 'd')} **{row.amount:+,}** "
            + discord.utils.escape_markdown(
                "Set by the staff" if row.reason == staff else row.description or row.get_reason_display()
            )
            async for row in rows
        ]
        if lines:
            embed.add_field(name="Last movements", value="\n".join(lines)[:1024], inline=False)
        await interaction.followup.send(embed=embed, ephemeral=True)

    # -- Info -------------------------------------------------------------------------------

    @app_commands.command()
    async def info(
        self, interaction: discord.Interaction["BallsDexBot"], character: Optional[DexCharacterTransform] = None
    ):
        """
        What a character gets in a battle, or what the current battle season changes.

        Parameters
        ----------
        character: Ball
            A character of the dex, yours or not. Leave it out to read about the season running now.
        """
        battle_settings = await self.get_settings()
        if character is None:
            season = await BattleSeason.arunning()
            if season is None:
                view = await battle_info.no_season_view(battle_settings)
            else:
                view = await battle_info.season_view(self.bot, season, interaction.user.id, battle_settings)
            await interaction.response.send_message(view=view, ephemeral=True)
            return
        refusal = battle_info.not_a_character(character, battle_settings)
        if refusal is not None:
            await interaction.response.send_message(refusal, ephemeral=True)
            return
        embed = await battle_info.character_embed(self.bot, character, battle_settings)
        await interaction.response.send_message(embed=embed, ephemeral=True)
