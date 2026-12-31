import logging
import random
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from asgiref.sync import sync_to_async
from currency_app import battle_coins
from currency_app.ledger import adjust_money
from currency_app.models import BattleWalletEntry, BerryTransaction
from discord.utils import format_dt
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from eventpass_app import wallet
from eventpass_app.models import EventPass, PassWalletEntry
from eventshop_app.boosts import buy_or_extend, describe
from eventshop_app.models import ActiveBoost, BoostKind
from merchant_app.models import GlobalShop, MerchantItem, MerchantPurchase, merchant_items
from redeem_app import discounts
from redeem_app.models import ShopDiscount

from ballsdex.core.game_events import Event, EventContext, bus
from bd_models.models import BallInstance, Player
from settings.models import settings
from settings.utils import format_currency

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot

log = logging.getLogger(__name__)

# what the player walks away with: a card, or an hour of boost on the main server
Bought = BallInstance | ActiveBoost

# the most packs or boosts one purchase can hold. Every card is saved on its own and every unit is announced on
# its own, so an item with no stock, no limit and a small price must not turn one click into thousands of rows
MAX_BULK = 25


class PurchaseError(Exception):
    """
    The purchase could not go through, the message is meant to be shown to the player.
    """


async def _release_player_claim(claimed: bool, player: Player, item: MerchantItem) -> None:
    """
    Give a player their slot back when a purchase that had claimed one fails, so a failed buy does not eat
    into their allowance.
    """
    if not claimed:
        return
    await MerchantPurchase.objects.filter(player=player, item=item, count__gt=0).aupdate(count=F("count") - 1)


async def _release_stock(item: MerchantItem):
    await MerchantItem.objects.filter(pk=item.pk, stock__isnull=False).aupdate(stock=F("stock") + 1)


async def _refresh_cached_stock(item: MerchantItem):
    stock = await MerchantItem.objects.filter(pk=item.pk).values_list("stock", flat=True).afirst()
    item.stock = stock
    if cached := merchant_items.get(item.pk):
        cached.stock = stock


async def _event_pass(item: MerchantItem):
    """
    The pass whose wallet pays for this item, fetched safely from async code.

    Reading a foreign key the caller did not select_related would open a connection on the event loop, which
    Django refuses. Going through sync_to_async works whether it was loaded ahead or not.
    """
    return await sync_to_async(lambda: item.event_pass)()


async def _boost(item: MerchantItem):
    """The boost this item sells, fetched the same careful way."""
    return await sync_to_async(lambda: item.boost)()


def _price(item: MerchantItem, discount_percent: int) -> int:
    """What this costs after the shop's happy hour, in whichever of its prices it carries."""
    return GlobalShop.discounted(item.asked_price, discount_percent)


def discount_for(shop: GlobalShop | None, code: ShopDiscount | None) -> tuple[int, ShopDiscount | None]:
    """
    The percent a purchase gets right now, and the player's own discount when that is where it comes from.

    The two never add up: a happy hour at least as good is used instead, and the player keeps their discount.
    """
    happy_hour = shop.discount_now() if shop is not None else 0
    if code is not None and code.percent > happy_hour:
        return code.percent, code
    return happy_hour, None


@asynccontextmanager
async def covered_by(code: ShopDiscount | None, quantity: int = 1):
    """
    Spend a player's discount on the purchase made inside, and give it back if that purchase is refused.

    Raises
    ------
    PurchaseError
        The discount ran out or was spent in the meantime. Nothing was charged.
    """
    if code is None:
        yield
        return
    if not await discounts.take(code, quantity):
        raise PurchaseError(
            "Your discount has expired, or does not cover that many items any more. Nothing was taken from you."
        )
    try:
        yield
    except PurchaseError:
        await discounts.give_back(code, quantity)
        raise


def _times(count: int) -> str:
    return f"{count} time{'s' if count != 1 else ''}"


