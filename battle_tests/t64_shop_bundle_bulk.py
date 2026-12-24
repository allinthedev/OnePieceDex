"""
The merchant's bundles, and buying several packs or boosts at once.

A bundle is one item that hands over every treasure of its list for one price: the limit per player and the
stock count bundles, the item's special is worn by every card, and the cards and the payment go through together
or not at all. A card out of a bundle is the same card as the treasure bought alone.

A pack or a boost asks how many through a modal that shows the balance and the price of one. The quantity is
bounded by the stock, by what is left of the player's limit and by what the balance pays for; a quantity past
one of them is refused with a line naming it and nothing moves. Two purchases racing for the last units never
sell more than there is. Several boosts add their time up.

Everything is created for the run under the mark of this file, on treasures in a rarity band no real treasure
sits in, and removed at the end with the players.
"""

import sys
import threading
from datetime import timedelta

sys.path.insert(0, "/work/battle_tests")

import harness as h  # noqa: E402
from asgiref.sync import async_to_sync  # noqa: E402
from currency_app.models import BerryTransaction  # noqa: E402
from django.contrib.admin.sites import site  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.core.exceptions import ValidationError  # noqa: E402
from django.db import connection  # noqa: E402
from django.test import RequestFactory  # noqa: E402
from eventpass_app import wallet  # noqa: E402
from eventpass_app.models import EventPass, PassWalletEntry  # noqa: E402
from eventshop_app.models import ActiveBoost, Boost, BoostKind  # noqa: E402
from merchant_app.models import GlobalShop, MerchantInstance, MerchantItem, MerchantPurchase  # noqa: E402
from merchant_ext.package import cog as merchant_cog  # noqa: E402
from merchant_ext.package import purchase  # noqa: E402
from merchant_ext.package.components import BuyItemView, QuantityModal  # noqa: E402

from ballsdex.core.game_events import Event  # noqa: E402
from bd_models.models import Ball, Regime, Special  # noqa: E402
from settings.models import settings  # noqa: E402

BLOCK = 64
r = h.Report("t64_shop_bundle_bulk")
PREFIX = "ZZT64 "
GUILD = h.GUILD_ID
Kind = MerchantItem.Kind
PRICE = 50
BUNDLE_PRICE = 255
HIGH = 9400.0
TRIO = ("Ace", "Luffy", "Sabo")

if "merchantitem_bundle_balls" not in connection.introspection.table_names():
    print("  FAIL  the scratch database has no bundle table: migrate merchant_app first (0012)")
    sys.exit(1)


# -- the rows the scenarios need ----------------------------------------------------------------------------


def wipe_rows():
    """Everything this file creates outside its players, leftovers of an interrupted run included."""
    GlobalShop.objects.filter(name__startswith=PREFIX).delete()
    MerchantItem.objects.filter(name__startswith=PREFIX).delete()
    ActiveBoost.objects.filter(label__startswith=PREFIX).delete()
    Boost.objects.filter(name__startswith=PREFIX).delete()
    h.BallInstance.all_objects.filter(ball__country__startswith=PREFIX).delete()
    Ball.objects.filter(country__startswith=PREFIX).delete()
    Special.objects.filter(name__startswith=PREFIX).delete()
    EventPass.objects.filter(name__startswith=PREFIX).delete()


def build() -> dict:
    regime = Regime.objects.first()
    world: dict = {"balls": {}}
    for index, name in enumerate((*TRIO, "Dragon", "pack a", "pack b")):
        ball = Ball.objects.create(
            country=PREFIX + name,
            health=100,
            attack=100,
            rarity=HIGH + index,
            emoji_id=0,
            wild_card="zzt64.png",
            collection_card="zzt64.png",
            credits="t64",
            capacity_name="",
            capacity_description="",
            regime=regime,
        )
        world["balls"][name] = ball
        h.bd.balls[ball.pk] = ball
    for key in ("special", "boost special", "burst special"):
        special = Special.objects.create(name=PREFIX + key, rarity=0, hidden=True)
        h.bd.specials[special.pk] = special
        world[key] = special
    now = h.timezone.now()
    world["pass"] = EventPass.objects.create(
        name=PREFIX + "pass",
        status=EventPass.Status.DRAFT,
        starts_at=now,
        ends_at=now + timedelta(days=1),
        currency_name="Testflakes",
        currency_emoji="❄️",
    )
    # a boost on a special of this file: `buy_or_extend` extends the running boost of the same kind and special,
    # so nothing else in the database can be the one it finds
    world["hour"] = Boost.objects.create(
        name=PREFIX + "hour", kind=BoostKind.SPECIAL, magnitude=25, duration_minutes=60, special=world["boost special"]
    )
    world["burst"] = Boost.objects.create(
        name=PREFIX + "burst", kind=BoostKind.SPAWN_PARTY, magnitude=0, duration_minutes=15, spawns=4
    )
    return world


def make(world: dict, name: str, kind=Kind.PACK, treasures=(), **fields) -> MerchantItem:
    """An item as the panel leaves it, priced in the test pass's currency unless told otherwise."""
    values: dict = {"kind": kind, "rarity": 0, "event_pass": world["pass"], "price_currency": PRICE}
    if kind == Kind.PACK:
        # the two treasures at the top of the band, and nothing else
        values.update(special=world["special"], pack_min_rarity=HIGH + 4, pack_max_rarity=HIGH + 5)
    elif kind == Kind.BOOST:
        values["boost"] = world["hour"]
    elif kind == Kind.BUNDLE:
        values["price_currency"] = BUNDLE_PRICE
    values.update(fields)
    if values.get("prize"):
        values.update(event_pass=None, price_currency=None)
    item = MerchantItem(name=PREFIX + name, **values)
    item.full_clean()
    item.save()
    if treasures:
        item.bundle_balls.set([world["balls"][key] for key in treasures])
        item.full_clean()
    return MerchantItem.objects.select_related("event_pass", "boost", "special").get(pk=item.pk)


