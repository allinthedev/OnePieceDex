"""
What BallsDex 3.3 brought in, on the code of this dex: safer gifts and trades, hooks and events, card renderers.

The gifts, the trades and the catch are places where both sides changed the same lines. What is checked here is
that the two still work together:

- a donation is accepted once however many times the button is clicked, frees the cards, records one trade, and
  still tells the goals and the achievements about it;
- a card that left the giver in the meantime is not moved;
- a trade goes through whole or not at all, and a package can refuse it with a reason;
- a catch asks the hooks, sends the events, and keeps its own message;
- a spawn drawn by the frames package sends the same event as a plain one;
- a spawn narrowed to a group only draws from it;
- a variant, a renderer and a group icon change the card, and a frame is drawn over any renderer.
"""

import asyncio
import io
import sys
import tempfile
from types import SimpleNamespace

sys.path.insert(0, "/work/battle_tests")
import harness as h  # noqa: E402
from django.core.files.base import ContentFile  # noqa: E402
from django.core.files.storage import default_storage  # noqa: E402
from django.test import override_settings  # noqa: E402
from django.utils import timezone  # noqa: E402
from frames.package.cog import FramesCog  # noqa: E402
from PIL import Image  # noqa: E402

from ballsdex.core.image_generator import image_gen  # noqa: E402
from ballsdex.core.image_generator.renderer_default import CARD_SIZE  # noqa: E402
from ballsdex.packages.balls.donation import BulkDonationRequest, DonationRequest  # noqa: E402
from ballsdex.packages.countryballs import countryball as spawn_module  # noqa: E402
from ballsdex.packages.countryballs.countryball import BallSpawnView, CountryballNamePrompt  # noqa: E402
from ballsdex.packages.trade.cog import Trade as TradeCog  # noqa: E402
from ballsdex.packages.trade.trade import TradeInstance  # noqa: E402
from bd_models.models import Ball, BallGroup, BallInstance, Player, Trade, TradeObject, Variant  # noqa: E402

BLOCK = 68
r = h.Report("t68_ballsdex_3_3")
BASE = h.ID_ROOT + BLOCK * 1000
GIVER, TAKER, OTHER = 1, 2, 3
PLAIN = sorted(name for name, pk in h.BALL.items() if h.bd.balls[pk].enabled and h.bd.balls[pk].rarity > 0)[:4]


def trades_between(w: h.World, a: int, b: int):
    return Trade.objects.filter(player1__discord_id=w.user(a).id, player2__discord_id=w.user(b).id)


async def cards(ids: list[int]) -> list[BallInstance]:
    rows = [x async for x in BallInstance.objects.filter(pk__in=ids).select_related("player", "ball", "special")]
    return sorted(rows, key=lambda x: ids.index(x.pk))


async def owners(ids: list[int]) -> list[int]:
    return [x.player.discord_id - BASE for x in await cards(ids)]


def events(w: h.World, name: str) -> list:
    return [payload for event, payload in w.bot.dispatched if event == name]


async def press(w: h.World, n: int, view, button: str, message: h.FakeMessage) -> h.FakeInteraction:
    """Call a button the way discord.py does, without the harness refusing a view that already stopped."""
    interaction = h.FakeInteraction(w, w.user(n), message, {"custom_id": "x"})
    await getattr(view, button).callback(interaction)
    return interaction