def _take_limit_and_stock(player: Player, item: MerchantItem, quantity: int) -> None:
    """
    Count `quantity` sales against the player's limit and take them out of the stock, or refuse all of them.

    Has to run inside a transaction: a refusal raised here, or by anything after it, puts both back. Each of
    the two is one conditional UPDATE, so two purchases racing for the last units cannot both get through:
    the second one finds the row already moved and matches nothing. The message names the bound that was hit.
    """
    limit = item.per_player_limit
    if limit is not None:
        row, _ = MerchantPurchase.objects.get_or_create(player=player, item=item)
        claimed = MerchantPurchase.objects.filter(pk=row.pk, count__lte=limit - quantity).update(
            count=F("count") + quantity
        )
        if not claimed:
            already = MerchantPurchase.objects.filter(pk=row.pk).values_list("count", flat=True).first() or 0
            left = max(limit - already, 0)
            if not left:
                raise PurchaseError(f"You have already bought **{item.name}** {_times(limit)}.")
            raise PurchaseError(
                f"You can only buy {left} more of **{item.name}**: it is limited to {limit} per player and you "
                f"have bought {already}. You asked for {quantity}, nothing was taken from you."
            )
    if item.stock is not None:
        if not MerchantItem.objects.filter(pk=item.pk, stock__gte=quantity).update(stock=F("stock") - quantity):
            left = MerchantItem.objects.filter(pk=item.pk).values_list("stock", flat=True).first() or 0
            if left <= 0:
                raise PurchaseError(f"**{item.name}** is sold out!")
            raise PurchaseError(
                f"Only {left} of **{item.name}** left in stock. You asked for {quantity}, nothing was taken from you."
            )


def _charge(
    bot: "BallsDexBot",
    player: Player,
    item: MerchantItem,
    total: int,
    *,
    quantity: int = 1,
    discount_percent: int = 0,
    server_id: int | None = None,
) -> None:
    """
    Take the price of `quantity` units in one movement, from the wallet or the berries it is paid with.

    Has to run inside a transaction. The wallet (or the player, for berries) is locked while it is charged,
    which is what makes two clicks at once two purchases only when there is enough for two.
    """
    if not total:
        return
    what = f"{quantity}x {item.name}" if quantity > 1 else item.name
    if item.paid_in_battle_coins:
        try:
            battle_coins.adjust(
                player.pk,
                -total,
                reason=BattleWalletEntry.Reason.SHOP,
                description=f"Bought {what}" + (f" ({discount_percent}% off)" if discount_percent else ""),
            )
        except battle_coins.NotEnough as error:
            raise PurchaseError(
                f"You don't have enough to buy **{what}**: that is {battle_coins.format_coins(total)} and you hold "
                f"{battle_coins.format_coins(error.held)}. Nothing was taken from you.\n"
                "-# They are won with the rewards of a battle season."
            )
        return
    if item.paid_in_currency:
        try:
            wallet.adjust(
                player.pk,
                item.event_pass_id,  # pyright: ignore[reportArgumentType]
                -total,
                reason=PassWalletEntry.Reason.SHOP,
                description=f"Bought {what} from the merchant"[: PassWalletEntry.DESCRIPTION_MAX_LENGTH],
            )
        except wallet.NotEnough as error:
            event_pass = item.event_pass
            if quantity > 1:
                raise PurchaseError(
                    f"You don't have enough to buy {quantity} of **{item.name}**: that is "
                    f"{wallet.format_tokens(event_pass, total)} and you hold "  # pyright: ignore[reportArgumentType]
                    f"{wallet.format_tokens(event_pass, error.held)}. Nothing was taken from you."  # pyright: ignore[reportArgumentType]
                )
            raise PurchaseError(
                f"You don't have enough to buy **{item.name}**\n"
                f"You hold {wallet.format_tokens(event_pass, error.held)}."  # pyright: ignore[reportArgumentType]
            )
        return
    try:
        adjust_money(
            player,
            -total,
            reason=BerryTransaction.Reason.MERCHANT_BUY,
            description=f"Bought {what} from the merchant"
            + (f" ({discount_percent}% off)" if discount_percent else ""),
            server_id=server_id,
        )
    except ValueError:
        player.refresh_from_db(fields=("money",))  # pyright: ignore[reportArgumentType]
        if quantity > 1:
            raise PurchaseError(
                f"You don't have enough {settings.currency_display_plural(bot)} to buy {quantity} of "
                f"**{item.name}**: that is {format_currency(total, False, bot)} and you hold "
                f"{format_currency(player.money, False, bot)}. Nothing was taken from you."
            )
        raise PurchaseError(
            f"You don't have enough {settings.currency_display_plural(bot)} to buy **{item.name}**\n"
            f"Your actual balance: {format_currency(player.money, False, bot)}"
        )


