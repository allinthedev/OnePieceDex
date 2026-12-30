"""
75. the battle coins: paid by a season, once, then spent on the merchant items priced in them.

A season is the only way to win some, so what is checked most is that nothing is ever paid twice, that nobody
spends what they do not hold, even with several purchases at the same moment, and that a price in coins never
moves a berry. Everything made here is named `ZZT75` and deleted before and after.
"""

import sys
import threading
from datetime import timedelta
from types import SimpleNamespace

sys.path.insert(0, "/work/battle_tests")
import harness as h  # noqa: E402
from asgiref.sync import async_to_sync  # noqa: E402
from battle_app.battle_ext import info, season_desk  # noqa: E402
from currency_app import battle_coins as coins  # noqa: E402
from currency_app.models import BattleWallet, BattleWalletEntry, BerryTransaction  # noqa: E402
from django.contrib import admin  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.core.exceptions import ValidationError  # noqa: E402
from django.db import connection  # noqa: E402
from django.test import Client, RequestFactory  # noqa: E402
from django.urls import reverse  # noqa: E402
from eventpass_app import wallet as wallet_of  # noqa: E402
from eventpass_app.models import EventPass  # noqa: E402
from eventshop_app.package import cog as shop_cog  # noqa: E402
from merchant_app.models import GlobalShop, MerchantItem, MerchantPurchase, merchant_items  # noqa: E402
from merchant_ext.package import cog as merchant_cog  # noqa: E402
from merchant_ext.package import purchase  # noqa: E402
from merchant_ext.package.components import BuyItemView  # noqa: E402

from ballsdex.core.game_events import Event  # noqa: E402
from bd_models.models import Special  # noqa: E402
from settings.models import Settings, settings  # noqa: E402

BLOCK = 75
r = h.Report("t75_battle_coins")
bm, sync = h.bm, h.sync_to_async
PREFIX = "ZZT75 "
Kind, Reason = MerchantItem.Kind, BattleWalletEntry.Reason
NOW = h.timezone.now()
NAMING = ["battle_coin_name", "battle_coin_plural_name", "battle_coin_emoji"]


def clear_rows(base: int):
    mine = {"player__discord_id__gte": base, "player__discord_id__lt": base + 1000}
    bm.BattleSeason.objects.filter(name__startswith=PREFIX).delete()
    GlobalShop.objects.filter(name__startswith=PREFIX).delete()
    EventPass.objects.filter(name__startswith=PREFIX).delete()
    MerchantItem.objects.filter(name__startswith=PREFIX).delete()
    BattleWallet.objects.filter(**mine).delete()
    h.BallInstance.objects.filter(**mine).delete()
    for pk in [pk for pk, item in merchant_items.items() if item.name.startswith(PREFIX)]:
        del merchant_items[pk]


async def clear(w: h.World):
    await w.close_everything()
    await sync(clear_rows)(w.base)
    mine = {"player1__discord_id__gte": w.base, "player1__discord_id__lt": w.base + 1000}
    await bm.BattleRecord.objects.filter(**mine).adelete()


def make(name: str, price: int | None = 100, **fields) -> MerchantItem:
    values = {"kind": Kind.TREASURE, "ball_id": h.BALL["Kaido"], "rarity": 1, "price_battle_coins": price}
    if fields.get("kind", Kind.TREASURE) != Kind.TREASURE:
        values["ball_id"] = None
    return MerchantItem.objects.create(name=PREFIX + name, **(values | fields))


amake = sync(make)


async def rich(w: h.World, n: int, amount: int, berries: int = 0):
    player = await w.player(n, berries)
    await coins.aadjust(player.pk, amount, reason=Reason.SEASON, description="t75")
    return player


async def cards(player) -> int:
    return await h.BallInstance.objects.filter(player=player).acount()


async def refusal(awaitable) -> str:
    try:
        await awaitable
    except purchase.PurchaseError as error:
        return str(error)
    return ""


# -- the wallet ---------------------------------------------------------------------------------------------


