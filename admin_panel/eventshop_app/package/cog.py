"""
The /shop commands: spend a pass's own currency, see what it buys, and give some of it to your crew.

The shop stays open as long as the pass lets anything be claimed — set a pass's `claim_until` past its `ends_at`
and players keep a window after the event to spend what they earned during it, which is what an advent event
wants: the quests stop, the spending does not.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord
from currency_app import battle_coins as coins
from currency_app.models import BattleWalletEntry
from discord import app_commands
from discord.ext import commands, tasks
from discord.utils import format_dt
from django.utils import timezone
from eventpass_app import wallet
from eventpass_app.models import EventPass, PassWalletEntry
from eventpass_app.transformers import EventPassTransform

from ballsdex.core.utils.broadcast import main_spawn_channel
from ballsdex.core.utils.utils import is_staff
from bd_models.models import Player
from settings.models import settings

from ..boosts import BURST_SECONDS_PER_SPAWN, describe
from ..boosts import refresh as refresh_boosts
from ..models import ActiveBoost, BoostKind

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot

log = logging.getLogger("eventshop")

# how often the snapshot of the running boosts is rebuilt, and how often one spawn of a burst goes out
TICK_SECONDS = BURST_SECONDS_PER_SPAWN


def shop_open(event_pass: EventPass, at=None) -> bool:
    """
    Whether this pass's shop takes money right now.

    Open from the moment the pass starts until the last date it lets anything be claimed, so the window after
    an event — where the quests are over but the currency is still worth something — comes for free.
    """
    at = at or timezone.now()
    if event_pass.status != EventPass.Status.ACTIVE or not event_pass.currency_name:
        return False
    if event_pass.starts_at and at < event_pass.starts_at:
        return False
    closes = event_pass.claim_until or event_pass.ends_at
    return not closes or at <= closes


async def open_shops() -> list[EventPass]:
    """Every pass whose shop is open, in the order the passes are listed."""
    now = timezone.now()
    found = [
        event_pass
        async for event_pass in EventPass.objects.filter(status=EventPass.Status.ACTIVE)
        .exclude(currency_name="")
        .order_by("position", "pk")
    ]
    return [event_pass for event_pass in found if shop_open(event_pass, now)]


async def only_shop(event_pass: EventPass | None) -> tuple[EventPass | None, str]:
    """
    The pass to work on: the one named, else the only one with an open shop. Returns (pass, what to say).
    """
    if event_pass is not None:
        if not shop_open(event_pass):
            return None, f"The shop of **{event_pass.name}** is closed."
        return event_pass, ""
    shops = await open_shops()
    if not shops:
        return None, "No event shop is open right now."
    if len(shops) > 1:
        names = ", ".join(f"**{shop.name}**" for shop in shops)
        return None, f"Several shops are open: name the one you mean with `event_pass`. ({names})"
    return shops[0], ""


class EventShopCog(commands.GroupCog, name="Event shop", group_name="shop"):
    """Spend what an event pass hands out."""

    admin = app_commands.Group(name="admin", description="Staff commands for the event shop.")

    def __init__(self, bot: "BallsDexBot"):
        self.bot = bot

    async def cog_load(self):
        self.tick.start()

    def cog_unload(self):
        self.tick.cancel()

    # ── the loop ────────────────────────────────────────────────────────────────────────────────

    @tasks.loop(seconds=TICK_SECONDS)
    async def tick(self):
        """
        Keep the snapshot of the running boosts current, announce the new ones, and let a burst spawn.

        Everything in here is guarded on its own: a burst that cannot find its channel must not stop the
        snapshot from being rebuilt, or every server would keep playing with an hour that is long over.
        """
        try:
            await refresh_boosts()
        except Exception:
            log.exception("could not refresh the boosts")
        try:
            await self.announce_boosts()
        except Exception:
            log.exception("could not announce a boost")
        try:
            await self.run_bursts()
        except Exception:
            log.exception("could not run a burst of spawns")

    @tick.before_loop
    async def before_tick(self):
        await self.bot.wait_until_ready()

    async def announce_boosts(self):
        """
        Say in the main server that a boost has started. The date is written only once the message is out, so a
        boost nobody could be told about is still announced on the next pass rather than silently skipped.
        """
        now = timezone.now()
        due = ActiveBoost.objects.filter(
            announced_at__isnull=True, ends_at__gt=now, started_at__lte=now
        ).select_related("boost")
        async for running in due:
            if running.boost is not None and not running.boost.announce:
                await ActiveBoost.objects.filter(pk=running.pk).aupdate(announced_at=now)
                continue
            channel = await main_spawn_channel(self.bot, running.channel_id)
            if channel is None:
                continue
            embed = discord.Embed(
                title=f"{running.label or 'A boost'} is live",
                colour=settings.embed_colour,
                description=describe(
                    running.kind,
                    running.magnitude,
                    running.spawns_left,
                    running.cached_special.name if running.cached_special else "",
                ).capitalize()
                + ". For everyone, on this server.",
            )
            if running.kind != BoostKind.SPAWN_PARTY:
                embed.add_field(name="Until", value=format_dt(running.ends_at, style="R"))
            if running.cached_special:
                embed.add_field(name="The special", value=running.cached_special.name)
            try:
                await channel.send(embed=embed)
            except discord.HTTPException:
                log.warning("could not announce boost %s in %s", running.pk, channel.id)
                continue
            await ActiveBoost.objects.filter(pk=running.pk).aupdate(announced_at=now)

    async def run_bursts(self):
        """
        Let one spawn of each running burst go out, so five spawns land over a few minutes rather than all at
        once. The count lives in the row, so a restart halfway through loses nothing.
        """
        now = timezone.now()
        spawner = self.bot.get_cog("CountryBallsSpawner")
        if spawner is None:
            return
        due = ActiveBoost.objects.filter(
            kind=BoostKind.SPAWN_PARTY, spawns_left__gt=0, started_at__lte=now, ends_at__gt=now
        )
        async for burst in due:
            channel = await main_spawn_channel(self.bot, burst.channel_id)
            if channel is None:
                continue
            # claim the spawn before sending it: two overlapping ticks cannot both spend the same one
            if not await ActiveBoost.objects.filter(pk=burst.pk, spawns_left__gt=0).aupdate(
                spawns_left=burst.spawns_left - 1
            ):
                continue
            ball = await spawner.countryball_cls.get_random(self.bot, guild_id=channel.guild.id)  # pyright: ignore[reportAttributeAccessIssue]
            await ball.spawn(channel)

    # ── the commands ────────────────────────────────────────────────────────────────────────────

    @app_commands.command()
    @app_commands.describe(event_pass="The event, when more than one shop is open.")
    async def balance(
        self, interaction: discord.Interaction["BallsDexBot"], event_pass: EventPassTransform | None = None
    ):
        """
        What you hold of an event's currency.
        """
        await interaction.response.defer(thinking=True, ephemeral=True)
        event_pass, problem = await only_shop(event_pass)
        if event_pass is None:
            await interaction.followup.send(problem)
            return
        player, _ = await Player.objects.aget_or_create(discord_id=interaction.user.id)
        held = await wallet.abalance(player.pk, event_pass.pk)
        embed = discord.Embed(
            title=f"{event_pass.emoji} {event_pass.name}".strip(),
            colour=settings.embed_colour,
            description=f"You hold **{wallet.format_tokens(event_pass, held)}**.",
        )
        closes = event_pass.claim_until or event_pass.ends_at
        if closes:
            embed.set_footer(text="Spend it before the shop closes.")
            embed.add_field(name="Shop closes", value=format_dt(closes, style="R"))
        await interaction.followup.send(embed=embed)

    @admin.command(name="tokens")
    @app_commands.describe(
        user="Who to credit.",
        amount="How much. A negative number takes it back.",
        event_pass="The event, when more than one pass has a currency.",
        battle_coins="True for the coins of the battle seasons, instead of an event's currency.",
    )
    async def admin_tokens(
        self,
        interaction: discord.Interaction["BallsDexBot"],
        user: discord.User,
        amount: app_commands.Range[int, -1_000_000_000, 1_000_000_000],
        event_pass: EventPassTransform | None = None,
        battle_coins: bool = False,
    ):
        """
        Give a player an event's currency or battle coins, or take it back.
        """
        await interaction.response.defer(thinking=True, ephemeral=True)
        if not await is_staff(interaction):
            await interaction.followup.send("That one is for staff.")
            return
        if not amount:
            await interaction.followup.send("That would move nothing.")
            return
        if battle_coins and event_pass is not None:
            await interaction.followup.send("Choose one: `event_pass` or `battle_coins`, not both.")
            return
        if not battle_coins:
            # battle coins belong to no pass: they can be given with every event shop closed
            event_pass, problem = await only_shop(event_pass)
            if event_pass is None:
                await interaction.followup.send(problem)
                return

        def shown(value: int) -> str:
            return coins.format_coins(value) if event_pass is None else wallet.format_tokens(event_pass, value)

        player, _ = await Player.objects.aget_or_create(discord_id=user.id)
        by = f"By {interaction.user}"
        try:
            if event_pass is None:
                left = await coins.aadjust(player.pk, amount, reason=BattleWalletEntry.Reason.ADMIN, description=by)
            else:
                left = await wallet.aadjust(
                    player.pk,
                    event_pass.pk,
                    amount,
                    reason=PassWalletEntry.Reason.ADMIN,
                    description=by[: PassWalletEntry.DESCRIPTION_MAX_LENGTH],
                )
        except (wallet.NotEnough, coins.NotEnough) as error:
            await interaction.followup.send(
                f"{user.mention} only holds {shown(error.held)}.", allowed_mentions=discord.AllowedMentions.none()
            )
            return

        moved = shown(abs(amount))
        verb = "Gave" if amount > 0 else "Took back"
        await interaction.followup.send(
            f"{verb} {moved} {'to' if amount > 0 else 'from'} {user.mention}. They now hold {shown(left)}.",
            allowed_mentions=discord.AllowedMentions.none(),
        )
        log.info(
            "%s %s %s %s %s on %s, leaving %s.",
            interaction.user,
            verb.lower(),
            moved,
            "to" if amount > 0 else "from",
            user,
            "the battle coins" if event_pass is None else event_pass.name,
            left,
            extra={"webhook": True},
        )

    @app_commands.command()
    async def boosts(self, interaction: discord.Interaction["BallsDexBot"]):
        """
        The boosts running on the main server right now.
        """
        await interaction.response.defer(thinking=True)
        now = timezone.now()
        running = [
            boost
            async for boost in ActiveBoost.objects.filter(ends_at__gt=now, started_at__lte=now).order_by("ends_at")
        ]
        if not running:
            await interaction.followup.send("Nothing is boosted right now.")
            return
        lines = []
        for boost in running:
            what = describe(
                boost.kind,
                boost.magnitude,
                boost.spawns_left,
                boost.cached_special.name if boost.cached_special else "",
            )
            if boost.kind == BoostKind.SPAWN_PARTY:
                lines.append(f"**{boost.label}** — {boost.spawns_left} spawns still to come")
                continue
            lines.append(f"**{boost.label}** — {what}, until {format_dt(boost.ends_at, style='R')}")
        embed = discord.Embed(title="Running now", colour=settings.embed_colour, description="\n".join(lines))
        embed.set_footer(text="Boosts only ever apply to the main server.")
        await interaction.followup.send(embed=embed)