def buy_bulk(
    bot: "BallsDexBot",
    player: Player,
    item: MerchantItem,
    quantity: int = 1,
    *,
    server_id: int | None = None,
    discount_percent: int = 0,
) -> list[Bought]:
    """
    Buy `quantity` of a random pack or of a boost in one go. Returns what each unit gave, in order.

    Nothing here is undone by hand: the limit, the stock, the price and everything handed over sit in one
    transaction, so a purchase that cannot be paid for, or that fails on its last card, leaves no trace at
    all. The quantity is taken from the limit and from the stock in one statement each, and paid for in one
    movement, so N is either sold whole or not at all, whoever else is buying at the same moment.

    A pack draws once per unit, weighted by rarity the way a spawn is: the commoner treasures of the range
    come out more often. A boost is started once per unit: the first one puts it in force (or extends the one
    of its kind already running) and each of the others adds its own duration on top, so three one-hour boosts
    are three hours. A burst of spawns is not a duration: each unit is its own burst, one after the other.

    Runs synchronously and tells nobody: `buy_many` is what the bot calls, and what dispatches the events.

    Raises
    ------
    PurchaseError
        The purchase failed, with a message explaining why. Nothing was charged.
    """
    if not item.sold_in_bulk:
        raise PurchaseError(f"**{item.name}** is sold one at a time.")
    if quantity < 1:
        raise PurchaseError("Buy at least one.")
    if quantity > MAX_BULK:
        raise PurchaseError(
            f"You can buy {MAX_BULK} at a time at most. You asked for {quantity}, nothing was taken from you."
        )
    total = _price(item, discount_percent) * quantity
    with transaction.atomic():
        pool: list[tuple[int, float]] = []
        boost = None
        if item.is_pack:
            if item.special_id is None:
                raise PurchaseError(f"**{item.name}** has no special set up behind it. Tell the staff.")
            pool = list(item.pack_pool().values_list("pk", "rarity"))
            if not pool:
                raise PurchaseError(
                    f"**{item.name}** is empty: no treasure sits in its range right now. Nothing was taken from "
                    "you. Tell the staff."
                )
        else:
            boost = item.boost
            if boost is None:
                raise PurchaseError(f"**{item.name}** has no boost set up behind it. Tell the staff.")

        _take_limit_and_stock(player, item, quantity)
        _charge(bot, player, item, total, quantity=quantity, discount_percent=discount_percent, server_id=server_id)

        if boost is not None:
            return [buy_or_extend(boost, player.pk, label=item.name) for _ in range(quantity)]

        cards: list[Bought] = []
        drawn = random.choices(pool, weights=[rarity for _, rarity in pool], k=quantity)
        for ball_id, _ in drawn:
            # saved one by one, not bulk created: the frames package and the ownership signals hang on `save`,
            # as they do for the cards the shop sells by name
            card = BallInstance(
                player=player,
                ball_id=ball_id,
                special_id=item.special_id,
                health_bonus=random.randint(-settings.max_health_bonus, settings.max_health_bonus),
                attack_bonus=random.randint(-settings.max_attack_bonus, settings.max_attack_bonus),
                tradeable=True,
                catch_date=timezone.now(),
                server_id=server_id,
            )
            card.save()
            cards.append(card)
    return cards


