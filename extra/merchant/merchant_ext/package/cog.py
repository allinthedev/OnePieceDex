import logging
import random
from typing import TYPE_CHECKING

import discord
from asgiref.sync import sync_to_async
from currency_app import battle_coins
from currency_app.models import BerryTransaction
from discord import app_commands
from discord.ext import commands, tasks
from discord.utils import format_dt
from django.db import transaction
from django.utils import timezone
from eventpass_app import wallet
from eventpass_app.models import EventPass, PassWalletEntry
from eventshop_app.boosts import explain
from merchant_app.models import (
    GlobalShop,
    MerchantInstance,
    MerchantItem,
    MerchantSettings,
    global_shops,
    merchant_items,
)
from redeem_app.discounts import best_discount

from ballsdex.core.utils import checks
from ballsdex.core.utils.broadcast import announce_to_spawn_channels
from ballsdex.core.utils.buttons import ConfirmChoiceView
from ballsdex.core.utils.menus.old import FieldPageSource, Pages
from bd_models.models import BallInstance, Player, specials
from settings.models import settings
from settings.utils import format_currency

from .components import BuyItemView, ask_quantity, shelf_order
from .purchase import PurchaseError, bundle_contents, buy_item, purchase_message
from .transformers import GlobalShopTransform

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot

log = logging.getLogger(__name__)


