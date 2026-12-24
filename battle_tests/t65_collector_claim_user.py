"""
`/collector claim user:` shows what somebody else is still missing for a collector card, and never claims.

A player can't claim for a friend, so until now the only way to help was to ask them for a screenshot. The
`user` parameter opens the same recipe page counted for that player: which treasures, how many, which tier.

What is checked here, through the real command and the real view on the fake Discord of the harness:

- without `user`, and with `user` naming the caller, the command is what it was: the page speaks to the
  caller and the button claims;
- for a friend missing treasures, the page counts the friend's copies and not the caller's, says whose
  progress it is, and a click that gets past the greyed-out button claims nothing;
- a friend who meets everything is told apart from one who already holds the card;
- nothing is created, spent or charged for either player, the recipe using treasures up and costing berries
  so that a claim would show;
- the privacy rules of the commands showing an inventory apply: a private profile (which is what a player
  who never opened their settings has), a friends-only one, a block, a blacklisted player; a bot and
  somebody who never played get a sentence, and no player row.

Not covered: the "same server" policy with a real guild (the harness has none, so only its refusal outside
a server is checked), and the staff bypass of the privacy rules.
"""

import sys
from types import SimpleNamespace

sys.path.insert(0, "/work/battle_tests")
import harness as h  # noqa: E402
from collector_app.models import (  # noqa: E402
    Collector,
    CollectorInstance,
    CollectorRequirement,
    CollectorTier,
    CollectorTierLevel,
)
from collector_ext.package.cog import Collector as CollectorCog  # noqa: E402
from collector_ext.package.requirements import claim_tier  # noqa: E402
from collector_ext.package.views import ClaimTierButton, CollectorClaimView  # noqa: E402

from bd_models.enums import PrivacyPolicy  # noqa: E402
from bd_models.models import BallInstance, Block, Friendship, Player  # noqa: E402

BLOCK = 65
r = h.Report("t65_collector_claim_user")
BASE = h.ID_ROOT + BLOCK * 1000
PREFIX = "ZZTEST65 "
NAME = f"{PREFIX}collector"
FREE = f"{PREFIX}free tier"
PAID = f"{PREFIX}paid tier"
PRICE = 100
MONEY = 1000

# who is who
CALLER, MISSING, COMPLETE, HOLDER, PRIVATE, FRIENDS_ONLY, BLOCKER, BANNED, A_BOT, STRANGER, SERVER = range(1, 12)
PLAYERS = (CALLER, MISSING, COMPLETE, HOLDER, PRIVATE, FRIENDS_ONLY, BLOCKER, BANNED, SERVER)


def clean_up():
    CollectorInstance.objects.filter(collector__name=NAME).delete()
    CollectorRequirement.objects.filter(collector__name=NAME).delete()
    CollectorTier.objects.filter(collector__name=NAME).delete()
    Collector.objects.filter(name=NAME).delete()
    CollectorTierLevel.objects.filter(name__in=(FREE, PAID)).delete()
    BallInstance.all_objects.filter(player__discord_id__gte=BASE, player__discord_id__lt=BASE + 1000).delete()
    Player.objects.filter(discord_id__gte=BASE, discord_id__lt=BASE + 1000).delete()


