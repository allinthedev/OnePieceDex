"""
/augment and the flat surcharge a special adds to it (`AugmentSpecialSurcharge`).

The rule under test: the price of an augment is what the treasure's own stats and the augments it has taken
come to, and a special listed in the panel adds a fixed number of berries to every one of them, after the
growth. What the player is shown, what leaves the wallet, what the ledger keeps and what `buy` compares the
agreed offer with must be one and the same figure.

Nothing here leans on what the scratch database happens to hold: the specials are created for the run (and
deleted with their surcharges at the end), the augment settings are set to the shipped defaults for the run
and put back as they were, and the expected prices are worked out in this file, not read from `formulas`.
"""

import asyncio
import os
import sys
import threading
import tomllib
from types import SimpleNamespace

sys.path.insert(0, "/work/battle_tests")


def switch_augment_on():
    """
    The harness's package list was written for the battle mode and may not name the augment package, without
    which Django does not know its models. In that case this run gets a copy of the list with the package
    added, kept in the throwaway container. Once the shared list names it this does nothing.
    """
    path = os.environ.get("BALLSDEXBOT_EXTRA_TOML")
    if not path:
        return
    with open(path, "rb") as file:
        text = file.read().decode()
    packages = tomllib.loads(text).get("ballsdex", {}).get("packages", [])
    if any(package.get("path") == "augment_app" for package in packages):
        return
    entry = '\n[[ballsdex.packages]]\nlocation = "/code/extra/augment"\npath = "augment_app"\nenabled = true\n'
    copy = "/tmp/t20-extra.toml"
    with open(copy, "w") as file:
        file.write(text + entry)
    os.environ["BALLSDEXBOT_EXTRA_TOML"] = copy


switch_augment_on()
import harness as h  # noqa: E402
from augment_app import formulas, purchase  # noqa: E402
from augment_app.augment_ext import cog as augment_cog  # noqa: E402
from augment_app.augment_ext.cog import Augment  # noqa: E402
from augment_app.models import AugmentedCard, AugmentSettings, AugmentSpecialSurcharge  # noqa: E402
from currency_app.models import BerryTransaction  # noqa: E402
from django.contrib import admin  # noqa: E402
from django.core.exceptions import ValidationError  # noqa: E402
from django.db import IntegrityError, connection, transaction  # noqa: E402

from bd_models.models import Special  # noqa: E402
from settings.models import settings  # noqa: E402
from settings.utils import format_currency  # noqa: E402

BLOCK = 20
r = h.Report("t20_augment")
PREFIX = "ZZTEST "
HAKI, SHINY, MYTHICAL, PLAIN_SPECIAL = (PREFIX + name for name in ("Haki", "Shiny", "Mythical", "Unlisted"))
CARD = "Roronoa Zoro"
# the figures the package ships with, which the prices below are worked out from
DEFAULTS = {
    "enabled": True,
    "attack_step": 1,
    "health_step": 1,
    "max_augments": 5,
    "attack_ceiling": 20,
    "health_ceiling": 20,
    "cost_per_stat_point": 7.0,
    "min_first_cost": 500,
    "cost_growth_percent": 150,
}
RICH = 10_000_000
CHANGED_TEXT = "changed while you were deciding"

if "augmentspecialsurcharge" not in connection.introspection.table_names():
    print("  FAIL  the scratch database has no augmentspecialsurcharge table: migrate augment_app first (0004)")
    sys.exit(1)


def ladder(ball) -> list[int]:
    """The five prices of a treasure with no surcharge, from the rule as the panel states it."""
    first = max(500, round(7 * (ball.attack + ball.health)))
    return [round(first * 2.5**level) for level in range(5)]


BASE = ladder(h.bd.balls[h.BALL[CARD]])


# -- the rows the scenarios need, and what the database holds afterwards ------------------------------------


def wipe_specials():
    """The specials of this file, and with them the surcharges entered for them."""
    Special.objects.filter(name__startswith=PREFIX).delete()


def set_surcharge(special_id: int, berries: int | None):
    """What the panel does: add or edit the row of a special, or delete it (None)."""
    if berries is None:
        AugmentSpecialSurcharge.objects.filter(special_id=special_id).delete()
    else:
        AugmentSpecialSurcharge.objects.update_or_create(special_id=special_id, defaults={"extra_berries": berries})


