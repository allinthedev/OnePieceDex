from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import discord
from asgiref.sync import sync_to_async
from currency_app.ledger import adjust_money
from currency_app.models import BerryTransaction, CurrencySettings, DailyBonusRole
from discord import app_commands
from discord.ext import commands
from discord.utils import format_dt
from django.db import transaction
from django.db.models import Count, Sum
from django.utils import timezone
from eventpass_app import wallet as pass_wallet
from eventpass_app.transformers import EventPassTransform

from ballsdex.core.game_events import Event, EventContext, bus, command_did_nothing
from ballsdex.core.utils.buttons import ConfirmChoiceView
from ballsdex.core.utils.leaderboard import EXTRA_ROWS, LEADERBOARD_SIZE, send_leaderboard
from ballsdex.core.utils.short_numbers import ShortAmount
from ballsdex.core.utils.utils import can_mention, member_role_ids
from bd_models.enums import BerryPolicy
from bd_models.models import Player, Trade
from settings.models import settings
from settings.utils import format_currency

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot


class NotEnoughMoney(RuntimeError):
    """
    The sender's balance dropped below the donated amount before the transaction locked it.
    """


async def claims_in_a_row(player_id: int, grace: timedelta) -> int:
    """
    How many daily claims the player has made without a break, up to their last one, read from the berry ledger.

    Only for a player whose streak was not being counted yet: from then on it is kept with their other data.
    """
    count, newer = 0, None
    dates = BerryTransaction.objects.filter(player_id=player_id, reason=BerryTransaction.Reason.DAILY)
    async for claimed_at in dates.order_by("-created_at").values_list("created_at", flat=True):
        if newer is not None and newer - claimed_at > grace:
            break
        count, newer = count + 1, claimed_at
    return count