async def donation(w: h.World):
    giver, taker = await w.player(GIVER), await w.player(TAKER)
    pk = await w.give(GIVER, PLAIN[0])
    card = (await cards([pk]))[0]
    r.check("the card can be locked", await card.try_lock_for_trade(), True)
    r.check("but only once", await (await cards([pk]))[0].try_lock_for_trade(), False)

    w.events.clear()
    view = DonationRequest(w.bot, h.FakeInteraction(w, w.user(GIVER)), card, taker)
    message = h.FakeMessage(w, w.channel, "gift", view=view)
    w.latency = 0.05
    clicks = await asyncio.gather(*(press(w, TAKER, view, "accept", message) for _ in range(3)))
    w.latency = 0.0
    r.ok("every click is answered", all(click.answered for click in clicks))
    r.check("the card changed hands", await owners([pk]), [TAKER])
    row = (await cards([pk]))[0]
    r.check("it is free again", (row.locked, row.favorite, row.trade_player_id), (None, False, giver.pk))
    r.check("one trade is recorded for three clicks", await trades_between(w, GIVER, TAKER).acount(), 1)
    r.ok("the message says so", "accepted" in message.text(), message.text())
    names = [str(event[1]) for event in w.events] if w.events else []
    r.note(f"game events: {names}")
    r.check("BallGiven was sent once", len(events(w, "ballsdex_ball_given")), 1)
    r.check("the achievements know where to congratulate", getattr(card, "_notify_channel_id", None), w.channel.id)

    kept, gone = await w.give(GIVER, PLAIN[0]), await w.give(GIVER, PLAIN[1])
    rows = await cards([kept, gone])
    view = BulkDonationRequest(w.bot, h.FakeInteraction(w, w.user(GIVER)), rows, taker, giver)
    message = h.FakeMessage(w, w.channel, "gifts", view=view)
    await w.player(OTHER)
    await w.hand_over(gone, OTHER)
    await press(w, TAKER, view, "accept", message)
    r.check("a card that left the giver stays where it is", await owners([kept, gone]), [TAKER, OTHER])
    r.ok("and is not counted", "donation of 1 " in message.text(), message.text())

    pk = await w.give(GIVER, PLAIN[0])
    row = (await cards([pk]))[0]
    view = DonationRequest(w.bot, h.FakeInteraction(w, w.user(GIVER)), row, taker)
    message = h.FakeMessage(w, w.channel, "gift", view=view)
    await w.hand_over(pk, OTHER)
    before = await Trade.objects.acount()
    await press(w, TAKER, view, "accept", message)
    r.ok("a gift that is gone says so", "no longer available" in message.text(), message.text())
    r.check("and records nothing", (await owners([pk]), await Trade.objects.acount()), ([OTHER], before))


async def start_trade(w: h.World, a_ids: list[int], b_ids: list[int], a_money: int = 0) -> TradeInstance:
    a, b = await w.player(GIVER, 1000), await w.player(TAKER, 1000)
    trade = TradeInstance.configure(TradeCog(w.bot), (a, w.user(GIVER)), (b, w.user(TAKER)))
    trade.message = h.FakeMessage(w, w.channel, view=None)
    trade.message.guild = SimpleNamespace(id=h.GUILD_ID)
    await trade.trader1.add_to_proposal(BallInstance.objects.filter(pk__in=a_ids))
    await trade.trader2.add_to_proposal(BallInstance.objects.filter(pk__in=b_ids))
    trade.trader1.money = a_money
    await trade.trader1.lock()
    await trade.trader2.lock()
    return trade


def told(trade: TradeInstance) -> str:
    return "\n".join(x.content for x in trade.walk_children() if hasattr(x, "content"))


async def confirm(trade: TradeInstance):
    await trade.trader1.confirm()
    await trade.trader2.confirm()
    await trade.edit_message(None)


async def trading(w: h.World):
    a, b = await w.give(GIVER, PLAIN[0]), await w.give(TAKER, PLAIN[1])
    trade = await start_trade(w, [a], [b], a_money=300)
    await confirm(trade)
    r.check("both cards changed hands", await owners([a, b]), [TAKER, GIVER])
    r.check("the berries too", (await w.money(GIVER), await w.money(TAKER)), (700, 1300))
    r.check("no card stays locked", [x.locked for x in await cards([a, b])], [None, None])
    r.ok("the message says completed", "completed" in told(trade), told(trade))
    r.check("TradeCompleted was sent once", len(events(w, "ballsdex_trade_completed")), 1)

    # a card given to somebody else behind the trade's back
    a, b = await w.give(GIVER, PLAIN[0]), await w.give(TAKER, PLAIN[1])
    trade = await start_trade(w, [a], [b], a_money=300)
    await w.hand_over(a, OTHER)
    await confirm(trade)
    r.check("a trade that went wrong moves nothing", await owners([a, b]), [OTHER, TAKER])
    r.check("not even the berries", (await w.money(GIVER), await w.money(TAKER)), (1000, 1000))
    r.ok("and says it is cancelled", trade.cancelled and "cancelled" in told(trade), told(trade))
    r.check("the other card is freed", (await cards([b]))[0].locked, None)

    async def refuse(ctx):
        ctx.cancel("Not today.")

    w.bot.hooks.register("pre_trade", refuse)
    a, b = await w.give(GIVER, PLAIN[0]), await w.give(TAKER, PLAIN[1])
    trade = await start_trade(w, [a], [b])
    await confirm(trade)
    w.bot.hooks.unregister("pre_trade", refuse)
    r.check("a hook can refuse a trade", await owners([a, b]), [GIVER, TAKER])
    r.ok("its reason is shown", "Not today." in told(trade), told(trade))
    r.check("the cards are freed", [x.locked for x in await cards([a, b])], [None, None])

    trade = await start_trade(w, [], [])
    r.ok("locking two empty proposals cancels", trade.cancelled and "without proposing" in told(trade), told(trade))