aset_surcharge = h.sync_to_async(set_surcharge)


async def special(name: str, berries: int | None = None) -> int:
    row = await Special.objects.acreate(name=name, rarity=0, hidden=True)
    if berries is not None:
        await aset_surcharge(row.pk, berries)
    return row.pk


async def attempt(function, *args):
    """The receipt or the offer, or the reason it was refused."""
    try:
        return await function(*args)
    except purchase.Refused as refused:
        return refused


def reason(outcome) -> str:
    if isinstance(outcome, purchase.Refused):
        return str(outcome.reason)
    # an offer and a balance from `quote`, a receipt from `buy`; anything else is an error and reads as one
    return "sold" if isinstance(outcome, (tuple, purchase.Receipt)) else repr(outcome)


async def facts(w: h.World, n: int, card: int) -> tuple:
    """What a purchase moves: the wallet, the ledger, the card's two bonuses and its count of augments."""
    row = await h.BallInstance.all_objects.aget(pk=card)
    record = await AugmentedCard.objects.filter(instance_id=card).afirst()
    counted = (record.level, record.berries_spent) if record else (0, 0)
    return (await w.money(n), len(await w.ledger(n)), row.attack_bonus, row.health_bonus, *counted)


async def last_line(w: h.World, n: int) -> tuple:
    row = await BerryTransaction.objects.filter(player__discord_id=w.user(n).id).order_by("-pk").afirst()
    return (row.amount, row.reason, row.description, row.balance_after) if row else ()


# -- the rule, on the owner's own figures ------------------------------------------------------------------


async def the_example(w: h.World, specials: dict):
    config = await AugmentSettings.aload()
    ball = SimpleNamespace(attack=330, health=390, country="Example")

    def offers(special_id):
        # a treasure that is in no database: only its special is looked up
        card = SimpleNamespace(ball=ball, special_id=special_id, locked=None, attack_bonus=0, health_bonus=0)
        return [purchase._offer(config, card, level) for level in range(5)]

    plain = await h.sync_to_async(offers)(None)
    r.check("330 attack and 390 health, no special", [o.price for o in plain], [5_040, 12_600, 31_500, 78_750, 196_875])
    haki = await h.sync_to_async(offers)(specials[HAKI])
    r.check("the same treasure as a Haki at +2,000", [o.price for o in haki], [7_040, 14_600, 33_500, 80_750, 198_875])
    r.check("its price without the surcharge is the plain one", [o.base_price for o in haki], [o.price for o in plain])
    r.check(
        "the surcharge is the same on every augment: it is not grown", {o.price - o.base_price for o in haki}, {2_000}
    )
    shiny = await h.sync_to_async(offers)(specials[SHINY])
    mythical = await h.sync_to_async(offers)(specials[MYTHICAL])
    r.check("a Shiny at +4,000", [o.price for o in shiny][:2], [9_040, 16_600])
    r.check("a Mythical at +8,000", [o.price for o in mythical][:2], [13_040, 20_600])
    r.check("all five for the plain one", (plain[0].total_cost, formulas.total_cost(config, ball)), (324_765, 324_765))
    r.check(
        "all five for the Haki: five surcharges more",
        (haki[0].total_cost, formulas.total_cost(config, ball, 0, 2_000)),
        (334_765, 334_765),
    )
    r.check("what is left from the fourth on", (haki[3].total_cost, haki[4].total_cost), (279_625, 198_875))


# -- no special, and a special the panel does not list -----------------------------------------------------


async def no_surcharge(w: h.World, specials: dict):
    await w.player(1, money=RICH)
    plain = await w.give(1, CARD)
    unlisted = await w.give(1, CARD, special=specials[PLAIN_SPECIAL])
    player = (await w.player(1)).pk

    offer, balance = await purchase.aquote(player, plain)
    r.check("no special: the price is the augment's own", (offer.price, offer.base_price), (BASE[0], BASE[0]))
    r.check("no surcharge and no special named", (offer.surcharge, offer.surcharge_special), (0, None))
    r.check("the one after, and all five", (offer.next_price, offer.total_cost), (BASE[1], sum(BASE)))
    twin, _ = await purchase.aquote(player, unlisted)
    r.check("a special with no row: the very same offer", twin, offer)

    for label, card in (("no special", plain), ("a special with no row", unlisted)):
        before = await w.money(1)
        receipt = await purchase.abuy(player, card, offer)
        r.check(f"{label}: the wallet loses the plain price", before - await w.money(1), BASE[0])
        r.check(f"{label}: the receipt says what is left", receipt.balance, await w.money(1))
        r.check(
            f"{label}: the ledger line names the augment and no surcharge",
            (await last_line(w, 1))[:3],
            (-BASE[0], "augment_buy", f"Augment 1 of #{card:0X} {CARD}"),
        )
    following, _ = await purchase.aquote(player, unlisted)
    r.check("a special with no row: the second augment too", (following.price, following.surcharge), (BASE[1], 0))


