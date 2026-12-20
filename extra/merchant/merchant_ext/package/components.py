import logging
from typing import TYPE_CHECKING

import discord
from discord.ui import Select, select
from eventshop_app.boosts import describe
from merchant_app.models import GlobalShop, MerchantItem

from ballsdex.core.utils.menus.old import ListPageSource, Pages
from bd_models.models import Player

from .purchase import PurchaseError, buy_item, purchase_message

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot

log = logging.getLogger(__name__)


# what a shop shows first: the treasures people come for, then the packs, then the boosts
SHELVES = (MerchantItem.Kind.TREASURE, MerchantItem.Kind.PACK, MerchantItem.Kind.BOOST)


def shelf_order(item: MerchantItem) -> tuple[int, int, str]:
    """
    Where an item sits in its shop: treasures, packs, boosts, each from the cheapest up.

    Sorted here because the database promises no order, and moves an item every time its stock changes.
    """
    price = item.price_currency if item.paid_in_currency else item.prize
    return SHELVES.index(item.kind), price or 0, item.name.lower()


class BuyItemSource(ListPageSource):
    def __init__(self, entries: list[MerchantItem]):
        super().__init__(entries, per_page=25)

    async def format_page(self, menu, items):
        menu.set_options(items)
        pages = self.get_max_pages()
        # a menu holds 25 lines: without this, nothing says that the rest of the shop is one button away
        menu.buy_item_select.placeholder = "Select an item to buy" + (
            f" (page {menu.current_page + 1} of {pages}, use Next for more)" if pages > 1 else ""
        )
        return True  # signal to edit the page


class BuyItemView(Pages):
    def __init__(self, interaction: discord.Interaction["BallsDexBot"], shop: GlobalShop, items: list[MerchantItem]):
        self.bot = interaction.client
        self.shop = shop
        source = BuyItemSource(items)
        super().__init__(source, interaction=interaction)
        self.add_item(self.buy_item_select)

    def set_options(self, items: list[MerchantItem]):
        discount = self.shop.discount_now()
        options: list[discord.SelectOption] = []
        for item in items:
            asked = item.price_currency if item.paid_in_currency else item.prize
            unit = ""
            if item.paid_in_currency and item.event_pass:
                unit = f" {item.event_pass.currency_name}"
            if discount and asked:
                description = f"Price: {GlobalShop.discounted(asked, discount)}{unit} (-{discount}%)"
            else:
                description = f"Price: {str(asked) + unit if asked else 'Free'}"
            if item.stock is not None:
                description += f" • {item.stock_text}"
            if item.is_boost and item._state.fields_cache.get("boost") is not None:
                # a menu line holds 100 characters: the effect itself, the price first
                boost = item.boost
                special = boost.cached_special
                what = describe(boost.kind, boost.magnitude, boost.spawns, special.name if special else "")
                description = f"{description} • {what}"
            options.append(
                discord.SelectOption(label=item.name, description=description[:100], value=str(item.pk))
            )
        self.buy_item_select.options = options

    @select(placeholder="Select an item to buy")
    async def buy_item_select(self, interaction: discord.Interaction["BallsDexBot"], select: Select):
        value = int(select.values[0])
        item = await MerchantItem.objects.select_related("event_pass", "boost", "ball", "special").aget(
            pk=value
        )
        if item.sold_out:
            await interaction.response.send_message(f"**{item.name}** is sold out!", ephemeral=True)
            return
        if not item.enabled:
            await interaction.response.send_message("This item isn't enabled.", ephemeral=True)
            return
        await interaction.response.defer(thinking=True, ephemeral=True)

        try:
            player = await Player.objects.aget(discord_id=interaction.user.id)
        except Player.DoesNotExist:
            await interaction.followup.send("You're not registred in the economy system yet.")
            return

        # read again at the click, not when the menu was built: a happy hour that ran out while the
        # player was browsing must not still take berries off
        discount = self.shop.discount_now()
        try:
            bought = await buy_item(
                self.bot, player, item, server_id=interaction.guild_id, discount_percent=discount
            )
        except PurchaseError as error:
            await interaction.followup.send(str(error))
            return
        await interaction.followup.send(
            await purchase_message(self.bot, item, bought, discount_percent=discount)
        )