async def guess(w: h.World, n: int, view: BallSpawnView, name: str) -> h.FakeInteraction:
    prompt = CountryballNamePrompt(view)
    prompt.name._value = name
    interaction = h.FakeInteraction(w, w.user(n), view.message)
    interaction.followup.edit_message = lambda message_id, **kwargs: view.message.edit(**kwargs)
    await prompt.on_submit(interaction)
    return interaction


async def catching(w: h.World):
    ball = h.bd.balls[h.BALL[PLAIN[0]]]

    def spawned() -> BallSpawnView:
        view = BallSpawnView(w.bot, ball)
        view.message = h.FakeMessage(w, w.channel)
        view.message.created_at = timezone.now()
        return view

    async def refuse(ctx):
        ctx.cancel("Too soon.")

    async def roll(ctx):
        ctx.attack_bonus, ctx.health_bonus = 7, -3

    async def message(ctx):
        ctx.content += " (seen by a hook)"

    async def broken(ctx):
        raise RuntimeError("a package is broken")

    view = spawned()
    w.bot.hooks.register("pre_catch", refuse)
    refused = await guess(w, OTHER, view, ball.country)
    w.bot.hooks.unregister("pre_catch", refuse)
    r.ok("a hook can refuse a catch", refused.said("Too soon.") and not view.caught, refused.texts())

    for name, func in (("catch_roll", broken), ("catch_roll", roll), ("catch_message", message)):
        w.bot.hooks.register(name, func)
    w.bot.dispatched.clear()
    caught = await guess(w, OTHER, view, ball.country)
    for name, func in (("catch_roll", broken), ("catch_roll", roll), ("catch_message", message)):
        w.bot.hooks.unregister(name, func)
    r.ok("the treasure stays there for the next guess", view.caught, caught.texts())
    r.ok("the message goes through the hook", caught.said("(seen by a hook)"), caught.texts())
    sent = events(w, "ballsdex_ball_caught")
    r.check("BallCaught was sent once", len(sent), 1)
    if sent:
        row = await BallInstance.objects.aget(pk=sent[0].ball_instance.pk)
        r.check("a hook changes the roll, a broken one is skipped", (row.attack_bonus, row.health_bonus), (7, -3))
    late = await guess(w, GIVER, view, ball.country)
    r.ok("a late guess is told it is late", late.answered and len(late.sent) == 1, late.texts())


async def spawning(w: h.World):
    ball = h.bd.balls[h.BALL[PLAIN[0]]]
    art = io.BytesIO()
    Image.new("RGB", (8, 8)).save(art, "PNG")
    kept = ball.wild_card.name
    channel = w.channel
    channel.guild = SimpleNamespace(id=h.GUILD_ID, me=None)
    channel.permissions_for = lambda _: SimpleNamespace(attach_files=True, send_messages=True)
    ball.wild_card.name = default_storage.save("t68.png", ContentFile(art.getvalue()))
    frames = None
    try:
        for label in ("a plain spawn", "a spawn of the frames package"):
            w.bot.dispatched.clear()
            view = BallSpawnView(w.bot, ball)
            r.check(f"{label} works", await view.spawn(channel), True)
            r.check("and sends BallSpawned", [e.view is view for e in events(w, "ballsdex_ball_spawned")], [True])
            frames = frames or FramesCog(w.bot)
    finally:
        if frames:
            frames.cog_unload()
        ball.wild_card.name = kept

    members = [h.BALL[name] for name in PLAIN[1:3]]
    group = BallGroup(pk=-68, name="t68")
    group._ball_ids = frozenset(members)
    h.bd.groups[group.pk] = group
    try:
        drawn = {(await BallSpawnView.get_random(w.bot, group)).model.pk for _ in range(60)}
        r.check("a group only draws its own", drawn, set(members))
        r.ok("the whole dex is still the default", (await BallSpawnView.get_random(w.bot)).model.enabled)
        r.ok("a boosted server too", (await BallSpawnView.get_random(w.bot, guild_id=h.GUILD_ID)).model.enabled)
        seen = []
        real = spawn_module.boosted_weights
        spawn_module.boosted_weights = lambda weights, guild_id: seen.append(guild_id) or real(weights, guild_id)
        try:
            await BallSpawnView.get_random(w.bot, guild_id=5)
            await BallSpawnView.get_random(w.bot, group)
        finally:
            spawn_module.boosted_weights = real
        r.check("only a wild spawn carries its server to the boosts", seen, [5, None])
    finally:
        del h.bd.groups[group.pk]