# -- a special with a row ----------------------------------------------------------------------------------


async def listed(w: h.World, specials: dict):
    start = sum(BASE) + 5 * 2_000
    player = (await w.player(2, money=start)).pk
    card = await w.give(2, CARD, special=specials[HAKI])
    spent = 0
    for level in range(5):
        offer, balance = await purchase.aquote(player, card)
        last = level == 4
        r.check(
            f"augment {level + 1}: the grown price, plus the flat 2,000",
            (offer.base_price, offer.surcharge, offer.surcharge_special, offer.price),
            (BASE[level], 2_000, HAKI, BASE[level] + 2_000),
        )
        r.check(
            f"augment {level + 1}: the one after, and everything still to pay",
            (offer.next_price, offer.total_cost),
            (None if last else BASE[level + 1] + 2_000, sum(BASE[level:]) + 2_000 * (5 - level)),
        )
        receipt = await purchase.abuy(player, card, offer)
        spent += offer.price
        r.check(
            f"augment {level + 1}: the wallet loses that price, to the berry",
            (balance - receipt.balance, await w.money(2)),
            (BASE[level] + 2_000, start - spent),
        )
        told = f"Augment {level + 1} of #{card:0X} {CARD} ({BASE[level]:,} + 2,000 {HAKI} surcharge)"
        r.check(
            f"augment {level + 1}: the ledger keeps the amount and what it is made of",
            await last_line(w, 2),
            (-(BASE[level] + 2_000), "augment_buy", told, start - spent),
        )
    r.check("five augments emptied the wallet that held exactly their price", await w.money(2), 0)
    r.check(
        "the card: five points on each stat, five augments, everything paid counted",
        (await facts(w, 2, card))[2:],
        (5, 5, 5, start),
    )
    r.check("the ledger holds five lines", len(await w.ledger(2)), 5)
    r.check("a sixth is refused as before", reason(await attempt(purchase.aquote, player, card)), "no_augment_left")

    # the offer stops where the sale will: a ceiling cuts the count of surcharges still to pay as well
    await w.player(2, money=RICH)
    near = await w.give(2, CARD, attack_bonus=19, health_bonus=19, special=specials[HAKI])
    offer, _ = await purchase.aquote(player, near)
    r.check(
        "one point under both ceilings: one augment left, one surcharge",
        (offer.price, offer.next_price, offer.total_cost),
        (BASE[0] + 2_000, None, BASE[0] + 2_000),
    )
    two = await w.give(2, CARD, attack_bonus=18, health_bonus=20, special=specials[HAKI])
    offer, _ = await purchase.aquote(player, two)
    r.check(
        "two points under one ceiling: two augments left, two surcharges",
        (offer.next_price, offer.total_cost),
        (BASE[1] + 2_000, BASE[0] + BASE[1] + 4_000),
    )
    full = await w.give(2, CARD, attack_bonus=20, health_bonus=20, special=specials[HAKI])
    r.check("at both ceilings nothing is sold", reason(await attempt(purchase.aquote, player, full)), "at_ceiling")

    # each special its own figure, on the same treasure
    prices = []
    for name in (HAKI, SHINY, MYTHICAL):
        offer, _ = await purchase.aquote(player, await w.give(2, CARD, special=specials[name]))
        prices.append((offer.surcharge_special, offer.price - BASE[0]))
    r.check("each listed special adds its own figure", prices, [(HAKI, 2_000), (SHINY, 4_000), (MYTHICAL, 8_000)])


# -- the price of the augment, but not of the surcharge ------------------------------------------------------