def set_up() -> dict:
    """
    One collector with two recipes. The free one asks to hold one copy of a second treasure and uses nothing
    up, so it is claimed with one click. The paid one uses three plain copies up and costs berries: a claim
    made by mistake would leave a trace on both counts.
    """
    clean_up()
    card_ball, other_ball = sorted(h.BALL.values())[:2]
    free = CollectorTierLevel.objects.create(
        name=FREE, position=1, claimable=True, monitored=False, repeatable=False, count_every_copy=False
    )
    paid = CollectorTierLevel.objects.create(
        name=PAID, position=2, claimable=True, monitored=False, repeatable=False, count_every_copy=False
    )
    collector = Collector.objects.create(name=NAME, ball_id=card_ball)
    tiers = {}
    for level, price in ((free, 0), (paid, PRICE)):
        tiers[level.name] = CollectorTier.objects.create(
            collector=collector, level=level, no_special=True, tradeable=True, enabled=True, price=price
        )
    CollectorRequirement.objects.create(
        collector=collector, level=free, ball_id=other_ball, special=None, amount=1, delete_balls=False
    )
    CollectorRequirement.objects.create(
        collector=collector, level=paid, ball_id=card_ball, special=None, amount=3, delete_balls=True
    )
    CollectorRequirement.objects.create(
        collector=collector, level=paid, ball_id=other_ball, special=None, amount=1, delete_balls=False
    )

    def give(n: int, card_copies: int, other_copies: int):
        player = Player.objects.get(discord_id=BASE + n)
        for ball_id, count in ((card_ball, card_copies), (other_ball, other_copies)):
            for _ in range(count):
                BallInstance.objects.create(player=player, ball_id=ball_id)

    for n in PLAYERS:
        Player.objects.create(discord_id=BASE + n, money=MONEY)
    give(CALLER, 3, 1)  # meets both recipes
    give(MISSING, 1, 0)  # one of the three copies, none of the second treasure
    give(COMPLETE, 3, 1)
    give(HOLDER, 0, 1)
    for n in (PRIVATE, FRIENDS_ONLY, BLOCKER, BANNED, SERVER):
        give(n, 1, 0)

    holder = Player.objects.get(discord_id=BASE + HOLDER)
    held = claim_tier(holder.pk, tiers[FREE].pk, None).status
    # a profile nobody touched is private: that is the default of the dex, and PRIVATE is left on it
    Player.objects.filter(discord_id__in=[BASE + n for n in (MISSING, COMPLETE, HOLDER, BLOCKER, BANNED)]).update(
        privacy_policy=PrivacyPolicy.ALLOW
    )
    Player.objects.filter(discord_id=BASE + FRIENDS_ONLY).update(privacy_policy=PrivacyPolicy.FRIENDS)
    Player.objects.filter(discord_id=BASE + SERVER).update(privacy_policy=PrivacyPolicy.SAME_SERVER)
    Block.objects.create(
        player1=Player.objects.get(discord_id=BASE + BLOCKER), player2=Player.objects.get(discord_id=BASE + CALLER)
    )
    return {"collector": collector, "free": free, "paid": paid, "held": held}


def befriend(a: int, b: int):
    Friendship.objects.create(
        player1=Player.objects.get(discord_id=BASE + a), player2=Player.objects.get(discord_id=BASE + b)
    )


def snapshot() -> dict:
    """Everything a claim could move, for every player of the block: a look must leave it as it was."""
    out = {}
    for player in Player.objects.filter(discord_id__gte=BASE, discord_id__lt=BASE + 1000).order_by("discord_id"):
        out[player.discord_id - BASE] = (
            player.money,
            BallInstance.objects.filter(player=player).count(),
            BallInstance.all_objects.filter(player=player).count(),
            CollectorInstance.objects.filter(player=player).count(),
        )
    return out


asnapshot = h.sync_to_async(snapshot)


def button_of(message) -> ClaimTierButton | None:
    if message is None or message.view is None:
        return None
    return next((item for item in message.view.walk_children() if isinstance(item, ClaimTierButton)), None)


def page_of(interaction):
    """The message carrying the recipe page, when the command sent one."""
    return next((m for m in interaction.sent if isinstance(m.view, CollectorClaimView)), None)