def fund(player_id: int, world: dict, amount: int) -> None:
    held = wallet.balance(player_id, world["pass"].pk)
    if amount != held:
        wallet.adjust(player_id, world["pass"].pk, amount - held, description="t64")


def facts(player_id: int, world: dict, item: MerchantItem) -> tuple:
    """What a purchase moves: the wallet, its shop lines, the cards held, the count against the limit, the stock."""
    bought = MerchantPurchase.objects.filter(player_id=player_id, item=item).values_list("count", flat=True).first()
    return (
        wallet.balance(player_id, world["pass"].pk),
        PassWalletEntry.objects.filter(wallet__player_id=player_id, reason=PassWalletEntry.Reason.SHOP).count(),
        h.BallInstance.all_objects.filter(player_id=player_id).count(),
        bought or 0,
        MerchantItem.objects.values_list("stock", flat=True).get(pk=item.pk),
    )


def attempt(function, *arguments, **options):
    """What the purchase handed over, or the reason it was refused."""
    try:
        return function(None, *arguments, server_id=GUILD, **options)
    except purchase.PurchaseError as refused:
        return refused


def one_line(message) -> str:
    return str(message).replace("\n", " / ")


def refused(result) -> bool:
    return isinstance(result, purchase.PurchaseError)


def race(clicks: list) -> list:
    """Every click on a database connection of its own, let go at the same instant."""
    gate = threading.Barrier(len(clicks))
    outcomes: list = []

    def click(function):
        try:
            gate.wait(timeout=10)
            outcomes.append(function())
        except Exception as error:
            outcomes.append(error)
        finally:
            connection.close()

    threads = [threading.Thread(target=click, args=(function,)) for function in clicks]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    return outcomes


def reread(player):
    return h.Player.objects.get(pk=player.pk)


class BreaksAfter:
    """`random` for the purchase code, failing once `calls` bonuses have been rolled: a card that cannot be made."""

    def __init__(self, calls: int):
        self.left = calls

    def randint(self, low, high):
        if not self.left:
            raise RuntimeError("t64: this card cannot be made")
        self.left -= 1
        return 0

    def choices(self, population, weights=None, k=1):
        return [population[0]] * k


# -- the panel ----------------------------------------------------------------------------------------------


def errors_of(item: MerchantItem) -> dict:
    try:
        item.full_clean()
    except ValidationError as error:
        return error.message_dict
    return {}


def panel_rules(world: dict):
    def unsaved(**fields) -> dict:
        values = {"name": PREFIX + "never saved", "kind": Kind.BUNDLE, "rarity": 0, "prize": 10}
        values.update(fields)
        return errors_of(MerchantItem(**values))

    r.check("a bundle with a price and nothing else wrong passes before its list exists", unsaved(), {})
    found = unsaved(ball=world["balls"]["Ace"])
    r.check("a bundle naming a single treasure is refused on that field", sorted(found), ["ball"])
    r.ok("and told where its treasures go", "bundle list" in found["ball"][0], found["ball"][0])
    r.check("a bundle with a boost is refused", sorted(unsaved(boost=world["hour"])), ["boost"])
    r.check(
        "a bundle with a pack range is refused on both bounds",
        sorted(unsaved(pack_min_rarity=1, pack_max_rarity=2)),
        ["pack_max_rarity", "pack_min_rarity"],
    )
    r.check(
        "a bundle with two prices is refused like any item",
        sorted(unsaved(event_pass=world["pass"], price_currency=5)),
        ["price_currency"],
    )
    r.check("a currency price with no pass too", sorted(unsaved(prize=None, price_currency=5)), ["event_pass"])

    item = MerchantItem.objects.create(name=PREFIX + "growing", kind=Kind.BUNDLE, rarity=0, prize=10)
    found = errors_of(item)
    r.check("saved with an empty list, it is refused on the list", sorted(found), ["bundle_balls"])
    r.ok("with a line saying two are needed", "at least two treasures" in found["bundle_balls"][0])
    item.bundle_balls.add(world["balls"]["Ace"])
    r.check("one treasure is still not a bundle", sorted(errors_of(item)), ["bundle_balls"])
    item.bundle_balls.add(world["balls"]["Sabo"])
    r.check("two treasures are", errors_of(item), {})
    item.special = world["special"]
    r.check("with a special, still fine", errors_of(item), {})
    item.kind = Kind.TREASURE
    item.ball = world["balls"]["Ace"]
    found = errors_of(item)
    r.check("a treasure item that kept a bundle list is refused on it", sorted(found), ["bundle_balls"])
    r.ok("and told only a bundle reads it", "Only a bundle" in found["bundle_balls"][0])
    item.delete()

    r.check(
        "a bundle is not sold in bulk, a pack and a boost are",
        [MerchantItem(kind=kind).sold_in_bulk for kind in (Kind.TREASURE, Kind.BUNDLE, Kind.PACK, Kind.BOOST)],
        [False, False, True, True],
    )


