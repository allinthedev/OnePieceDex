"""
The random pack of the merchant: one treasure drawn in a rarity range, guaranteed to wear a special.

The rule under test: an item of kind "pack" hands out one treasure that is enabled, tradeable, above rarity 0
and inside its two inclusive bounds (an empty bound leaves that side open), always wearing the item's special,
weighted by rarity like a spawn. The price, the limit per player, the stock and the card are one transaction:
a pack that cannot be sold leaves nothing behind, and two clicks at once are two sales only when two can be
paid for. A sale is announced like every other purchase of the merchant, with the card.

The treasures the scenarios draw from are created for the run in two bands no real treasure sits in (above
9000, and under 1), with a pass, a special and the items; all of it carries the mark of this file and is removed
at the end, with the players. What a range should hold is worked out here from every row of the dex, not asked
of the code under test. The last scenario reads the four packs `scripts/setup_christmas_2026.py` adds to the
Christmas shop: it writes nothing to them, and fails with a line saying so when the script was never run on
this database.
"""

import sys
import threading
from datetime import timedelta

sys.path.insert(0, "/work/battle_tests")

import harness as h  # noqa: E402
from currency_app.models import BerryTransaction  # noqa: E402
from django.contrib import admin  # noqa: E402
from django.core.exceptions import ValidationError  # noqa: E402
from django.db import connection  # noqa: E402
from eventpass_app import wallet  # noqa: E402
from eventpass_app.models import EventPass, PassWalletEntry  # noqa: E402
from merchant_app.models import GlobalShop, MerchantItem, MerchantPurchase  # noqa: E402
from merchant_ext.package import purchase  # noqa: E402
from merchant_ext.package.cog import Merchant  # noqa: E402

from ballsdex.core.game_events import Event  # noqa: E402
from bd_models.models import Ball, Regime, Special  # noqa: E402
from settings.models import settings  # noqa: E402

BLOCK = 40
r = h.Report("t40_shop_packs")
PREFIX = "ZZT40 "
GUILD = h.GUILD_ID
PRICE = 50
# the band the test treasures live in: far above the commonest treasure of any dex
HIGH = 9000.0
# (name, rarity, enabled, tradeable)
TREASURES = [
    ("a", HIGH + 1, True, True),
    ("b", HIGH + 2, True, True),
    ("c", HIGH + 3, True, True),
    ("d", HIGH + 4, True, True),
    ("e", HIGH + 5, True, True),
    # the two that sit in the middle of the band and must never come out
    ("retired", HIGH + 3, False, True),
    ("bound", HIGH + 3, True, False),
    # under every real treasure, to open the range downwards and to weigh a draw: twice the rarity, twice as often
    ("rare", 0.25, True, True),
    ("less rare", 0.5, True, True),
    ("unobtainable", 0.0, True, True),
]
# what the setup script is expected to have put in the Christmas shop: name, minimum, maximum, price, limit
CHRISTMAS = [
    ("Stocking pack 🧦 (rarity 200 and above)", 200, None, 40, 10),
    ("Sleigh pack 🛷 (rarity 75 to 199)", 75, 199, 70, 10),
    ("Reindeer pack 🦌 (rarity 35 to 74)", 35, 74, 200, 5),
    ("Star pack ⭐ (rarity 2 to 34)", 2, 34, 600, 3),
]

if "pack_min_rarity" not in [
    column.name for column in connection.introspection.get_table_description(connection.cursor(), "merchantitem")
]:
    print("  FAIL  the scratch database has no pack columns: migrate merchant_app first (0010)")
    sys.exit(1)


# -- the rows the scenarios need ----------------------------------------------------------------------------


def wipe_rows():
    """Everything this file creates outside its players, leftovers of an interrupted run included."""
    MerchantItem.objects.filter(name__startswith=PREFIX).delete()
    h.BallInstance.all_objects.filter(ball__country__startswith=PREFIX).delete()
    Ball.objects.filter(country__startswith=PREFIX).delete()
    Special.objects.filter(name__startswith=PREFIX).delete()
    EventPass.objects.filter(name__startswith=PREFIX).delete()


