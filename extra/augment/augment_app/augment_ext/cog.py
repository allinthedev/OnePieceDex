import logging
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from augment_app import purchase
from augment_app.purchase import Refusal
from ballsdex.core.game_events import Event, EventContext, bus, command_did_nothing, command_worked
from ballsdex.core.utils.buttons import ConfirmChoiceView
from ballsdex.core.utils.transformers import BallInstanceTransform
from bd_models.models import Player
from settings.models import settings
from settings.utils import format_currency

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot
    from bd_models.models import BallInstance

log = logging.getLogger(__name__)


class Augment(commands.Cog):
    """
    Spend berries to raise a card's stats for good, a limited number of times per card.
    """

    def __init__(self, bot: "BallsDexBot"):
        self.bot = bot

    @app_commands.command()
    @app_commands.checks.cooldown(1, 5, key=lambda i: i.user.id)
    async def augment(self, interaction: discord.Interaction["BallsDexBot"], countryball: BallInstanceTransform):
        """
        Spend berries to raise a card's attack and health for good. A card only takes a few augments.

        Parameters
        ----------
        countryball: BallInstance
            The card you want to augment.
        """
        await interaction.response.defer(thinking=True, ephemeral=True)
        player, _ = await Player.objects.aget_or_create(discord_id=interaction.user.id)

        try:
            offer, balance = await purchase.aquote(player.pk, countryball.pk)
        except purchase.Refused as refused:
            command_did_nothing(interaction)
            await interaction.followup.send(self._explain(refused), ephemeral=True)
            return

        embed = self._build_prompt_embed(countryball, offer, balance)
        view = ConfirmChoiceView(interaction, accept_message="Augmenting...", cancel_message="Augment cancelled.")
        await interaction.followup.send(embed=embed, view=view, ephemeral=True)
        await view.wait()
        if not view.value:
            command_did_nothing(interaction)
            return

        # The prompt may have been open for a minute and a half: the purchase is decided on what the
        # database holds now, and only goes through if that is still the offer shown above.
        try:
            receipt = await purchase.abuy(player.pk, countryball.pk, offer, server_id=interaction.guild_id)
        except purchase.Refused as refused:
            command_did_nothing(interaction)
            await interaction.followup.send(f"{self._explain(refused)}\nYou were not charged.", ephemeral=True)
            return

        command_worked(interaction)
        countryball.attack_bonus = offer.attack_after
        countryball.health_bonus = offer.health_after
        try:
            await interaction.followup.send(
                embed=self._build_result_embed(countryball, offer, receipt.balance), ephemeral=True
            )
        except discord.HTTPException:
            # the augment is bought and paid for whether or not Discord took the message: the event
            # below still has to go out, or a quest would miss an augment the player did pay for
            log.warning("Could not confirm the augment of %s to player %s", countryball.pk, player.pk, exc_info=True)
        # the card goes with the event, with its new stats, so a quest can ask for a card augmented past a
        # bonus rather than only for the purchase
        await bus.dispatch(
            player,
            Event.AUGMENT,
            context=EventContext(
                instances=[countryball], amount=-offer.price, price=offer.price, server_id=interaction.guild_id
            ),
            channel_id=interaction.channel_id,
        )

    def _explain(self, refused: purchase.Refused) -> str:
        """Why an augment was not sold, in the words the player reads."""
        name = settings.collectible_name
        config = refused.config
        match refused.reason:
            case Refusal.CLOSED:
                return "Augments are closed at the moment."
            case Refusal.NOT_OWNED:
                return f"This {name} is not in your collection any more."
            case Refusal.LOCKED:
                return f"This {name} is locked for a trade or a sale and cannot be augmented right now."
            case Refusal.NO_AUGMENT_LEFT:
                return f"This {name} has already taken every augment one can hold ({config.max_augments})."
            case Refusal.AT_CEILING:
                return (
                    f"An augment has nothing to add to this {name}: its stats are already as high as an "
                    f"augment can take them (ATK {config.attack_ceiling:+d}%, HP {config.health_ceiling:+d}%)."
                )
            case Refusal.CANNOT_AFFORD:
                offer = refused.offer
                made_of = ""
                if offer is not None and offer.surcharge:
                    # a player who has the price of the augment itself has to be told what the rest is
                    made_of = (
                        f" ({format_currency(offer.base_price, False, self.bot)} for the augment + "
                        f"{format_currency(offer.surcharge, False, self.bot)} {offer.surcharge_special} surcharge)"
                    )
                return (
                    f"You don't have enough {settings.currency_display_plural(self.bot)} to augment this {name}.\n"
                    f"Cost: **{format_currency(refused.price, False, self.bot)}**{made_of}\n"
                    f"Your balance: **{format_currency(refused.balance, False, self.bot)}**"
                )
            case _:
                return (
                    f"This {name} or the price of its augment changed while you were deciding. "
                    "Run the command again to see the current offer."
                )

    @staticmethod
    def _stat_line(label: str, before: int, after: int) -> str:
        if after == before:
            # at its ceiling, or a stat the panel gives no step to: either way this augment leaves it alone
            return f"{label}: **{before:+d}%** (unchanged)"
        return f"{label}: {before:+d}% \N{RIGHTWARDS ARROW} **{after:+d}%**"

    def _build_prompt_embed(self, countryball: "BallInstance", offer: purchase.Offer, balance: int) -> discord.Embed:
        price = format_currency(offer.price, False, self.bot)
        if offer.surcharge:
            # the two parts of the price on their own lines, then their sum: a total alone would not say
            # why this card pays more than the same one without its special
            cost = (
                f"**Augment:** {format_currency(offer.base_price, False, self.bot)}\n"
                f"**{offer.surcharge_special} surcharge:** +{format_currency(offer.surcharge, False, self.bot)}\n"
                f"**Cost:** {price}"
            )
            included = f", {offer.surcharge_special} surcharge included"
        else:
            cost = f"**Cost:** {price}"
            included = ""
        if offer.next_price is None:
            following = f"It is the last augment this {settings.collectible_name} can take."
        else:
            following = f"The one after would cost {format_currency(offer.next_price, False, self.bot)}{included}."
        return discord.Embed(
            title=f"Augment {countryball.countryball.country}",
            description=(
                f"{countryball.description(include_emoji=True, bot=self.bot)}\n\n"
                f"**Augment {offer.level + 1} of {offer.max_level}**\n"
                f"{self._stat_line('ATK', offer.attack_before, offer.attack_after)}\n"
                f"{self._stat_line('HP', offer.health_before, offer.health_after)}\n\n"
                f"{cost}\n"
                f"**Your balance:** {format_currency(balance, False, self.bot)}\n"
                f"{following}\n\n"
                f"An augment always works and is permanent: it stays on the {settings.collectible_name} "
                "when it changes hands, and it cannot be undone or refunded.\n\n"
                f"Do you want to augment this {settings.collectible_name} for **{price}**?"
            ),
            color=settings.embed_colour,
        )

    def _build_result_embed(self, countryball: "BallInstance", offer: purchase.Offer, balance: int) -> discord.Embed:
        return discord.Embed(
            title="Augment done!",
            description=(
                f"{countryball.description(include_emoji=True, bot=self.bot)}\n\n"
                f"{self._stat_line('ATK', offer.attack_before, offer.attack_after)}\n"
                f"{self._stat_line('HP', offer.health_before, offer.health_after)}\n"
                f"Augment {offer.level + 1} of {offer.max_level}\n\n"
                f"Remaining balance: **{format_currency(balance, False, self.bot)}**"
            ),
            color=settings.embed_colour,
        )
