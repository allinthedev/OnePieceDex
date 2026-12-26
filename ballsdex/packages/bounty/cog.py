"""
Wanted posters: the announcement side of them, and the board players read them on.

Claiming one happens in the catch itself, in `ballsdex.packages.countryballs.countryball`, so
that the card comes out already carrying the special. This cog puts the poster up in every
spawn channel once the bounty opens, and answers `/bounties` with what is still up for grabs
and who collected what lately.
"""

import logging
from datetime import timedelta
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands, tasks
from discord.utils import format_dt
from django.utils import timezone

from ballsdex.core.utils.broadcast import announce_to_spawn_channels
from bd_models.enums import AnnouncementScope
from bd_models.models import Bounty
from settings.models import settings
from settings.utils import format_currency

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot

log = logging.getLogger("ballsdex.packages.bounty")

# how far back the board looks for collected bounties
RECENT = timedelta(hours=24)
# an embed description holds 4096 characters; the two lists share it, with room for the headings
BOARD_ROOM = 3900


class Bounties(commands.Cog):
    """Puts wanted posters up when their bounty opens, and shows players the board of them."""

    def __init__(self, bot: "BallsDexBot"):
        self.bot = bot

    async def cog_load(self):
        self.put_up_posters.start()

    def cog_unload(self):
        self.put_up_posters.cancel()

    def poster(self, bounty: Bounty) -> discord.Embed:
        """The wanted poster itself."""
        ball = bounty.cached_ball
        embed = discord.Embed(
            title=f"WANTED — {ball.country}",
            colour=settings.embed_colour,
            description=bounty.announcement_text
            or f"A bounty is out on **{ball.country}**. The first to catch one takes it.",
        )
        if bounty.reward:
            embed.add_field(name="Reward", value=f"**{format_currency(bounty.reward, False, self.bot)}**")
        embed.add_field(name="Until", value=format_dt(bounty.ends_at, style="R"))
        if bounty.cached_special:
            embed.add_field(name="The card", value=f"Comes out as **{bounty.cached_special.name}**", inline=False)
        if ball.wild_card:
            embed.set_thumbnail(url=f"{settings.site_base_url}/media/{ball.wild_card}")
        embed.set_footer(text="Only the first catch collects it.")
        return embed

    def treasure(self, bounty: Bounty) -> str:
        """The treasure of a bounty as the board names it, with its emoji when the bot has it."""
        ball = bounty.cached_ball
        emoji = self.bot.get_emoji(ball.emoji_id)
        return f"{emoji} **{ball.country}**" if emoji else f"**{ball.country}**"

    async def board(self) -> discord.Embed:
        """
        Every bounty that can be collected right now, then the ones collected in the last 24 hours
        with who took them.

        A bounty that has not opened yet is left out: when the next poster goes up is not something
        players are told in advance. One that ran out with nobody catching the treasure is left out
        too, there being nothing left to say about it.
        """
        now = timezone.now()
        live = [
            f"{self.treasure(bounty)} · {format_currency(bounty.reward, True, self.bot)}"
            + (f" · {bounty.cached_special.name}" if bounty.cached_special else "")
            + f" · ends {format_dt(bounty.ends_at, style='R')}"
            async for bounty in Bounty.objects.filter(claimed_by__isnull=True, starts_at__lte=now, ends_at__gte=now)
            .select_related("ball", "special")
            .order_by("ends_at", "pk")
        ]
        collected = [
            f"{self.treasure(bounty)} · {format_currency(bounty.reward, True, self.bot)}"
            f" · <@{bounty.claimed_by.discord_id}> {format_dt(bounty.claimed_at, style='R')}"  # pyright: ignore[reportArgumentType, reportOptionalMemberAccess]
            async for bounty in Bounty.objects.filter(claimed_by__isnull=False, claimed_at__gte=now - RECENT)
            .select_related("ball", "claimed_by")
            .order_by("-claimed_at", "-pk")
        ]
        embed = discord.Embed(title="Wanted posters", colour=settings.embed_colour)
        embed.description = "\n\n".join(
            (
                self.section(f"Up for grabs ({len(live)})", live, "No bounty is running right now.", BOARD_ROOM // 2),
                self.section(
                    f"Collected in the last 24 hours ({len(collected)})",
                    collected,
                    "Nobody collected a bounty in the last 24 hours.",
                    BOARD_ROOM // 2,
                ),
            )
        )
        embed.set_footer(text="Only the first catch collects a bounty.")
        return embed

    @staticmethod
    def section(heading: str, lines: list[str], when_empty: str, room: int) -> str:
        """One list of the board, cut at a whole line and saying how many it left out when it is too long."""
        if not lines:
            return f"### {heading}\n{when_empty}"
        shown: list[str] = []
        used = 0
        for line in lines:
            if used + len(line) + 1 > room:
                break
            shown.append(line)
            used += len(line) + 1
        if len(shown) < len(lines):
            shown.append(f"… and {len(lines) - len(shown)} more")
        return f"### {heading}\n" + "\n".join(shown)

    @app_commands.command()
    async def bounties(self, interaction: discord.Interaction["BallsDexBot"]):
        """
        See the bounties up for grabs, and who collected one in the last 24 hours.
        """
        await interaction.response.send_message(
            embed=await self.board(), ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
        )

    @tasks.loop(minutes=2)
    async def put_up_posters(self):
        """
        Announce the bounties that have opened and not been announced yet.

        The date is written before the announcement goes out, and only when the row is still
        unannounced, so two overlapping runs of this loop cannot both post the same poster.

        It is written back to NULL when the poster reached nobody: a send that fails, or that
        finds no channel to post in because the main server or its spawn channel is not set up
        yet, used to leave the bounty marked as announced for good, with nothing ever posted.
        The next run tries again instead.
        """
        now = timezone.now()
        due = Bounty.objects.filter(
            announced_at__isnull=True, claimed_by__isnull=True, starts_at__lte=now, ends_at__gte=now
        ).select_related("ball", "special")
        async for bounty in due:
            claimed_the_announcement = await Bounty.objects.filter(pk=bounty.pk, announced_at__isnull=True).aupdate(
                announced_at=now
            )
            if not claimed_the_announcement:
                continue
            await self.put_up_one(bounty)

    async def put_up_one(self, bounty: Bounty):
        """
        Post one poster, and hand the bounty back to the next run of the loop if it did not go out.

        A bounty announced nowhere is the one case where reaching no channel is the intent, so it
        stays marked as announced rather than being tried again every two minutes.
        """
        ball = bounty.cached_ball
        try:
            sent, missed = await announce_to_spawn_channels(self.bot, self.poster(bounty), scope=bounty.announce_to)
        except Exception:
            await self.announce_again(bounty)
            log.error(
                f"Wanted poster for {ball.country} ({bounty.reward:,}) could not go out. It stays unannounced "
                f"and the next run will try again.",
                exc_info=True,
                extra={"webhook": True},
            )
            return
        if not sent and bounty.announce_to != AnnouncementScope.NONE:
            await self.announce_again(bounty)
            log.warning(
                f"Wanted poster for {ball.country} ({bounty.reward:,}) reached no channel ({missed} missed). "
                f"Check the main server and its spawn channel; the next run will try again.",
                extra={"webhook": True},
            )
            return
        log.info(
            f"Wanted poster for {ball.country} ({bounty.reward:,}) went out to {sent} channels, {missed} missed.",
            extra={"webhook": True},
        )

    @staticmethod
    async def announce_again(bounty: Bounty):
        """Put the bounty back in the queue of the loop, so its poster is tried again."""
        await Bounty.objects.filter(pk=bounty.pk).aupdate(announced_at=None)

    @put_up_posters.before_loop
    async def before_put_up_posters(self):
        await self.bot.wait_until_ready()
