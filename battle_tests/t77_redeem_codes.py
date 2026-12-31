"""
77. the codes: typed in /redeem, hidden in spawns and catches, and the shop discounts some of them give.

What is checked most is that nothing is ever given twice, by two clicks or by two players at the same moment, and
that a discount is only spent by a purchase that went through. Everything here is named `ZZT77`.
"""

import sys
import threading
from datetime import timedelta
from types import SimpleNamespace

sys.path.insert(0, "/work/battle_tests")
import harness as h  # noqa: E402
from currency_app.models import BerryTransaction  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.core.exceptions import ValidationError  # noqa: E402
from django.db import connection  # noqa: E402
from django.test import Client  # noqa: E402
from django.urls import reverse  # noqa: E402
from eventpass_app.models import Reward, RewardLine  # noqa: E402
from merchant_app.models import GlobalShop, MerchantItem, merchant_items  # noqa: E402
from merchant_ext.package import purchase  # noqa: E402
from merchant_ext.package.components import BuyItemView, QuantityModal  # noqa: E402
from redeem_app import codes  # noqa: E402
from redeem_app.discounts import best_discount  # noqa: E402
from redeem_app.models import Prize, RedeemCode, RedeemSettings, Redemption, ShopDiscount  # noqa: E402
from redeem_app.package.cog import RedeemCog  # noqa: E402

from ballsdex.packages.countryballs.countryball import BallSpawnView  # noqa: E402
from bd_models.models import Ball, BallGroup, Special  # noqa: E402
from settings.models import settings  # noqa: E402

BLOCK = 77
P = "ZZT77"
r = h.Report("t77_redeem_codes")
sync = h.sync_to_async
Origin = RedeemCode.Origin


def clear_rows():
    RedeemCode.objects.filter(prize__name__startswith=P).delete()
    Prize.objects.filter(name__startswith=P).delete()
    BallGroup.objects.filter(name__startswith=P).delete()
    Reward.objects.filter(name__startswith=P).delete()
    GlobalShop.objects.filter(name__startswith=P).delete()
    MerchantItem.objects.filter(name__startswith=P).delete()
    ShopDiscount.objects.filter(player__discord_id__gte=h.ID_ROOT).delete()
    get_user_model().objects.filter(username=P).delete()
    for pk in [pk for pk, item in merchant_items.items() if item.name.startswith(P)]:
        del merchant_items[pk]


async def typed(w, cog, n: int, code: str) -> str:
    click = h.FakeInteraction(w, w.user(n))
    await RedeemCog.redeem.callback(cog, click, code)
    return "\n".join(click.texts())


async def staff_codes(w, cog):
    r.section("codes staff write")
    prize = await Prize.objects.acreate(name=f"{P} berries", berries_min=500, berries_max=500)
    code = await RedeemCode.objects.acreate(code=f"{P}NewYear", prize=prize)
    await w.player(1, 100)
    r.ok("typed in any case", "redeemed" in await typed(w, cog, 1, f"  {P.lower()}newyear "))
    r.check("the berries arrive", await w.money(1), 600)
    r.check("with their reason in the ledger", await w.ledger(1), [(500, BerryTransaction.Reason.REDEEM_CODE)])
    r.ok("once per player", "already used" in await typed(w, cog, 1, code.code))
    r.check("and nothing more is paid", await w.money(1), 600)
    r.ok("another player can", "redeemed" in await typed(w, cog, 2, code.code))
    await RedeemCode.objects.filter(pk=code.pk).aupdate(uses_per_player=3)
    texts = [await typed(w, cog, 1, code.code) for _ in range(3)]
    r.check("three uses each when staff say so", ["redeemed" in text for text in texts], [True, True, False])
    r.ok("and the count is told", "3 times" in texts[2], texts[2])
    r.check("each use pays", await w.money(1), 1600)
    await RedeemCode.objects.filter(pk=code.pk).aupdate(uses_per_player=1, max_uses=4)
    r.ok("until it is used up", "used up" in await typed(w, cog, 3, code.code))
    now = h.timezone.now()
    await RedeemCode.objects.filter(pk=code.pk).aupdate(max_uses=None, expires_at=now)
    r.ok("or expired", "expired" in await typed(w, cog, 3, code.code))
    await RedeemCode.objects.filter(pk=code.pk).aupdate(expires_at=None, starts_at=now + timedelta(hours=1))
    r.ok("before its time it does not exist", "does not exist" in await typed(w, cog, 3, code.code))
    for _ in range(4):
        await typed(w, cog, 3, "nope")
    await RedeemCode.objects.filter(pk=code.pk).aupdate(starts_at=None)
    r.ok("five wrong codes and one has to wait", "Too many" in await typed(w, cog, 3, code.code))
    r.ok("the others do not", "redeemed" in await typed(w, cog, 4, code.code))