async def wallet(w: h.World):
    player = await w.player(1)
    r.check("nobody starts with any", await coins.abalance(player.pk), 0)
    await coins.aadjust(player.pk, 300, reason=Reason.SEASON)
    await coins.aadjust(player.pk, -120, reason=Reason.SHOP)
    await coins.aadjust(player.pk, 50, reason=Reason.REFUND)
    held = await BattleWallet.objects.aget(player=player)
    r.check("the balance, and what the seasons gave", (held.balance, held.earned), (230, 300))
    try:
        await coins.aadjust(player.pk, -231, reason=Reason.SHOP)
        asked = None
    except coins.NotEnough as error:
        asked = (error.held, error.asked)
    r.check("one too many is refused", (asked, await coins.abalance(player.pk)), ((230, 231), 230))
    rows = [(row.amount, row.balance_after) async for row in held.entries.order_by("pk")]
    r.check("every movement is written, the refused one is not", rows, [(300, 300), (-120, 180), (50, 230)])
    said = [coins.format_coins(n) for n in (0, 1, 1200)]
    r.check("as players read it", said, ["0 🪙 Wapocoins", "1 🪙 Wapocoin", "1,200 🪙 Wapocoins"])


# -- the season ---------------------------------------------------------------------------------------------


async def season_pays(w: h.World):
    start = NOW.replace(year=2003)
    end = start + timedelta(days=30)
    of = await bm.BattleSeason.objects.acreate(
        name=PREFIX + "season", starts_at=start, ends_at=end, rewards_channel_id=w.channel.id
    )
    loser = await w.player(9)
    players = [await w.player(n) for n in (1, 2, 3)]
    for wins, player in zip((3, 2, 1), players):
        for _ in range(wins):
            record = await bm.BattleRecord.objects.acreate(player1=player, player2=loser, winner=player)
            await bm.BattleRecord.objects.filter(pk=record.pk).aupdate(created_at=start + timedelta(days=1))
    lines = bm.BattleSeasonReward.objects
    await lines.acreate(season=of, first_place=1, last_place=1, battle_coins=500, berries=10)
    await lines.acreate(season=of, first_place=1, last_place=2, battle_coins=200)

    told = await info.season_prizes(w.bot, of)
    r.ok("/battle info announces them", "500 🪙 Wapocoins" in told, told)
    desk = season_desk.SeasonDesk(w.bot)
    await desk.tick(end + timedelta(minutes=3))
    held = [await coins.abalance(player.pk) for player in players]
    r.check("both lines to the first, one to the second, none to the third", held, [700, 200, 0])
    r.check("next to the berries", await w.money(1), 10)
    said = w.channel.texts()[-1]
    r.ok("the channel reads them", "500 🪙 Wapocoins" in said and "200 🪙 Wapocoins" in said, said)
    row = await BattleWalletEntry.objects.filter(wallet__player=players[1]).afirst()
    r.check("the history names the season", (row.reason, of.name in row.description), ("season", True))
    await season_desk.SeasonDesk(w.bot).tick(end + timedelta(minutes=5))
    await bm.BattleSeason.objects.filter(pk=of.pk).aupdate(rewards_given_at=None)
    await season_desk.SeasonDesk(w.bot).tick(end + timedelta(minutes=6))
    r.check("a restart or a season reopened pays nothing more", await coins.abalance(players[0].pk), 700)


# -- the shop -----------------------------------------------------------------------------------------------


async def buying(w: h.World):
    player = await rich(w, 1, 250, berries=5000)
    written = await BerryTransaction.objects.filter(player=player).acount()
    card = await amake("card", stock=5, per_player_limit=2)
    heard = len(w.events)
    await purchase.buy_item(w.bot, player, card, server_id=h.GUILD_ID)
    r.check("the card for the coins", (await cards(player), await coins.abalance(player.pk)), (1, 150))
    new = [(name, context.price, context.amount) for _, name, context, _ in w.events[heard:]]
    r.check("one purchase, told as no berries, and no event shop", new, [(str(Event.MERCHANT_BUY), 0, 0)])
    await purchase.buy_item(w.bot, player, card, discount_percent=50)
    r.check("a happy hour is taken off", await coins.abalance(player.pk), 100)
    why = await refusal(purchase.buy_item(w.bot, player, card))
    r.ok("the limit per player holds", "already bought" in why, why)
    dear = await amake("dear", 101, stock=1, per_player_limit=1)
    why = await refusal(purchase.buy_item(w.bot, player, dear))
    r.ok("one coin short is refused, saying what is held", "101 🪙" in why and "100 🪙" in why, why)
    await dear.arefresh_from_db()
    counted = [n async for n in MerchantPurchase.objects.filter(item=dear).values_list("count", flat=True)]
    r.check("the stock and the limit are given back", (dear.stock, sum(counted)), (1, 0))
    r.check("not a berry moved", await w.money(1), 5000)
    r.check("nor was one written", await BerryTransaction.objects.filter(player=player).acount(), written)

    real = purchase.BallInstance
    purchase.BallInstance = SimpleNamespace(objects=SimpleNamespace(acreate=None))
    try:
        cheap = await amake("breaks", 60, stock=1)
        why = await refusal(purchase.buy_item(w.bot, player, cheap))
    finally:
        purchase.BallInstance = real
    await cheap.arefresh_from_db()
    state = (bool(why), await coins.abalance(player.pk), cheap.stock)
    r.check("a purchase that breaks halfway is refunded", state, (True, 100, 1))
    nobody = await w.player(2, 5000)
    why = await refusal(purchase.buy_item(w.bot, nobody, await amake("one", 1)))
    r.ok("berries buy nothing here", "0 🪙 Wapocoins" in why and "battle season" in why, why)