async def main(w: h.World):
    # what the real bot has and the fake one lacks, read by the privacy checks
    async def is_owner(user) -> bool:
        return False

    w.bot.is_owner = is_owner
    w.bot.blacklist = {BASE + BANNED}
    w.bot.intents = SimpleNamespace(members=True)

    try:
        world = await h.sync_to_async(set_up)()
        collector, free, paid = world["collector"], world["free"], world["paid"]
        cog = CollectorCog(w.bot)

        async def claim(n: int, **arguments):
            interaction = h.FakeInteraction(w, w.user(n))
            await CollectorCog.claim.callback(cog, interaction, **arguments)
            return interaction

        async def look(target: int, level=paid, bot: bool = False):
            return await claim(CALLER, collector=collector, tier=level, user=w.user(target, bot=bot))

        r.check("the fourth player holds the free card before anything is looked at", world["held"], "claimed")
        parameter = CollectorCog.claim._params["user"]
        r.check("the command has a `user` parameter", parameter.required, False)
        r.ok("which says that nothing is claimed", "Nothing is claimed" in str(parameter.description))
        before = await asnapshot()

        await r.scenario("a friend who is missing treasures", friend_missing, w, look, before)
        await r.scenario("a friend who meets every requirement", friend_complete, w, look, before)
        await r.scenario("a friend who already holds the card", friend_holder, w, look, free, before)
        await r.scenario("browsing a friend's recipes", browsing, w, claim, paid, before)
        await r.scenario("privacy", privacy, w, look, before)
        await r.scenario("a bot, and somebody who never played", nobody, w, look, before)
        # last: it is the one scenario that is meant to change something
        await r.scenario("one's own claim is what it was", own_claim, w, claim, collector, free, paid, before)
    finally:
        await h.sync_to_async(clean_up)()

    r.check("no callback raised along the way", [repr(e) for e in w.errors], [])
    r.finish()


async def friend_missing(w, look, before):
    interaction = await look(MISSING)
    message = page_of(interaction)
    r.ok("the recipe page is shown", message is not None, interaction.texts())
    text = message.text()
    r.ok("it says whose progress this is", "Tester2's progress, not yours" in text, text)
    r.ok("it counts what is missing for the friend", "Tester2 is missing 2 of 2 requirements:" in text, text)
    # the caller holds 3/3 and 1/1: these two lines can only be the friend's
    r.ok("one of the three copies the recipe uses up", "\N{CROSS MARK} 1/3" in text, text)
    r.ok("none of the treasure to hold", "\N{CROSS MARK} 0/1" in text, text)
    r.ok("the tier is named", PAID in text, text)
    r.ok("the caller is not told they can claim", "You meet every requirement" not in text, text)
    button = button_of(message)
    r.check("the button is greyed out", button.disabled, True)
    r.check("and says why", button.label, "Only they can claim it")

    # a click that was already on its way when the button went grey
    forced = await w.dispatch(CALLER, message.view, button, message=message, force=True)
    r.ok("a click that gets through is refused", forced.said("only they can claim it"), forced.texts())
    r.check("nothing moved for anybody", await asnapshot(), before)


async def friend_complete(w, look, before):
    interaction = await look(COMPLETE)
    message = page_of(interaction)
    text = message.text()
    r.ok("it says the friend meets everything", "Tester3 meets every requirement" in text, text)
    r.ok("and that they can claim it themselves", "they can claim it themselves" in text, text)
    r.ok("every line is met", "\N{CROSS MARK}" not in text and "3/3" in text, text)
    button = button_of(message)
    r.check("the button is greyed out all the same", button.disabled, True)
    forced = await w.dispatch(CALLER, message.view, button, message=message, force=True)
    r.ok("a click that gets through claims nothing", forced.said("only they can claim it"), forced.texts())
    # the friend may not press it either: the page belongs to whoever ran the command
    theirs = await w.dispatch(COMPLETE, message.view, button, message=message, force=True)
    r.ok("the friend can't claim from that page either", theirs.said("not allowed to interact"), theirs.texts())
    r.check("no card, no berries taken, no treasure used up", await asnapshot(), before)


async def friend_holder(w, look, free, before):
    interaction = await look(HOLDER, free)
    text = page_of(interaction).text()
    r.ok("it says the friend has the card", "Tester4 already has this collector card" in text, text)
    r.ok("and does not list anything as missing", "is missing" not in text, text)
    r.check("the button is greyed out", button_of(page_of(interaction)).disabled, True)
    r.check("nothing moved for anybody", await asnapshot(), before)


