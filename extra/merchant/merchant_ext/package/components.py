import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

import discord
from currency_app import battle_coins
from discord.ui import Button, Select, button, select
from eventshop_app.boosts import describe
from merchant_app.models import GlobalShop, MerchantItem
from redeem_app.discounts import best_discount
from redeem_app.models import ShopDiscount

from ballsdex.core.utils.menus.old import ListPageSource, Pages
from bd_models.models import Player

from .purchase import (
    MAX_BULK,
    BulkOffer,
    PurchaseError,
    bulk_offer,
    buy_item,
    buy_many,
    covered_by,
    discount_for,
    nothing_to_buy,
    offer_amount,
    purchase_message,
)

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot

log = logging.getLogger(__name__)


# what a shop shows first: the treasures people come for and the bundles of them, then the packs, then the boosts
SHELVES = (MerchantItem.Kind.TREASURE, MerchantItem.Kind.BUNDLE, MerchantItem.Kind.PACK, MerchantItem.Kind.BOOST)


def shelf_order(item: MerchantItem) -> tuple[int, int, str]:
    """
    Where an item sits in its shop: treasures, bundles, packs, boosts, each from the cheapest up.

    Sorted here because the database promises no order, and moves an item every time its stock changes.
    """
    return SHELVES.index(item.kind), item.asked_price or 0, item.name.lower()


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
        code: ShopDiscount | None = None,
        after: Callable[[], Awaitable[None]] | None = None,
    ):
        super().__init__(title=f"Buy {item.name}"[:45])
        self.bot = bot
        self.player = player
        self.item = item
        self.shop = shop
        self.discount_percent = discount_percent
        self.code = code
        self.after = after
        self.most = offer.most

        lines = [f"**Your balance:** {offer_amount(bot, offer, offer.balance)}"]
        if not offer.unit:
            lines.append("**Price of one:** free")
        elif discount_percent:
            lines.append(
                f"**Price of one:** {offer_amount(bot, offer, offer.unit)} "
                f"({'your code' if code else 'happy hour'}, {discount_percent}% off)"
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
        if offer.code_left is not None:
            bounds.append(f"your code covers {offer.code_left}")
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
        discount, code = discount_for(self.shop, self.code)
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
            async with covered_by(code, quantity):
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
            await purchase_message(self.bot, self.item, bought, discount_percent=discount, code=code), ephemeral=True
        )
        if code is not None and self.after is not None:
            await self.after()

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
    code: ShopDiscount | None = None,
    after: Callable[[], Awaitable[None]] | None = None,
) -> None:
    """
    Answer an interaction with the quantity modal of a pack or a boost, or with the reason not even one can
    be bought. The interaction must not have been answered yet: a modal can only ever be a first answer.

    `code` is the player's own discount when it is what sets the price, and `after` runs once it was spent.
    """
    offer = await bulk_offer(player, item, discount_percent=discount_percent)
    if code is not None:
        offer.code_left = code.items_left
    if offer.most < 1:
        await interaction.response.send_message(nothing_to_buy(interaction.client, item, offer), ephemeral=True)
        return
    await interaction.response.send_modal(
        QuantityModal(
            interaction.client,
            player,
            item,
            offer,
            shop=shop,
            discount_percent=discount_percent,
            code=code,
            after=after,
        )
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
    # the discount the player won with a code, and whether they chose to use it: never spent without asking
    code: ShopDiscount | None = None
    code_on: bool = False

    def __init__(
        self,
        interaction: discord.Interaction["BallsDexBot"],
        shop: GlobalShop,
        items: list[MerchantItem],
        inside: dict[int, list[str]] | None = None,
        code: ShopDiscount | None = None,
    ):
        self.bot = interaction.client
        self.shop = shop
        # the treasures of each bundle, by item id: read by the cog, a menu line cannot query
        self.inside = inside or {}
        source = BuyItemSource(items)
        super().__init__(source, interaction=interaction)
        self.add_item(self.buy_item_select)
        self.code = code
        if code is not None:
            self.label_code_button()
            self.add_item(self.code_button)

    def discount(self) -> tuple[int, ShopDiscount | None]:
        """The percent off right now, and the player's own discount if it is the one that applies."""
        return discount_for(self.shop, self.code if self.code_on else None)

    def label_code_button(self):
        if self.code is None:
            return
        covers = f"{self.code.items_left} item{'s' if self.code.items_left != 1 else ''}"
        self.code_button.label = f"My {self.code.percent}% off ({covers}): {'ON' if self.code_on else 'OFF'}"
        self.code_button.style = discord.ButtonStyle.green if self.code_on else discord.ButtonStyle.grey

    @button(label="My discount", style=discord.ButtonStyle.grey)
    async def code_button(self, interaction: discord.Interaction["BallsDexBot"], button: Button):
        self.code_on = not self.code_on
        self.label_code_button()
        await self.show_page(interaction, self.current_page)

    async def refresh_code(self):
        """Once a discount was spent, show what is left of it, or the prices without it."""
        self.code_on = False
        self.code = await best_discount(self.original_interaction.user.id, self.shop.pk)
        if self.code is None:
            self.remove_item(self.code_button)
        else:
            self.label_code_button()
        self.set_options(await self.source.get_page(self.current_page))
        try:
            await self.original_interaction.edit_original_response(view=self)
        except discord.HTTPException:
            log.debug("could not refresh a shop menu after a discount was used")

    def set_options(self, items: list[MerchantItem]):
        discount, _ = self.discount()
        options: list[discord.SelectOption] = []
        for item in items:
            asked = item.asked_price
            unit = ""
            if item.paid_in_battle_coins:
                unit = f" {battle_coins.coin_name(asked or 0)}"
            elif item.paid_in_currency and item.event_pass:
                unit = f" {item.event_pass.currency_name}"
            if discount and asked:
                description = f"Price: {GlobalShop.discounted(asked, discount)}{unit} (-{discount}%)"
            else:
                description = f"Price: {str(asked) + unit if asked else 'Free'}"
            if item.stock is not None:
                description += f" • {item.stock_text}"
            if item.is_boost and item._state.fields_cache.get("boost") is not None:  # pyright: ignore[reportAttributeAccessIssue]
                # a menu line holds 100 characters: the effect itself, the price first
                boost = item.boost
                special = boost.cached_special  # pyright: ignore[reportAttributeAccessIssue]
                what = describe(boost.kind, boost.magnitude, boost.spawns, special.name if special else "")  # pyright: ignore[reportAttributeAccessIssue]
                description = f"{description} • {what}"
            if item.is_bundle and self.inside.get(item.pk):
                description = f"{description} • {', '.join(self.inside[item.pk])}"
            options.append(discord.SelectOption(label=item.name, description=description[:100], value=str(item.pk)))
        self.buy_item_select.options = options

    @select(placeholder="Select an item to buy")
    async def buy_item_select(self, interaction: discord.Interaction["BallsDexBot"], select: Select):
        value = int(select.values[0])
        item = await MerchantItem.objects.select_related("event_pass", "boost", "ball", "special").aget(pk=value)
        if item.sold_out:
            await interaction.response.send_message(f"**{item.name}** is sold out!", ephemeral=True)
            return
        if not item.enabled:
            await interaction.response.send_message("This item isn't enabled.", ephemeral=True)
            return
        # read again at the click, not when the menu was built: a happy hour that ran out while the
        # player was browsing must not still take berries off
        discount, code = self.discount()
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
            await ask_quantity(
                interaction, player, item, shop=self.shop, discount_percent=discount, code=code, after=self.refresh_code
            )
            return
        await interaction.response.defer(thinking=True, ephemeral=True)

        try:
            player = await Player.objects.aget(discord_id=interaction.user.id)
        except Player.DoesNotExist:
            await interaction.followup.send("You're not registred in the economy system yet.")
            return

        try:
            async with covered_by(code):
                bought = await buy_item(
                    self.bot, player, item, server_id=interaction.guild_id, discount_percent=discount
                )
        except PurchaseError as error:
            await interaction.followup.send(str(error))
            return
        await interaction.followup.send(
            await purchase_message(self.bot, item, bought, discount_percent=discount, code=code)
        )
        if code is not None:
            await self.refresh_code()