async def several(w: h.World):
    player = await rich(w, 1, 1000)
    special = await Special.objects.afirst()
    pack = await amake("pack", 300, kind=Kind.PACK, special=special)
    offer = await purchase.bulk_offer(player, pack)
    r.check("a pack is bounded by the coins held", (offer.balance, offer.unit, offer.most), (1000, 300, 3))
    r.check("shown as coins", purchase.offer_amount(w.bot, offer, offer.unit), "300 🪙 Wapocoins")
    why = await refusal(purchase.buy_many(w.bot, player, pack, 4))
    r.check("four for three: nothing moves", ("1,200 🪙" in why, await coins.abalance(player.pk)), (True, 1000))
    bought = await purchase.buy_many(w.bot, player, pack, 3)
    r.check("three in one go", (len(bought), await cards(player), await coins.abalance(player.pk)), (3, 3, 100))
    text = await purchase.purchase_message(w.bot, pack, bought)
    r.ok("the receipt", "900 🪙 Wapocoins" in text and "300 🪙 Wapocoins each" in text, text[:120])

    def bundled():
        item = make("bundle", 90, kind=Kind.BUNDLE)
        item.bundle_balls.set([h.BALL["Kaido"], h.BALL["Marco"]])
        return item

    bundle = await sync(bundled)()
    got = await purchase.buy_item(w.bot, player, bundle)
    r.check("a bundle", (len(got), await coins.abalance(player.pk)), (2, 10))


async def at_once(w: h.World):
    """Six purchases at the same moment, coins for two: each in a thread and a connection of its own."""
    player = await rich(w, 1, 200)
    special = await Special.objects.afirst()
    for name, more in (("raced card", {}), ("raced pack", {"kind": Kind.PACK, "special": special})):
        item = await amake(name, 100, **more)
        before = await cards(player)

        def click(results):
            try:
                async_to_sync(purchase.buy_item)(w.bot, player, item)
                results.append("bought")
            except purchase.PurchaseError:
                results.append("refused")
            finally:
                connection.close()

        def together():
            results: list = []
            threads = [threading.Thread(target=click, args=(results,)) for _ in range(6)]
            [t.start() for t in threads]
            [t.join() for t in threads]
            return sorted(results)

        r.check(f"{name}: two are sold", await sync(together)(), ["bought"] * 2 + ["refused"] * 4)
        state = (await cards(player) - before, await coins.abalance(player.pk))
        r.check(f"{name}: two cards, no coin left, none below zero", state, (2, 0))
        await coins.aadjust(player.pk, 200, reason=Reason.SEASON)


async def in_the_shop(w: h.World):
    player = await rich(w, 1, 100)
    cog = merchant_cog.Merchant(w.bot)
    shop = await GlobalShop.objects.acreate(name=PREFIX + "Battle shop")
    card, later = await amake("card", 80), await amake("dearer", 900)
    await shop.items.aadd(card, later)
    shown = h.FakeInteraction(w, w.user(1))
    await merchant_cog.Merchant.global_shop.callback(cog, shown, shop)
    embed = shown.sent[-1].embeds[0]
    fields = [(field.name, field.value) for field in embed.fields]
    r.check("the shop lists them in coins", fields, [(card.name, "80 🪙 Wapocoins"), (later.name, "900 🪙 Wapocoins")])

    view = BuyItemView(h.FakeInteraction(w, w.user(1)), shop, [card, later])
    view.set_options([card, later])
    told = [option.description for option in view.buy_item_select.options]
    r.check("and the menu too", told, ["Price: 80 Wapocoins", "Price: 900 Wapocoins"])
    click = h.FakeInteraction(w, w.user(1))
    chosen = SimpleNamespace(values=[str(card.pk)])
    await BuyItemView.buy_item_select(view, click, chosen)
    r.ok("bought from the menu", "80 🪙 Wapocoins" in click.first, click.first)
    r.check("and paid", await coins.abalance(player.pk), 20)

    merchant_items.update({card.pk: card, later.pk: later})
    drawn = await cog._get_random_items(10_000) or []
    r.check("never in the rotation", [item.name for item in drawn if item.name.startswith(PREFIX)], [])