def panel_form(world: dict):
    """The real page of the panel: its form, posted the way the browser posts it."""
    page = site._registry[MerchantItem]
    request = RequestFactory().post("/")
    request.user = get_user_model()(is_superuser=True, is_staff=True, is_active=True)
    shown = [name for _, options in page.get_fieldsets(request) for name in options["fields"]]
    r.ok("the page offers the list of treasures", "bundle_balls" in shown)
    r.ok("as a search box, like the treasure of an item", "bundle_balls" in page.autocomplete_fields)
    form_class = page.get_form(request)
    balls = world["balls"]

    def post(instance=None, **fields):
        data = {"name": PREFIX + "from the panel", "kind": Kind.BUNDLE, "rarity": "0", "prize": "255"}
        data.update(fields)
        return form_class(data=data, instance=instance)

    form = post(bundle_balls=[str(balls["Ace"].pk)])
    r.check("one treasure picked: the page refuses, on the list", sorted(form.errors), ["bundle_balls"])
    form = post()
    r.check("none picked: refused the same way", sorted(form.errors), ["bundle_balls"])
    form = post(bundle_balls=[str(balls[name].pk) for name in TRIO], ball=str(balls["Ace"].pk))
    r.check("three picked and a single treasure on top: refused on the treasure", sorted(form.errors), ["ball"])
    form = post(bundle_balls=[str(balls[name].pk) for name in TRIO], special=str(world["special"].pk))
    r.check("three picked, a special, one price: accepted", form.errors, {})
    item = form.save()
    r.check(
        "and saved with its three treasures",
        sorted(item.bundle_balls.values_list("country", flat=True)),
        sorted(PREFIX + name for name in TRIO),
    )
    listed = page.get_queryset(request).get(pk=item.pk)
    r.check("the list of items names them", page.ball_name(listed), "Bundle: " + ", ".join(PREFIX + n for n in TRIO))

    form = post(instance=item, bundle_balls=[str(balls["Ace"].pk)], special=str(world["special"].pk))
    r.check("edited down to one treasure: refused, whatever was saved before", sorted(form.errors), ["bundle_balls"])

    plain = MerchantItem.objects.create(
        name=PREFIX + "was a card", kind=Kind.TREASURE, rarity=0, prize=5, ball=balls["Ace"]
    )
    form = post(instance=plain, name=plain.name, bundle_balls=[str(balls[name].pk) for name in TRIO])
    r.check("a treasure item turned into a bundle of three in one save: accepted", form.errors, {})
    form = post(
        instance=plain,
        name=plain.name,
        kind=Kind.TREASURE,
        ball=str(balls["Ace"].pk),
        bundle_balls=[str(balls["Sabo"].pk), str(balls["Luffy"].pk)],
    )
    r.check("a treasure item given a bundle list: refused on the list", sorted(form.errors), ["bundle_balls"])
    item.delete()
    plain.delete()


# -- buying a bundle ----------------------------------------------------------------------------------------


def bundle_sale(world: dict, player, other):
    balls = world["balls"]
    bundle = make(world, "ASL bundle", Kind.BUNDLE, TRIO, special=world["special"], stock=3, per_player_limit=2)
    fund(player.pk, world, 600)
    before = facts(player.pk, world, bundle)
    cards = attempt(purchase.buy_bundle, player, bundle)
    r.ok("the bundle is sold", isinstance(cards, list), one_line(cards))
    r.check(
        "one card of each treasure, in the order the shop names them",
        [card.ball_id for card in cards],
        [balls[name].pk for name in TRIO],
    )
    r.check("every card wears the special of the item", {card.special_id for card in cards}, {world["special"].pk})
    r.check("they are the player's", {card.player_id for card in cards}, {player.pk})
    after = facts(player.pk, world, bundle)
    r.check(
        "one price, one line in the wallet, three cards, one against the limit, one out of the stock",
        tuple(b - a for a, b in zip(before, after)),
        (-BUNDLE_PRICE, 1, 3, 1, -1),
    )

    alone = make(world, "Ace alone", Kind.TREASURE, ball=balls["Ace"], special=world["special"])
    fund(player.pk, world, 600)

    def as_bought_alone():
        return async_to_sync(purchase.buy_item)(None, player, alone, server_id=GUILD)

    single = as_bought_alone()
    twin = h.BallInstance.all_objects.get(pk=cards[0].pk)
    single = h.BallInstance.all_objects.get(pk=single.pk)
    same = ("ball_id", "special_id", "tradeable", "favorite", "locked", "extra_data", "server_id", "trade_player_id")
    r.check(
        "a card out of the bundle carries what the same treasure bought alone carries",
        {name: getattr(twin, name) for name in same},
        {name: getattr(single, name) for name in same},
    )
    r.ok(
        "and its bonuses were rolled in the same range",
        all(
            abs(card.attack_bonus) <= settings.max_attack_bonus and abs(card.health_bonus) <= settings.max_health_bonus
            for card in cards
        ),
    )

    bare = make(world, "no special", Kind.BUNDLE, ("Ace", "Sabo"), price_currency=10)
    cards = attempt(purchase.buy_bundle, player, bare)
    r.check("a bundle with no special gives plain cards", [card.special_id for card in cards], [None, None])

    fund(player.pk, world, BUNDLE_PRICE - 1)
    before = facts(player.pk, world, bundle)
    result = attempt(purchase.buy_bundle, player, bundle)
    r.ok("one short of the price: refused", refused(result) and "enough" in str(result), one_line(result))
    r.check("and nothing moved: no card, no stock, no count", facts(player.pk, world, bundle), before)

    fund(player.pk, world, 1_000)
    half = attempt(purchase.buy_bundle, player, bundle, discount_percent=20)
    r.ok("a second one during a happy hour is sold", isinstance(half, list), one_line(half))
    r.check("at the price less 20%", wallet.balance(player.pk, world["pass"].pk), 1_000 - 204)
    result = attempt(purchase.buy_bundle, player, bundle)
    r.ok(
        "a third is past the limit of two bundles",
        refused(result) and "already bought" in str(result),
        one_line(result),
    )
    r.check("the limit counted bundles, not cards", facts(player.pk, world, bundle)[3], 2)

    fund(other.pk, world, 1_000)
    purchase.random = BreaksAfter(4)
    try:
        before = facts(other.pk, world, bundle)
        try:
            purchase.buy_bundle(None, other, bundle, server_id=GUILD)
            broke = None
        except RuntimeError as error:
            broke = error
        r.ok("a bundle whose third card cannot be made fails", broke is not None)
        r.check(
            "and takes back the two cards, the price, the count and the stock", facts(other.pk, world, bundle), before
        )

        def through_the_shop():
            try:
                return async_to_sync(purchase.buy_item)(None, other, bundle, server_id=GUILD)
            except purchase.PurchaseError as error:
                return error

        purchase.random = BreaksAfter(4)
        result = through_the_shop()
        r.ok("through the shop the player is told, not shown a crash", refused(result), one_line(result))
        r.check("with nothing taken either", facts(other.pk, world, bundle), before)
    finally:
        purchase.random = __import__("random")

    broken = make(world, "lost a treasure", Kind.BUNDLE, ("Ace", "Sabo"))
    broken.bundle_balls.remove(balls["Sabo"])
    before = facts(other.pk, world, broken)
    result = attempt(purchase.buy_bundle, other, broken)
    r.ok(
        "a bundle left with one treasure is not sold",
        refused(result) and "Tell the staff" in str(result),
        one_line(result),
    )
    r.check("and charges nothing", facts(other.pk, world, broken), before)

    berries = make(world, "in berries", Kind.BUNDLE, TRIO, prize=300)
    h.Player.objects.filter(pk=other.pk).update(money=700)
    other.refresh_from_db()
    cards = attempt(purchase.buy_bundle, other, berries, discount_percent=10)
    r.ok("a bundle priced in berries is sold", isinstance(cards, list), one_line(cards))
    r.check("for its price less the happy hour", h.Player.objects.get(pk=other.pk).money, 700 - 270)
    lines = list(
        BerryTransaction.objects.filter(player=other, reason=BerryTransaction.Reason.MERCHANT_BUY).values_list(
            "amount", "description"
        )
    )
    r.check("in one line of the ledger", lines, [(-270, f"Bought {berries.name} from the merchant (10% off)")])
    h.Player.objects.filter(pk=other.pk).update(money=10)
    other.refresh_from_db()
    result = attempt(purchase.buy_bundle, other, berries)
    r.ok("too few berries: refused with the balance", refused(result) and "Your actual balance" in str(result))


