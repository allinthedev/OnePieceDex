"""The /redeem command, and the two places codes are hidden in."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

import discord
from asgiref.sync import sync_to_async
from discord import app_commands
from discord.ext import commands

from ballsdex.core.hooks import CatchMessageContext, SpawnMessageContext, hook
from ballsdex.core.utils.formatting import format_command_mentions
from bd_models.models import Player

from ..codes import Refused, UnknownCode, hide, redeem
from ..models import RedeemCode, RedeemSettings

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot

log = logging.getLogger("redeem")


class RedeemCog(commands.Cog, name="Redeem"):
    """Codes that give something."""

    def __init__(self, bot: "BallsDexBot"):
        self.bot = bot
        # when each player typed a wrong code, to stop anybody going through them all
        self.wrong: dict[int, list[float]] = {}

    def recent_wrong(self, user_id: int, minutes: int) -> list[float]:
        since = time.monotonic() - minutes * 60
        recent = [at for at in self.wrong.get(user_id, ()) if at > since]
        if recent:
            self.wrong[user_id] = recent
        else:
            self.wrong.pop(user_id, None)
        return recent

    @app_commands.command(name="redeem")
    @app_commands.describe(code="The code you found.")
    async def redeem(self, interaction: discord.Interaction["BallsDexBot"], code: app_commands.Range[str, 1, 32]):
        """
        Use a code and get what is behind it.
        """
        await interaction.response.defer(thinking=True, ephemeral=True)
        config = await sync_to_async(RedeemSettings.load)()
        user = interaction.user
        if config.wrong_tries and len(self.recent_wrong(user.id, config.wrong_minutes)) >= config.wrong_tries:
            await interaction.followup.send(
                f"Too many wrong codes. Try again in {config.wrong_minutes} minutes.", ephemeral=True
            )
            return
        player, _ = await Player.objects.aget_or_create(discord_id=user.id)
        try:
            result = await sync_to_async(redeem)(
                code, player.pk, server_id=interaction.guild_id, channel_id=interaction.channel_id
            )
        except Refused as error:
            if isinstance(error, UnknownCode):
                self.wrong.setdefault(user.id, []).append(time.monotonic())
            await interaction.followup.send(str(error), ephemeral=True)
            return
        log.info("%s (%s) used code %s: %s", user, user.id, result.code, ", ".join(result.lines))
        got = "\n".join(f"- {line}" for line in result.lines)
        await interaction.followup.send(f"🎁 Code **{result.code}** redeemed! You got:\n{got}", ephemeral=True)
        if result.code.hidden and config.announce_finds:
            try:
                await interaction.followup.send(
                    f"🎁 {user.mention} got the hidden code **{result.code}**!",
                    ephemeral=False,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except discord.HTTPException:
                log.warning("could not say who got code %s", result.code)

    @hook("spawn_message")
    async def hide_in_spawn(self, ctx: SpawnMessageContext):
        # `algo` is only set on a natural spawn: one made by staff or by a paid burst carries no code
        if ctx.view.algo is None:
            return
        if line := await sync_to_async(hide)(RedeemCode.Origin.SPAWN, ctx.guild_id, ctx.view.model.pk):
            ctx.content = f"{ctx.content}\n{format_command_mentions(line, self.bot)}".strip()

    @hook("catch_message")
    async def hide_in_catch(self, ctx: CatchMessageContext):
        # a dropped card can be dropped and caught again for ever
        if ctx.view.ballinstance is not None:
            return
        card = ctx.ball_instance
        guild_id = ctx.interaction.guild_id
        if line := await sync_to_async(hide)(RedeemCode.Origin.CATCH, guild_id, card.ball_id, card.special_id):
            ctx.content = f"{ctx.content.rstrip()}\n{format_command_mentions(line, self.bot)}"