# -- the commands -------------------------------------------------------------------------------------------


async def commands(w: h.World):
    empty = await w.cmd(1, "coins")
    r.ok("/battle coins with none", "0 🪙 Wapocoins" in empty.sent[0].embeds[0].description and empty.sent[0].ephemeral)
    r.check("and no history", len(empty.sent[0].embeds[0].fields), 0)
    player = await w.player(1)
    desk = shop_cog.EventShopCog(w.bot)
    real, staff = shop_cog.is_staff, [True]

    async def is_staff(interaction, *perms):
        return staff[0]

    async def give(n: int, amount: int, **more) -> str:
        click = h.FakeInteraction(w, w.user(5))
        await shop_cog.EventShopCog.admin_tokens.callback(desk, click, w.user(n), amount, **more)
        return click.first

    shop_cog.is_staff = is_staff
    try:
        text = await give(1, 40, battle_coins=True)
        r.ok("/shop admin tokens gives some, with no event shop open", "Gave 40 🪙 Wapocoins to" in text, text)
        text = await give(1, -15, battle_coins=True)
        r.ok("and takes back", "Took back 15 🪙" in text and "now hold 25 🪙 Wapocoins" in text, text)
        text = await give(1, -26, battle_coins=True)
        r.ok("not more than is held", "only holds 25 🪙 Wapocoins" in text, text)
        await give(1, 0, battle_coins=True)

        event = await EventPass.objects.acreate(
            name=PREFIX + "pass",
            currency_name="ZZflake",
            status=EventPass.Status.ACTIVE,
            starts_at=NOW - timedelta(days=1),
            ends_at=NOW + timedelta(days=1),
        )
        text = await give(1, 5, battle_coins=True, event_pass=event)
        r.ok("a pass and the coins together are refused", "not both" in text, text)
        held = await wallet_of.abalance(player.pk, event.pk), await coins.abalance(player.pk)
        r.check("and neither moved", held, (0, 25))
        text = await give(1, 7, event_pass=event)
        r.ok("without the option it is the event's currency, as before", "ZZflake" in text, text)
        held = await wallet_of.abalance(player.pk, event.pk), await coins.abalance(player.pk)
        r.check("which leaves the coins alone", held, (7, 25))
        text = await give(1, -8, event_pass=event)
        r.ok("and still refuses too much", "only holds" in text and "ZZflake" in text, text)
        staff[0] = False
        text = await give(1, 5, battle_coins=True)
        r.check("not for players", (text, await coins.abalance(player.pk)), ("That one is for staff.", 25))
    finally:
        shop_cog.is_staff = real
    r.check("what staff give is not counted as won", (await BattleWallet.objects.aget(player=player)).earned, 0)
    row = await BattleWalletEntry.objects.filter(wallet__player=player).afirst()
    r.check("the panel keeps who did it", row.description, f"By {w.user(5)}")
    embed = (await w.cmd(1, "coins")).sent[0].embeds[0]
    history = embed.fields[0].value.split("\n")
    r.ok("the player reads the last first, not who", "-15** Set by the staff" in history[0], history)
    for _ in range(9):
        await coins.aadjust(player.pk, 1, reason=Reason.SEASON, description="`*_~" * 32)
    embed = (await w.cmd(1, "coins")).sent[0].embeds[0]
    r.ok("a long history still fits in the message", len(embed.fields[0].value) <= 1024, len(embed.fields[0].value))
    settings.battle_coin_name, settings.battle_coin_plural_name = "Belly", "Bellies"
    said = [coins.format_coins(n) for n in (1, 2)]
    settings.battle_coin_name, settings.battle_coin_plural_name = "Wapocoin", ""
    r.check("another name, with its own plural", said, ["1 🪙 Belly", "2 🪙 Bellies"])


# -- the panel ----------------------------------------------------------------------------------------------


def superuser_request(user):
    request = RequestFactory().get("/")
    request.user = user
    return request