class Merchant(commands.GroupCog):
    """
    Merchant commands.
    """

    def __init__(self, bot: "BallsDexBot"):
        self.bot = bot
        self._merchant_settings: MerchantSettings | None = None

    async def cog_load(self):
        self.weekly_announcements.start()

    def cog_unload(self):
        self.weekly_announcements.cancel()

    rotation = app_commands.Group(name="rotation", description="Merchant rotation commands.")
    global_group = app_commands.Group(name="global", description="Merchant global commands.")

    @commands.group(invoke_without_command=True)
    async def merchant(self, ctx: commands.Context):
        """
        Merchant prefix commands.
        """
        await ctx.send_help(ctx.command)

    @merchant.command()
    @commands.is_owner()
    async def reloadcache(self, ctx: commands.Context["BallsDexBot"]):
        """
        Reload the cache of Merchant models.
        """
        merchant_items.clear()
        async for merchant in MerchantItem.objects.all():
            merchant_items[merchant.pk] = merchant

        global_shops.clear()
        async for shop in GlobalShop.objects.all():
            global_shops[shop.pk] = shop

        await ctx.message.add_reaction("✅")

    async def _announce_shop(self, shop: GlobalShop, items: list[MerchantItem]) -> tuple[int, int, int]:
        """
        Announce one shop everywhere and start its happy hour. Returns `(sent, missed, discount)`.

        The happy hour is counted from the announcement, so the clock starts here rather than
        when an admin saved the shop.
        """
        shop.announced_at = timezone.now()
        await shop.asave(update_fields=("announced_at",))
        if cached := global_shops.get(shop.pk):
            cached.announced_at = shop.announced_at
        discount = shop.discount_now()

        embed = discord.Embed(
            title=shop.name,
            colour=settings.embed_colour,
            description=shop.announcement_text or f"**{shop.name}** just restocked.",
        )
        embed.add_field(
            name="Have a look",
            value=f"`/merchant global shop` and pick **{shop.name}**.\n"
            f"{len(items)} item{'s' if len(items) > 1 else ''} on sale.",
            inline=False,
        )
        if discount:
            embed.add_field(
                name="Happy hour",
                value=f"**{discount}% off everything**, ending {format_dt(shop.happy_hour_ends_at, style='R')}.",  # type: ignore
                inline=False,
            )
        if shop.banner:
            embed.set_image(url=f"{settings.site_base_url}/media/{shop.banner.name}")

        sent, missed = await announce_to_spawn_channels(self.bot, embed)
        return sent, missed, discount

    @merchant.command(name="announce")
    @checks.has_permissions("merchant_app.change_globalshop")
    async def announce(self, ctx: commands.Context["BallsDexBot"], *, shop_name: str):
        """
        Tell every spawn channel a global shop has new stock, and start its happy hour.
        """
        shop = await GlobalShop.objects.filter(name__iexact=shop_name.strip()).afirst()
        if shop is None:
            names = [name async for name in GlobalShop.objects.values_list("name", flat=True)]
            await ctx.send(
                f"No global shop called `{shop_name}`."
                + (f" There is: {', '.join(f'`{name}`' for name in names)}." if names else " There are none yet.")
            )
            return

        items = [item async for item in shop.items.all() if item.enabled]
        if not items:
            await ctx.send(f"**{shop.name}** has no item on sale, so there is nothing to announce yet.")
            return

        sent, missed, discount = await self._announce_shop(shop, items)
        await ctx.send(
            f"Announced **{shop.name}** in {sent} spawn channel{'s' if sent != 1 else ''}"
            + (f", {missed} could not be reached" if missed else "")
            + (f". Happy hour: {discount}% off for {shop.happy_hour_minutes} minutes." if discount else ".")
        )
        log.info(
            f"{ctx.author} ({ctx.author.id}) announced global shop {shop.name} to {sent} channels "
            f"({missed} missed), discount={discount}%.",
            extra={"webhook": True},
        )

    @tasks.loop(minutes=5)
    async def weekly_announcements(self):
        """
        Announce the shops that are on a weekly schedule, without anyone having to be around.

        Runs every few minutes and leans on `due_for_announcement` to decide: the day and the
        hour have to match, and a shop announced in the last twelve hours is left alone, so a
        slot cannot fire twice however often this loop ticks.
        """
        now = timezone.now()
        async for shop in GlobalShop.objects.filter(auto_announce_weekday__isnull=False):
            if not shop.due_for_announcement(now):
                continue
            items = [item async for item in shop.items.all() if item.enabled]
            if not items:
                log.warning("merchant: %s was due for its weekly announcement with nothing on sale", shop.name)
                continue
            sent, missed, discount = await self._announce_shop(shop, items)
            log.info(
                f"merchant: weekly announcement for {shop.name} went out to {sent} channels "
                f"({missed} missed), discount={discount}%.",
                extra={"webhook": True},
            )

    @weekly_announcements.before_loop
    async def before_weekly_announcements(self):
        await self.bot.wait_until_ready()

    @rotation.command(name="shop")
    async def rotation_shop(self, interaction: discord.Interaction["BallsDexBot"]):
        """
        Check the available items in the rotation shop.
        """
        await interaction.response.defer(thinking=True, ephemeral=True)
        player, _ = await Player.objects.aget_or_create(discord_id=interaction.user.id)
        merchant_settings = await self.get_merchant_settings()
        instance, created = await MerchantInstance.objects.prefetch_related("items").aget_or_create(
            player=player, defaults={"rotation_ends_at": timezone.now() + merchant_settings.rotation_delta}
        )
        has_items = bool(instance.items)

        if created or not has_items or instance.rotation_expired:
            items = await self._get_random_items(merchant_settings.items)
            if not items:
                await interaction.followup.send("Failed to select items for rotation.")
                return

            if not created and has_items:
                await instance.items.aclear()
            await instance.items.aadd(*items)

            instance.rotation_ends_at = timezone.now() + merchant_settings.rotation_delta
            await instance.asave(update_fields=("rotation_ends_at",))
        else:
            items = [x async for x in instance.items.select_related("event_pass", "boost").all()]

        inside = await bundle_contents(items)
        entries: list[tuple[str, str]] = [
            (x.name, self._price_text(x, inside=inside.get(x.pk))) for x in items if x.enabled
        ]
        source = FieldPageSource(entries, per_page=merchant_settings.items, inline=True, clear_description=False)
        source.embed.title = f"{settings.bot_name} shop"
        source.embed.description = (
            "Check out your items! Your rotation will update "
            f"Your rotation will update {format_dt(instance.rotation_ends_at)}"
            "\n-# Note: Cost depends on rarity."
        )

        pages = Pages(source, interaction=interaction, compact=True)
        await pages.start()

    @rotation.command()
    @app_commands.rename(item_id="item")
    async def buy(self, interaction: discord.Interaction["BallsDexBot"], item_id: int):
        """
        Buy an item from the rotation shop.

        Parameters
        ----------
        item_id: int
            The item that you want to
        """
        try:
            item = await MerchantItem.objects.select_related("event_pass", "boost").aget(pk=item_id)
        except MerchantItem.DoesNotExist:
            await interaction.response.send_message(f"Item with id `#{item_id:0X}` doesn't exist.", ephemeral=True)
            return
        try:
            player = await Player.objects.aget(discord_id=interaction.user.id)
            instance = await MerchantInstance.objects.aget(player=player)
        except (Player.DoesNotExist, MerchantInstance.DoesNotExist):
            await interaction.response.send_message("You're not registred in the economy system yet.")
            return

        has_item = await instance.items.filter(pk=item_id).aexists()
        if not has_item:
            await interaction.response.send_message(
                "You can't buy this item because it's not in your current selection.", ephemeral=True
            )
            return
        if item.sold_out:
            await interaction.response.send_message(f"**{item.name}** is sold out!", ephemeral=True)
            return
        if not item.enabled:
            await interaction.response.send_message(f"**{item.name}** isn't available anymore.", ephemeral=True)
            return
        if item.sold_in_bulk:
            # a pack or a boost asks how many first, in a modal that carries the purchase through
            await ask_quantity(interaction, player, item)
            return

        await interaction.response.defer(thinking=True, ephemeral=True)

        try:
            bought = await buy_item(self.bot, player, item, server_id=interaction.guild_id)
        except PurchaseError as error:
            await interaction.followup.send(str(error))
            return
        await interaction.followup.send(await purchase_message(self.bot, item, bought))

    @global_group.command(name="shop")
    async def global_shop(self, interaction: discord.Interaction["BallsDexBot"], shop: GlobalShopTransform):
        """
        Check the available items from a global shop.

        Parameters
        ----------
        shop: GlobalShop
            The shop you want to visit
        """
        await interaction.response.defer(thinking=True)
        discount = shop.discount_now()
        # what has ended is gone for good. A sold out item or one that has yet to start stays, and says so
        items = [x async for x in shop.items.select_related("event_pass", "boost").all() if not x.ended]
        if not items:
            await interaction.followup.send(f"{shop.name} has nothing on sale right now.")
            return
        inside = await bundle_contents(items)
        entries: list[tuple[str, str]] = [
            (x.name, self._price_text(x, discount, inside.get(x.pk))) for x in sorted(items, key=shelf_order)
        ]
        source = FieldPageSource(entries, per_page=3, inline=True)
        source.embed.title = f"{settings.bot_name} {shop.name}"
        source.embed.set_image(url=f"{settings.site_base_url}/media/{shop.banner.name}")
        if discount:
            ends_at = shop.happy_hour_ends_at
            source.embed.description = (
                f"🔥 **Happy hour: {discount}% off everything**, until {format_dt(ends_at, style='R')}."  # type: ignore
            )
        pages = Pages(source, interaction=interaction, compact=True)
        await pages.start()

    @global_group.command(name="buy")
    async def global_buy(self, interaction: discord.Interaction["BallsDexBot"], shop: GlobalShopTransform):
        """
        Buy an item from a global shop.

        Parameters
        ----------
        shop: GlobalShop
            The shop that you want to buy items
        """
        items = [x async for x in shop.items.select_related("event_pass", "boost").all() if x.enabled]
        if not items:
            await interaction.response.send_message(f"{shop.name} doesn't any active items.", ephemeral=True)
            return

        paginator = BuyItemView(
            interaction,
            shop,
            sorted(items, key=shelf_order),
            await bundle_contents(items),
            await best_discount(interaction.user.id, shop.pk),
        )
        await paginator.start(ephemeral=True)

    @app_commands.command()
    @app_commands.choices(
        token=[
            app_commands.Choice(name="Plain tokens, into berries", value="plain"),
            app_commands.Choice(name="Event tokens, into the event currency", value="event"),
        ]
    )
    async def convert_token(
        self,
        interaction: discord.Interaction["BallsDexBot"],
        amount: int = 1,
        token: app_commands.Choice[str] | None = None,
    ):
        """
        Convert tokens into berries, or event tokens into the event currency.

        Parameters
        ----------
        amount: int
            Number of tokens to convert.
        token: app_commands.Choice[str]
            Which tokens: the plain ones (berries) or the ones of the running event (its currency).
        """
        merchant_settings = await self.get_merchant_settings()
        if not merchant_settings.cached_token_ball:
            await interaction.response.send_message("This command isn't configured yet.", ephemeral=True)
            return
        if amount <= 0:
            await interaction.response.send_message("Please select a valid amount.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        if token is not None and token.value == "event":
            await self.convert_event_tokens(interaction, merchant_settings, amount)
            return

        token_ball = merchant_settings.cached_token_ball
        player, _ = await Player.objects.aget_or_create(discord_id=interaction.user.id)
        query = BallInstance.objects.filter(player=player, special_id__isnull=True, ball_id=token_ball.pk)
        # a token marked by a frame alone wears no special: it is an event token all the same, and is kept out
        # of the berries so that the two never mix
        fresh = await MerchantSettings.aload()
        if fresh.event_tokens_on and fresh.token_ball_id == token_ball.pk:
            # by id: excluding on a key of extra_data would also drop every card that has no such key
            marked = BallInstance.objects.filter(player=player, **fresh.event_token_filter())
            query = query.exclude(pk__in=marked.values("pk"))
        if (count := await query.acount()) < amount:
            await interaction.followup.send(
                f"You can't convert **{amount} tokens** because you don't have that amount.\n"
                f"Actual amount: **{count} tokens**"
            )
            return
        query = query.order_by("-catch_date")[:amount]

        grammar = "token" if amount == 1 else "tokens"
        view = ConfirmChoiceView(
            interaction,
            accept_message=f"Confirmed, converting {amount} {grammar}...",
            cancel_message="Request cancelled.",
        )
        await interaction.followup.send(
            f"Are you sure you want to convert **{amount} {grammar}** into "
            f"**{format_currency(merchant_settings.token_conversion_rate * amount, False, self.bot)}**?",
            view=view,
            ephemeral=True,
        )
        await view.wait()
        if not view.value:
            return

        ids = [x async for x in query.values_list("id", flat=True)]
        try:
            await BallInstance.objects.filter(id__in=ids).adelete()
        except Exception:
            log.exception("Failed to delete token ball instances while converting tokens.", exc_info=True)
            await interaction.followup.send("An error occurred while trying to convert tokens.")
            return
        else:
            await player.add_money(
                merchant_settings.token_conversion_rate * amount,
                reason=BerryTransaction.Reason.MERCHANT_TOKEN,
                description=f"Converted {amount} merchant token(s)",
                server_id=interaction.guild_id,
            )
            await interaction.followup.send(
                f"Converted! All tokens successfully converted into {settings.currency_plural}.\n"
                f"Converted tokens: **{amount}**\n"
                "Given amount: "
                f"**{format_currency(merchant_settings.token_conversion_rate * amount, False, self.bot)}**\n"
                f"Actual balance: **{format_currency(player.money, False, self.bot)}**",
                ephemeral=True,
            )

    async def convert_event_tokens(
        self, interaction: discord.Interaction["BallsDexBot"], merchant_settings: MerchantSettings, amount: int
    ):
        """
        Turn tokens wearing the event's special into the currency of its pass.

        The settings are read afresh rather than from the cog's copy, so a rate changed in the panel is the rate
        paid. The tokens are deleted and the wallet credited in one transaction: either both happen or neither.
        """
        fresh = await MerchantSettings.aload()
        if not fresh.event_tokens_on or not fresh.token_ball_id:
            await interaction.followup.send("There are no event tokens to convert right now.", ephemeral=True)
            return
        event_pass = await EventPass.objects.filter(pk=fresh.event_token_pass_id).afirst()
        if event_pass is None:
            await interaction.followup.send("There are no event tokens to convert right now.", ephemeral=True)
            return
        special = specials.get(fresh.event_token_special_id) if fresh.event_token_special_id else None
        # named by its frame when one is asked for, since that is what the player sees on the card
        frame_name = await sync_to_async(fresh.event_token_frame_name)() if fresh.event_token_frame else ""
        special_name = frame_name or (special.name if special is not None else "event")
        token_ball = merchant_settings.cached_token_ball
        token_name = token_ball.country if token_ball is not None else "token"

        player, _ = await Player.objects.aget_or_create(discord_id=interaction.user.id)
        owned = BallInstance.objects.filter(player=player, **fresh.event_token_filter())
        if (count := await owned.acount()) < amount:
            await interaction.followup.send(
                f"You can't convert **{amount}** {special_name} {token_name}: you have **{count}**.", ephemeral=True
            )
            return

        total = fresh.event_token_rate * amount
        view = ConfirmChoiceView(
            interaction, accept_message=f"Confirmed, converting {amount}...", cancel_message="Request cancelled."
        )
        await interaction.followup.send(
            f"Convert **{amount}** {special_name} {token_name} into **{wallet.format_tokens(event_pass, total)}**?\n"
            f"-# {wallet.format_tokens(event_pass, fresh.event_token_rate)} each. The tokens are gone for good.",
            view=view,
            ephemeral=True,
        )
        await view.wait()
        if not view.value:
            return

        def convert() -> int | None:
            with transaction.atomic():
                ids = list(owned.order_by("-catch_date").values_list("id", flat=True)[:amount])
                if len(ids) < amount:
                    return None
                deleted, _ = BallInstance.objects.filter(id__in=ids, player=player).delete()
                if deleted < amount:
                    # some of them left in the meantime, in a trade or another conversion: nothing is taken
                    transaction.set_rollback(True)
                    return None
                return wallet.adjust(
                    player.pk,
                    event_pass.pk,
                    total,
                    reason=PassWalletEntry.Reason.TOKEN,
                    description=f"Converted {amount} {special_name} {token_name}",
                )

        try:
            balance = await sync_to_async(convert)()
        except Exception:
            log.exception("Failed to convert event tokens.")
            await interaction.followup.send("An error occurred while converting. Nothing was taken.", ephemeral=True)
            return
        if balance is None:
            await interaction.followup.send(
                "Some of those tokens are no longer yours. Nothing was converted.", ephemeral=True
            )
            return
        await interaction.followup.send(
            f"Converted **{amount}** {special_name} {token_name} into "
            f"**{wallet.format_tokens(event_pass, total)}**.\n"
            f"You now have **{wallet.format_tokens(event_pass, balance)}**.",
            ephemeral=True,
        )

    @buy.autocomplete("item_id")
    async def item_autocomplete(
        self, interaction: discord.Interaction["BallsDexBot"], current: str
    ) -> list[app_commands.Choice[int]]:
        player, _ = await Player.objects.aget_or_create(discord_id=interaction.user.id)
        merchant_settings = await self.get_merchant_settings()
        instance, created = await MerchantInstance.objects.prefetch_related("items").aget_or_create(
            player=player, defaults={"rotation_ends_at": timezone.now() + merchant_settings.rotation_delta}
        )
        has_items = bool(instance.items)

        if created or not has_items or instance.rotation_expired:
            items = await self._get_random_items(merchant_settings.items)
            if not items:
                return []

            if not created and has_items:
                await instance.items.aclear()
            await instance.items.aadd(*items)

            instance.rotation_ends_at = timezone.now() + merchant_settings.rotation_delta
            await instance.asave(update_fields=("rotation_ends_at",))
        else:
            items = [x async for x in instance.items.select_related("event_pass", "boost").all()]

        return [
            app_commands.Choice(
                name=f"#{x.pk:0X} {x.name} ({format_currency(x.prize or 0)})"
                + (f" • {x.stock_text}" if x.stock is not None else ""),
                value=x.pk,
            )
            for x in items
            if current.lower() in x.name.lower()
        ]

    def _amount_text(self, item: MerchantItem, amount: int) -> str:
        """
        One amount, written in the currency the item is paid in.

        The event pass is read straight off the item, so every place that lists items has to load it
        with select_related: touching it lazily from async code is what Django refuses.
        """
        if item.paid_in_battle_coins:
            return battle_coins.format_coins(amount)
        if item.paid_in_currency:
            return wallet.format_tokens(item.event_pass, amount)  # pyright: ignore[reportArgumentType]
        return format_currency(amount, False, self.bot)

    def _price_text(self, item: MerchantItem, discount: int = 0, inside: list[str] | None = None) -> str:
        asked = item.asked_price
        if discount and asked:
            paid = GlobalShop.discounted(asked, discount)
            text = f"~~{self._amount_text(item, asked)}~~ {self._amount_text(item, paid)}"
        else:
            text = self._amount_text(item, asked or 0)
        if item.is_pack:
            # read from the cache only: the special is not loaded with the item, and a lazy fetch here would
            # be a query on the event loop
            special = specials.get(item.special_id) if item.special_id else None
            text += f"\n-# One random treasure, {item.pack_range_text}" + (
                f", always {special.name}" if special else ""
            )
        if item.is_bundle:
            # the names come from the caller (`bundle_contents`), for the same reason: no query from here
            special = specials.get(item.special_id) if item.special_id else None
            text += f"\n-# All of: {', '.join(inside)}" if inside else "\n-# Several treasures at once"
            if special:
                text += f", each one {special.name}"
        # only a boost loaded with the item: fetching it here would be a query on the event loop
        if item.is_boost and item._state.fields_cache.get("boost") is not None:  # pyright: ignore[reportAttributeAccessIssue]
            text += f"\n-# {explain(item.boost)}"  # pyright: ignore[reportArgumentType]
        if item.stock is not None:
            text += f"\n-# {item.stock_text}"
        if not item.enabled and not item.sold_out:
            # the buy menu leaves it out: say so here rather than let players look for it
            text += "\n-# Not on sale yet"
            if item.start_date:
                text += f", starts {format_dt(item.start_date, style='R')}"
        return text

    async def _get_random_items(self, amount: int) -> list[MerchantItem] | None:
        # the cached items may hold an outdated stock, sold out items are checked in the database
        sold_out = {pk async for pk in MerchantItem.objects.filter(stock=0).values_list("pk", flat=True)}
        population = [
            x for x in merchant_items.values() if x.enabled and x.pk not in sold_out and not x.paid_in_battle_coins
        ]

        if not population:
            return None

        amount = min(amount, len(population))
        selected = []

        for _ in range(amount):
            weights = [x.rarity for x in population]
            choice = random.choices(population, weights=weights, k=1)[0]
            selected.append(choice)
            population.remove(choice)

        return selected

    async def get_merchant_settings(self, refresh: bool = True):
        if not self._merchant_settings:
            self._merchant_settings = await MerchantSettings.aload()
        if refresh:
            await self._merchant_settings.arefresh_from_db()
        return self._merchant_settings