def build() -> dict:
    regime = Regime.objects.first()
    world: dict = {"balls": {}}
    for name, rarity, enabled, tradeable in TREASURES:
        ball = Ball.objects.create(
            country=PREFIX + name,
            health=100,
            attack=100,
            rarity=rarity,
            emoji_id=0,
            wild_card="zzt40.png",
            collection_card="zzt40.png",
            credits="t40",
            capacity_name="",
            capacity_description="",
            enabled=enabled,
            tradeable=tradeable,
            regime=regime,
        )
        world["balls"][name] = ball.pk
        # the bot holds every treasure in memory; a card of one it never loaded cannot be described
        h.bd.balls[ball.pk] = ball
    special = Special.objects.create(name=PREFIX + "Special", rarity=0, hidden=True)
    h.bd.specials[special.pk] = special
    world["special"] = special
    now = h.timezone.now()
    world["pass"] = EventPass.objects.create(
        name=PREFIX + "pass",
        status=EventPass.Status.DRAFT,
        starts_at=now,
        ends_at=now + timedelta(days=1),
        currency_name="Testflakes",
        currency_emoji="❄️",
    )
    return world


def make_pack(world: dict, name: str, low, high, **fields) -> MerchantItem:
    """A pack as the panel saves it: through `full_clean`, priced in the test pass's currency unless told."""
    values = {
        "kind": MerchantItem.Kind.PACK,
        "special": world["special"],
        "pack_min_rarity": low,
        "pack_max_rarity": high,
        "rarity": 0,
        "event_pass": world["pass"],
        "price_currency": PRICE,
    }
    values.update(fields)
    item = MerchantItem(name=PREFIX + name, **values)
    item.full_clean()
    item.save()
    return item


def refused_by_panel(world: dict, **fields) -> list[str]:
    """The fields the panel refuses an item on, without saving it."""
    values = {
        "name": PREFIX + "never saved",
        "kind": MerchantItem.Kind.PACK,
        "special": world["special"],
        "rarity": 0,
        "event_pass": world["pass"],
        "price_currency": PRICE,
    }
    values.update(fields)
    try:
        MerchantItem(**values).full_clean()
    except ValidationError as error:
        return sorted(error.message_dict)
    return []


def expected(low, high) -> set[int]:
    """What a range should hold, worked out from every row of the dex rather than asked of the model."""
    return {
        ball.pk
        for ball in Ball.objects.all()
        if ball.enabled
        and ball.tradeable
        and ball.rarity > 0
        and (low is None or ball.rarity >= low)
        and (high is None or ball.rarity <= high)
    }


def fund(player_id: int, world: dict, amount: int) -> None:
    """Set the wallet of the test pass to exactly `amount`."""
    held = wallet.balance(player_id, world["pass"].pk)
    if amount != held:
        wallet.adjust(player_id, world["pass"].pk, amount - held, description="t40")


def facts(player_id: int, world: dict, item: MerchantItem) -> tuple:
    """What a purchase moves: the wallet, its ledger, the cards held, the count against the limit, the stock."""
    bought = MerchantPurchase.objects.filter(player_id=player_id, item=item).values_list("count", flat=True).first()
    return (
        wallet.balance(player_id, world["pass"].pk),
        PassWalletEntry.objects.filter(wallet__player_id=player_id, reason=PassWalletEntry.Reason.SHOP).count(),
        h.BallInstance.all_objects.filter(player_id=player_id).count(),
        bought or 0,
        MerchantItem.objects.values_list("stock", flat=True).get(pk=item.pk),
    )


def attempt(player, item: MerchantItem, **options):
    """The card, or the reason the pack was refused."""
    try:
        return purchase.buy_pack(None, player, item, server_id=GUILD, **options)
    except purchase.PurchaseError as refused:
        return refused


def one_line(message) -> str:
    """A message of several lines as one, so that it fits on the line of its test."""
    return str(message).replace("\n", " / ")


def outcome(result) -> str:
    if isinstance(result, h.BallInstance):
        return "sold"
    text = str(result)
    for word in ("enough", "sold out", "already bought", "is empty", "no special"):
        if word in text:
            return word
    return repr(result)


def draw(player, item: MerchantItem, times: int) -> list:
    return [attempt(player, item) for _ in range(times)]


def race(buyers: list, item: MerchantItem) -> list:
    """One purchase per buyer, each on a database connection of its own, let go at the same instant."""
    gate = threading.Barrier(len(buyers))
    outcomes: list = []

    def click(player):
        try:
            gate.wait(timeout=10)
            outcomes.append(attempt(player, item))
        except Exception as error:
            outcomes.append(error)
        finally:
            connection.close()

    threads = [threading.Thread(target=click, args=(player,)) for player in buyers]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    return outcomes