def buy_pack(
    bot: "BallsDexBot", player: Player, item: MerchantItem, *, server_id: int | None = None, discount_percent: int = 0
) -> BallInstance:
    """
    Buy one random pack: draw one treasure in the item's rarity range and hand it over wearing the item's
    special. `buy_bulk` with a quantity of one, see there for what is guaranteed.

    Raises
    ------
    PurchaseError
        The purchase failed, with a message explaining why. Nothing was charged.
    """
    if not item.is_pack:
        raise PurchaseError(f"**{item.name}** is not a random pack.")
    (card,) = buy_bulk(bot, player, item, 1, server_id=server_id, discount_percent=discount_percent)
    return card  # type: ignore[return-value]


def buy_bundle(
    bot: "BallsDexBot", player: Player, item: MerchantItem, *, server_id: int | None = None, discount_percent: int = 0
) -> list[BallInstance]:
    """
    Buy a bundle: every treasure of the item's list, one card each, for the item's single price.

    One transaction, like a pack: the limit, the stock, the price and all the cards go through together or not
    at all. The limit and the stock count one bundle, however many cards it holds. Each card is made the way a
    treasure item makes its own (same bonuses, same special, same flags), so a card out of a bundle cannot be
    told from the same treasure bought alone.

    Runs synchronously and tells nobody: `buy_item` is what the bot calls, and what dispatches the events.

    Raises
    ------
    PurchaseError
        The purchase failed, with a message explaining why. Nothing was charged.
    """
    price = _price(item, discount_percent)
    with transaction.atomic():
        ball_ids = item.bundle_ball_ids()
        if len(ball_ids) < 2:
            raise PurchaseError(
                f"**{item.name}** has no treasures set up behind it. Nothing was taken from you. Tell the staff."
            )
        _take_limit_and_stock(player, item, 1)
        _charge(bot, player, item, price, discount_percent=discount_percent, server_id=server_id)
        cards = []
        for ball_id in ball_ids:
            # one by one, for the same reason as the packs: what hangs on `save` has to run for each card
            cards.append(
                BallInstance.objects.create(
                    player=player,
                    ball_id=ball_id,
                    special_id=item.special_id,
                    health_bonus=random.randint(-settings.max_health_bonus, settings.max_health_bonus),
                    attack_bonus=random.randint(-settings.max_attack_bonus, settings.max_attack_bonus),
                    catch_date=timezone.now(),
                    server_id=server_id,
                )
            )
    return cards


async def _announce_purchase(
    player: Player, item: MerchantItem, bought: "Bought | list[BallInstance]", price: int, server_id: int | None
) -> None:
    """Tell the rest of the bot about a purchase that went through, whatever was bought."""
    in_berries = not (item.paid_in_currency or item.paid_in_battle_coins)
    if isinstance(bought, list):
        cards = bought
    else:
        cards = [bought] if isinstance(bought, BallInstance) else []
    await bus.dispatch(
        player,
        Event.MERCHANT_BUY,
        context=EventContext(
            instances=cards,
            merchant_item_id=item.pk,
            # a quest that counts berries must not be fed a price paid in snowflakes, so an item paid in
            # another currency moves no berries here. It still counts as one purchase
            price=price if in_berries else 0,
            amount=-price if in_berries else 0,
            server_id=server_id,
        ),
    )
    if item.paid_in_currency:
        # the same purchase said a second way: paid out of an event pass's own purse rather than in berries,
        # which is the one thing a quest about that pass's shop wants to count
        await bus.dispatch(
            player,
            Event.EVENT_SHOP_BUY,
            context=EventContext(instances=cards, merchant_item_id=item.pk, tokens=price, server_id=server_id),
        )