async def browsing(w, claim, paid, before):
    # no collector named: the browse menu, narrowed to the test tier so the real recipes stay out of it
    interaction = await claim(CALLER, tier=paid, user=w.user(MISSING))
    message = page_of(interaction)
    r.ok("the browse menu opens on the friend's progress", message is not None, interaction.texts())
    text = message.text()
    r.ok("counted for the friend", "Tester2 is missing 2 of 2 requirements:" in text, text)
    r.check("and read-only", button_of(message).disabled, True)
    r.check("nothing moved for anybody", await asnapshot(), before)


async def privacy(w, look, before):
    interaction = await look(PRIVATE)
    r.ok(
        "a private profile, the default, is refused",
        interaction.said("has set their inventory to private"),
        interaction.texts(),
    )
    r.check("and no page is shown", page_of(interaction), None)

    interaction = await look(FRIENDS_ONLY)
    r.ok("a friends-only profile is refused to a stranger", interaction.said("added as friends"), interaction.texts())
    r.check("and no page is shown", page_of(interaction), None)
    await h.sync_to_async(befriend)(CALLER, FRIENDS_ONLY)
    interaction = await look(FRIENDS_ONLY)
    r.ok("and shown to a friend", page_of(interaction) is not None, interaction.texts())

    interaction = await look(SERVER)
    r.ok("a same-server profile is refused outside a server", interaction.said("private"), interaction.texts())
    r.check("and no page is shown", page_of(interaction), None)

    interaction = await look(BLOCKER)
    r.ok("a player who blocked the caller is refused", interaction.said("has you blocked"), interaction.texts())
    r.check("and no page is shown", page_of(interaction), None)

    interaction = await look(BANNED)
    r.ok("a blacklisted player is refused", interaction.said("blacklisted user"), interaction.texts())
    r.check("and no page is shown", page_of(interaction), None)
    r.check("nothing moved for anybody", await asnapshot(), before)


async def nobody(w, look, before):
    interaction = await look(A_BOT, bot=True)
    r.ok("a bot gets a sentence", interaction.said("Bots don't claim collector cards"), interaction.texts())
    r.check("and no page", page_of(interaction), None)

    interaction = await look(STRANGER)
    r.ok("so does somebody who never played", interaction.said("Tester10 doesn't have any"), interaction.texts())
    r.check("and no page", page_of(interaction), None)
    created = await Player.objects.filter(discord_id__in=(BASE + A_BOT, BASE + STRANGER)).acount()
    r.check("neither was made a player by being looked at", created, 0)
    r.check("nothing moved for anybody", await asnapshot(), before)


async def own_claim(w, claim, collector, free, paid, before):
    plain = await claim(CALLER, collector=collector, tier=free)
    named = await claim(CALLER, collector=collector, tier=free, user=w.user(CALLER))
    text = page_of(plain).text()
    r.ok("the page speaks to the caller", "You meet every requirement, you can claim it!" in text, text)
    r.ok("and is nobody else's", "progress, not yours" not in text, text)
    r.check("naming oneself shows the same page", page_of(named).text(), text)
    button = button_of(page_of(named))
    r.check("with the button that claims", (button.label, button.disabled), (f"Claim {FREE}", False))

    # the paid recipe, where the caller is short of nothing: the wording of a ready recipe is the old one too
    ready = page_of(await claim(CALLER, collector=collector, tier=paid)).text()
    r.ok("a recipe with a price reads as before", "You meet every requirement" in ready and "Cost:" in ready, ready)

    r.check("nothing moved before the click", await asnapshot(), before)
    message = page_of(named)
    clicked = await w.dispatch(CALLER, message.view, button, message=message)
    r.ok("the click claims the card", clicked.said("claimed the"), clicked.texts())
    after = await asnapshot()
    money, alive, every, cards = before[CALLER]
    r.check(
        "the caller holds one more treasure and one collector card", after[CALLER], (money, alive + 1, every + 1, 1)
    )
    r.check(
        "and nobody else changed",
        {n: row for n, row in after.items() if n != CALLER},
        {n: row for n, row in before.items() if n != CALLER},
    )
    r.ok("the page now says so", "Already claimed" in message.text(), message.text())


h.run(BLOCK, main)