async def short_of_the_surcharge(w: h.World, specials: dict):
    player = (await w.player(3, money=BASE[0] + 1_999)).pk
    haki = await w.give(3, CARD, special=specials[HAKI])
    plain = await w.give(3, CARD)

    refused = await attempt(purchase.aquote, player, haki)
    r.check("one berry short of augment + surcharge: no prompt", reason(refused), "cannot_afford")
    r.check(
        "the refusal quotes the whole price and the balance",
        (refused.price, refused.balance),
        (BASE[0] + 2_000, BASE[0] + 1_999),
    )
    r.check(
        "and carries what the price is made of",
        (refused.offer.base_price, refused.offer.surcharge, refused.offer.surcharge_special),
        (BASE[0], 2_000, HAKI),
    )
    r.check(
        "the same wallet does buy the plain card's augment",
        reason(await attempt(purchase.aquote, player, plain)),
        "sold",
    )
    r.check("nothing moved", await facts(w, 3, haki), (BASE[0] + 1_999, 0, 0, 0, 0, 0))

    # the berries go between the prompt and the confirmation
    await w.player(3, money=BASE[0] + 2_000)
    offer, _ = await purchase.aquote(player, haki)
    await w.player(3, money=BASE[0])
    refused = await attempt(purchase.abuy, player, haki, offer)
    r.check("berries spent while the prompt was open: refused at the confirmation", reason(refused), "cannot_afford")
    r.check("with the same figures", (refused.price, refused.balance, refused.offer), (BASE[0] + 2_000, BASE[0], offer))
    r.check("not a berry taken, not a point added, nothing counted", await facts(w, 3, haki), (BASE[0], 0, 0, 0, 0, 0))
    await w.player(3, money=BASE[0] + 2_000)
    receipt = await attempt(purchase.abuy, player, haki, offer)
    r.check("with exactly the price in the wallet it goes through", (reason(receipt), await w.money(3)), ("sold", 0))


# -- the panel moves while a prompt is open ----------------------------------------------------------------


async def edited_meanwhile(w: h.World, specials: dict):
    player = (await w.player(4, money=RICH)).pk
    moving = await special(PREFIX + "Moving", 2_000)
    card = await w.give(4, CARD, special=moving)
    untouched = (RICH, 0, 0, 0, 0, 0)

    for label, figure in (("raised to 3,000", 3_000), ("lowered to 1,000", 1_000), ("deleted", None)):
        await aset_surcharge(moving, 2_000)
        shown, _ = await purchase.aquote(player, card)
        await aset_surcharge(moving, figure)
        refused = await attempt(purchase.abuy, player, card, shown)
        r.check(f"the surcharge {label} between the prompt and the confirmation: refused", reason(refused), "changed")
        r.check(f"{label}: nothing charged, nothing added", await facts(w, 4, card), untouched)
        fresh, _ = await purchase.aquote(player, card)
        r.check(
            f"{label}: the next prompt shows the new price",
            (fresh.price, fresh.surcharge, fresh.surcharge_special),
            (BASE[0] + (figure or 0), figure or 0, None if figure is None else PREFIX + "Moving"),
        )

    # the row is gone at this point: the card is a plain one again, and a row coming back is a change too
    shown, _ = await purchase.aquote(player, card)
    await aset_surcharge(moving, 2_000)
    r.check(
        "a surcharge added while the prompt was open: refused, not sold at the old price",
        (reason(await attempt(purchase.abuy, player, card, shown)), await facts(w, 4, card)),
        ("changed", untouched),
    )
    shown, _ = await purchase.aquote(player, card)
    await h.BallInstance.all_objects.filter(pk=card).aupdate(special_id=specials[SHINY])
    r.check(
        "the card given another special meanwhile: refused",
        (reason(await attempt(purchase.abuy, player, card, shown)), await facts(w, 4, card)),
        ("changed", untouched),
    )
    await h.BallInstance.all_objects.filter(pk=card).aupdate(special_id=moving)

    # after all that, the price finally agreed to is the one charged
    await aset_surcharge(moving, 3_000)
    shown, _ = await purchase.aquote(player, card)
    receipt = await purchase.abuy(player, card, shown)
    r.check("the offer shown last is sold as shown", RICH - receipt.balance, BASE[0] + 3_000)
    await aset_surcharge(moving, None)
    following, _ = await purchase.aquote(player, card)
    r.check(
        "with its row deleted the card pays the plain price from then on",
        (following.price, following.surcharge, following.total_cost),
        (BASE[1], 0, sum(BASE[1:])),
    )
    before = await w.money(4)
    await purchase.abuy(player, card, following)
    r.check("and is charged it", before - await w.money(4), BASE[1])
    r.check(
        "the ledger line of that one names no surcharge",
        (await last_line(w, 4))[:3],
        (-BASE[1], "augment_buy", f"Augment 2 of #{card:0X} {CARD}"),
    )
    r.check("the card counts what was really paid", (await facts(w, 4, card))[4:], (2, BASE[0] + 3_000 + BASE[1]))