async def buy_many(
    bot: "BallsDexBot",
    player: Player,
    item: MerchantItem,
    quantity: int,
    *,
    server_id: int | None = None,
    discount_percent: int = 0,
) -> list[Bought]:
    """
    Buy `quantity` of a pack or of a boost for a player, then tell the rest of the bot.

    Each unit is announced as a purchase of its own, at the unit price and with its own card: a quest that
    counts purchases, or berries spent in the shop, sees the same thing as if the player had bought them one
    by one.

    Raises
    ------
    PurchaseError
        The purchase failed, with a message explaining why. Nothing was charged.
    """
    try:
        bought = await sync_to_async(buy_bulk)(
            bot, player, item, quantity, server_id=server_id, discount_percent=discount_percent
        )
    except PurchaseError:
        raise
    except Exception:
        # the transaction took everything back with it, so there is nothing to refund
        log.exception("Failed to hand over a bulk purchase while a user was buying it.")
        raise PurchaseError("An error occurred while trying to buy the item. Nothing was taken from you.")
    finally:
        # sold or sold out, the stock the caller holds is out of date either way
        if item.stock is not None:
            await _refresh_cached_stock(item)
    unit = _price(item, discount_percent)
    for one in bought:
        await _announce_purchase(player, item, one, unit, server_id)
    return bought


async def buy_item(
    bot: "BallsDexBot", player: Player, item: MerchantItem, *, server_id: int | None = None, discount_percent: int = 0
) -> "Bought | list[BallInstance]":
    """
    Buy a merchant item for a player: take one unit of stock if the item is limited, take the price,
    then hand over what was bought. Every step is reverted if a later one fails.

    An item is paid in berries, in an event pass's own currency or in battle coins — which one is decided
    by the item, not by the player. An item that sells a boost makes no card: it starts the boost on the main
    server, or adds its time to the one of its kind already running, and that boost needs no event to be live.
    A random pack goes through `buy_pack` instead, where all of it is one transaction, and so does a bundle
    through `buy_bundle`: it returns the list of its cards, and is announced as one purchase holding them all.

    `discount_percent` is the shop's happy hour, if one is running. It is taken off here rather than by the
    caller so that what is charged, the ledger line and the refund can never disagree about the price.

    Raises
    ------
    PurchaseError
        The purchase failed, with a message explaining why.
    """
    in_currency = item.paid_in_currency
    price = _price(item, discount_percent)
    event_pass = await _event_pass(item) if in_currency else None

    if item.is_pack:
        try:
            card = await sync_to_async(buy_pack)(
                bot, player, item, server_id=server_id, discount_percent=discount_percent
            )
        except PurchaseError:
            raise
        except Exception:
            # the transaction took everything back with it, so there is nothing to refund
            log.exception("Failed to hand over a random pack while a user was buying it.")
            raise PurchaseError("An error occurred while trying to buy the item.")
        finally:
            # sold or sold out, the stock the caller holds is out of date either way
            if item.stock is not None:
                await _refresh_cached_stock(item)
        await _announce_purchase(player, item, card, price, server_id)
        return card

    if item.is_bundle:
        try:
            cards = await sync_to_async(buy_bundle)(
                bot, player, item, server_id=server_id, discount_percent=discount_percent
            )
        except PurchaseError:
            raise
        except Exception:
            log.exception("Failed to hand over a bundle while a user was buying it.")
            raise PurchaseError("An error occurred while trying to buy the item. Nothing was taken from you.")
        finally:
            if item.stock is not None:
                await _refresh_cached_stock(item)
        await _announce_purchase(player, item, cards, price, server_id)
        return cards

    claimed = False
    if item.per_player_limit is not None:
        # raising the count only while it is under the limit is atomic, the same way the stock is:
        # two clicks from the same player cannot both get through
        row, _ = await MerchantPurchase.objects.aget_or_create(player=player, item=item)
        claimed = (
            await MerchantPurchase.objects.filter(pk=row.pk, count__lt=item.per_player_limit).aupdate(
                count=F("count") + 1
            )
            > 0
        )
        if not claimed:
            raise PurchaseError(
                f"You have already bought **{item.name}** "
                f"{item.per_player_limit} time{'s' if item.per_player_limit > 1 else ''}."
            )

    reserved = False
    if item.stock is not None:
        # decrementing only when some stock is left is atomic, two players can't buy the last unit
        reserved = await MerchantItem.objects.filter(pk=item.pk, stock__gt=0).aupdate(stock=F("stock") - 1) > 0
        if not reserved:
            await _release_player_claim(claimed, player, item)
            await _refresh_cached_stock(item)
            raise PurchaseError(f"**{item.name}** is sold out!")

    try:
        if price:
            if item.paid_in_battle_coins:
                await sync_to_async(_charge)(bot, player, item, price, discount_percent=discount_percent)
            elif in_currency:
                try:
                    await wallet.aadjust(
                        player.pk,
                        item.event_pass_id,  # pyright: ignore[reportArgumentType]
                        -price,
                        reason=PassWalletEntry.Reason.SHOP,
                        description=f"Bought {item.name} from the merchant"[: PassWalletEntry.DESCRIPTION_MAX_LENGTH],
                    )
                except wallet.NotEnough as error:
                    raise PurchaseError(
                        f"You don't have enough to buy **{item.name}**\n"
                        f"You hold {wallet.format_tokens(event_pass, error.held)}."  # pyright: ignore[reportArgumentType]
                    )
            else:
                try:
                    await player.remove_money(
                        price,
                        reason=BerryTransaction.Reason.MERCHANT_BUY,
                        description=f"Bought {item.name} from the merchant"
                        + (f" ({discount_percent}% off)" if discount_percent and item.prize else ""),
                        server_id=server_id,
                    )
                except ValueError:
                    await player.arefresh_from_db(fields=("money",))  # pyright: ignore[reportArgumentType]
                    raise PurchaseError(
                        f"You don't have enough {settings.currency_display_plural(bot)} to buy **{item.name}**\n"
                        f"Your actual balance: {format_currency(player.money, False, bot)}"
                    )

        try:
            if item.is_boost:
                boost = await _boost(item)
                if boost is None:
                    raise PurchaseError(f"**{item.name}** has no boost set up behind it. Tell the staff.")
                bought: Bought = await sync_to_async(buy_or_extend)(boost, player.pk, label=item.name)
            else:
                bought = await BallInstance.objects.acreate(
                    player=player,
                    ball=item.cached_ball,
                    special=item.cached_special,
                    health_bonus=random.randint(-settings.max_health_bonus, settings.max_health_bonus),
                    attack_bonus=random.randint(-settings.max_attack_bonus, settings.max_attack_bonus),
                    catch_date=timezone.now(),
                    server_id=server_id,
                )
        except PurchaseError:
            if price:
                await _refund(player, item, price, server_id)
            raise
        except Exception:
            log.exception("Failed to hand over a merchant item while a user was buying it.")
            if price:
                await _refund(player, item, price, server_id)
            raise PurchaseError("An error occurred while trying to buy the item.")
    except PurchaseError:
        if reserved:
            await _release_stock(item)
        await _release_player_claim(claimed, player, item)
        raise

    if reserved:
        await _refresh_cached_stock(item)
    await _announce_purchase(player, item, bought, price, server_id)
    return bought