def panel(player_id: int):
    for more, wrong in (({}, []), ({"prize": 5}, ["price_battle_coins"]), ({"price_currency": 5}, None)):
        item = MerchantItem(name=PREFIX + "x", kind=Kind.TREASURE, ball_id=1, rarity=0, price_battle_coins=5, **more)
        try:
            item.clean()
            errors = []
        except ValidationError as error:
            errors = sorted(error.message_dict)
        r.check(f"a price in coins and {more or 'nothing else'}", "price_battle_coins" in errors, wrong != [])
    user = get_user_model().objects.create_superuser(username="ZZTEST75", password=None)
    try:
        client = Client(SERVER_NAME="localhost")
        client.force_login(user)
        for page in (
            "currency_app_battlewallet",
            "currency_app_battlewalletentry",
            "merchant_app_merchantitem",
            "battle_app_battleseason",
        ):
            r.check(f"{page} opens", client.get(reverse(f"admin:{page}_changelist")).status_code, 200)
        form = admin.site._registry[Settings].get_form(superuser_request(user)).base_fields
        r.check("the name is chosen in the panel", [n for n in form if n.startswith("battle_coin")], NAMING)
        held = BattleWallet.objects.get(player_id=player_id)
        page = reverse("admin:currency_app_battlewallet_change", args=(held.pk,))
        client.post(page, {"balance": 999_999})
        held.refresh_from_db()
        r.check("a balance cannot be typed over", held.balance, 70)
        entry = reverse("admin:currency_app_battlewalletentry_change", args=(held.entries.first().pk,))
        r.check("a movement opens", client.get(entry).status_code, 200)

        data = {"name": PREFIX + "panel", "kind": Kind.TREASURE, "rarity": "0", "price_battle_coins": "450"}
        data |= {"ball": h.BALL["Kaido"]}
        answer = client.post(reverse("admin:merchant_app_merchantitem_add"), data)
        saved = MerchantItem.objects.filter(name=PREFIX + "panel").values_list("price_battle_coins", "prize")
        r.check("an item is saved with its price", (answer.status_code, list(saved)), (302, [(450, None)]))
        listed = client.get(reverse("admin:merchant_app_merchantitem_changelist") + "?q=ZZT75").content.decode()
        r.ok("and listed with it", "450 🪙 Wapocoins" in listed)

        inlines = "pages special_bonuses group_bonuses ball_bonuses matchups dodges synergies abilities".split()
        form = {f"{name}-{key}": "0" for name in ["rewards", *inlines] for key in ("TOTAL_FORMS", "INITIAL_FORMS")}
        form |= {"name": PREFIX + "panel", "enabled": "on", "rewards-TOTAL_FORMS": "1"}
        form |= {"starts_at_0": "2003-03-01", "starts_at_1": "00:00", "ends_at_0": "2003-03-31", "ends_at_1": "00:00"}
        line = {"first_place": 1, "last_place": 3, "berries": 0, "battle_coins": 250, "pass_currency": 0}
        line |= {"war_points": 0, "amount": 1}
        client.post(reverse("admin:battle_app_battleseason_add"), form | {f"rewards-0-{k}": v for k, v in line.items()})
        rows = bm.BattleSeasonReward.objects.filter(season__name=PREFIX + "panel")
        r.check("a season is saved with its coins", list(rows.values_list("battle_coins", flat=True)), [250])
    finally:
        user.delete()


async def in_panel(w: h.World):
    player = await rich(w, 1, 70)
    await sync(panel)(player.pk)


async def main(w: h.World):
    await clear(w)
    # the names below are the defaults, whatever this database holds
    fields = ("battle_coin_name", "battle_coin_plural_name", "battle_coin_emoji")
    named = [getattr(settings, field) for field in fields]
    for field, value in zip(fields, ("Wapocoin", "", "🪙")):
        setattr(settings, field, value)
    scenarios = [
        ("the wallet", wallet),
        ("a season pays them", season_pays),
        ("buying with them", buying),
        ("several at a time, and bundles", several),
        ("six purchases at once", at_once),
        ("through the shop", in_the_shop),
        ("the commands", commands),
        ("the panel", in_panel),
    ]
    try:
        for title, scenario in scenarios:
            await r.scenario(title, scenario, w)
            await clear(w)
        r.check("no callback raised along the way", [repr(e) for e in w.errors], [])
    finally:
        for field, value in zip(fields, named):
            setattr(settings, field, value)
        await clear(w)


h.run(BLOCK, main)
r.finish()
