import logging
from typing import TYPE_CHECKING

import discord
from discord.ui import Select, select
from eventshop_app.boosts import describe
from merchant_app.models import GlobalShop, MerchantItem

from ballsdex.core.utils.menus.old import ListPageSource, Pages
from bd_models.models import Player

from .purchase import (
    MAX_BULK,
    BulkOffer,
    PurchaseError,
    bulk_offer,
    buy_item,
    buy_many,
    nothing_to_buy,
    offer_amount,
    purchase_message,
)

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot

log = logging.getLogger(__name__)


# what a shop shows first: the treasures people come for and the bundles of them, then the packs, then the boosts
SHELVES = (
    MerchantItem.Kind.TREASURE,
    MerchantItem.Kind.BUNDLE,
    MerchantItem.Kind.PACK,
    MerchantItem.Kind.BOOST,
)


def shelf_order(item: MerchantItem) -> tuple[int, int, str]:
    """
    Where an item sits in its shop: treasures, bundles, packs, boosts, each from the cheapest up.

    Sorted here because the database promises no order, and moves an item every time its stock changes.
    """
    price = item.price_currency if item.paid_in_currency else item.prize
    return SHELVES.index(item.kind), price or 0, item.name.lower()


class QuantityModal(discord.ui.Modal):
    """
    Asks how many of a pack or of a boost the player wants, with what they hold and what one costs in front
    of them. The purchase itself checks every bound again: what is shown here is only what was true when the
    modal opened.
    """

    def __init__(
        self,
        bot: "BallsDexBot",
        player: Player,
        item: MerchantItem,
        offer: BulkOffer,
        *,
        shop: GlobalShop | None = None,
        discount_percent: int = 0,
    ):
        super().__init__(title=f"Buy {item.name}"[:45])
        self.bot = bot
        self.player = player
        self.item = item
        self.shop = shop
        self.discount_percent = discount_percent
        self.most = offer.most

        lines = [f"**Your balance:** {offer_amount(bot, offer, offer.balance)}"]
        if not offer.unit:
            lines.append("**Price of one:** free")
        elif discount_percent:
            lines.append(
                f"**Price of one:** {offer_amount(bot, offer, offer.unit)} (happy hour, {discount_percent}% off)"
            )
        else:
            lines.append(f"**Price of one:** {offer_amount(bot, offer, offer.unit)}")
        bounds = []
        if offer.stock_left is not None:
            bounds.append(f"{offer.stock_left} left in stock")
        if offer.limit_left is not None:
            bounds.append(f"you may still buy {offer.limit_left}")
        if offer.affordable is not None:
            bounds.append(f"your balance pays for {offer.affordable}")
        bounds.append(f"{MAX_BULK} at a time at most")
        lines.append(f"**You can buy up to {offer.most}** ({', '.join(bounds)}).")
        self.summary = "\n".join(lines)
        self.add_item(discord.ui.TextDisplay(self.summary))

        self.quantity = discord.ui.TextInput(default="1", max_length=3, placeholder=f"1 to {offer.most}")
        self.add_item(
            discord.ui.Label(
                text="How many?", description=f"A whole number from 1 to {offer.most}.", component=self.quantity
            )
        )

    async def on_submit(self, interaction: discord.Interaction["BallsDexBot"]):
        typed = self.quantity.value.strip()
        if not typed.isascii() or not typed.isdigit() or int(typed) < 1:
            await interaction.response.send_message(
                f"`{typed[:20]}` is not a quantity. Type a whole number from 1 to {self.most}. Nothing was "
                "taken from you.",
                ephemeral=True,
            )
            return
        quantity = int(typed)
        # read again when the modal comes back, not when it opened: the price the player was shown is the one
        # they pay, so a happy hour that started or ran out in between sends them back to the shop instead
        discount = self.shop.discount_now() if self.shop is not None else 0
        if discount != self.discount_percent:
            await interaction.response.send_message(
                f"The price of **{self.item.name}** changed while you were choosing: the happy hour "
                f"{'ended' if discount < self.discount_percent else 'started'}. Nothing was taken from you, "
                "pick it again to see the new price.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(thinking=True, ephemeral=True)
        try:
            bought = await buy_many(
                self.bot,
                self.player,
                self.item,
                quantity,
                server_id=interaction.guild_id,
                discount_percent=discount,
            )
        except PurchaseError as error:
            await interaction.followup.send(str(error), ephemeral=True)
            return
        await interaction.followup.send(
            await purchase_message(self.bot, self.item, bought, discount_percent=discount), ephemeral=True
        )

    async def on_error(self, interaction: discord.Interaction["BallsDexBot"], error: Exception):
        log.exception("The quantity modal of the merchant failed.", exc_info=error)
        message = "An error occurred while trying to buy the item."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)


async def ask_quantity(
    interaction: discord.Interaction["BallsDexBot"],
    player: Player,
    item: MerchantItem,
    *,
    shop: GlobalShop | None = None,
    discount_percent: int = 0,
) -> None:
    """
    Answer an interaction with the quantity modal of a pack or a boost, or with the reason not even one can
    be bought. The interaction must not have been answered yet: a modal can only ever be a first answer.
    """
    offer = await bulk_offer(player, item, discount_percent=discount_percent)
    if offer.most < 1:
        await interaction.response.send_message(nothing_to_buy(interaction.client, item, offer), ephemeral=True)
        return
    await interaction.response.send_modal(
        QuantityModal(interaction.client, player, item, offer, shop=shop, discount_percent=discount_percent)
    )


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
    def __init__(
        self,
        interaction: discord.Interaction["BallsDexBot"],
        shop: GlobalShop,
        items: list[MerchantItem],
        inside: dict[int, list[str]] | None = None,
    ):
        self.bot = interaction.client
        self.shop = shop
        # the treasures of each bundle, by item id: read by the cog, a menu line cannot query
        self.inside = inside or {}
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
            if item.is_bundle and self.inside.get(item.pk):
                description = f"{description} • {', '.join(self.inside[item.pk])}"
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
        # read again at the click, not when the menu was built: a happy hour that ran out while the
        # player was browsing must not still take berries off
        discount = self.shop.discount_now()
        if item.sold_in_bulk:
            # a pack or a boost asks how many first. The modal has to be the first answer, so nothing is
            # deferred on this path
            try:
                player = await Player.objects.aget(discord_id=interaction.user.id)
            except Player.DoesNotExist:
                await interaction.response.send_message(
                    "You're not registred in the economy system yet.", ephemeral=True
                )
                return
            await ask_quantity(interaction, player, item, shop=self.shop, discount_percent=discount)
            return
        await interaction.response.defer(thinking=True, ephemeral=True)

        try:
            player = await Player.objects.aget(discord_id=interaction.user.id)
        except Player.DoesNotExist:
            await interaction.followup.send("You're not registred in the economy system yet.")
            return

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