def reread(player):
    """The same player read again: each click of a race comes with its own copy, as each interaction does."""
    return h.Player.objects.get(pk=player.pk)


# -- what comes out -----------------------------------------------------------------------------------------


def ranges(world: dict, player):
    balls = world["balls"]
    fund(player.pk, world, 1_000_000)

    both = make_pack(world, "both bounds", HIGH + 2, HIGH + 4)
    wanted = {balls["b"], balls["c"], balls["d"]}
    r.check(
        "9002 to 9004 holds the three treasures on and between the bounds",
        set(both.pack_pool().values_list("pk", flat=True)),
        wanted,
    )
    r.check("worked out from the whole dex, the same three", expected(HIGH + 2, HIGH + 4), wanted)
    cards = draw(player, both, 150)
    r.check("150 packs bought, 150 cards", [outcome(card) for card in cards].count("sold"), 150)
    r.check("both bounds come out, and the one between them", {card.ball_id for card in cards}, wanted)
    r.ok(
        "the retired treasure and the untradeable one of the same rarity never did",
        not {card.ball_id for card in cards} & {balls["retired"], balls["bound"]},
    )
    r.check("every card wears the special of the item", {card.special_id for card in cards}, {world["special"].pk})
    r.ok(
        "attack and health bonuses stay within the bounds of the settings",
        all(
            abs(card.attack_bonus) <= settings.max_attack_bonus and abs(card.health_bonus) <= settings.max_health_bonus
            for card in cards
        ),
        f"±{settings.max_attack_bonus} / ±{settings.max_health_bonus}",
    )
    r.ok("the bonuses are rolled, not fixed", len({(card.attack_bonus, card.health_bonus) for card in cards}) > 1)
    stored = h.BallInstance.objects.get(pk=cards[0].pk)
    r.check(
        "the card is the player's, tradeable, dated and tied to the server it was bought on",
        (stored.player_id, stored.tradeable, stored.is_tradeable, stored.catch_date is not None, stored.server_id),
        (player.pk, True, True, True, GUILD),
    )
    r.check("150 packs charged, not one more", wallet.balance(player.pk, world["pass"].pk), 1_000_000 - 150 * PRICE)

    single = make_pack(world, "one rarity", HIGH + 5, HIGH + 5)
    r.check(
        "a range of one rarity holds that treasure", {card.ball_id for card in draw(player, single, 5)}, {balls["e"]}
    )

    upwards = make_pack(world, "no maximum", HIGH + 4, None)
    r.check("no maximum: everything from the minimum up", expected(HIGH + 4, None), {balls["d"], balls["e"]})
    r.check(
        "and that is what comes out", {card.ball_id for card in draw(player, upwards, 60)}, {balls["d"], balls["e"]}
    )

    downwards = make_pack(world, "no minimum", None, 0.5)
    low = {balls["rare"], balls["less rare"]}
    r.check("no minimum: everything up to the maximum, rarity 0 left out", expected(None, 0.5), low)
    cards = draw(player, downwards, 300)
    drawn = [card.ball_id for card in cards]
    r.check("that is what comes out, and never the treasure at rarity 0", set(drawn), low)
    r.ok(
        "the commoner of the two comes out more often, as it would spawn",
        drawn.count(balls["less rare"]) > drawn.count(balls["rare"]),
        f"{drawn.count(balls['less rare'])} at 0.5 against {drawn.count(balls['rare'])} at 0.25",
    )

    anything = make_pack(world, "no bound at all", None, None)
    whole = expected(None, None)
    r.check(
        "no bound at all: every treasure that is enabled, tradeable and above 0",
        anything.pack_pool().count(),
        len(whole),
    )
    r.ok("which is not the whole dex", len(whole) < Ball.objects.count(), f"{len(whole)} of {Ball.objects.count()}")
    r.ok("a pack with no bound sells", outcome(attempt(player, anything)) == "sold")