# -- a surcharge of 0 --------------------------------------------------------------------------------------


async def zero(w: h.World, specials: dict):
    player = (await w.player(5, money=RICH)).pk
    nothing = await special(PREFIX + "Nothing", 0)
    card = await w.give(5, CARD, special=nothing)
    plain, _ = await purchase.aquote(player, await w.give(5, CARD))
    offer, _ = await purchase.aquote(player, card)
    r.check("a row at 0: the very offer of a card with no special", offer, plain)
    r.check("no special is named for a surcharge of nothing", (offer.surcharge, offer.surcharge_special), (0, None))
    # the price does not move when that row goes, so a prompt left open across it is still the offer shown
    await aset_surcharge(nothing, None)
    receipt = await attempt(purchase.abuy, player, card, offer)
    r.check(
        "a row at 0 deleted meanwhile: sold all the same", (reason(receipt), RICH - await w.money(5)), ("sold", BASE[0])
    )
    await aset_surcharge(nothing, 0)
    following, _ = await purchase.aquote(player, card)
    r.check(
        "and the second augment at 0 is the plain one",
        (following.price, following.total_cost),
        (BASE[1], sum(BASE[1:])),
    )
    await aset_surcharge(nothing, 1)
    r.check(
        "but a row going from 0 to 1 is a change",
        reason(await attempt(purchase.abuy, player, card, following)),
        "changed",
    )


# -- two confirmations landing together --------------------------------------------------------------------


