"""
Weekend of 19-20 December 2026: five wanted posters wearing the Christmas 2026 special, and a Water 7 &
Enies Lobby global shop of fifteen treasures wearing Christmas 2026, one per player, seven in Snowflakes and
eight in berries.

A dry run unless APPLY=1, and refused if the shop or one of its items already exists. Run from ~/OpDex/OnePieceDex:

    docker compose exec -T admin-panel python3 -m django shell < scripts/weekend_water7_2026_12.py
    docker compose exec -T -e APPLY=1 admin-panel python3 -m django shell < scripts/weekend_water7_2026_12.py

then `op.merchant reloadcache` on Discord. One-off.
"""

import os
from datetime import datetime
from datetime import timezone as tz

from django.db import transaction
from eventpass_app.models import EventPass
from merchant_app.models import GlobalShop, MerchantItem

from bd_models.models import Ball, Bounty, Special

APPLY = os.environ.get("APPLY") == "1"


def U(year: int, month: int, day: int, hour: int, minute: int) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=tz.utc)


SHOP = "Water 7 & Enies Lobby 🚂"
SHOP_TEXT = "The Sea Train is in! CP9, the Galley-La shipwrights and the Franky Family are up for grabs."
ENDS = U(2027, 1, 5, 23, 59)
WEEKEND_END = U(2026, 12, 20, 22, 0)  # Sunday 11pm Paris

# (treasure, reward, opens at UTC, poster text)
BOUNTIES = [
    (
        "Kalifa",
        50000,
        U(2026, 12, 19, 9, 0),
        "The Galley-La secretary had a second job all along. Fifty thousand berries to whoever brings her in.",
    ),
    (
        "Jabra",
        75000,
        U(2026, 12, 19, 14, 0),
        "The wolf of CP9 slipped off the Sea Train. Seventy-five thousand berries.",
    ),
    (
        "Kaku",
        100000,
        U(2026, 12, 19, 19, 0),
        "A giraffe with a square nose was seen on the rooftops of Water 7. One hundred thousand berries.",
    ),
    (
        "Franky",
        120000,
        U(2026, 12, 20, 9, 0),
        "The cyborg is SUPER wanted this Christmas. One hundred and twenty thousand berries.",
    ),
    (
        "Rob Lucci",
        150000,
        U(2026, 12, 20, 14, 0),
        "The strongest of CP9 is loose on the Tower of Justice. One hundred and fifty thousand berries.",
    ),
]
# (treasure, item name, snowflakes, berries, stock, limit per player); every item wears Christmas 2026, one per player
ITEMS = [
    ("Rob Lucci", "Rob Lucci 🎄", 500, None, 5, 1),
    ("Kaku", "Kaku 🎄", 350, None, 7, 1),
    ("Jabra", "Jabra 🎄", 220, None, 7, 1),
    ("Kalifa", "Kalifa 🎄", 100, None, 10, 1),
    ("Kumadori", "Kumadori 🎄", 100, None, 10, 1),
    ("Blueno", "Blueno 🎄", 100, None, 10, 1),
    ("Spandam", "Spandam 🎄", 80, None, 10, 1),
    ("Franky", "Franky 🎄", None, 30000, None, 1),
    ("Funkfreed (Elephant)", "Funkfreed 🎄", None, 6000, 20, 1),
    ("Yokozuna", "Yokozuna 🎄", None, 5000, 20, 1),
    ("Tom", "Tom 🎄", None, 4500, None, 1),
    ("Fukurou", "Fukurou 🎄", None, 4000, None, 1),
    ("Paulie", "Paulie 🎄", None, 4000, None, 1),
    ("Kokoro", "Kokoro 🎄", None, 3500, None, 1),
    ("Chimney", "Chimney 🎄", None, 3500, None, 1),
]

problems = []
balls = {}
for name in {b[0] for b in BOUNTIES} | {i[0] for i in ITEMS}:
    ball = Ball.objects.filter(country__iexact=name).first()
    if ball is None:
        problems.append(f"no treasure called {name!r}")
    balls[name] = ball
special = Special.objects.filter(name__iexact="Christmas 2026").first()
event_pass = EventPass.objects.filter(name__iexact="Christmas 2026").first()
if special is None:
    problems.append("no special 'Christmas 2026'")
if event_pass is None:
    problems.append("no pass 'Christmas 2026'")
if GlobalShop.objects.filter(name=SHOP).exists():
    problems.append(f"shop {SHOP!r} already exists")
for _, item, *_ in ITEMS:
    if MerchantItem.objects.filter(name=item).exists():
        problems.append(f"item {item!r} already exists")
for name, *_ in BOUNTIES:
    if balls.get(name) and not balls[name].enabled:
        problems.append(f"{name} is disabled, it never spawns: no bounty")
for p in problems:
    print("!!", p)

transaction.set_autocommit(False)
try:
    if not problems:
        print("== WANTED (special Christmas 2026, main server, until Sun 20 22:00 UTC)")
        for name, reward, opens, text in BOUNTIES:
            b = Bounty(
                ball=balls[name],
                reward=reward,
                special=special,
                starts_at=opens,
                ends_at=WEEKEND_END,
                announce_to="main",
                announcement_text=text,
            )
            b.full_clean()
            b.save()
            print(f"  {name:12} {reward:>7,} berries  opens {opens:%a %d %H:%M} UTC")
        shop = GlobalShop(name=SHOP, announcement_text=SHOP_TEXT)
        shop.full_clean()
        shop.save()
        print(f"== SHOP {SHOP} (until {ENDS:%d/%m/%Y})")
        for ball_name, item, flakes, berries, stock, limit in ITEMS:
            it = MerchantItem(
                name=item,
                kind="treasure",
                ball=balls[ball_name],
                rarity=0,
                special=special,
                price_currency=flakes,
                prize=berries,
                event_pass=event_pass if flakes else None,
                stock=stock,
                per_player_limit=limit,
                end_date=ENDS,
            )
            it.full_clean()
            it.save()
            shop.items.add(it)
            price = f"{flakes} Snowflakes" if flakes else f"{berries:,} berries"
            print(f"  {item:22} {price:>17}  stock {stock or '-':>3}  max {limit}/player")
    print(f"{len(BOUNTIES)} wanted, {len(ITEMS)} items, {len(problems)} problem(s)")
    if APPLY and not problems:
        transaction.commit()
        print("WRITTEN. Now run op.merchant reloadcache on Discord.")
    else:
        transaction.rollback()
        print("DRY RUN, nothing written (APPLY=1 to write)")
finally:
    transaction.set_autocommit(True)