def bundle_race(world: dict, players: list):
    last = make(world, "last bundle", Kind.BUNDLE, TRIO, stock=1)
    for player in players:
        fund(player.pk, world, 1_000)
    held = sum(h.BallInstance.all_objects.filter(player=p).count() for p in players)
    outcomes = race([lambda p=p: attempt(purchase.buy_bundle, reread(p), last) for p in players])
    sold = [o for o in outcomes if isinstance(o, list)]
    r.check("four players on the last bundle: one sale", len(sold), 1)
    r.ok("the three others are told it is sold out", sum("sold out" in str(o) for o in outcomes) == 3, outcomes)
    r.check(
        "three cards were made in all",
        sum(h.BallInstance.all_objects.filter(player=p).count() for p in players) - held,
        3,
    )
    r.check("the stock is at zero, not under", MerchantItem.objects.get(pk=last.pk).stock, 0)
    r.check(
        "one price was paid in all", sum(1_000 - wallet.balance(p.pk, world["pass"].pk) for p in players), BUNDLE_PRICE
    )


# -- several packs at once ----------------------------------------------------------------------------------


def bulk_packs(world: dict, player):
    pack = make(world, "pack", stock=10, per_player_limit=6)
    allowed = {world["balls"]["pack a"].pk, world["balls"]["pack b"].pk}
    fund(player.pk, world, 1_000)
    before = facts(player.pk, world, pack)
    cards = attempt(purchase.buy_bulk, player, pack, 3)
    r.ok("three packs in one purchase are sold", isinstance(cards, list) and len(cards) == 3, one_line(cards))
    r.ok("each card comes out of the range", {card.ball_id for card in cards} <= allowed)
    r.check("each wears the special", {card.special_id for card in cards}, {world["special"].pk})
    r.check(
        "three prices in one line of the wallet, three cards, three against the limit, three out of the stock",
        tuple(b - a for a, b in zip(before, facts(player.pk, world, pack))),
        (-3 * PRICE, 1, 3, 3, -3),
    )
    line = PassWalletEntry.objects.filter(wallet__player_id=player.pk, reason=PassWalletEntry.Reason.SHOP).latest("pk")
    r.check(
        "the line says how many", (line.amount, line.description), (-150, f"Bought 3x {pack.name} from the merchant")
    )

    def nothing_moves(label: str, quantity: int, needle: str, item=pack, **options):
        before = facts(player.pk, world, item)
        result = attempt(purchase.buy_bulk, player, item, quantity, **options)
        r.ok(f"{label}: refused", refused(result) and needle in str(result), one_line(result))
        r.check(f"{label}: nothing moved", facts(player.pk, world, item), before)

    # the limit: 3 bought, 6 allowed
    nothing_moves("four more with three left of the limit", 4, "You can only buy 3 more")
    r.ok(
        "the refusal gives the limit and what was bought",
        "limited to 6 per player and you have bought 3" in str(attempt(purchase.buy_bulk, player, pack, 4)),
    )
    # the stock: 7 left, the limit out of the way
    MerchantItem.objects.filter(pk=pack.pk).update(per_player_limit=None, stock=2)
    pack.refresh_from_db()
    nothing_moves("three with two in stock", 3, "Only 2 of")
    # the balance
    MerchantItem.objects.filter(pk=pack.pk).update(stock=10)
    pack.refresh_from_db()
    fund(player.pk, world, 2 * PRICE + PRICE - 1)
    nothing_moves("three with the balance of two", 3, "You don't have enough to buy 3 of")
    result = attempt(purchase.buy_bulk, player, pack, 3)
    r.ok(
        "the refusal gives the total and the balance",
        "150 ❄️ Testflakes and you hold 149 ❄️ Testflakes" in str(result),
        one_line(result),
    )
    nothing_moves("zero", 0, "at least one")
    nothing_moves("more than a purchase holds", purchase.MAX_BULK + 1, f"{purchase.MAX_BULK} at a time")
    cards = attempt(purchase.buy_bulk, player, pack, 2)
    r.ok("two, which the balance does pay for, are sold", isinstance(cards, list) and len(cards) == 2, one_line(cards))
    r.check("and leave the rest of it", wallet.balance(player.pk, world["pass"].pk), PRICE - 1)

    fund(player.pk, world, 1_000)
    cards = attempt(purchase.buy_bulk, player, pack, 4, discount_percent=50)
    r.ok("four during a happy hour at 50%", isinstance(cards, list) and len(cards) == 4)
    r.check("cost four times the reduced price", wallet.balance(player.pk, world["pass"].pk), 1_000 - 4 * 25)

    purchase.random = BreaksAfter(4)
    try:
        before = facts(player.pk, world, pack)
        try:
            purchase.buy_bulk(None, player, pack, 3, server_id=GUILD)
            broke = None
        except RuntimeError as error:
            broke = error
        r.ok("three packs whose last card cannot be made fail", broke is not None)
        r.check(
            "and take back the two cards, the price, the count and the stock", facts(player.pk, world, pack), before
        )
    finally:
        purchase.random = __import__("random")

    bundle = make(world, "not in bulk", Kind.BUNDLE, TRIO)
    nothing_moves("a bundle asked for in bulk", 2, "one at a time", item=bundle)

    berries = make(world, "berry pack", prize=40)
    h.Player.objects.filter(pk=player.pk).update(money=130)
    player.refresh_from_db()
    result = attempt(purchase.buy_bulk, player, berries, 4)
    r.ok(
        "four berry packs with berries for three: refused",
        refused(result) and "to buy 4 of" in str(result),
        one_line(result),
    )
    r.check("no berries left the player", h.Player.objects.get(pk=player.pk).money, 130)
    cards = attempt(purchase.buy_bulk, player, berries, 3)
    r.ok("three are sold", isinstance(cards, list) and len(cards) == 3, one_line(cards))
    r.check("for three prices", h.Player.objects.get(pk=player.pk).money, 10)
    lines = list(
        BerryTransaction.objects.filter(player=player, reason=BerryTransaction.Reason.MERCHANT_BUY).values_list(
            "amount", "description"
        )
    )
    r.check("in one line of the ledger", lines, [(-120, f"Bought 3x {berries.name} from the merchant")])


