from dataclasses import dataclass
from typing import TYPE_CHECKING

import discord
from asgiref.sync import sync_to_async
from collector_app.models import Collector, CollectorTier
from discord.ui import ActionRow, Button, Separator, TextDisplay

from ballsdex.core.discord import Container, LayoutView, Modal
from ballsdex.core.utils.buttons import ConfirmChoiceView
from ballsdex.core.utils.utils import can_mention
from bd_models.models import Player
from settings.models import settings
from settings.utils import format_currency

from .requirements import (
    ClaimResult,
    RequirementStatus,
    claim_tier,
    counting_rules,
    evaluate_requirements,
    is_claimed,
    tier_requirements,
)

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot

type Interaction = discord.Interaction["BallsDexBot"]

# a collector asking for dozens of treasures can't show them all in a message
MAX_REQUIREMENT_LINES = 10
# a recipe has a whole page to itself, it can list more
PAGE_REQUIREMENT_LINES = 20


def missing_text(statuses: list[RequirementStatus], bot: "BallsDexBot | None" = None) -> str:
    lines = [status.describe(bot) for status in statuses[:MAX_REQUIREMENT_LINES]]
    if len(statuses) > MAX_REQUIREMENT_LINES:
        lines.append(f"-# ...and {len(statuses) - MAX_REQUIREMENT_LINES} more")
    return "\n".join(lines)


@dataclass
class TierState:
    tier: CollectorTier
    claimed: bool
    statuses: list[RequirementStatus]

    @property
    def available(self) -> bool:
        return self.tier.enabled and self.tier.level.claimable

    @property
    def missing(self) -> list[RequirementStatus]:
        return [status for status in self.statuses if not status.met]

    @property
    def ready(self) -> bool:
        return self.available and not self.claimed and not self.missing

    @property
    def needs_confirmation(self) -> bool:
        return bool(self.tier.price) or any(status.consumed for status in self.statuses)

    @property
    def progress(self) -> float:
        """
        How close the player is to claiming, from 0 to 1. Lines count equally, so a recipe missing a copy of one
        treasure out of two comes before one missing both, and 98 of the 99 copies asked beats 2 of them.
        """
        lines = [status for status in self.statuses if status.requirement.amount]
        if not lines:
            return 1.0
        owned = sum(min(x.owned, x.requirement.amount) / x.requirement.amount for x in lines)
        return owned / len(lines)


@dataclass
class RecipePage:
    """
    A page of the claim menu: one tier of a collector, with the player's progress on it.
    """

    collector: Collector
    tier: CollectorTier
    state: TierState | None = None

    @property
    def ready(self) -> bool:
        return self.state is not None and self.state.ready

    @property
    def pending(self) -> bool:
        """
        Whether the player can still claim it, now or once they meet the requirements.
        """
        return self.state is not None and self.state.available and not self.state.claimed

    @property
    def missing_count(self) -> int:
        # recipes that can't be claimed anymore come last
        return len(self.state.missing) if self.pending and self.state else 999

    @property
    def progress(self) -> float:
        # recipes that can't be claimed anymore come last, below a recipe nothing has been gathered for
        return self.state.progress if self.pending and self.state else -1.0


def load_tier_states(player_id: int, tiers: list[CollectorTier]) -> list[TierState]:
    rules = counting_rules()
    return [
        TierState(
            tier=tier,
            claimed=is_claimed(player_id, tier),
            statuses=evaluate_requirements(player_id, tier_requirements(tier), rules),
        )
        for tier in tiers
    ]


class ClaimTierButton(Button["CollectorClaimView"]):
    def __init__(self, state: TierState, *, watching: bool = False):
        level = state.tier.level
        if watching:
            # somebody else's progress: there is nothing to press, the button only says why
            style, label = discord.ButtonStyle.secondary, "Only they can claim it"
        elif state.claimed:
            style, label = discord.ButtonStyle.secondary, "Already claimed"
        elif not state.available:
            style, label = discord.ButtonStyle.secondary, "Not available yet"
        else:
            # a click on an incomplete recipe tells exactly what is missing
            style = discord.ButtonStyle.success if not state.missing else discord.ButtonStyle.primary
            label = f"Claim {level.name}"
        super().__init__(
            style=style,
            label=label,
            emoji=level.emoji or None,
            disabled=watching or state.claimed or not state.available,
        )

    async def callback(self, interaction: Interaction):
        assert self.view
        await self.view.claim(interaction)