async def _refund(player: Player, item: MerchantItem, price: int, server_id: int | None) -> None:
    """Give the price back on whichever side it was taken from."""
    if item.paid_in_battle_coins:
        await battle_coins.aadjust(
            player.pk,
            price,
            reason=BattleWalletEntry.Reason.REFUND,
            description=f"Refunded {item.name}, the purchase failed",
        )
        return
    if item.paid_in_currency:
        await wallet.aadjust(
            player.pk,
            item.event_pass_id,  # pyright: ignore[reportArgumentType]
            price,
            reason=PassWalletEntry.Reason.REFUND,
            description=f"Refunded {item.name}, the purchase failed"[: PassWalletEntry.DESCRIPTION_MAX_LENGTH],
        )
        return
    await player.add_money(
        price,
        reason=BerryTransaction.Reason.MERCHANT_BUY,
        description=f"Refunded {item.name}, the purchase failed",
        server_id=server_id,
    )


async def price_label(bot: "BallsDexBot", item: MerchantItem, amount: int) -> str:
    """An amount written in the currency this item is paid in."""
    if not amount:
        return "**free!**"
    if item.paid_in_battle_coins:
        return f"**{battle_coins.format_coins(amount)}!**"
    if item.paid_in_currency:
        event_pass = await _event_pass(item)
        return f"**{wallet.format_tokens(event_pass, amount)}!**"  # pyright: ignore[reportArgumentType]
    return f"**{format_currency(amount, False, bot)}!**"