def bulk_races(world: dict, players: list):
    def cards_of(group) -> int:
        return sum(h.BallInstance.all_objects.filter(player=p).count() for p in group)

    for player in players:
        fund(player.pk, world, 1_000)

    stock = make(world, "five left", stock=5)
    held = cards_of(players)
    outcomes = race([lambda p=p: attempt(purchase.buy_bulk, reread(p), stock, 2) for p in players])
    sold = [o for o in outcomes if isinstance(o, list)]
    r.check("four players asking two each of a stock of five: two sales", len(sold), 2)
    r.check("four cards made", cards_of(players) - held, 4)
    r.check("one left in stock, never under zero", MerchantItem.objects.get(pk=stock.pk).stock, 1)
    r.ok(
        "the two others are told how many are left",
        sum("Only 1 of" in str(o) for o in outcomes) == 2,
        [one_line(o) for o in outcomes if refused(o)],
    )
    r.check("four prices paid in all", sum(1_000 - wallet.balance(p.pk, world["pass"].pk) for p in players), 4 * PRICE)

    exact = make(world, "exactly enough", stock=6)
    outcomes = race([lambda p=p: attempt(purchase.buy_bulk, reread(p), exact, 3) for p in players[:2]])
    r.check(
        "two players asking three each of a stock of six: both served", sum(isinstance(o, list) for o in outcomes), 2
    )
    r.check("and the stock is at zero", MerchantItem.objects.get(pk=exact.pk).stock, 0)

    one = players[0]
    limited = make(world, "five per player", per_player_limit=5)
    fund(one.pk, world, 1_000)
    held = cards_of([one])
    outcomes = race([lambda: attempt(purchase.buy_bulk, reread(one), limited, 3) for _ in range(3)])
    r.check(
        "one player clicking three times for three, limit of five: one sale",
        sum(isinstance(o, list) for o in outcomes),
        1,
    )
    r.check("three cards, three against the limit", (cards_of([one]) - held, facts(one.pk, world, limited)[3]), (3, 3))
    r.check("one purchase paid", wallet.balance(one.pk, world["pass"].pk), 1_000 - 3 * PRICE)

    free_stock = make(world, "the balance decides")
    fund(one.pk, world, 3 * PRICE)
    held = cards_of([one])
    outcomes = race([lambda: attempt(purchase.buy_bulk, reread(one), free_stock, 2) for _ in range(3)])
    r.check("three clicks for two with the balance of three: one sale", sum(isinstance(o, list) for o in outcomes), 1)
    r.check(
        "two cards, one price of one left",
        (cards_of([one]) - held, wallet.balance(one.pk, world["pass"].pk)),
        (2, PRICE),
    )


# -- several boosts at once ---------------------------------------------------------------------------------