def panel_rules(world: dict):
    r.check(
        "a pack with a special and a range is accepted",
        refused_by_panel(world, pack_min_rarity=2, pack_max_rarity=34),
        [],
    )
    r.check("a pack with no bound is accepted", refused_by_panel(world), [])
    r.check("a pack without a special is refused", refused_by_panel(world, special=None), ["special"])
    r.check("a pack naming a treasure is refused", refused_by_panel(world, ball_id=world["balls"]["a"]), ["ball"])
    r.check(
        "a minimum above the maximum is refused",
        refused_by_panel(world, pack_min_rarity=199, pack_max_rarity=75),
        ["pack_max_rarity"],
    )
    r.check(
        "a range on an item that sells a treasure is refused",
        refused_by_panel(world, kind=MerchantItem.Kind.TREASURE, ball_id=world["balls"]["a"], pack_min_rarity=2),
        ["pack_min_rarity"],
    )
    r.check(
        "a treasure item without a range is accepted as before",
        refused_by_panel(world, kind=MerchantItem.Kind.TREASURE, ball_id=world["balls"]["a"], special=None),
        [],
    )
    r.check("a pack priced both ways is refused like any item", refused_by_panel(world, prize=100), ["price_currency"])


# -- what is refused, and what it costs ---------------------------------------------------------------------


def refusals(world: dict, player):
    fund(player.pk, world, 500)
    empty = make_pack(world, "empty range", HIGH + 6, HIGH + 7, stock=5, per_player_limit=2)
    r.check("nothing sits between 9006 and 9007", expected(HIGH + 6, HIGH + 7), set())
    before = facts(player.pk, world, empty)
    refused = attempt(player, empty)
    r.check("an empty range is refused", outcome(refused), "is empty")
    r.ok("the player is told nothing was taken", "Nothing was taken" in str(refused), str(refused))
    r.check("wallet, ledger, cards, limit and stock are as they were", facts(player.pk, world, empty), before)

    only_retired = make_pack(world, "retired only", HIGH + 3, HIGH + 3)
    # the range holds three treasures: c, the retired one and the untradeable one
    Ball.objects.filter(pk=world["balls"]["c"]).update(enabled=False)
    try:
        r.check(
            "a range left with a retired and an untradeable treasure is empty too",
            outcome(attempt(player, only_retired)),
            "is empty",
        )
    finally:
        Ball.objects.filter(pk=world["balls"]["c"]).update(enabled=True)
    r.check("it sells again once a treasure of the range is enabled", outcome(attempt(player, only_retired)), "sold")
    fund(player.pk, world, 500)

    orphan = make_pack(world, "special deleted", HIGH + 1, HIGH + 5)
    MerchantItem.objects.filter(pk=orphan.pk).update(special=None)
    orphan.refresh_from_db()
    before = facts(player.pk, world, orphan)
    r.check("a pack whose special is gone is refused", outcome(attempt(player, orphan)), "no special")
    r.check("and charges nothing", facts(player.pk, world, orphan), before)

    dear = make_pack(world, "too dear", HIGH + 1, HIGH + 5, price_currency=501, stock=5, per_player_limit=2)
    before = facts(player.pk, world, dear)
    refused = attempt(player, dear)
    r.check("501 asked of a wallet of 500: refused", outcome(refused), "enough")
    r.ok("the player is told what they hold", "500 ❄️ Testflakes" in str(refused), one_line(refused))
    r.check(
        "nothing moved: the limit and the stock were given back with the rest", facts(player.pk, world, dear), before
    )
    MerchantItem.objects.filter(pk=dear.pk).update(price_currency=500)
    dear.refresh_from_db()
    r.check("at 500 it sells", outcome(attempt(player, dear)), "sold")
    r.check(
        "and empties the wallet, with one line, one card, one of two bought, four left",
        facts(player.pk, world, dear),
        (0, before[1] + 1, before[2] + 1, 1, 4),
    )
    line = PassWalletEntry.objects.filter(wallet__player_id=player.pk).order_by("-pk").first()
    r.check(
        "the wallet line says what was bought",
        (line.amount, line.reason, line.description, line.balance_after),
        (-500, "shop", f"Bought {dear.name} from the merchant", 0),
    )


def berries(world: dict, player):
    """The same item priced in berries, since a merchant item carries either price."""
    pack = make_pack(world, "for berries", HIGH + 1, HIGH + 5, event_pass=None, price_currency=None, prize=1_000)
    h.Player.objects.filter(pk=player.pk).update(money=999)
    player.refresh_from_db()
    rows = BerryTransaction.objects.filter(player=player).count()
    refused = attempt(player, pack)
    r.check("1,000 berries asked of 999: refused", outcome(refused), "enough")
    r.check(
        "no berry moved and no card was made",
        (h.Player.objects.get(pk=player.pk).money, BerryTransaction.objects.filter(player=player).count()),
        (999, rows),
    )
    h.Player.objects.filter(pk=player.pk).update(money=2_500)
    player.refresh_from_db()
    r.check("with 2,500 it sells", outcome(attempt(player, pack)), "sold")
    r.check("half off in a happy hour sells too", outcome(attempt(player, pack, discount_percent=50)), "sold")
    lines = list(
        BerryTransaction.objects.filter(player=player)
        .order_by("-pk")
        .values_list("amount", "reason", "description")[:2]
    )
    r.check(
        "the ledger holds both, the discount named",
        lines,
        [
            (-500, "merchant_buy", f"Bought {pack.name} from the merchant (50% off)"),
            (-1_000, "merchant_buy", f"Bought {pack.name} from the merchant"),
        ],
    )
    r.check("1,500 berries left the player in all", h.Player.objects.get(pk=player.pk).money, 1_000)


