"""
The global shop of the merchant: what a player sees first, and how they learn there is more.

The real `/merchant global buy` and `/merchant global shop`, on a shop this file creates and removes, stocked
like the Christmas one: boosts first, more than a menu's 25 lines, and a treasure added once stocks had moved.
"""

import sys

sys.path.insert(0, "/work/battle_tests")
from datetime import timedelta  # noqa: E402

import harness as h  # noqa: E402
from eventshop_app.models import Boost, BoostKind  # noqa: E402
from merchant_app.models import GlobalShop, MerchantItem  # noqa: E402
from merchant_ext.package import cog as merchant_cog  # noqa: E402
from merchant_ext.package.components import BuyItemView  # noqa: E402

BLOCK = 59
r = h.Report("t59_shop_order")
PREFIX = "ZZTEST59 "
Kind = MerchantItem.Kind


def clean_up():
    GlobalShop.objects.filter(name__startswith=PREFIX).delete()
    MerchantItem.objects.filter(name__startswith=PREFIX).delete()
    Boost.objects.filter(name__startswith=PREFIX).delete()


def build() -> GlobalShop:
    shop = GlobalShop.objects.create(name=PREFIX + "shop", banner="none.png")
    boost = Boost.objects.create(name=PREFIX + "Blizzard", kind=BoostKind.RARITY, magnitude=25)
    ball = h.BALL["Nami"]

    def add(name: str, kind, price: int, **more):
        item = MerchantItem.objects.create(name=PREFIX + name, kind=kind, prize=price, rarity=0, **more)
        shop.items.add(item)
        return item

    for n in range(4):
        add(f"boost {n}", Kind.BOOST, 10 + n, boost=boost)
    cards = [add(f"card {n:02}", Kind.TREASURE, 1000 - n, ball_id=ball, stock=10) for n in range(26)]
    for n in range(4):
        add(f"pack {n}", Kind.PACK, 20 + n, special_id=next(iter(h.SPECIAL.values())))
    for card in cards[::2]:
        MerchantItem.objects.filter(pk=card.pk).update(stock=9)
    add("Hajrudin", Kind.TREASURE, 300, ball_id=ball, stock=5)
    add("gone", Kind.TREASURE, 1, ball_id=ball, stock=0)
    add("over", Kind.TREASURE, 3, ball_id=ball, end_date=h.timezone.now() - timedelta(days=1))
    add("later", Kind.TREASURE, 2, ball_id=ball, start_date=h.timezone.now() + timedelta(days=1))
    return shop


def panel_states() -> dict[str, int]:
    """How many of this file's items each state of the panel's filter shows, through the real page."""
    from django.contrib.admin.sites import site
    from django.contrib.auth import get_user_model
    from django.test import RequestFactory

    found = {}
    for state in ("on", "soon", "ended", "sold_out", "no_shop"):
        request = RequestFactory().get("/", {"sale": state, "q": PREFIX.strip()})
        request.user = get_user_model()(is_superuser=True, is_staff=True, is_active=True)
        page = site._registry[MerchantItem].get_changelist_instance(request)
        found[state] = page.queryset.count()
    return found


async def main(w: h.World):
    await h.sync_to_async(clean_up)()
    started = []

    async def start(view, **kwargs):
        started.append(view)

    real_buy, real_pages = BuyItemView.start, merchant_cog.Pages.start
    try:
        shop = await h.sync_to_async(build)()
        cog = merchant_cog.Merchant(w.bot)
        BuyItemView.start = merchant_cog.Pages.start = start
        interaction = h.FakeInteraction(w, h.FakeUser(h.ID_ROOT + BLOCK * 1000, "buyer"))

        r.section("the buy menu")
        await merchant_cog.Merchant.global_buy.callback(cog, interaction, shop)
        menu = started.pop()
        pages = []
        for number in range(menu.source.get_max_pages()):
            menu.current_page = number
            await menu._get_kwargs_from_page(await menu.source.get_page(number))
            select = menu.buy_item_select
            pages.append(([option.label.removeprefix(PREFIX) for option in select.options], select.placeholder))
        lines = [label for labels, _ in pages for label in labels]
        r.check("two pages, 25 lines on the first", [len(labels) for labels, _ in pages], [25, 10])
        r.check("the treasure added last, the cheapest one, opens the menu", lines[0], "Hajrudin")
        r.check("the first page holds nothing but treasures", {x.split()[0] for x in pages[0][0]}, {"card", "Hajrudin"})
        r.check(
            "packs then boosts close it, from the cheapest up",
            lines[-8:],
            [f"pack {n}" for n in range(4)] + [f"boost {n}" for n in range(4)],
        )
        r.check("sold out and not yet on sale are left out", {"gone", "later", "over"} & set(lines), set())
        r.check(
            "each page says there is another",
            [placeholder for _, placeholder in pages],
            [f"Select an item to buy (page {n} of 2, use Next for more)" for n in (1, 2)],
        )

        r.section("the shop window")
        interaction = h.FakeInteraction(w, h.FakeUser(h.ID_ROOT + BLOCK * 1000, "buyer"))
        await merchant_cog.Merchant.global_shop.callback(cog, interaction, shop)
        entries = {name.removeprefix(PREFIX): text for name, text in started.pop().source.entries}
        r.check("same order", [x for x in entries if x not in ("gone", "later")], lines)
        r.ok("ended: not listed at all", "over" not in entries, sorted(entries))
        r.ok("not started: said, with its date", "Not on sale yet, starts <t:" in entries["later"], entries["later"])
        r.ok("sold out: said once", "Sold out" in entries["gone"] and "Not on sale" not in entries["gone"])
        r.ok("on sale: nothing added", "Not on sale" not in entries["Hajrudin"])
        await shop.items.all().aupdate(end_date=h.timezone.now() - timedelta(hours=1))
        interaction = h.FakeInteraction(w, h.FakeUser(h.ID_ROOT + BLOCK * 1000, "buyer"))
        await merchant_cog.Merchant.global_shop.callback(cog, interaction, shop)
        r.check("everything ended: no window to open", started, [])

        r.section("the panel")
        states = await h.sync_to_async(panel_states)()
        r.check("ended", states["ended"], 36 + 2)
        r.check("on sale", states["on"], 0)
        r.check("not started", states["soon"], 1)
        r.check("sold out", states["sold_out"], 1)
        r.check("in no shop", states["no_shop"], 0)
    finally:
        BuyItemView.start, merchant_cog.Pages.start = real_buy, real_pages
        await h.sync_to_async(clean_up)()


h.run(BLOCK, main)
r.finish()