class PageButton(Button["CollectorClaimView"]):
    def __init__(self, label: str, step: int, disabled: bool):
        super().__init__(style=discord.ButtonStyle.secondary, label=label, disabled=disabled)
        self.step = step

    async def callback(self, interaction: Interaction):
        assert self.view
        await self.view.show_page(interaction, self.view.index + self.step)


class JumpButton(Button["CollectorClaimView"]):
    def __init__(self, label: str):
        super().__init__(style=discord.ButtonStyle.primary, label=label)

    async def callback(self, interaction: Interaction):
        assert self.view
        await interaction.response.send_modal(JumpModal(self.view))


class JumpModal(Modal, title="Go to a recipe"):
    page = discord.ui.TextInput(label="Page number", placeholder="Enter a number", min_length=1, max_length=5)

    def __init__(self, view: "CollectorClaimView"):
        super().__init__()
        self.claim_view = view
        self.page.placeholder = f"Enter a number between 1 and {len(view.pages)}"

    async def on_submit(self, interaction: Interaction):
        try:
            index = int(self.page.value) - 1
        except ValueError:
            await interaction.response.send_message("That's not a number.", ephemeral=True)
            return
        if not 0 <= index < len(self.claim_view.pages):
            await interaction.response.send_message(
                f"Enter a number between 1 and {len(self.claim_view.pages)}.", ephemeral=True
            )
            return
        await self.claim_view.show_page(interaction, index)