def bulk_boosts(world: dict, player):
    hour = make(world, "hour of boost", Kind.BOOST, stock=10)
    fund(player.pk, world, 1_000)
    running = ActiveBoost.objects.filter(kind=BoostKind.SPECIAL, special=world["boost special"])
    start = h.timezone.now()
    bought = attempt(purchase.buy_bulk, player, hour, 3)
    r.ok(
        "three boosts of one hour in one purchase are sold",
        isinstance(bought, list) and len(bought) == 3,
        one_line(bought),
    )
    r.check("they are one boost in force, not three", running.count(), 1)
    boost = running.get()
    minutes = (boost.ends_at - start).total_seconds() / 60
    r.ok("that runs for three hours", 179.5 < minutes < 180.5, f"{minutes:.1f} minutes")
    r.check(
        "three prices were paid, three taken out of the stock", facts(player.pk, world, hour)[::4], (1_000 - 150, 7)
    )
    r.check("the boost carries the name of the item", boost.label, hour.name)

    bought = attempt(purchase.buy_bulk, player, hour, 2)
    boost.refresh_from_db()
    minutes = (boost.ends_at - start).total_seconds() / 60
    r.check("two more go on the same boost", running.count(), 1)
    r.ok("and bring it to five hours", 299.5 < minutes < 300.5, f"{minutes:.1f} minutes")

    fund(player.pk, world, 2 * PRICE)
    before = (facts(player.pk, world, hour), boost.ends_at)
    result = attempt(purchase.buy_bulk, player, hour, 3)
    boost.refresh_from_db()
    r.ok("three with the balance of two: refused", refused(result) and "enough" in str(result), one_line(result))
    r.check("no time added, nothing paid, no stock taken", (facts(player.pk, world, hour), boost.ends_at), before)

    burst = make(world, "bursts", Kind.BOOST, boost=world["burst"])
    fund(player.pk, world, 1_000)
    bought = attempt(purchase.buy_bulk, player, burst, 2)
    rows = ActiveBoost.objects.filter(boost=world["burst"])
    r.check(
        "two bursts of spawns are two bursts, each with its own spawns",
        sorted(rows.values_list("spawns_left", flat=True)),
        [4, 4],
    )
    r.check("handed back one by one", len({b.pk for b in bought}), 2)


# -- what the players see: the shop, the modal ----------------------------------------------------------------


async def through_the_shop(w: h.World, world: dict):
    started = []

    async def start(view, **kwargs):
        started.append(view)

    real_buy, real_pages = BuyItemView.start, merchant_cog.Pages.start
    BuyItemView.start = merchant_cog.Pages.start = start
    try:
        await in_the_shop(w, world, started)
    finally:
        BuyItemView.start, merchant_cog.Pages.start = real_buy, real_pages


def heard(w: h.World, player, name: Event) -> list:
    return [context for owner, event, context, _ in w.events if owner == player.pk and event == str(name)]