def race(player: int, card: int, offer: purchase.Offer, count: int = 2) -> list:
    """`count` confirmations of one offer, each on a database connection of its own, let go at the same instant."""
    gate = threading.Barrier(count)
    outcomes: list = []

    def confirm():
        try:
            gate.wait(timeout=10)
            outcomes.append(purchase.buy(player, card, offer))
        except Exception as error:
            outcomes.append(error)
        finally:
            connection.close()

    threads = [threading.Thread(target=confirm) for _ in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    return outcomes


async def together(w: h.World, specials: dict):
    player = (await w.player(6, money=RICH)).pk
    card = await w.give(6, CARD, special=specials[MYTHICAL])
    offer, _ = await purchase.aquote(player, card)
    outcomes = await asyncio.to_thread(race, player, card, offer)
    r.check(
        "two confirmations at the same instant: one sale, one refusal",
        sorted(map(reason, outcomes)),
        ["changed", "sold"],
    )
    price = BASE[0] + 8_000
    r.check("charged once, augmented once, counted once", await facts(w, 6, card), (RICH - price, 1, 1, 1, 1, price))

    offer, _ = await purchase.aquote(player, card)
    outcomes = await asyncio.to_thread(race, player, card, offer, 5)
    r.check(
        "five at once on the second augment: still one sale",
        sorted(map(reason, outcomes)),
        ["changed", "changed", "changed", "changed", "sold"],
    )
    price += BASE[1] + 8_000
    r.check("and one charge", await facts(w, 6, card), (RICH - price, 2, 2, 2, 2, price))

    # the wallet covers one of two cards: the player's row is what the two sales wait on, not the cards'
    first = await w.give(6, CARD, special=specials[HAKI])
    second = await w.give(6, CARD, special=specials[HAKI])
    await w.player(6, money=BASE[0] + 2_000)
    offers = [(await purchase.aquote(player, pk))[0] for pk in (first, second)]
    one, other = await asyncio.gather(
        asyncio.to_thread(race, player, first, offers[0], 1), asyncio.to_thread(race, player, second, offers[1], 1)
    )
    r.check(
        "two cards confirmed together with berries for one: one sale, and no debt",
        (sorted(map(reason, one + other)), await w.money(6)),
        (["cannot_afford", "sold"], 0),
    )


# -- what the player reads ---------------------------------------------------------------------------------


class Confirmation(augment_cog.ConfirmChoiceView):
    """
    The bot's own confirmation view, built for the harness's interaction.

    The view tells an interaction from a command context by its class, and the harness's interaction is not
    discord.py's: it is handed over the way a context hands its own, which leads to the same view.
    """

    def __init__(self, interaction, **messages):
        super().__init__(SimpleNamespace(interaction=interaction, author=interaction.user), **messages)


class Prompt:
    """`/augment` run through the real command, stopped at its confirmation."""

    def __init__(self, w: h.World, cog: Augment, n: int):
        self.w = w
        self.cog = cog
        self.n = n
        self.interaction = h.FakeInteraction(w, w.user(n))
        self.task: asyncio.Task | None = None

    async def open(self, card: int) -> str:
        """Run the command up to the prompt, or to its refusal. Returns what the player was told."""
        instance = await h.BallInstance.objects.aget(pk=card)
        callback = Augment.augment.callback
        self.task = asyncio.create_task(callback(self.cog, self.interaction, countryball=instance))
        for _ in range(500):
            if self.interaction.sent or self.task.done():
                break
            await asyncio.sleep(0.01)
        if self.task.done():
            # a refusal ends the command here; an exception in it is the scenario's to report
            self.task.result()
        return self.interaction.first

    async def press(self, button: str) -> list[str]:
        """Press the tick or the cross, let the command finish, and return everything said after the prompt."""
        message = self.interaction.sent[0]
        await self.w.click(self.n, message.view, button, message=message)
        await asyncio.wait_for(self.task, timeout=30)
        return self.interaction.texts()[1:]


def reads(label: str, condition, text):
    """A check on a message. The message itself is printed only when the check fails: it runs over ten lines."""
    r.ok(label, condition, "" if condition else text)


async def the_prompt(w: h.World, specials: dict):
    cog = Augment(w.bot)
    augment_cog.ConfirmChoiceView = Confirmation

    def berries(amount: int) -> str:
        return format_currency(amount, False, w.bot)

    await w.player(7, money=RICH)
    plain = await w.give(7, CARD)
    haki = await w.give(7, CARD, special=specials[HAKI])

    prompt = Prompt(w, cog, 7)
    text = await prompt.open(plain)
    reads("no special: the prompt gives the cost on one line", f"\n**Cost:** {berries(BASE[0])}\n" in text, text)
    reads("and speaks of no surcharge", "surcharge" not in text and "**Augment:**" not in text, text)
    reads("the one after is the plain second price", f"The one after would cost {berries(BASE[1])}." in text, text)
    await prompt.press("cancel_button")
    r.check("cancelled: nothing charged", await w.money(7), RICH)

    prompt = Prompt(w, cog, 7)
    text = await prompt.open(haki)
    lines = (
        f"**Augment:** {berries(BASE[0])}\n"
        f"**{HAKI} surcharge:** +{berries(2_000)}\n"
        f"**Cost:** {berries(BASE[0] + 2_000)}\n"
        f"**Your balance:** {berries(RICH)}\n"
        f"The one after would cost {berries(BASE[1] + 2_000)}, {HAKI} surcharge included."
    )
    reads("a listed special: the augment, the surcharge with the special's name, then their sum", lines in text, text)
    asked = f"Do you want to augment this {settings.collectible_name} for **{berries(BASE[0] + 2_000)}**?"
    reads("the question asks for the whole price", text.endswith(asked), text[-120:])
    reads("the prompt is for the player alone", prompt.interaction.sent[0].ephemeral, "")
    said = await prompt.press("confirm_button")
    reads("confirmed: the augment is done", len(said) == 1 and said[0].startswith("Augment done!"), said)
    r.check("and the price shown is the price paid", RICH - await w.money(7), BASE[0] + 2_000)
    reads(
        "the result gives the balance that is left",
        f"Remaining balance: **{berries(await w.money(7))}**" in said[0],
        said,
    )
    paid = [context.price for _, event, context, _ in w.events if str(event) == "augment"]
    r.check("the event quests listen to carries that same price", paid, [BASE[0] + 2_000])

    # the surcharge is edited in the panel while the prompt is on screen
    before = await facts(w, 7, haki)
    prompt = Prompt(w, cog, 7)
    text = await prompt.open(haki)
    reads(
        "second augment: the prompt shows it with the surcharge",
        f"**Cost:** {berries(BASE[1] + 2_000)}\n" in text,
        text,
    )
    await aset_surcharge(specials[HAKI], 9_000)
    said = await prompt.press("confirm_button")
    reads(
        "the surcharge edited while the prompt was open: the player is told to look again, and that nothing was taken",
        len(said) == 1 and CHANGED_TEXT in said[0] and said[0].endswith("You were not charged."),
        said,
    )
    r.check("and nothing was", await facts(w, 7, haki), before)
    prompt = Prompt(w, cog, 7)
    text = await prompt.open(haki)
    reads(
        "the next prompt shows the new surcharge",
        f"**{HAKI} surcharge:** +{berries(9_000)}\n**Cost:** {berries(BASE[1] + 9_000)}\n" in text,
        text,
    )
    await prompt.press("cancel_button")
    await aset_surcharge(specials[HAKI], 2_000)

    # the last augment a card can take
    last = await w.give(7, CARD, attack_bonus=19, health_bonus=19, special=specials[HAKI])
    prompt = Prompt(w, cog, 7)
    text = await prompt.open(last)
    reads(
        "a last augment says so, surcharge or not",
        "It is the last augment this" in text and "included" not in text,
        text,
    )
    await prompt.press("cancel_button")

    # the price of the augment in the wallet, but not the surcharge
    await w.player(8, money=BASE[0] + 500)
    poor = await w.give(8, CARD, special=specials[HAKI])
    prompt = Prompt(w, cog, 8)
    text = await prompt.open(poor)
    wanted = (
        f"Cost: **{berries(BASE[0] + 2_000)}** ({berries(BASE[0])} for the augment + "
        f"{berries(2_000)} {HAKI} surcharge)\n"
        f"Your balance: **{berries(BASE[0] + 500)}**"
    )
    reads("short of the surcharge: the refusal says what the price is made of", text.endswith(wanted), text)
    reads("and shows no button", prompt.interaction.sent[0].view is None and prompt.task.done(), "")
    plain_poor = await w.give(8, CARD)
    await w.player(8, money=BASE[0] - 1)
    text = await Prompt(w, cog, 8).open(plain_poor)
    reads(
        "short on a plain card: the refusal as it has always read",
        text.endswith(f"Cost: **{berries(BASE[0])}**\nYour balance: **{berries(BASE[0] - 1)}**"),
        text,
    )


# -- the panel and the table -------------------------------------------------------------------------------


def panel_facts(special_id: int, other_id: int) -> dict:
    page = admin.site._registry.get(AugmentSpecialSurcharge)
    settings_page = admin.site._registry[AugmentSettings]
    field = AugmentSpecialSurcharge._meta.get_field("extra_berries")
    seen = {"registered": page is not None}
    seen["help gives the example"] = all(
        word in field.help_text for word in ("2,000", "Haki", "4,000", "Shiny", "8,000", "Mythical")
    )
    seen["edited in the list"] = page is not None and "extra_berries" in page.list_editable
    try:
        with transaction.atomic():
            AugmentSpecialSurcharge.objects.create(special_id=special_id, extra_berries=1)
        seen["one row per special"] = False
    except IntegrityError:
        seen["one row per special"] = True
    try:
        AugmentSpecialSurcharge(special_id=other_id, extra_berries=-5).full_clean()
        seen["no negative surcharge"] = False
    except ValidationError as error:
        seen["no negative surcharge"] = "extra_berries" in error.message_dict
    try:
        AugmentSpecialSurcharge(special_id=special_id, extra_berries=5).full_clean()
        seen["the form refuses a second row"] = False
    except ValidationError as error:
        seen["the form refuses a second row"] = "special" in error.message_dict
    summary = str(settings_page.special_surcharges(AugmentSettings.load()))
    seen["the settings page lists it"] = f"{HAKI} +2,000" in summary and "augmentspecialsurcharge" in summary
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT a.attname, c.confdeltype FROM pg_constraint c "
            "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey) "
            "WHERE c.conrelid = 'augmentspecialsurcharge'::regclass AND c.contype = 'f'"
        )
        keys = {name: action if isinstance(action, str) else bytes(action).decode() for name, action in cursor}
    seen["the database cascades from the special"] = keys == {"special_id": "c"}
    return seen