def _card_lines(bot: "BallsDexBot", cards: list[BallInstance], *, room: int = 1500) -> str:
    """One line per card with its bonuses, cut short with a count when a message could not hold them all."""
    lines: list[str] = []
    used = 0
    for index, card in enumerate(cards):
        line = (
            f"- {card.description(short=True, include_emoji=True, bot=bot)} "
            f"· ATK {card.attack_bonus:+d}% · HP {card.health_bonus:+d}%"
        )
        if used + len(line) > room:
            lines.append(f"- and {len(cards) - index} more, all in your collection")
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines)


async def purchase_message(
    bot: "BallsDexBot",
    item: MerchantItem,
    bought: "Bought | list[Bought] | list[BallInstance]",
    *,
    discount_percent: int = 0,
    code: ShopDiscount | None = None,
) -> str:
    """
    What the player reads once a purchase went through. `bought` is what `buy_item` or `buy_many` returned:
    one thing, or the list of what a bundle or a purchase of several held.
    """
    everything: list = bought if isinstance(bought, list) else [bought]
    bought = everything[-1]
    # a bundle is one purchase however many cards it holds, the others are one purchase per thing handed over
    quantity = 1 if item.is_bundle else len(everything)
    unit = _price(item, discount_percent)
    paid = unit * quantity
    price = await price_label(bot, item, paid)
    name = f"{quantity}× {item.name}" if quantity > 1 else item.name
    head = f"You've bought {name} for {price}"
    if quantity > 1 and unit:
        head += f"\n-# {(await price_label(bot, item, unit)).strip('*!')} each"
    if isinstance(bought, ActiveBoost):
        special = bought.cached_special
        what = describe(bought.kind, bought.magnitude, bought.spawns_left, special.name if special else "")
        what = what[:1].upper() + what[1:]
        if bought.kind == BoostKind.SPAWN_PARTY:
            line = f"{what}. They are on their way."
            if quantity > 1:
                line = f"{quantity} bursts, one after the other. Each: {what[:1].lower() + what[1:]}."
        else:
            line = f"{what}, until {format_dt(bought.ends_at, style='R')}."
            if quantity > 1:
                line += f"\n-# Each of the {quantity} added its own time to the boost."
        text = f"{head}\n{line}\n-# Boosts only ever apply to the main server."
    elif item.is_bundle:
        special = bought.specialcard  # pyright: ignore[reportAttributeAccessIssue]
        wearing = f" Every one wears **{special.name}**." if special else ""
        text = f"{head}\nInside, {len(everything)} treasures.{wearing}\n{_card_lines(bot, everything)}"
    elif item.is_pack and quantity > 1:
        special = bought.specialcard  # pyright: ignore[reportAttributeAccessIssue]
        wearing = f", each wearing **{special.name}**" if special else ""
        text = f"{head}\nInside, {quantity} treasures{wearing}:\n{_card_lines(bot, everything)}"
    elif item.is_pack:
        special = bought.specialcard  # pyright: ignore[reportAttributeAccessIssue]
        wearing = f", wearing **{special.name}**" if special else ""
        text = (
            f"{head}\n"
            f"Inside: {bought.description(short=True, include_emoji=True, bot=bot)}{wearing}\n"  # pyright: ignore[reportAttributeAccessIssue]
            f"-# Rarity {bought.countryball.rarity:g} · ATK {bought.attack_bonus:+d}% · HP {bought.health_bonus:+d}%"  # pyright: ignore[reportAttributeAccessIssue]
        )
    else:
        text = f"{head}\n{bought.description(include_emoji=True, bot=bot)}"  # pyright: ignore[reportAttributeAccessIssue]
    asked = item.asked_price
    if discount_percent and asked and unit != asked:
        shown = (await price_label(bot, item, asked)).strip("*!")
        text += f"\n-# {'Your code' if code else 'Happy hour'}: {discount_percent}% off, down from {shown}" + (
            " each." if quantity > 1 else "."
        )
    if item.stock is not None:
        text += f"\n-# {item.stock_text}"
    return text