async def in_the_shop(w: h.World, world: dict, started: list):
    cog = merchant_cog.Merchant(w.bot)
    amake = h.sync_to_async(make)
    afund = h.sync_to_async(fund)
    afacts = h.sync_to_async(facts)
    player = await w.player(20)
    user = w.user(20)

    def build_shop():
        shop = GlobalShop.objects.create(name=PREFIX + "shop", banner="none.png")
        items = {
            "bundle": make(world, "shop bundle", Kind.BUNDLE, TRIO, special=world["special"], stock=5),
            "card": make(world, "shop card", Kind.TREASURE, ball=world["balls"]["Dragon"], price_currency=30),
            "pack": make(world, "shop pack", stock=8, per_player_limit=6),
            "boost": make(world, "shop boost", Kind.BOOST),
        }
        shop.items.set(items.values())
        return shop, items

    shop, items = await h.sync_to_async(build_shop)()
    bundle, card, pack, boost = items["bundle"], items["card"], items["pack"], items["boost"]
    names = ", ".join(PREFIX + name for name in TRIO)

    r.section("the shop window and the buy menu")
    await merchant_cog.Merchant.global_shop.callback(cog, h.FakeInteraction(w, user), shop)
    entries = dict(started.pop().source.entries)
    r.check(
        "treasure, bundle, pack, boost: the order of the shelves",
        list(entries),
        [x.name for x in (card, bundle, pack, boost)],
    )
    r.ok("the bundle names what is inside", f"All of: {names}" in entries[bundle.name], one_line(entries[bundle.name]))
    r.ok("and the special every card wears", f"each one {world['special'].name}" in entries[bundle.name])
    r.ok(
        "with its one price and its stock",
        "255 ❄️ Testflakes" in entries[bundle.name] and "5 left" in entries[bundle.name],
    )

    async def open_menu():
        await merchant_cog.Merchant.global_buy.callback(cog, h.FakeInteraction(w, user), shop)
        menu = started.pop()
        await menu._get_kwargs_from_page(await menu.source.get_page(0))
        return menu

    menu = await open_menu()
    line = next(option for option in menu.buy_item_select.options if option.value == str(bundle.pk))
    r.ok("the line of the menu names them too", names in line.description, line.description)

    async def pick(item) -> h.FakeInteraction:
        # the callback itself: a menu of pages checks who clicks against the Discord user, which is not under test
        menu.buy_item_select._values = [str(item.pk)]
        interaction = h.FakeInteraction(w, user)
        await menu.buy_item_select.callback(interaction)
        return interaction

    r.section("a bundle bought from the menu")
    await afund(player.pk, world, 1_000)
    w.events.clear()
    answer = await pick(bundle)
    r.ok("no modal: a bundle is bought one at a time", answer.modal is None)
    mine = h.BallInstance.all_objects.filter(player=player)
    r.check("the three cards are there", await mine.acount(), 3)
    text = answer.first
    r.ok(
        "the answer names the bundle and the price",
        f"You've bought {bundle.name} for **255 ❄️ Testflakes!**" in text,
        one_line(text),
    )
    r.ok("it names each treasure inside", all(PREFIX + name in text for name in TRIO))
    r.ok("and the special they wear", f"Every one wears **{world['special'].name}**" in text)
    r.ok("and what is left in stock", text.endswith("4 left"))
    merchant, event_shop = heard(w, player, Event.MERCHANT_BUY), heard(w, player, Event.EVENT_SHOP_BUY)
    r.check("it is announced as one purchase", (len(merchant), len(event_shop)), (1, 1))
    r.check("that carries the three cards", (len(merchant[0].instances), event_shop[0].tokens), (3, BUNDLE_PRICE))

    answer = await pick(card)
    r.ok("a treasure is still bought at once, with no modal", answer.modal is None and "You've bought" in answer.first)
    r.check("one more card", await mine.acount(), 4)

    r.section("a pack asks how many")
    await afund(player.pk, world, 420)
    before = await afacts(player.pk, world, pack)
    answer = await pick(pack)
    modal = answer.modal
    r.ok("picking a pack opens a modal", isinstance(modal, QuantityModal))
    r.check("and buys nothing yet", await afacts(player.pk, world, pack), before)
    r.ok(
        "the modal shows the balance in the currency of the item",
        "**Your balance:** 420 ❄️ Testflakes" in modal.summary,
        one_line(modal.summary),
    )
    r.ok("and the price of one", "**Price of one:** 50 ❄️ Testflakes" in modal.summary)
    r.ok(
        "and each bound, with the most that can be bought",
        "**You can buy up to 6**" in modal.summary
        and "8 left in stock" in modal.summary
        and "you may still buy 6" in modal.summary
        and "your balance pays for 8" in modal.summary,
    )
    payload = modal.to_dict()
    kinds = [component["type"] for component in payload["components"]]
    r.check("Discord gets a text and one labelled input", kinds, [10, 18])
    r.ok("titled with the item", payload["title"] == f"Buy {pack.name}"[:45], payload["title"])

    async def submit(modal, typed: str) -> h.FakeInteraction:
        modal.quantity._value = typed
        interaction = h.FakeInteraction(w, user)
        await modal.on_submit(interaction)
        return interaction

    for typed in ("abc", "0", "-2", "1.5", ""):
        answer = await submit(modal, typed)
        r.ok(f"typing {typed!r} is refused", "not a quantity" in answer.first, one_line(answer.first))
    r.check("and none of that bought anything", await afacts(player.pk, world, pack), before)

    answer = await submit(modal, "7")
    r.ok(
        "seven, past the limit of six, is refused by name",
        "You can only buy 6 more" in answer.first,
        one_line(answer.first),
    )
    r.check("nothing charged", await afacts(player.pk, world, pack), before)

    w.events.clear()
    answer = await submit(modal, " 3 ")
    text = answer.first
    r.ok("three are bought", f"You've bought 3× {pack.name} for **150 ❄️ Testflakes!**" in text, one_line(text))
    r.ok("the answer gives the price of one", "50 ❄️ Testflakes each" in text)
    r.ok("and lists the three cards with their bonuses", text.count("· ATK ") == 3 and text.count("· HP ") == 3)
    r.ok("and the stock left", text.endswith("5 left"))
    r.check(
        "three prices, one line, three cards, three against the limit, three out of the stock",
        tuple(b - a for a, b in zip(before, await afacts(player.pk, world, pack))),
        (-150, 1, 3, 3, -3),
    )
    merchant, event_shop = heard(w, player, Event.MERCHANT_BUY), heard(w, player, Event.EVENT_SHOP_BUY)
    r.check("each pack is announced as a purchase of its own", (len(merchant), len(event_shop)), (3, 3))
    r.check("with one card and the price of one", [(len(c.instances), c.tokens) for c in event_shop], [(1, PRICE)] * 3)

    answer = await pick(pack)
    r.ok(
        "the next modal counts what is left",
        "**You can buy up to 3**" in answer.modal.summary,
        one_line(answer.modal.summary),
    )
    before = await afacts(player.pk, world, pack)
    await MerchantItem.objects.filter(pk=pack.pk).aupdate(stock=1)
    late = await submit(answer.modal, "2")
    r.ok("stock that left while the modal was open: refused by name", "Only 1 of" in late.first, one_line(late.first))
    r.check("nothing charged", (await afacts(player.pk, world, pack))[:4], before[:4])

    r.section("a happy hour")
    await MerchantItem.objects.filter(pk=pack.pk).aupdate(stock=8, per_player_limit=None)
    shop.happy_hour_minutes, shop.happy_hour_discount_percent, shop.announced_at = 60, 20, h.timezone.now()
    await shop.asave()
    await afund(player.pk, world, 200)
    menu = await open_menu()
    answer = await pick(pack)
    modal = answer.modal
    r.ok(
        "the modal shows the reduced price",
        "**Price of one:** 40 ❄️ Testflakes (happy hour, 20% off)" in modal.summary,
        one_line(modal.summary),
    )
    r.ok("and what the balance pays for at that price", "your balance pays for 5" in modal.summary)
    answer = await submit(modal, "5")
    r.ok(
        "five at the reduced price",
        "for **200 ❄️ Testflakes!**" in answer.first and "20% off, down from 50 ❄️ Testflakes each" in answer.first,
        one_line(answer.first),
    )
    r.check("empty the wallet exactly", await h.sync_to_async(wallet.balance)(player.pk, world["pass"].pk), 0)

    await afund(player.pk, world, 200)
    answer = await pick(pack)
    shop.announced_at = h.timezone.now() - timedelta(hours=2)
    before = await afacts(player.pk, world, pack)
    late = await submit(answer.modal, "2")
    r.ok(
        "a happy hour that ended while the modal was open: nothing is bought",
        "happy hour ended" in late.first,
        one_line(late.first),
    )
    r.check("and nothing charged at a price never shown", await afacts(player.pk, world, pack), before)

    r.section("nothing to buy")
    await afund(player.pk, world, PRICE - 1)
    answer = await pick(pack)
    r.ok("a balance under the price of one: no modal", answer.modal is None)
    r.ok(
        "but the reason, with the price and the balance",
        "one costs 50 ❄️ Testflakes and you hold 49 ❄️ Testflakes" in answer.first,
        one_line(answer.first),
    )
    await afund(player.pk, world, 500)
    await MerchantItem.objects.filter(pk=pack.pk).aupdate(per_player_limit=3)
    answer = await pick(pack)
    r.ok(
        "a limit already reached: no modal, and the reason",
        answer.modal is None and "already bought" in answer.first,
        one_line(answer.first),
    )

    r.section("a boost asks how many")
    answer = await pick(boost)
    modal = answer.modal
    r.ok(
        "picking a boost opens the same modal",
        isinstance(modal, QuantityModal) and "**Price of one:** 50" in modal.summary,
    )
    w.events.clear()
    in_force = ActiveBoost.objects.filter(kind=BoostKind.SPECIAL, special=world["boost special"])
    ends_before = (await in_force.alatest("pk")).ends_at
    answer = await submit(modal, "2")
    text = answer.first
    r.ok("two are bought", f"You've bought 2× {boost.name} for **100 ❄️ Testflakes!**" in text, one_line(text))
    r.ok("the answer says each added its time", "Each of the 2 added its own time" in text)
    running = await in_force.alatest("pk")
    r.check("the boost already running got two hours more", running.ends_at - ends_before, timedelta(hours=2))
    r.check(
        "two purchases announced, with no card",
        [len(c.instances) for c in heard(w, player, Event.MERCHANT_BUY)],
        [0, 0],
    )

    r.section("the rotation shop")
    berry_pack = await amake(world, "rotation pack", prize=40, stock=4)
    rotation_card = await amake(world, "rotation bundle", Kind.BUNDLE, ("Ace", "Sabo"), prize=90)

    def stock_rotation():
        instance, _ = MerchantInstance.objects.get_or_create(
            player=player, defaults={"rotation_ends_at": h.timezone.now() + timedelta(days=1)}
        )
        instance.items.set([berry_pack, rotation_card])

    await h.sync_to_async(stock_rotation)()
    await h.Player.objects.filter(pk=player.pk).aupdate(money=100)
    answer = h.FakeInteraction(w, user)
    await merchant_cog.Merchant.buy.callback(cog, answer, berry_pack.pk)
    modal = answer.modal
    r.ok("/merchant rotation buy on a pack opens the modal", isinstance(modal, QuantityModal))
    r.ok(
        "with the balance in berries and the price of one",
        "**Your balance:** 100" in modal.summary and "**Price of one:** 40" in modal.summary,
        one_line(modal.summary),
    )
    r.ok("bounded by the balance", "**You can buy up to 2**" in modal.summary)
    late = await submit(modal, "3")
    r.ok("three with berries for two: refused by name", "to buy 3 of" in late.first, one_line(late.first))
    r.check("no berries taken", (await h.Player.objects.aget(pk=player.pk)).money, 100)
    held = await mine.acount()
    answer = await submit(modal, "2")
    r.ok("two are bought", f"You've bought 2× {berry_pack.name}" in answer.first, one_line(answer.first))
    r.check(
        "for 80 berries, two cards",
        ((await h.Player.objects.aget(pk=player.pk)).money, await mine.acount() - held),
        (20, 2),
    )
    r.check(
        "two berry purchases announced at the price of one",
        [c.price for c in heard(w, player, Event.MERCHANT_BUY)][-2:],
        [40, 40],
    )

    await h.Player.objects.filter(pk=player.pk).aupdate(money=100)
    held = await mine.acount()
    answer = h.FakeInteraction(w, user)
    await merchant_cog.Merchant.buy.callback(cog, answer, rotation_card.pk)
    r.ok(
        "a bundle in the rotation is bought at once, no modal",
        answer.modal is None and "Inside, 2 treasures" in answer.first,
        one_line(answer.first),
    )
    r.check(
        "two cards for its one price",
        (await mine.acount() - held, (await h.Player.objects.aget(pk=player.pk)).money),
        (2, 10),
    )

    await merchant_cog.Merchant.rotation_shop.callback(cog, h.FakeInteraction(w, user))
    entries = dict(started.pop().source.entries)
    r.ok(
        "the rotation window names what the bundle holds",
        f"All of: {PREFIX}Ace, {PREFIX}Sabo" in entries[rotation_card.name],
        one_line(entries[rotation_card.name]),
    )