def delete_behind_django(special_id: int) -> int:
    """
    Delete a special as Django does when the augment package is not installed: it takes the special off the
    cards that wear it, which it knows about, and deletes the row, knowing nothing of the surcharge table.
    """
    with connection.cursor() as cursor:
        cursor.execute('UPDATE "ballinstance" SET "special_id" = NULL WHERE "special_id" = %s', [special_id])
        cursor.execute('DELETE FROM "special" WHERE "id" = %s', [special_id])
        return cursor.rowcount


async def panel(w: h.World, specials: dict):
    seen = await h.sync_to_async(panel_facts)(specials[HAKI], specials[PLAIN_SPECIAL])
    for label, value in seen.items():
        r.ok(f"panel: {label}", value, "")

    player = (await w.player(9, money=RICH)).pk
    for label, remove in (
        ("through the panel", lambda pk: Special.objects.filter(pk=pk).adelete()),
        ("with the package off", lambda pk: h.sync_to_async(delete_behind_django)(pk)),
    ):
        doomed = await special(PREFIX + "Doomed", 5_000)
        card = await w.give(9, CARD, special=doomed)
        shown, _ = await purchase.aquote(player, card)
        try:
            await remove(doomed)
            r.ok(f"a special with a surcharge can be deleted {label}", True)
        except Exception as error:
            r.ok(f"a special with a surcharge can be deleted {label}", False, repr(error))
        r.check(
            f"{label}: its surcharge went with it",
            await AugmentSpecialSurcharge.objects.filter(special_id=doomed).acount(),
            0,
        )
        refused = await attempt(purchase.abuy, player, card, shown)
        r.check(f"{label}: a prompt open on one of its cards is refused, not charged", reason(refused), "changed")
        offer, _ = await purchase.aquote(player, card)
        r.check(f"{label}: the card, now plain, pays the plain price", (offer.price, offer.surcharge), (BASE[0], 0))
    r.check("none of that charged anybody", (await w.money(9), len(await w.ledger(9))), (RICH, 0))
    others = await AugmentSpecialSurcharge.objects.exclude(special__name__startswith=PREFIX).acount()
    r.note(f"surcharge rows in the scratch database that are not this file's: {others}")