def limits(world: dict, first, second):
    fund(first.pk, world, 1_000)
    fund(second.pk, world, 1_000)
    twice = make_pack(world, "two per player", HIGH + 1, HIGH + 5, per_player_limit=2)
    r.check(
        "limit of 2: two sell, the third is refused",
        [outcome(result) for result in draw(first, twice, 3)],
        ["sold", "sold", "already bought"],
    )
    r.check("charged twice, counted twice", facts(first.pk, world, twice)[::3], (1_000 - 2 * PRICE, 2))
    r.check("the limit is each player's own", outcome(attempt(second, twice)), "sold")

    last = make_pack(world, "one in stock", HIGH + 1, HIGH + 5, stock=1)
    before = facts(second.pk, world, last)
    r.check("stock of 1: the first buyer gets it", outcome(attempt(first, last)), "sold")
    last.refresh_from_db()
    r.check("the second is told it is sold out", outcome(attempt(second, last)), "sold out")
    r.check("and pays nothing", facts(second.pk, world, last), (*before[:4], 0))


def together(world: dict, players: list):
    solo = players[0]
    pack = make_pack(world, "raced", HIGH + 1, HIGH + 5)

    fund(solo.pk, world, PRICE)
    held = h.BallInstance.all_objects.filter(player=solo).count()
    outcomes = race([reread(solo), reread(solo)], pack)
    r.check("two clicks with enough for one: one sale, one refusal", sorted(map(outcome, outcomes)), ["enough", "sold"])
    r.check(
        "one card, and the wallet at zero rather than below",
        (h.BallInstance.all_objects.filter(player=solo).count() - held, wallet.balance(solo.pk, world["pass"].pk)),
        (1, 0),
    )

    fund(solo.pk, world, 2 * PRICE)
    outcomes = race([reread(solo), reread(solo)], pack)
    r.check("two clicks with enough for two: two sales", sorted(map(outcome, outcomes)), ["sold", "sold"])
    r.check("both paid for", wallet.balance(solo.pk, world["pass"].pk), 0)

    fund(solo.pk, world, 2 * PRICE + PRICE - 1)
    held = h.BallInstance.all_objects.filter(player=solo).count()
    outcomes = race([reread(solo) for _ in range(6)], pack)
    r.check("six clicks with enough for two and a bit: two sales", sorted(map(outcome, outcomes)).count("sold"), 2)
    r.check(
        "two cards, and what could not buy a third is still there",
        (h.BallInstance.all_objects.filter(player=solo).count() - held, wallet.balance(solo.pk, world["pass"].pk)),
        (2, PRICE - 1),
    )

    capped = make_pack(world, "raced, one each", HIGH + 1, HIGH + 5, per_player_limit=1)
    fund(solo.pk, world, 10 * PRICE)
    outcomes = race([reread(solo) for _ in range(4)], capped)
    r.check(
        "four clicks on a pack limited to one: one sale",
        sorted(map(outcome, outcomes)),
        ["already bought"] * 3 + ["sold"],
    )
    r.check("charged once", wallet.balance(solo.pk, world["pass"].pk), 9 * PRICE)

    scarce = make_pack(world, "raced, two in stock", HIGH + 1, HIGH + 5, stock=2)
    for player in players:
        fund(player.pk, world, 10 * PRICE)
    outcomes = race(list(players), scarce)
    r.check(
        f"{len(players)} players on a stock of 2: two sales",
        sorted(map(outcome, outcomes)),
        ["sold", "sold"] + ["sold out"] * (len(players) - 2),
    )
    r.check(
        "the stock is at zero and only the two buyers paid",
        (
            MerchantItem.objects.values_list("stock", flat=True).get(pk=scarce.pk),
            sorted(wallet.balance(player.pk, world["pass"].pk) for player in players),
        ),
        (0, [9 * PRICE] * 2 + [10 * PRICE] * (len(players) - 2)),
    )


