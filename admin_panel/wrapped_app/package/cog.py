"""The player side of the wrapped: one command that hands a player the link to their own page."""

import logging
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands
from django.urls import reverse

from settings.models import settings
from wrapped_app.models import PlayerWrapped, WrappedEdition

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot

log = logging.getLogger("ballsdex.packages.wrapped")


def page_url(wrapped: PlayerWrapped) -> str:
    """The address of a wrapped, on the site the panel is served from."""
    return f"{settings.site_base_url.rstrip('/')}{reverse('wrapped_app:page', args=(wrapped.token,))}"


class WrappedCog(commands.Cog):
    def __init__(self, bot: "BallsDexBot"):
        self.bot = bot

    @app_commands.command(name="wrapped")
    async def wrapped(self, interaction: discord.Interaction["BallsDexBot"]):
        """
        Open your year in review.
        """
        await interaction.response.defer(thinking=True, ephemeral=True)
        # the latest edition that is out, and this player's page in it
        edition = await WrappedEdition.objects.filter(published=True).order_by("-year").afirst()
        if edition is None:
            await interaction.followup.send(
                "The wrapped is not out yet. It will be announced as soon as your year is ready.", ephemeral=True
            )
            return
        wrapped = await PlayerWrapped.objects.filter(edition=edition, player__discord_id=interaction.user.id).afirst()
        if wrapped is None:
            await interaction.followup.send(
                f"There is no {edition.year} wrapped under your name: "
                "it only covers the captains who were at sea before the year was sealed.",
                ephemeral=True,
            )
            return

        view = discord.ui.View()
        view.add_item(discord.ui.Button(label=f"Open my {edition.year} wrapped", url=page_url(wrapped)))
        said = f"## Your {edition.year} wrapped is ready\nA whole year at sea, one page at a time."
        if wrapped.title_name:
            said += " There is a title waiting for you at the end."
        # the link opens the page for whoever holds it, hence the warning
        said += "\n-# This link is yours alone: anyone who has it can read your year."
        await interaction.followup.send(said, view=view, ephemeral=True)