def drawing():
    def picture(name: str, colour, size=(60, 40), mode="RGB") -> str:
        out = io.BytesIO()
        Image.new(mode, size, colour).save(out, "PNG")
        return default_storage.save(name, ContentFile(out.getvalue()))

    regime = h.bd.Regime(pk=-68, name="t68", background=picture("bg.png", (10, 10, 10), CARD_SIZE))
    ball = Ball(
        pk=-68, country="T68", regime=regime, health=1, attack=1, rarity=1, credits="me",
        capacity_name="Name", capacity_description="Text", collection_card=picture("art.png", (200, 0, 0)),
    )  # fmt: skip
    h.bd.balls[ball.pk], h.bd.regimes[regime.pk] = ball, regime
    variant = Variant(pk=-68, name="v", base_ball=ball, collection_card=picture("variant.png", (0, 200, 0)))
    group = BallGroup(pk=-68, name="t68", icon=picture("icon.png", (0, 0, 200, 255), (50, 50), "RGBA"))
    group._ball_ids = frozenset({ball.pk})
    frame = default_storage.path(picture("frame.png", (200, 200, 0)))
    middle, icon = (700, 600), (1328, 992)

    def look(at=middle, instance=None, **options):
        image, _ = image_gen.draw_card(instance or BallInstance(ball=ball), **options)
        return image.size, image.convert("RGB").getpixel(at)

    try:
        r.check("the plain card", look(), (CARD_SIZE, (200, 0, 0)))
        r.check("a variant brings its own art", look(instance=BallInstance(ball=ball, variant=variant))[1], (0, 200, 0))
        r.check("no group icon", look(icon)[1], (10, 10, 10))
        h.bd.groups[group.pk] = group
        r.check("a group icon", look(icon)[1], (0, 0, 200))
        r.check("a frame replaces the art", look(artwork=frame)[1], (200, 200, 0))
        ball.renderer = "fullart"
        r.check("the full art renderer covers the card", look((20, 600)), (CARD_SIZE, (200, 0, 0)))
        r.check("a frame is drawn whatever the renderer", look((20, 600), artwork=frame)[1], (10, 10, 10))
        r.check("a full art frame too", look((20, 600), full_art=frame)[1], (200, 200, 0))
        ball.renderer = "a package that is gone"
        r.check("an unknown renderer falls back on the plain card", look(), (CARD_SIZE, (200, 0, 0)))
    finally:
        h.bd.groups.pop(group.pk, None)
        del h.bd.balls[ball.pk], h.bd.regimes[regime.pk]


def clean_up():
    TradeObject.objects.filter(trade__player1__discord_id__range=(BASE, BASE + 999)).delete()
    Trade.objects.filter(player1__discord_id__range=(BASE, BASE + 999)).delete()
    BallInstance.all_objects.filter(player__discord_id__range=(BASE, BASE + 999)).delete()
    Player.objects.filter(discord_id__range=(BASE, BASE + 999)).delete()


async def main(w: h.World):
    await h.sync_to_async(clean_up)()
    # what a catch and the tip of a spawn read on the bot
    w.bot.catch_log = set()
    w.bot.tree = SimpleNamespace(get_command=lambda *args, **kwargs: None)
    with tempfile.TemporaryDirectory() as folder, override_settings(MEDIA_ROOT=folder):
        try:
            await r.scenario("a donation", donation, w)
            await r.scenario("a trade", trading, w)
            await r.scenario("a catch", catching, w)
            await r.scenario("a spawn", spawning, w)
            await r.scenario("a card", h.sync_to_async(drawing))
        finally:
            await h.sync_to_async(clean_up)()
    r.check("no callback raised along the way", [repr(e) for e in w.errors], [])
    r.finish()


h.run(BLOCK, main)