def together(jobs) -> list[str]:
    """Run each job in a thread of its own, let go at the same moment."""
    barrier, out = threading.Barrier(len(jobs)), []

    def work(job):
        try:
            barrier.wait()
            job()
            out.append("ok")
        except codes.Refused as error:
            out.append(str(error))
        finally:
            connection.close()

    threads = [threading.Thread(target=work, args=(job,)) for job in jobs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return out


async def races(w):
    r.section("at the same moment")
    prize = await Prize.objects.aget(name=f"{P} berries")
    one = await RedeemCode.objects.acreate(code=f"{P}one", prize=prize, max_uses=1, origin=Origin.SPAWN)
    pks = [(await w.player(n, 0)).pk for n in range(10, 18)]
    out = await sync(together)([lambda pk=pk: codes.redeem(one.code, pk) for pk in pks])
    r.check("eight players, one winner", out.count("ok"), 1)
    r.check("paid once", sum([await w.money(n) for n in range(10, 18)]), 500)
    many = await RedeemCode.objects.acreate(code=f"{P}many", prize=prize)
    out = await sync(together)([lambda: codes.redeem(many.code, pks[0])] * 6)
    r.check("one player six times, once given", out.count("ok"), 1)
    r.check("one line written", await Redemption.objects.filter(code=many).acount(), 1)
    await RedeemCode.objects.filter(pk=many.pk).aupdate(uses_per_player=3)
    out = await sync(together)([lambda: codes.redeem(many.code, pks[1])] * 6)
    r.check("three allowed, six at once, three given", out.count("ok"), 3)


async def treasures(w, cog):
    r.section("treasures")
    special = await Special.objects.afirst()
    kaido = await Ball.objects.aget(pk=h.BALL["Kaido"])
    before = kaido.capacity_logic
    reward = await Reward.objects.acreate(name=f"{P} bundle")
    line = await RewardLine.objects.acreate(reward=reward, ball=kaido, special=special, frame_key="none")
    prize = await Prize.objects.acreate(name=f"{P} card", reward=reward)
    code = await RedeemCode.objects.acreate(code=f"{P}card", prize=prize)
    text = await typed(w, cog, 20, code.code)
    r.ok("the treasure and its special are named", kaido.country in text and special.name in text, text)
    card = await h.BallInstance.objects.aget(player__discord_id=w.user(20).id)
    r.check("and it is in the collection", (card.ball_id, card.special_id), (kaido.pk, special.pk))

    # put on the treasure in the caches only: nothing is written on the row
    cached = h.bd.balls[kaido.pk]
    cached.capacity_logic = {**(before or {}), "zzt77": {"name": "ZZT77 Aura", "card": "zzt77.png"}}
    try:
        line.frame_key = "zzt77 aura"
        await line.asave()
        text = await typed(w, cog, 21, code.code)
    finally:
        cached.capacity_logic = before
    card = await h.BallInstance.objects.aget(player__discord_id=w.user(21).id)
    r.ok("with a frame, named in the panel", (card.extra_data or {}).get("card") == "zzt77.png", card.extra_data)
    r.check("and the special on the same card", (card.special_id, "(framed)" in text), (special.pk, True))

    line.ball, line.min_rarity, line.max_rarity = None, 99998, 99999
    await line.asave()
    text = await typed(w, cog, 22, code.code)
    r.ok("an empty pool uses nothing up", "nothing behind it" in text, text)
    r.check(
        "so it can be tried again",
        await Redemption.objects.filter(code=code, player__discord_id=w.user(22).id).acount(),
        0,
    )


async def hidden(w, cog):
    r.section("hidden codes")
    kaido = h.BALL["Kaido"]
    config = await sync(RedeemSettings.load)()
    saved = {f.name: getattr(config, f.name) for f in RedeemSettings._meta.concrete_fields if not f.primary_key}
    was_new, main = config.pk is None, settings.main_server_id
    others = [(p.pk, p.hidden_weight) async for p in Prize.objects.filter(hidden_weight__gt=0)]
    await Prize.objects.filter(pk__in=[pk for pk, _ in others]).aupdate(hidden_weight=0)
    tips, settings.tip_chance = settings.tip_chance, 0
    settings.main_server_id = h.GUILD_ID
    w.bot.tree = SimpleNamespace(get_command=lambda name: None)
    try:
        config.spawn_chance = config.catch_chance = 100
        config.max_per_day, config.words, config.text = (
            1000,
            f"{P}LeBron",
            "Use code `{code}` on </redeem> for {prize} {x}",
        )
        await config.asave()
        r.check("no prize to hide, no code", await sync(codes.hide)(Origin.SPAWN, h.GUILD_ID, kaido), None)
        await Prize.objects.filter(name=f"{P} berries").aupdate(hidden_weight=5, announced_as="berries")

        w.bot.hooks.add_cog(cog)
        view = BallSpawnView(w.bot, h.bd.balls[h.BALL["Kaido"]])
        view.algo = "test"
        await view.build("A wild one!", "x.png", h.GUILD_ID)
        shown = view.children[0].content
        code = await RedeemCode.objects.filter(origin=Origin.SPAWN, code__startswith=f"{P}LeBron").afirst()
        r.check("a spawn says it", shown, f"A wild one!\nUse code `{code.code}` on `/redeem` for berries {{x}}")
        r.ok("a word and two digits", code.code[-2:].isdigit() and len(code.code) == len(P) + 8, code.code)
        text = await typed(w, cog, 30, code.code)
        r.ok("the first to type it gets it, and it is said", "got the hidden code" in text, text)
        r.ok("the next one is late", "Too late" in await typed(w, cog, 31, code.code))

        view = BallSpawnView(w.bot, h.bd.balls[h.BALL["Kaido"]])
        await view.build("A wild one!", "x.png", h.GUILD_ID)
        r.check("a spawn made by staff has none", view.children[0].content, "A wild one!")

        def ctx(dropped):
            return SimpleNamespace(
                view=SimpleNamespace(ballinstance=dropped),
                interaction=SimpleNamespace(guild_id=h.GUILD_ID),
                ball_instance=SimpleNamespace(ball_id=kaido, special_id=None),
                content="Caught!\n\n",
            )

        caught, dropped = ctx(None), ctx(object())
        await cog.hide_in_catch(caught)
        await cog.hide_in_catch(dropped)
        r.ok("a catch says one too", caught.content.startswith("Caught!\nUse code"), caught.content)
        r.check("not a dropped card", dropped.content, "Caught!\n\n")
        r.check("not another server", await sync(codes.hide)(Origin.SPAWN, 1, kaido), None)
        config.main_server_only = False
        await config.asave()
        r.ok("unless staff say so", await sync(codes.hide)(Origin.SPAWN, 1, kaido))
        await targets(kaido)
        await staff_code_shown(kaido, config)
        config.max_per_day = 1
        await config.asave()
        r.check("the limit of the day holds", await sync(codes.hide)(Origin.SPAWN, h.GUILD_ID, kaido), None)
        config.max_per_day, config.spawn_chance = 1000, 0
        await config.asave()
        r.check(
            "a chance of 0 is never",
            [await sync(codes.hide)(Origin.SPAWN, h.GUILD_ID, kaido) for _ in range(20)],
            [None] * 20,
        )
        config.spawn_chance, config.digits = 100, 1
        await config.asave()
        made = [await sync(codes.hide)(Origin.SPAWN, h.GUILD_ID, kaido) for _ in range(25)]
        r.ok("short names running out get longer", all(made) and len(set(made)) == 25)
    finally:
        w.bot.hooks.remove_cog(cog)
        settings.main_server_id, settings.tip_chance = main, tips
        for pk, weight in others:
            await Prize.objects.filter(pk=pk).aupdate(hidden_weight=weight)
        if was_new:
            await config.adelete()
        else:
            await RedeemSettings.objects.filter(pk=config.pk).aupdate(**saved)


async def targets(kaido: int):
    """Prizes kept for a treasure, a group or a special. Every shared chance is at 100 here."""
    luffy = next(pk for pk in h.bd.balls if pk != kaido)
    first, second = [special async for special in Special.objects.order_by("pk")[:2]]
    plain = await Prize.objects.aget(name=f"{P} berries")

    async def shown(origin, ball, special=None) -> bool:
        return await sync(codes.hide)(origin, h.GUILD_ID, ball, special) is not None

    await plain.only_balls.aset([kaido])
    r.check("one treasure", [await shown(Origin.SPAWN, b) for b in (kaido, luffy)], [True, False])
    group = await BallGroup.objects.acreate(name=f"{P} group")
    await group.countryballs.aset([luffy])
    await plain.only_groups.aset([group])
    r.check("a treasure or a group", [await shown(Origin.SPAWN, b) for b in (kaido, luffy)], [True, True])
    await plain.only_balls.aclear()
    r.check("one group", [await shown(Origin.SPAWN, b) for b in (kaido, luffy)], [False, True])
    await plain.only_specials.aset([first])
    got = [await shown(Origin.CATCH, luffy, s) for s in (first.pk, second.pk, None)]
    r.check("a special, on the catch", got, [True, False, False])
    r.check("with the treasure still asked for", await shown(Origin.CATCH, kaido, first.pk), False)
    r.check("never in a spawn", await shown(Origin.SPAWN, luffy), False)
    await plain.only_specials.aclear()
    await plain.only_groups.aclear()

    plain.hidden_chance = 0
    await plain.asave()
    r.check("a chance of its own replaces the settings", await shown(Origin.SPAWN, kaido), False)
    plain.hidden_chance, plain.hidden_weight, plain.hidden_uses, plain.hidden_uses_per_player = 100, 0, 6, 2
    await plain.asave()
    r.check("and the weight", await shown(Origin.SPAWN, kaido), True)
    code = await RedeemCode.objects.filter(prize=plain).order_by("-pk").afirst()
    r.check("the code takes the uses of its prize", (code.max_uses, code.uses_per_player), (6, 2))
    plain.hidden_chance, plain.hidden_weight, plain.hidden_uses, plain.hidden_uses_per_player = None, 5, 1, 1
    await plain.asave()


async def staff_code_shown(kaido: int, config: RedeemSettings):
    """A code staff wrote, shown as it is. Codes of the bot's own are at 100 here, so they fill in when it is not."""
    luffy = next(pk for pk in h.bd.balls if pk != kaido)
    now = h.timezone.now()
    prize = await Prize.objects.acreate(name=f"{P} shown", berries_min=1, berries_max=1, announced_as="a Hornet")
    code = await RedeemCode.objects.acreate(code=f"{P}HappyNY", prize=prize, show_catch_chance=100)

    async def shown(origin=Origin.CATCH, ball=kaido, guild=h.GUILD_ID) -> bool:
        line = await sync(codes.hide)(origin, guild, ball)
        return f"`{code.code}` on </redeem> for a Hornet" in (line or "")

    async def when(**values) -> bool:
        before = {name: getattr(code, name) for name in values}
        await RedeemCode.objects.filter(pk=code.pk).aupdate(**values)
        try:
            return await shown()
        finally:
            await RedeemCode.objects.filter(pk=code.pk).aupdate(**before)

    made = await RedeemCode.objects.acount()
    r.check("the code of staff is in every catch", [await shown() for _ in range(5)], [True] * 5)
    r.check("and no code is made for it", await RedeemCode.objects.acount(), made)
    r.check("not in a spawn, left at 0", await shown(Origin.SPAWN), False)
    r.check("switched off", await when(enabled=False), False)
    r.check("not started", await when(starts_at=now + timedelta(hours=1)), False)
    r.check("over", await when(expires_at=now), False)
    player, _ = await h.Player.objects.aget_or_create(discord_id=h.ID_ROOT + BLOCK * 1000 + 60)
    await sync(codes.redeem)(code.code, player.pk)
    r.check("used up", await when(max_uses=1), False)
    r.check("still some left", await when(max_uses=2), True)
    await prize.only_balls.aset([luffy])
    r.check("its prize kept for a treasure", [await shown(ball=b) for b in (kaido, luffy)], [False, True])
    await prize.only_balls.aclear()

    limits = config.max_per_day, config.hidden_enabled
    config.max_per_day, config.hidden_enabled, config.main_server_only = 0, False, True
    await config.asave()
    r.check("with the bot's own codes off", await shown(), True)
    r.check("only in the main server when asked", await shown(guild=1), False)
    config.max_per_day, config.hidden_enabled = limits
    config.main_server_only = False
    await config.asave()
    await RedeemCode.objects.filter(pk=code.pk).aupdate(show_catch_chance=50)
    seen = sum([await shown() for _ in range(200)])
    r.ok("half of the catches at 50", 60 <= seen <= 140, seen)
    await RedeemCode.objects.filter(pk=code.pk).aupdate(show_catch_chance=0)


async def shop_discounts(w, cog):
    r.section("shop discounts")
    shop = await GlobalShop.objects.acreate(name=f"{P} shop")
    other = await GlobalShop.objects.acreate(name=f"{P} other")
    ball = h.bd.balls[h.BALL["Kaido"]]
    special = await Special.objects.afirst()
    card = await MerchantItem.objects.acreate(name=f"{P} card", kind="treasure", prize=1000, rarity=1, ball=ball)
    pack = await MerchantItem.objects.acreate(
        name=f"{P} pack", kind="pack", prize=100, rarity=1, special=special, pack_min_rarity=0, pack_max_rarity=99999
    )
    await shop.items.aset([card, pack])
    prize = await Prize.objects.acreate(
        name=f"{P} discount", discount_percent=20, discount_items=2, discount_shop=shop, discount_days=3
    )
    await RedeemCode.objects.acreate(code=f"{P}shop", prize=prize)
    player = await w.player(40, 800)
    text = await typed(w, cog, 40, f"{P}shop")
    r.ok("the player is told where and how", f"20% off 2 items in {P} shop" in text, text)
    uid = w.user(40).id
    r.check("not in another shop", await best_discount(uid, other.pk), None)
    mine = await best_discount(uid, shop.pk)

    async def left() -> int:
        return (await ShopDiscount.objects.aget(pk=mine.pk)).items_left

    opened = h.FakeInteraction(w, w.user(40))
    view = BuyItemView(opened, shop, [card, pack], None, mine)
    await view.source._prepare_once()
    await view.source.format_page(view, await view.source.get_page(0))
    view._update_labels(0)
    await opened.response.send_message("shop", view=view)

    def price() -> str:
        return view.buy_item_select.options[0].description

    r.ok("off until asked for", "OFF" in view.code_button.label and price() == "Price: 1000", price())

    async def pick(item):
        click = h.FakeInteraction(w, w.user(40))
        await BuyItemView.buy_item_select(view, click, SimpleNamespace(values=[str(item.pk)]))
        return click

    click = await pick(card)
    r.ok("full price is too much", "don't have enough" in click.texts()[-1], click.texts())

    async def show_page(interaction, page):
        view.set_options([card, pack])

    view.show_page = show_page
    await BuyItemView.code_button(view, h.FakeInteraction(w, w.user(40)), view.code_button)
    r.ok("on, the prices follow", "ON" in view.code_button.label and "800" in price() and "-20%" in price(), price())
    await h.Player.objects.filter(pk=player.pk).aupdate(money=799)
    await pick(card)
    r.check("a refused purchase spends nothing", (await left(), await w.money(40)), (2, 799))
    await h.Player.objects.filter(pk=player.pk).aupdate(money=1000)
    text = (await pick(card)).texts()[-1]
    r.check("20% off, one item spent", (await left(), await w.money(40)), (1, 200))
    r.ok("and it says why", "Your code: 20% off" in text, text)
    r.ok("the button goes back off", not view.code_on and "1 item)" in view.code_button.label, view.code_button.label)

    view.code_on = True
    click = await pick(pack)
    modal = click.modal
    r.ok(
        "a pack asks how many",
        isinstance(modal, QuantityModal) and "your code covers 1" in modal.summary,
        modal and modal.summary,
    )
    r.check("no more than it covers", modal.most, 1)
    for quantity, expected in (("2", (1, 200)), ("1", (0, 120))):
        modal.quantity._value = quantity
        await modal.on_submit(h.FakeInteraction(w, w.user(40)))
        r.check(f"{quantity} packs at 20% off", (await left(), await w.money(40)), expected)
    r.ok("once spent the button is gone", view.code is None and view.code_button not in view.children)

    r.section("happy hour and races")
    half = await ShopDiscount.objects.acreate(
        player=player, percent=20, items_left=1, expires_at=h.timezone.now() + timedelta(days=1)
    )
    shop.happy_hour_minutes, shop.happy_hour_discount_percent, shop.announced_at = 60, 50, h.timezone.now()
    r.check("a better happy hour is used instead", purchase.discount_for(shop, half), (50, None))
    shop.happy_hour_discount_percent = 10
    r.check("a worse one is not", purchase.discount_for(shop, half), (20, half))
    await h.Player.objects.filter(pk=player.pk).aupdate(money=100000)

    async def buy():
        try:
            async with purchase.covered_by(half):
                await purchase.buy_item(w.bot, await w.player(40), card, discount_percent=20)
            return "sold"
        except purchase.PurchaseError:
            return "refused"

    out = await h.asyncio.gather(*(buy() for _ in range(5)))
    r.check("five purchases on one discount", sorted(out), ["refused"] * 4 + ["sold"])
    r.check("one is paid", await w.money(40), 99200)
    await ShopDiscount.objects.filter(pk=half.pk).aupdate(items_left=1, expires_at=h.timezone.now())
    r.check("expired, it is not offered", await best_discount(uid, shop.pk), None)
    r.check("nor taken", await buy(), "refused")


def refused(model) -> bool:
    try:
        model.full_clean()
    except ValidationError:
        return True
    return False


def panel():
    r.section("the panel")
    r.ok("a prize that gives nothing", refused(Prize(name=f"{P} x")))
    r.ok("a text without the code", refused(RedeemSettings(text="hello")))
    r.ok("the default settings pass", not refused(RedeemSettings()))
    prize = Prize.objects.get(name=f"{P} berries")
    r.ok("the same code in other capitals", refused(RedeemCode(code=f"{P}NEWYEAR", prize=prize)))
    r.ok("a code with a space", refused(RedeemCode(code="a b", prize=prize)))
    boss = get_user_model().objects.create_superuser(username=P, password=None)
    client = Client(HTTP_HOST="localhost")
    client.force_login(boss)
    for name in ("redeemsettings", "prize", "redeemcode", "redemption", "shopdiscount"):
        page = client.get(reverse(f"admin:redeem_app_{name}_changelist"))
        r.check(f"{name}: the list opens", page.status_code, 200)
        if name != "redemption":
            page = client.get(reverse(f"admin:redeem_app_{name}_add"))
            r.check(f"{name}: the form opens", page.status_code, 200)
    code = RedeemCode.objects.filter(prize=prize).first()
    r.check("a code opens", client.get(reverse("admin:redeem_app_redeemcode_change", args=[code.pk])).status_code, 200)
    page = client.post(
        reverse("admin:redeem_app_redeemcode_add"),
        {
            "code": f"{P}made",
            "prize": prize.pk,
            "enabled": "on",
            "uses_per_player": 2,
            "show_spawn_chance": 0,
            "show_catch_chance": 50,
        },
    )
    made = RedeemCode.objects.filter(code=f"{P}made").first()
    r.check("one is made from the panel", (page.status_code, made and made.origin), (302, "staff"))


async def main(w: h.World):
    await sync(clear_rows)()
    cog = RedeemCog(w.bot)
    try:
        await staff_codes(w, cog)
        await races(w)
        await treasures(w, cog)
        await hidden(w, cog)
        await shop_discounts(w, cog)
        await sync(panel)()
    finally:
        await sync(clear_rows)()


h.run(BLOCK, main)
r.finish()