class CollectorClaimView(LayoutView):
    """
    Shows one recipe per page, a tier of a collector with the player's progress on it, and a button to claim it.

    `watched` is the name of the player when somebody else is looking at their progress. The menu then only
    shows: it words every line about that player, its button is greyed out and `claim` refuses.
    """

    def __init__(
        self,
        bot: "BallsDexBot",
        player: Player,
        pages: list[RecipePage],
        *,
        index: int = 0,
        watched: str | None = None,
    ):
        super().__init__(timeout=300)
        self.bot = bot
        self.player = player
        self.watched = watched
        self.pages = pages
        self.index = index
        self.message: discord.Message | None = None

    @property
    def page(self) -> RecipePage:
        return self.pages[self.index]

    async def on_timeout(self):
        for item in self.walk_children():
            if isinstance(item, Button):
                item.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass

    async def show_page(self, interaction: Interaction, index: int):
        self.index = max(0, min(index, len(self.pages) - 1))
        await self.refresh()
        await interaction.response.edit_message(view=self)

    async def refresh(self, *, reload_state: bool = False):
        page = self.page
        if reload_state or page.state is None:
            page.state = (await sync_to_async(load_tier_states)(self.player.pk, [page.tier]))[0]
        self.clear_items()

        ball = page.collector.cached_ball
        emoji = self.bot.get_emoji(ball.emoji_id) if ball else None
        container = Container(
            TextDisplay(f"# {f'{emoji} ' if emoji else ''}{page.collector.name}"),
            *([TextDisplay(f"-# \N{EYES} {self.watched}'s progress, not yours")] if self.watched else []),
            Separator(),
            TextDisplay(self._describe(page.state)),
            accent_colour=settings.embed_colour,
        )
        if len(self.pages) > 1:
            container.add_item(TextDisplay(f"-# Recipe {self.index + 1}/{len(self.pages)}"))
            container.add_item(
                ActionRow(
                    PageButton("◀", -1, self.index == 0),
                    JumpButton(f"{self.index + 1}/{len(self.pages)}"),
                    PageButton("▶", 1, self.index >= len(self.pages) - 1),
                )
            )
        container.add_item(ActionRow(ClaimTierButton(page.state, watching=self.watched is not None)))
        self.add_item(container)

    def _describe(self, state: TierState) -> str:
        level = state.tier.level
        title = f"## {f'{level.emoji} ' if level.emoji else ''}{level.name}"
        who = self.watched
        if state.claimed:
            if who:
                return f"{title}\n\N{WHITE HEAVY CHECK MARK} {who} already has this collector card"
            return f"{title}\n\N{WHITE HEAVY CHECK MARK} Already claimed"
        if not state.available:
            return f"{title}\n\N{LOCK} Not available yet"

        lines = [title]
        if not state.statuses:
            lines.append(
                f"No requirement, {who} can claim it themselves for free!"
                if who
                else "No requirement, it's free to claim!"
            )
        elif state.missing:
            lines.append(
                f"{who} is missing {len(state.missing)} of {len(state.statuses)} requirements:"
                if who
                else f"Missing {len(state.missing)} of {len(state.statuses)} requirements:"
            )
        elif who:
            lines.append(f"\N{SPARKLES} {who} meets every requirement, they can claim it themselves!")
        else:
            lines.append("\N{SPARKLES} You meet every requirement, you can claim it!")

        # said once for the whole recipe rather than on every line when everything is used up
        all_consumed = bool(state.statuses) and all(status.consumed for status in state.statuses)
        if all_consumed:
            lines.append(f"-# Every {settings.collectible_name} of this recipe is used up when claiming.")

        # long recipes only show what is missing, a message can't hold hundreds of lines
        shown = state.statuses if len(state.statuses) <= PAGE_REQUIREMENT_LINES else (state.missing or [])
        lines.extend(
            status.describe(self.bot, show_consumed=not all_consumed) for status in shown[:PAGE_REQUIREMENT_LINES]
        )
        if len(shown) > PAGE_REQUIREMENT_LINES:
            lines.append(f"-# ...and {len(shown) - PAGE_REQUIREMENT_LINES} more missing")
        elif len(state.statuses) > PAGE_REQUIREMENT_LINES:
            lines.append(f"-# {len(state.statuses)} {settings.plural_collectible_name} needed in total")

        if state.tier.price:
            lines.append(f"Cost: **{format_currency(state.tier.price, False, self.bot)}**")
        return "\n".join(lines)

    async def claim(self, interaction: Interaction):
        page = self.page
        state = page.state
        assert state
        tier = state.tier
        tier_name = f"**{page.collector.name}** ({tier.level.name})"

        if self.watched:
            # the button is greyed out, this is for a click that got through anyway
            await interaction.response.send_message(
                f"This is {self.watched}'s progress on {tier_name}, only they can claim it.", ephemeral=True
            )
            return

        if state.missing:
            # tell exactly what is missing, the list above may be outdated
            statuses = await sync_to_async(evaluate_requirements)(
                self.player.pk, [status.requirement for status in state.statuses]
            )
            state.statuses = statuses
            if missing := state.missing:
                await interaction.response.send_message(
                    f"You can't claim {tier_name} yet, you're missing:\n" + missing_text(missing, self.bot),
                    ephemeral=True,
                )
                return

        if state.needs_confirmation:
            costs = []
            if tier.price:
                costs.append(f"cost **{format_currency(tier.price, False, self.bot)}**")
            if consumed := [status for status in state.statuses if status.consumed]:
                listed = ", ".join(
                    f"{status.requirement.amount}× {status.label(self.bot)}"
                    for status in consumed[:MAX_REQUIREMENT_LINES]
                )
                if len(consumed) > MAX_REQUIREMENT_LINES:
                    listed += f" and {len(consumed) - MAX_REQUIREMENT_LINES} more"
                costs.append(f"use up {listed}")
            confirm = ConfirmChoiceView(
                interaction, accept_message="Claiming...", cancel_message="The claim was cancelled."
            )
            await interaction.response.send_message(
                f"Claiming {tier_name} will {' and '.join(costs)}. Do you want to continue?",
                view=confirm,
                ephemeral=True,
            )
            await confirm.wait()
            if not confirm.value:
                return
            interaction = confirm.interaction_response
        else:
            await interaction.response.defer()

        result = await sync_to_async(claim_tier)(self.player.pk, tier.pk, interaction.guild_id)
        await self._send_result(interaction, tier_name, result)

    async def _send_result(self, interaction: Interaction, tier_name: str, result: ClaimResult):
        match result.status:
            case "claimed":
                assert result.card
                await self.refresh(reload_state=True)
                if self.message:
                    await self.message.edit(view=self)
                await interaction.followup.send(
                    f"\N{PARTY POPPER} {interaction.user.mention} claimed the {tier_name} collector card!\n"
                    f"{result.card.description(include_emoji=True, bot=self.bot)}",
                    allowed_mentions=await can_mention([self.player]),
                )
            case "missing":
                await interaction.followup.send(
                    f"You can't claim {tier_name} yet, you're missing:\n" + missing_text(result.missing, self.bot),
                    ephemeral=True,
                )
            case "already_claimed":
                await interaction.followup.send(f"You already claimed {tier_name}.", ephemeral=True)
            case "not_enough_money":
                await interaction.followup.send(
                    f"You don't have enough {settings.currency_display_plural(self.bot)} to claim {tier_name}.",
                    ephemeral=True,
                )
            case "locked":
                await interaction.followup.send(
                    f"Some of the {settings.plural_collectible_name} needed for {tier_name} are locked in a trade, "
                    "try again once it's over.",
                    ephemeral=True,
                )
            case "unavailable":
                await interaction.followup.send(f"{tier_name} can't be claimed right now.", ephemeral=True)