@dataclass
class BulkOffer:
    """What a player is told before they type how many: the price of one, what they hold, and each bound."""

    unit: int
    balance: int
    event_pass: EventPass | None
    in_battle_coins: bool
    stock_left: int | None
    limit_left: int | None
    affordable: int | None
    # how many a discount won with a code covers, when one is in use
    code_left: int | None = None

    @property
    def most(self) -> int:
        """The largest quantity that would go through right now."""
        bounds = [
            bound for bound in (self.stock_left, self.limit_left, self.affordable, self.code_left) if bound is not None
        ]
        return max(min([MAX_BULK, *bounds]), 0)


async def bulk_offer(player: Player, item: MerchantItem, *, discount_percent: int = 0) -> BulkOffer:
    """
    Read what bounds a purchase of several, to show it. Nothing is reserved: `buy_bulk` checks all of it again
    under its own locks, and is the only one whose answer counts.
    """
    unit = _price(item, discount_percent)
    event_pass = await _event_pass(item) if item.paid_in_currency else None
    if item.paid_in_battle_coins:
        balance = await battle_coins.abalance(player.pk)
    elif event_pass is not None:
        balance = await wallet.abalance(player.pk, event_pass.pk)
    else:
        balance = await Player.objects.filter(pk=player.pk).values_list("money", flat=True).afirst() or 0
    limit_left = None
    if item.per_player_limit is not None:
        already = (
            await MerchantPurchase.objects.filter(player=player, item=item).values_list("count", flat=True).afirst()
        ) or 0
        limit_left = max(item.per_player_limit - already, 0)
    stock_left = None
    if item.stock is not None:
        await _refresh_cached_stock(item)
        stock_left = max(item.stock or 0, 0)
    return BulkOffer(
        unit=unit,
        balance=balance,
        event_pass=event_pass,
        in_battle_coins=item.paid_in_battle_coins,
        stock_left=stock_left,
        limit_left=limit_left,
        affordable=balance // unit if unit else None,
    )


def offer_amount(bot: "BallsDexBot", offer: BulkOffer, amount: int) -> str:
    """An amount in the currency of the offer."""
    if offer.in_battle_coins:
        return battle_coins.format_coins(amount)
    if offer.event_pass is not None:
        return wallet.format_tokens(offer.event_pass, amount)
    return format_currency(amount, False, bot)


def nothing_to_buy(bot: "BallsDexBot", item: MerchantItem, offer: BulkOffer) -> str:
    """Why not even one can be bought, when `offer.most` is 0: the bound that is at zero, by name."""
    if offer.stock_left == 0:
        return f"**{item.name}** is sold out!"
    if offer.limit_left == 0:
        return f"You have already bought **{item.name}** {_times(item.per_player_limit or 0)}."
    return (
        f"You don't have enough to buy **{item.name}**: one costs {offer_amount(bot, offer, offer.unit)} and you "
        f"hold {offer_amount(bot, offer, offer.balance)}."
    )


async def bundle_contents(items: list[MerchantItem]) -> dict[int, list[str]]:
    """
    The names of the treasures inside each bundle of `items`, by item id, in the order they are handed over.

    One query for all of them, made here so that the code listing a shop never has to touch the relation of an
    item, which from async code would be a query on the event loop.
    """
    bundles = [item.pk for item in items if item.is_bundle]
    if not bundles:
        return {}
    rows = (
        MerchantItem.bundle_balls.through.objects.filter(merchantitem_id__in=bundles)
        .order_by("ball__country", "ball_id")
        .values_list("merchantitem_id", "ball__country")
    )
    inside: dict[int, list[str]] = {pk: [] for pk in bundles}
    async for item_id, country in rows:
        inside[item_id].append(country)
    return inside