# -- the run -----------------------------------------------------------------------------------------------


async def main(w: h.World):
    await h.sync_to_async(wipe_specials)()
    config = await AugmentSettings.aload()
    kept = {name: getattr(config, name) for name in DEFAULTS}
    await AugmentSettings.objects.filter(pk=config.pk).aupdate(**DEFAULTS)
    try:
        specials = {
            HAKI: await special(HAKI, 2_000),
            SHINY: await special(SHINY, 4_000),
            MYTHICAL: await special(MYTHICAL, 8_000),
            PLAIN_SPECIAL: await special(PLAIN_SPECIAL),
        }
        await r.scenario(
            "the owner's example: 5,040 then 12,600, with 2,000, 4,000 and 8,000 on top", the_example, w, specials
        )
        await r.scenario("no special, and a special with no row", no_surcharge, w, specials)
        await r.scenario("a special with a row: five augments", listed, w, specials)
        await r.scenario("berries for the augment but not for the surcharge", short_of_the_surcharge, w, specials)
        await r.scenario("the surcharge edited, added or deleted while a prompt is open", edited_meanwhile, w, specials)
        await r.scenario("a surcharge of 0", zero, w, specials)
        await r.scenario("confirmations landing together", together, w, specials)
        await r.scenario("what the player reads", the_prompt, w, specials)
        await r.scenario("the panel and the table", panel, w, specials)
    finally:
        await AugmentSettings.objects.filter(pk=config.pk).aupdate(**kept)
        await h.sync_to_async(wipe_specials)()
    config = await AugmentSettings.aload()
    r.check("the augment settings are back as they were", {name: getattr(config, name) for name in kept}, kept)
    r.check("no special of this file is left", await Special.objects.filter(name__startswith=PREFIX).acount(), 0)
    r.check(
        "nor any surcharge of theirs",
        await AugmentSpecialSurcharge.objects.filter(special__name__startswith=PREFIX).acount(),
        0,
    )
    r.check("no callback raised along the way", [repr(e) for e in w.errors], [])


h.run(BLOCK, main)
r.finish()