# -- what the rest of the bot hears, and what the player reads -------------------------------------------------


async def announced(w: h.World, world: dict):
    player = await w.player(20)
    await h.sync_to_async(fund)(player.pk, world, 1_000)
    pack = await h.sync_to_async(make_pack)(world, "announced", HIGH + 1, HIGH + 5, stock=3)
    pack = await MerchantItem.objects.select_related("event_pass", "special").aget(pk=pack.pk)

    def heard(name: Event) -> list:
        return [context for owner, event, context, _ in w.events if owner == player.pk and event == str(name)]

    w.events.clear()
    card = await purchase.buy_item(w.bot, player, pack, server_id=GUILD)
    r.ok("the real entry point of the shop hands back the card", isinstance(card, h.BallInstance) and card.pk)
    merchant, event_shop = heard(Event.MERCHANT_BUY), heard(Event.EVENT_SHOP_BUY)
    r.check("one merchant purchase and one event shop purchase are announced", (len(merchant), len(event_shop)), (1, 1))
    r.check(
        "the merchant purchase carries the card and the item, and no berries since none moved",
        ([i.pk for i in merchant[0].instances], merchant[0].merchant_item_id, merchant[0].price, merchant[0].amount),
        ([card.pk], pack.pk, 0, 0),
    )
    r.check(
        "the event shop purchase carries the card, the item and what was paid",
        ([i.pk for i in event_shop[0].instances], event_shop[0].merchant_item_id, event_shop[0].tokens),
        ([card.pk], pack.pk, PRICE),
    )
    r.check("the card of the event is the special one", merchant[0].instances[0].special_id, world["special"].pk)
    r.check("the stock the shop shows went down with the sale", pack.stock, 2)

    text = await purchase.purchase_message(w.bot, pack, card)
    ball = h.bd.balls[card.ball_id]
    r.ok(
        "the answer names the pack and the price",
        f"You've bought {pack.name} for **{PRICE} ❄️ Testflakes!**" in text,
        one_line(text),
    )
    r.ok("it names the treasure that came out", ball.country in text and f"#{card.pk:0X}" in text)
    r.ok("it names the special", f"wearing **{world['special'].name}**" in text)
    r.ok("it gives both bonuses", f"ATK {card.attack_bonus:+d}%" in text and f"HP {card.health_bonus:+d}%" in text)
    r.ok("and what is left in stock", text.endswith("2 left"))

    listed = Merchant(w.bot)._price_text(pack)
    r.ok(
        "the shop's list says what a pack is under its price",
        f"-# One random treasure, rarity 9001 to 9005, always {world['special'].name}" in listed,
        one_line(listed),
    )

    w.events.clear()
    card = await purchase.buy_item(w.bot, player, pack, server_id=GUILD, discount_percent=50)
    r.check(
        "in a happy hour the event carries the price really paid", heard(Event.EVENT_SHOP_BUY)[0].tokens, PRICE // 2
    )
    r.check(
        "and that is what left the wallet",
        await wallet.abalance(player.pk, world["pass"].pk),
        1_000 - PRICE - PRICE // 2,
    )
    text = await purchase.purchase_message(w.bot, pack, card, discount_percent=50)
    r.ok("the answer says so", "Happy hour: 50% off" in text, text.splitlines()[-2])

    w.events.clear()
    empty = await h.sync_to_async(make_pack)(world, "announced, empty", HIGH + 6, HIGH + 7)
    try:
        await purchase.buy_item(w.bot, player, empty, server_id=GUILD)
        refusal = "sold"
    except purchase.PurchaseError as error:
        refusal = str(error)
    r.ok("an empty pack is refused through the shop's entry point too", "is empty" in refusal, refusal)
    r.check("and nothing is announced", (len(heard(Event.MERCHANT_BUY)), len(heard(Event.EVENT_SHOP_BUY))), (0, 0))

    w.events.clear()
    paid_in_berries = await h.sync_to_async(make_pack)(
        world, "announced, berries", HIGH + 1, HIGH + 5, event_pass=None, price_currency=None, prize=300
    )
    player = await w.player(20, money=1_000)
    card = await purchase.buy_item(w.bot, player, paid_in_berries, server_id=GUILD)
    merchant = heard(Event.MERCHANT_BUY)
    r.check(
        "paid in berries: a merchant purchase with its price, and no event shop purchase",
        (
            len(merchant),
            merchant[0].price,
            merchant[0].amount,
            [i.pk for i in merchant[0].instances],
            len(heard(Event.EVENT_SHOP_BUY)),
        ),
        (1, 300, -300, [card.pk], 0),
    )
    text = await purchase.purchase_message(w.bot, paid_in_berries, card)
    r.ok(
        "the answer of a berry pack names the treasure and the special too",
        h.bd.balls[card.ball_id].country in text and "wearing" in text,
    )

    # the kinds that were there before still go through the same announcement
    plain = MerchantItem(
        name=PREFIX + "plain card", kind=MerchantItem.Kind.TREASURE, ball_id=world["balls"]["a"], rarity=0, prize=100
    )
    await h.sync_to_async(plain.full_clean)()
    await plain.asave()
    w.events.clear()
    card = await purchase.buy_item(w.bot, player, plain, server_id=GUILD)
    merchant = heard(Event.MERCHANT_BUY)
    r.check(
        "a card sold by name is still announced as before, with its card",
        (len(merchant), merchant[0].price, [i.pk for i in merchant[0].instances], card.ball_id, card.special_id),
        (1, 100, [card.pk], world["balls"]["a"], None),
    )