async def main(w: h.World):
    await h.sync_to_async(wipe_rows)()
    try:
        world = await h.sync_to_async(build)()
        players = [await w.player(n) for n in range(1, 10)]
        steps = [
            ("what the panel accepts for a bundle", panel_rules, (world,)),
            ("the page of the panel", panel_form, (world,)),
            ("buying a bundle", bundle_sale, (world, players[0], players[1])),
            ("the last bundle, four players at once", bundle_race, (world, players[2:6])),
            ("several packs in one purchase", bulk_packs, (world, players[6])),
            ("several packs, at the same instant", bulk_races, (world, players[2:6])),
            ("several boosts in one purchase", bulk_boosts, (world, players[7])),
        ]
        for title, step, arguments in steps:
            await r.scenario(title, h.sync_to_async(step), *arguments)
        await r.scenario("through the shop", through_the_shop, w, world)
    finally:
        # the cards go first: they point at the treasures and the specials removed next
        await h.sync_to_async(h.wipe)(BLOCK)
        await h.sync_to_async(wipe_rows)()
        for pk in [pk for pk, ball in h.bd.balls.items() if ball.country.startswith(PREFIX)]:
            del h.bd.balls[pk]
        for pk in [pk for pk, special in h.bd.specials.items() if special.name.startswith(PREFIX)]:
            del h.bd.specials[pk]


h.run(BLOCK, main)
r.finish()