class Money(commands.GroupCog):
    """
    Currency commands
    """

    def __init__(self, bot: "BallsDexBot"):
        self.bot = bot

    @app_commands.command()
    async def balance(self, interaction: discord.Interaction["BallsDexBot"]):
        """
        Check your balance.
        """
        try:
            player = await Player.objects.aget(discord_id=interaction.user.id)
        except Player.DoesNotExist:
            balance = 0
        else:
            balance = player.money
        await interaction.response.send_message(
            f"You have {format_currency(balance, shortened=False, bot=self.bot)}.", ephemeral=True
        )

    @app_commands.command()
    async def leaderboard(self, interaction: discord.Interaction["BallsDexBot"]):
        """
        Show the top 20 richest players.
        """
        await interaction.response.defer(thinking=True)
        holders = Player.objects.filter(money__gt=0)
        totals = await holders.aaggregate(total=Sum("money"), players=Count("id"))
        if not totals["total"]:
            await interaction.followup.send(f"Nobody has any {settings.currency_plural} yet.", ephemeral=True)
            return

        currency = settings.currency_display_plural(self.bot)
        await send_leaderboard(
            interaction,
            title=f"{(settings.currency_name or 'currency').capitalize()} Leaderboard",
            subtitle=f"Total: {totals['total']:,} {currency} owned by {totals['players']:,} players",
            ranking=[
                x
                async for x in holders.order_by("-money").values_list("discord_id", "money")[
                    : LEADERBOARD_SIZE + EXTRA_ROWS
                ]
            ],
            describe=lambda money: f"Balance: {money:,} {currency} ({money / totals['total'] * 100:.1f}% of all)",
        )

    @transaction.atomic()
    def perform_donation(self, old_player: Player, new_player: Player, amount: int) -> Trade:
        # a plain refresh does not lock, so two concurrent donations could both pass the check
        # below and overdraw the account. Ordering by primary key keeps two players donating to
        # each other from deadlocking.
        locked = {
            player.pk: player
            for player in Player.objects.select_for_update()
            .filter(pk__in=(old_player.pk, new_player.pk))
            .order_by("pk")
        }
        sender, recipient = locked[old_player.pk], locked[new_player.pk]
        if not sender.can_afford(amount):
            raise NotEnoughMoney(f"Player's balance changed, cannot afford donation anymore {amount=} {sender.money=}")
        # both sides go through the ledger so the donation is traceable; the rows are already locked
        # above, so the lock adjust_money takes itself is a no-op and cannot deadlock here
        adjust_money(
            sender, -amount, reason=BerryTransaction.Reason.GIVE_SENT, description=f"Gave to {recipient.discord_id}"
        )
        adjust_money(
            recipient,
            amount,
            reason=BerryTransaction.Reason.GIVE_RECEIVED,
            description=f"Received from {sender.discord_id}",
        )
        return Trade.objects.create(player1=sender, player2=recipient, player1_money=amount)

    @app_commands.command()
    async def give(
        self,
        interaction: discord.Interaction["BallsDexBot"],
        user: discord.User,
        amount: app_commands.Transform[int, ShortAmount(1)],
        event_pass: EventPassTransform | None = None,
    ):
        """
        Give money to a player.

        Parameters
        ----------
        user: discord.User
            The player you want to give money to.
        amount: int
            The amount to give: 15000, 15k or 1.5m.
        event_pass: EventPass
            Give that event's own currency instead of berries.
        """
        if event_pass is not None and not event_pass.currency_name:
            await interaction.response.send_message(
                f"**{event_pass.name}** has no currency of its own to give.", ephemeral=True
            )
            return

        def worth(value: int) -> str:
            """The amount written in whichever of the two is being given."""
            if event_pass is not None:
                return pass_wallet.format_tokens(event_pass, value)
            return format_currency(value, bot=self.bot)

        currency = event_pass.currency_name if event_pass is not None else settings.currency_display_plural(self.bot)

        if amount < 1:
            await interaction.response.send_message("Amount must be strictly positive.", ephemeral=True)
            return
        if user.bot:
            await interaction.response.send_message("You cannot donate to bots.", ephemeral=True)
            return
        if user == interaction.user:
            await interaction.response.send_message(f"You cannot give {currency} to yourself.", ephemeral=True)
            return

        await interaction.response.defer()
        old_player, _ = await Player.objects.aget_or_create(discord_id=interaction.user.id)
        if event_pass is not None:
            held = await pass_wallet.abalance(old_player.pk, event_pass.pk)
            enough = held >= amount
        else:
            enough = old_player.can_afford(amount)
        if not enough:
            await interaction.followup.send(f"You do not have enough {currency}.", ephemeral=True)
            return

        new_player, _ = await Player.objects.aget_or_create(discord_id=user.id)
        blocked = await new_player.is_blocked(old_player)
        if blocked:
            await interaction.followup.send("You cannot interact with a user that has blocked you.", ephemeral=True)
            return
        if new_player.discord_id in self.bot.blacklist:
            await interaction.followup.send("You cannot donate to a blacklisted user.", ephemeral=True)
            return

        # the policy is about who may send a player money, not about which money it is, so it guards both
        if new_player.berry_policy == BerryPolicy.ALWAYS_DENY:
            await interaction.followup.send(f"This player does not accept {currency}.", ephemeral=True)
            return
        if new_player.berry_policy == BerryPolicy.FRIENDS_ONLY and not await new_player.is_friend(old_player):
            await interaction.followup.send(f"This player only accepts {currency} from friends.", ephemeral=True)
            return
        if new_player.berry_policy == BerryPolicy.REQUEST_APPROVAL:
            view = ConfirmChoiceView(
                interaction,
                user=user,
                accept_message=f"Accepted, the {currency} are yours.",
                cancel_message="Declined.",
            )
            await interaction.followup.send(
                f"{user.mention}, {interaction.user.mention} wants to send you {worth(amount)}. Do you accept?",
                view=view,
                allowed_mentions=await can_mention([new_player]),
            )
            await view.wait()
            if view.value is not True:
                return
            # the balance can move while the prompt is open, so it is checked again below
            await old_player.arefresh_from_db(fields=("money",))  # pyright: ignore[reportArgumentType]

        if event_pass is not None:
            try:
                await pass_wallet.agive_to_player(
                    old_player.pk,
                    new_player.pk,
                    event_pass.pk,
                    amount,
                    # adjust() trims it to what the ledger column holds
                    label=f"{interaction.user} to {user}",
                )
            except pass_wallet.NotEnough as error:
                await interaction.followup.send(
                    f"Your balance changed, you only hold {worth(error.held)} now.", ephemeral=True
                )
                return
        else:
            try:
                await sync_to_async(self.perform_donation)(old_player, new_player, amount)
            except NotEnoughMoney:
                await interaction.followup.send(
                    f"Your balance changed, you do not have enough {currency} anymore.", ephemeral=True
                )
                return

        await interaction.followup.send(
            f"You just gave {worth(amount)} to {user.mention}!", allowed_mentions=await can_mention([new_player])
        )
        if event_pass is not None:
            # the berry quests read `amount` and `received_currency` as berries, so a gift in an event's own
            # currency stays out of them rather than counting as money it is not
            return
        bus.dispatch_soon(
            new_player.pk,
            Event.CURRENCY_RECEIVED,
            context=EventContext(partner_discord_id=interaction.user.id, received_currency=amount),
            channel_id=interaction.channel_id,
        )
        bus.dispatch_soon(
            old_player.pk,
            Event.CURRENCY_SENT,
            context=EventContext(partner_discord_id=user.id, amount=amount, server_id=interaction.guild_id),
            channel_id=interaction.channel_id,
        )

    @app_commands.command()
    async def daily(self, interaction: discord.Interaction["BallsDexBot"]):
        """
        Claim your daily payment.
        """
        await interaction.response.defer(thinking=True, ephemeral=True)
        player, _ = await Player.objects.aget_or_create(discord_id=interaction.user.id)
        now = timezone.now()

        raw_cooldown = player.extra_data.get("berry_daily_cooldown", None)
        cooldown = datetime.fromisoformat(raw_cooldown) if raw_cooldown else None
        if cooldown is not None and cooldown >= now:
            command_did_nothing(interaction)
            await interaction.followup.send(
                f"You've already claimed the daily payment. Come back in {format_dt(cooldown, 'R')}"
            )
            return

        currency_settings = await CurrencySettings.aload()

        # streak advances if claimed again within streak_grace_hours of the last claim, else resets to day 1
        raw_last_claim = player.extra_data.get("daily_last_claim_at", None)
        last_claim = datetime.fromisoformat(raw_last_claim) if raw_last_claim else None
        # `streak_day` is the day of the seven-day table of bonuses and goes back to 1 after 7. `streak` is how
        # long the player has really kept at it, which is what a quest asking for ten days in a row reads
        grace = timedelta(hours=currency_settings.streak_grace_hours)
        if last_claim is not None and now - last_claim <= grace:
            reached = player.extra_data.get("daily_streak_day", 0)
            streak_day = reached % 7 + 1
            streak = player.extra_data.get("daily_streak_total")
            if streak is None:
                streak = max(await claims_in_a_row(player.pk, grace), reached)
            streak += 1
        else:
            streak_day = streak = 1
        streak_bonus = getattr(currency_settings, f"day{streak_day}_reward")

        # a player with several qualifying roles gets every matching bonus added together
        matching_roles = []
        role_ids = member_role_ids(interaction.user)
        if interaction.guild_id is not None and role_ids:
            matching_roles = [
                candidate
                async for candidate in DailyBonusRole.objects.filter(
                    server__server_id=interaction.guild_id, role_id__in=role_ids
                )
            ]
        role_bonus = sum(candidate.bonus_amount for candidate in matching_roles)
        role_pass_bonus = sum(candidate.pass_currency_amount for candidate in matching_roles)
        total = currency_settings.base_daily_amount + streak_bonus + role_bonus

        cooldown_end = now + timedelta(hours=24)
        player.extra_data["berry_daily_cooldown"] = cooldown_end.isoformat()
        player.extra_data["daily_last_claim_at"] = now.isoformat()
        player.extra_data["daily_streak_day"] = streak_day
        player.extra_data["daily_streak_total"] = streak
        await player.add_money(
            total,
            reason=BerryTransaction.Reason.DAILY,
            description=f"Day {streak_day}/7 streak (+{streak_bonus:,} streak, +{role_bonus:,} roles)",
            server_id=interaction.guild_id,
        )
        await player.asave(update_fields=("extra_data",))
        await bus.dispatch(
            player,
            Event.CURRENCY_STREAK,
            context=EventContext(streak=streak, amount=total, server_id=interaction.guild_id),
            channel_id=interaction.channel_id,
        )

        lines = [
            # through the shared formatter, so the daily shows the symbol and the emoji like
            # everything else rather than picking one of them on its own
            f"**{format_currency(currency_settings.base_daily_amount, bot=self.bot)}** claimed!",
            f"+{streak_bonus:,} bonus for streak - {streak_day}/7 days streak \N{FIRE}"
            + (f" ({streak} days in a row)" if streak > 7 else ""),
        ]
        for candidate in matching_roles:
            if candidate.bonus_amount:
                lines.append(f"+{candidate.bonus_amount:,} bonus applied for being a <@&{candidate.role_id}> supporter")
        # whatever event is running pays its own currency alongside the berries, which is what
        # replaces a paid track: everybody who shows up daily earns the event's shop money
        # the roles that pay in the event's currency add to that same grant, and say so on its line
        for event_pass, extra in await pass_wallet.adaily_grant(
            player.pk, label=f"Daily claim, day {streak_day}/7", bonus=role_pass_bonus
        ):
            line = f"+{pass_wallet.format_tokens(event_pass, extra)} from **{event_pass.name}**"
            if role_pass_bonus:
                line += f" (+{role_pass_bonus:,} for your roles)"
            lines.append(line)
        lines.append(f"Come back tomorrow {format_dt(cooldown_end, 'R')}")

        embed = discord.Embed(description="\n".join(lines), color=settings.embed_colour)
        embed.set_footer(text=f"New balance: {player.money:,}")
        await interaction.followup.send(embed=embed)