# -- the panel ----------------------------------------------------------------------------------------------


def panel(world: dict):
    page = admin.site._registry[MerchantItem]
    shown = [name for _, options in page.get_fieldsets(None) for name in options["fields"]]
    r.ok(
        "the page offers the two bounds and the count",
        {"pack_min_rarity", "pack_max_rarity", "pack_contents"} <= set(shown),
    )
    r.ok("the count is read-only", "pack_contents" in page.get_readonly_fields(None))
    for field in ("pack_min_rarity", "pack_max_rarity"):
        text = MerchantItem._meta.get_field(field).help_text
        r.ok(
            f"the help of {field} says which way the scale goes",
            "RARER" in text or "common end" in text,
            text[:60] + "…",
        )
    r.ok(
        "and gives the four packs as an example",
        all(n in MerchantItem._meta.get_field("pack_min_rarity").help_text for n in ("200", "199", "74", "34")),
    )

    three = MerchantItem.objects.get(name=PREFIX + "both bounds")
    line = str(page.pack_contents(three))
    r.ok("a range of three says three", line.startswith("3 treasures at rarity 9002 to 9004 right now"), line)
    r.ok(
        "and names its rarest and its commonest",
        f"{PREFIX}b (9002, the rarest)" in line and f"{PREFIX}d (9004, the commonest)" in line,
    )
    one = MerchantItem.objects.get(name=PREFIX + "one rarity")
    r.ok(
        "a range of one says one, in the singular",
        str(page.pack_contents(one)).startswith("1 treasure at rarity 9005 to 9005"),
    )
    empty = MerchantItem.objects.get(name=PREFIX + "empty range")
    line = str(page.pack_contents(empty))
    r.ok(
        "an empty range says so, and that it cannot be bought",
        line.startswith("NO treasure at rarity 9006 to 9007") and "cannot be bought" in line,
        line,
    )
    orphan = MerchantItem.objects.get(name=PREFIX + "special deleted")
    r.ok("a pack that lost its special says so", "No special is picked" in str(page.pack_contents(orphan)))
    upwards = MerchantItem.objects.get(name=PREFIX + "no maximum")
    r.ok("an open bound is put in words", "2 treasures at rarity 9004 and above" in str(page.pack_contents(upwards)))
    plain = MerchantItem.objects.get(name=PREFIX + "plain card")
    r.ok(
        "an item that is not a pack is told what the line is for",
        "Only a random pack" in str(page.pack_contents(plain)),
    )
    r.ok("and so is a page not saved yet", "Only a random pack" in str(page.pack_contents(None)))
    r.check("the list shows the range in place of a treasure", page.ball_name(three), "Random, rarity 9002 to 9004")
    r.check("the list still shows the treasure of a card", page.ball_name(plain), PREFIX + "a")


# -- the four packs of the Christmas shop -----------------------------------------------------------------------


def christmas_rows() -> dict | None:
    shop = GlobalShop.objects.filter(name="Christmas shop").first()
    if shop is None:
        return None
    return {
        item.name: item
        for item in shop.items.select_related("special", "event_pass").filter(kind=MerchantItem.Kind.PACK)
    }


def christmas(player) -> None:
    # the treasures of this file sit above 200 and would pour out of the first pack: out of the dex first
    Ball.objects.filter(country__startswith=PREFIX).update(enabled=False)
    rows = christmas_rows()
    names = [name for name, *_ in CHRISTMAS]
    there = rows is not None and all(name in rows for name in names)
    hint = "they are added by scripts/setup_christmas_2026.py, run with APPLY=1 ONLY=shop on this database"
    if not r.ok(
        "the Christmas shop of this database holds the four packs of the setup script", there, "" if there else hint
    ):
        return
    covered: set[int] = set()
    for name, low, high, price, limit in CHRISTMAS:
        item = rows[name]
        r.check(
            f"{name}: range, price, limit, special, pass",
            (
                item.pack_min_rarity,
                item.pack_max_rarity,
                item.price_currency,
                item.prize,
                item.per_player_limit,
                item.special.name,
                item.event_pass.name,
                item.rarity,
                item.stock,
            ),
            (low, high, price, None, limit, "Christmas 2026", "Christmas 2026", 0, None),
        )
        try:
            item.full_clean()
            problem = ""
        except ValidationError as error:
            problem = str(error)
        r.check(f"{name}: the panel would accept it as it is", problem, "")
        pool = set(item.pack_pool().values_list("pk", flat=True))
        r.ok(
            f"{name}: holds the treasures its range should, and at least one",
            pool and pool == expected(low, high),
            f"{len(pool)} treasures",
        )
        r.ok(f"{name}: shares no treasure with the packs above it", not pool & covered)
        covered |= pool
        wallet.adjust(player.pk, item.event_pass_id, price, description="t40")
        card = attempt(player, item)
        ball = Ball.objects.get(pk=card.ball_id) if isinstance(card, h.BallInstance) else None
        r.ok(
            f"{name}: bought, the card is in the range and wears Christmas 2026",
            ball is not None and ball.pk in pool and card.special_id == item.special_id,
            f"{ball.country} at {ball.rarity:g}" if ball else str(card),
        )
        r.check(f"{name}: and cost its price exactly", wallet.balance(player.pk, item.event_pass_id), 0)
    whole = expected(None, None)
    left_out = Ball.objects.filter(pk__in=whole - covered)
    r.ok(
        "together they cover every obtainable treasure of rarity 2 and above",
        all(ball.rarity < 2 for ball in left_out),
        f"{len(covered)} covered, {left_out.count()} left out, all under 2",
    )
    r.ok(
        "no treasure at rarity 1 or 0 is in any of them", not Ball.objects.filter(pk__in=covered, rarity__lt=2).exists()
    )
    r.ok("no disabled treasure is in any of them", not Ball.objects.filter(pk__in=covered, enabled=False).exists())
    disabled = Ball.objects.filter(enabled=False, rarity__gte=2).exclude(country__startswith=PREFIX).count()
    r.note(f"disabled treasures the four ranges would otherwise cover: {disabled}")


async def main(w: h.World):
    await h.sync_to_async(wipe_rows)()
    try:
        world = await h.sync_to_async(build)()
        players = [await w.player(n) for n in range(1, 8)]
        steps = [
            ("what comes out of a range", ranges, (world, players[0])),
            ("what the panel accepts", panel_rules, (world,)),
            ("an empty range, a missing special, a player who cannot pay", refusals, (world, players[1])),
            ("priced in berries", berries, (world, players[2])),
            ("the limit per player and the stock", limits, (world, players[3], players[4])),
            ("purchases at the same instant", together, (world, players[3:7])),
        ]
        for title, step, arguments in steps:
            await r.scenario(title, h.sync_to_async(step), *arguments)
        await r.scenario("what the bot hears and what the player reads", announced, w, world)
        await r.scenario("the panel's line", h.sync_to_async(panel), world)
        await r.scenario("the four packs of the Christmas shop", h.sync_to_async(christmas), await w.player(30))
    finally:
        # the cards go first: they point at the treasures and the special removed next
        await h.sync_to_async(h.wipe)(BLOCK)
        await h.sync_to_async(wipe_rows)()
        for pk in [pk for pk, ball in h.bd.balls.items() if ball.country.startswith(PREFIX)]:
            del h.bd.balls[pk]
        for pk in [pk for pk, special in h.bd.specials.items() if special.name.startswith(PREFIX)]:
            del h.bd.specials[pk]


h.run(BLOCK, main)
r.finish()
