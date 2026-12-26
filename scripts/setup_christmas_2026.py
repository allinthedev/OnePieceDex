"""
Everything the Christmas 2026 pass leans on, created in one go:

- the Christmas shop: four boosts, the Christmas cards and four random packs, all sold for snowflakes
- the advent calendar: 25 doors, five streaks and a few surprises
- the Winter War: its scale of points and its reward ladder
- the wanted posters: seven heads over the month
- the hunt: the four Stones of Drum

Load the pass first (`eventexample/christmas_2026.json`): the shop is priced in its currency and the
calendar belongs to it. Then, through the panel container's Django shell, which needs nothing rebuilt
since the file is piped in:

    # what it would create, writing nothing
    docker compose exec -T admin-panel python3 -m django shell < scripts/setup_christmas_2026.py

    # and for real
    docker compose exec -T -e APPLY=1 admin-panel python3 -m django shell < scripts/setup_christmas_2026.py

Everything happens in one transaction, rolled back unless APPLY=1. Nothing is ever overwritten: a boost, a
shop item, a calendar, a war, a poster or a stone that already exists under the same name or window is
reported and left exactly as it is. So a second run is safe, and whatever was tuned in the panel since the
first one stays tuned.

Environment:
    APPLY=1        write it. Without this nothing is kept.
    PASS=...       the pass, "Christmas 2026" by default.
    SPECIAL=...    the special the cards are sold and given with, "Christmas 2026" by default.
    ONLY=...       a comma-separated choice among shop, advent, war, posters, hunt. Everything by default.

The figures are a starting point, not a balance carved in stone: every one of them is a field of the panel.
What sets the pace is the pass. It hands out about 2,100 snowflakes to a player who only does what each step
requires, and close to 6,800 to one who does everything every day.
"""

import os
from datetime import date, datetime
from datetime import timezone as dt_timezone

from advent_app.models import AdventCalendar, AdventDoor, AdventStreak, AdventSurprise
from collector_app.models import CollectorTierLevel
from crew_app.models import CrewWar, CrewWarReward, CrewWarRewardCard, CrewWarRule
from django.core.exceptions import ValidationError
from django.db import transaction
from eventpass_app.loader import PassLoader
from eventpass_app.models import EventPass
from eventshop_app.models import Boost, BoostKind
from hunt_app.models import Hunt, Poneglyph, PoneglyphRequirement
from merchant_app.models import GlobalShop, MerchantItem

from bd_models.enums import AnnouncementScope
from bd_models.models import Ball, Bounty, Special
from settings.models import Settings

APPLY = os.environ.get("APPLY") == "1"
PASS_NAME = os.environ.get("PASS", "Christmas 2026").strip()
SPECIAL_NAME = os.environ.get("SPECIAL", "Christmas 2026").strip()
ONLY = {part.strip() for part in os.environ.get("ONLY", "").split(",") if part.strip()}
PARTS = ("shop", "advent", "war", "posters", "hunt")


def utc(day: int, hour: int = 0, minute: int = 0, month: int = 12, year: int = 2026) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=dt_timezone.utc)


EVENT_START = utc(1, 0, 1)
EVENT_END = utc(26, 23, 59)
# the shop stays open for as long as the pass can still be claimed: snowflakes won on the last day are spent
CLAIMS_END = utc(5, 23, 59, month=1, year=2027)

# ── the shop ─────────────────────────────────────────────────────────────────────────────────────────────

SHOP_NAME = "Christmas shop"

# (name, emoji, kind, description, magnitude, minutes, spawns, price, limit per player)
BOOSTS = [
    (
        "Blizzard",
        "🌨️",
        BoostKind.RARITY,
        "For 1 hour, rare treasures spawn more often on the main server.",
        30,
        60,
        0,
        250,
        0,
    ),
    (
        "Christmas spirit",
        "🎄",
        BoostKind.SPECIAL,
        "For 1 hour, catches on the main server have more chance to be a Christmas treasure.",
        50,
        60,
        0,
        200,
        0,
    ),
    (
        "Gift rain",
        "🎁",
        BoostKind.SPAWN_PARTY,
        "Treasures spawn one after another in the main server's spawn channel. The first player to catch one keeps it.",
        0,
        20,
        5,
        150,
        2,
    ),
    (
        "Full purse",
        "💰",
        BoostKind.BERRIES,
        "For 1 hour, every catch on the main server pays more berries.",
        50,
        60,
        0,
        100,
        0,
    ),
]

# (treasure, price in snowflakes, limit per player, stock for everybody). The price follows the rarity; the
# limit is what keeps one player from emptying the cheap shelves into the trade market, and the stock on the
# last line is what makes it a race.
CARDS = [
    ("Miss Merry Christmas (Drophy)", 60, 5, None),
    ("Wapol", 60, 5, None),
    ("Dr. Kureha", 80, 5, None),
    ("Doctor Hiriluk", 80, 5, None),
    ("Iceburg", 100, 5, None),
    ("Charlotte Pudding", 100, 5, None),
    ("Dalton", 100, 5, None),
    ("Mogu Mogu no Mi (Mole Mole)", 110, 5, None),
    ("Bison", 110, 5, None),
    ("Monet", 120, 5, None),
    ("Uta", 150, 5, None),
    ("Baku Baku no Mi (Munch Munch)", 180, 3, None),
    ("Uta Uta no Mi (Sing Sing)", 220, 3, None),
    ("Hito Hito no Mi (Human Human)", 240, 3, None),
    ("Bepo", 250, 3, None),
    ("Carrot", 250, 3, None),
    ("Perona", 250, 3, None),
    ("Yuki Yuki no Mi (Snow Snow)", 400, 2, None),
    ("Brook", 450, 2, None),
    ("Tony Tony Chopper", 500, 2, None),
    ("Soul Solid", 500, 2, None),
    ("St. Ethanbaron V. Nusjuro", 700, 1, None),
    ("Yamato", 900, 1, None),
    ("Okuchi no Makami", 1000, 1, None),
    ("Bakotsu", 1100, 1, None),
    ("Kuzan", 1800, 1, None),
    ("Hie Hie no Mi (Chilly Chilly)", 2500, 1, 10),
]

# (name, minimum rarity, maximum rarity, price in snowflakes, limit per player). One random treasure of the
# range, always wearing the special. A LOWER rarity is a RARER treasure, both bounds are included and None
# leaves a side open; the treasures at rarity 1 are left out of the last one on purpose. Each pack is priced
# under the cards of its own range, since the player does not choose: the cards go from 60 around rarity 190
# to 180 around 90, from 220 to 400 between 67 and 39, and from 450 at 33 up to 2,500 at 7.
PACKS = [
    ("Stocking pack 🧦 (rarity 200 and above)", 200, None, 40, 10),
    ("Sleigh pack 🛷 (rarity 75 to 199)", 75, 199, 70, 10),
    ("Reindeer pack 🦌 (rarity 35 to 74)", 35, 74, 200, 5),
    ("Star pack ⭐ (rarity 2 to 34)", 2, 34, 600, 3),
]

# ── the advent calendar ──────────────────────────────────────────────────────────────────────────────────

CALENDAR_NAME = "Advent Calendar 2026"
CALENDAR_START = date(2026, 12, 1)
DOORS = 25
# berries to buy open a door whose day has gone by
CATCH_UP_PRICE = 2500
SURPRISE_CHANCE = 0.15

# day: (reward, line said when the door opens). A reward is written as in a pass file.
DOOR_REWARDS = {
    1: (
        {"currency": 10, "berries": 500},
        "Welcome to the advent calendar! Come back every day until 25 December: one new door a day.",
    ),
    2: ({"cards": ["Miss Merry Christmas (Drophy)"]}, "A Christmas card today. A new door opens tomorrow."),
    3: ({"currency": 15}, "Snowflakes are spent in the Christmas shop."),
    4: ({"cards": ["Wapol"]}, "A Christmas card today."),
    5: ({"berries": 1500}, "Berries today. Opening 5 doors in total gives a bonus gift."),
    6: ({"cards": ["Doctor Hiriluk"], "currency": 20}, "A Christmas card and snowflakes today."),
    7: ({"currency": 15}, "Missed a door? Open it later with `/advent catchup`, for berries."),
    8: ({"cards": ["Mogu Mogu no Mi (Mole Mole)"]}, "A Christmas card today."),
    9: ({"berries": 2000}, "Berries today."),
    10: ({"cards": ["Dr. Kureha"]}, "A Christmas card today. Opening 10 doors in total gives a bonus gift."),
    11: ({"currency": 20}, "Snowflakes today. Spend them in the Christmas shop."),
    12: ({"cards": ["Iceburg"]}, "A Christmas card today. You are halfway through the calendar."),
    13: ({"currency": 10, "berries": 2500}, "Snowflakes and berries today."),
    14: ({"cards": ["Dalton"]}, "A Christmas card today."),
    15: ({"currency": 25}, "Snowflakes today. Opening 15 doors in total gives a bonus card."),
    16: ({"cards": ["Bison"]}, "A Christmas card today."),
    17: ({"berries": 3000}, "Berries today."),
    18: ({"cards": ["Monet"]}, "A Christmas card today."),
    19: ({"currency": 30}, "Snowflakes today."),
    20: ({"cards": ["Uta"]}, "A Christmas card today. Opening 20 doors in total gives a bonus card. 5 doors left."),
    21: ({"currency": 20, "berries": 4000}, "Snowflakes and berries today."),
    22: ({"cards": ["Carrot"]}, "A Christmas card today. 3 doors left."),
    23: ({"cards": ["Bepo"]}, "A Christmas card today. 2 doors left."),
    24: (
        {"cards": ["Tony Tony Chopper"], "currency": 40},
        "A Christmas card and snowflakes today. It is Chopper's birthday! The last door opens tomorrow. 🦌",
    ),
    25: (
        {"cards": ["Yuki Yuki no Mi (Snow Snow)"], "currency": 50, "berries": 5000},
        "Merry Christmas! This is the last door. Opening all 25 doors gives a final bonus. 🎄",
    ),
}

# doors opened: (reward, line)
STREAKS = {
    5: ({"currency": 30}, "Bonus for opening 5 doors. The next bonus is at 10 doors."),
    10: ({"currency": 50, "berries": 3000}, "Bonus for opening 10 doors. The next bonus is at 15 doors."),
    15: ({"cards": ["Baku Baku no Mi (Munch Munch)"]}, "Bonus for opening 15 doors. The next bonus is at 20 doors."),
    20: (
        {"cards": ["Hito Hito no Mi (Human Human)"], "currency": 80},
        "Bonus for opening 20 doors. The last bonus is at 25 doors.",
    ),
    25: (
        {"cards": ["Soul Solid"], "currency": 150},
        "Bonus for opening all 25 doors. Thank you for playing every day!",
    ),
}

# (name, emoji, what the player reads, weight, reward or None, boost name or None, once per player)
SURPRISES = [
    (
        "A snowball to the face",
        "☃️",
        "A bonus on top of today's gift: extra snowflakes, for you only.",
        4,
        {"currency": 15},
        None,
        False,
    ),
    (
        "Lapahn tracks",
        "🐇",
        "A bonus on top of today's gift: extra berries, for you only.",
        3,
        {"berries": 1500},
        None,
        False,
    ),
    (
        "Cherry blossoms in the snow",
        "🌸",
        "You started a boost for everyone on the main server: for 1 hour, catches have more chance to be a "
        "Christmas treasure.",
        1,
        None,
        "Christmas spirit",
        False,
    ),
    (
        "A parcel fell off the sleigh",
        "🎁",
        "You started a boost for everyone on the main server: treasures spawn one after another in the spawn channel.",
        1,
        None,
        "Gift rain",
        False,
    ),
]

# ── the Winter War ───────────────────────────────────────────────────────────────────────────────────────

WAR_NAME = "The Winter War — Christmas 2026"
WAR_START = utc(12, 19)
WAR_END = utc(19, 19)
WAR_DESCRIPTION = (
    "One week of snow, every crew, one table. Every treasure caught, every card crafted, every battle won, "
    "every wanted head and every stone of Drum scores for the flag you fly. The crew at the top takes the "
    "table, and the players who carried their crew are paid whether their crew wins or not."
)

Source = CrewWarRule.Source
# (source, points, daily cap, minimum value, collector tier level or None)
RULES = [
    (Source.HUNT_COMPLETED, 150, 0, 0, None),
    (Source.BOUNTY_CLAIMED, 75, 0, 0, None),
    (Source.PONEGLYPH_CLAIMED, 40, 0, 0, None),
    (Source.BOSS_WIN, 50, 0, 0, None),
    (Source.BOSS_PLAYED, 10, 0, 0, None),
    (Source.BATTLE_WIN, 5, 25, 0, None),
    # on top of the win itself: a win with 5,000 berries or more staked pays 5 + 5. The minimum is what keeps
    # two friends from passing one berry back and forth
    (Source.BATTLE_WAGER_WIN, 5, 15, 5_000, None),
    (Source.BATTLE_PLAYED, 2, 10, 0, None),
    (Source.CRAFT, 30, 90, 0, "Elemental"),
    (Source.CRAFT, 15, 60, 0, None),
    (Source.CATCH_SPECIAL, 5, 50, 0, None),
    (Source.CATCH, 1, 40, 0, None),
    (Source.FRIEND, 5, 10, 0, None),
    # no minimum on trade and gift: they move no berries, so any minimum stops them scoring
    (Source.TRADE, 3, 15, 0, None),
    (Source.GIFT, 1, 5, 0, None),
    (Source.MERCHANT_BUY, 5, 20, 0, None),
    # a purchase paid in snowflakes is a merchant purchase too: it scores the line above and this one, 8 in all
    (Source.EVENT_SHOP_BUY, 3, 15, 0, None),
    (Source.AUCTION_WON, 5, 20, 10_000, None),
    (Source.AUCTION_SOLD, 5, 20, 10_000, None),
    (Source.AUGMENT, 3, 15, 0, None),
    (Source.SHOP_BUY, 3, 15, 0, None),
    (Source.PACK_BUY, 3, 15, 0, None),
    (Source.AUCTION_CREATE, 2, 10, 10_000, None),
    (Source.SELL, 1, 10, 5_000, None),
    (Source.AUCTION_BID, 1, 5, 10_000, None),
    (Source.WEEKLY_PACK, 15, 15, 0, None),
    (Source.PLAYED, 10, 10, 0, None),
    (Source.DAILY_BERRIES, 5, 5, 0, None),
    (Source.DAILY_PACK, 5, 5, 0, None),
    # the calendar: one door a day scores, however many are bought open with /advent catchup. The last door
    # opens on the 25th and this war ends on the 19th, so the line for the whole calendar pays nothing unless
    # the war is moved or extended: it is here so that a war that does run over Christmas has it priced
    (Source.ADVENT_OPEN, 5, 5, 0, None),
    (Source.ADVENT_COMPLETE, 100, 0, 0, None),
    # the Secret Santa: each step happens once, the caps only say so. Wrapping is the one that costs a card
    (Source.SANTA_JOIN, 10, 10, 0, None),
    (Source.SANTA_GIFT, 30, 30, 0, None),
    (Source.SANTA_OPEN, 10, 10, 0, None),
    # a vote is allowed every twelve hours
    (Source.VOTE, 5, 10, 0, None),
    (Source.ACHIEVEMENT_UNLOCK, 10, 30, 0, None),
]

Scope = CrewWarReward.Scope
# (scope, threshold, name, berries, line said, treasure handed over or None, medal special or None, snowflakes)
# The snowflakes are small next to the pass itself (about 1,050 at the very best, for 6,780 in the pass): the
# war tops a wallet up, it does not replace the quests.
LADDER = [
    (Scope.PLAYER, 1, "Snowball thrower", 15_000, "You flew the flag. That already counts.", None, None, 30),
    (Scope.PLAYER, 150, "Sled driver", 35_000, "You carried your share through the snow.", None, None, 60),
    (Scope.PLAYER, 400, "Ice breaker", 75_000, "The frozen sea knows your name now.", "Bepo", None, 120),
    (Scope.PLAYER, 900, "Winter warlord", 150_000, "Few crews had someone like you.", "Yamato", "Silver Medal", 200),
    (
        Scope.PLAYER,
        1_800,
        "Emperor of the ice",
        300_000,
        "One week. You did not join this war, you were it.",
        "Kuzan",
        "Gold Medal",
        350,
    ),
    (Scope.CREW, 1, "They took the winter", 150_000, "", "Charlotte Linlin (Big Mom)", "Gold Medal", 250),
    (Scope.CREW, 2, "Second through the snow", 100_000, "", "Perona", "Silver Medal", 150),
    (Scope.CREW, 3, "Third flag standing", 60_000, "", "Carrot", "Bronze Medal", 100),
    (Scope.CREW, 0, "Took the field", 15_000, "", None, None, 40),
]

# ── the wanted posters ───────────────────────────────────────────────────────────────────────────────────

# (starts, ends, treasure, berries, what the poster says)
POSTERS = [
    (
        utc(2, 19),
        utc(4, 19),
        "Wapol",
        50_000,
        "Wanted for eating a whole kingdom's Christmas dinner. Fifty thousand, and he is slow.",
    ),
    (
        utc(6, 19),
        utc(8, 19),
        "Miss Merry Christmas (Drophy)",
        60_000,
        "She dug under the tree and left with the presents. Sixty thousand berries.",
    ),
    (
        utc(10, 19),
        utc(12, 19),
        "Dalton",
        80_000,
        "Wanted alive: Drum needs its guardian back before the war opens. Eighty thousand.",
    ),
    (
        utc(14, 19),
        utc(16, 19),
        "Monet",
        100_000,
        "A harpy in a snowstorm. One hundred thousand to whoever can tell her from the weather.",
    ),
    (
        utc(18, 19),
        utc(20, 19),
        "Bepo",
        150_000,
        "A polar bear last seen apologising. One hundred and fifty thousand berries.",
    ),
    (
        utc(22, 19),
        utc(24, 19),
        "Tony Tony Chopper",
        250_000,
        "The reindeer is missing two days before Christmas. A quarter of a million. He is not a raccoon dog.",
    ),
    (
        utc(24, 19),
        utc(26, 19),
        "Kuzan",
        500_000,
        "The last poster of the year and the biggest: half a million on the man who froze the sea. It closes "
        "on the 26th.",
    ),
]

# ── the hunt ─────────────────────────────────────────────────────────────────────────────────────────────

HUNT_NAME = "The Stones of Drum"
HUNT_START = utc(5, 19)
HUNT_END = utc(26, 19)
HUNT_DESCRIPTION = (
    "Four stones were found under the snow of Drum the week the calendar went up. Two can be read today, a "
    "third surfaces when the war opens, and the last one without a word. Each asks for a set of the island's "
    "own: gather, trade, hand in. Every member who claims a stone is paid in full, and the crew takes a fifth "
    "on top."
)
HUNT_REWARD_BERRIES = 200_000
HUNT_REWARD_CARD = "Brook"

# (name, position, opens, announced where, hint, [(treasure, copies, handed in for good)])
STONES = [
    (
        "The Castle Stone",
        1,
        None,
        "",
        "Carved into the foundations of the castle on the mountain. It lists the island's doctors, and the "
        "king who chased them out.",
        [("Dr. Kureha", 1, True), ("Doctor Hiriluk", 1, True), ("Wapol", 1, True)],
    ),
    (
        "The Snowfield Stone",
        2,
        None,
        "",
        "Half buried on the plain. Whoever wrote it knew the guardian, the harpy and the mole.",
        [("Dalton", 1, True), ("Monet", 1, True), ("Miss Merry Christmas (Drophy)", 1, True)],
    ),
    (
        "The Summit Stone",
        3,
        WAR_START,
        "",
        "At the very top, where the air is thin. It only asks to be shown the right company: nothing is taken.",
        [("Tony Tony Chopper", 1, False), ("Carrot", 1, False), ("Bepo", 1, False)],
    ),
    (
        "The Frozen Stone",
        4,
        WAR_END,
        AnnouncementScope.NONE,
        "Nobody announced this one. It was under the ice the whole time.",
        [("Yuki Yuki no Mi (Snow Snow)", 1, False), ("Perona", 1, False)],
    ),
]


class Rollback(Exception):
    """Raised at the end of a dry run, so the transaction leaves nothing behind."""


notes: list[str] = []
made: dict[str, int] = {}


def say(line: str = "") -> None:
    print(line)


def warn(line: str) -> None:
    notes.append(line)
    print(f"  ! {line}")


def count(what: str, by: int = 1) -> None:
    made[what] = made.get(what, 0) + by


def wanted(part: str) -> bool:
    return not ONLY or part in ONLY


def treasure(name: str) -> Ball | None:
    """A treasure by its exact name. A missing one is reported once and whatever needed it is skipped."""
    found = Ball.objects.filter(country=name).first()
    if found is None:
        warn(f"No treasure is called {name!r}: whatever needed it was skipped.")
    elif not found.enabled:
        warn(f"{name!r} is retired from the dex: it was used all the same, check that this is wanted.")
    return found


unknown = ONLY - set(PARTS)
if unknown:
    raise SystemExit(f"ONLY takes {', '.join(PARTS)}: {', '.join(sorted(unknown))} is not one of them.")

try:
    with transaction.atomic():
        say("=" * 78)
        say(f"CHRISTMAS 2026 — {'WRITING' if APPLY else 'DRY RUN, nothing will be kept'}")
        say("=" * 78)

        # -- what has to be true before any of this is worth creating --------------------------------------

        say("")
        say("Before anything else")
        event_pass = EventPass.objects.filter(name=PASS_NAME).first()
        if event_pass is None:
            raise SystemExit(f"No pass named {PASS_NAME!r}. Load eventexample/christmas_2026.json first.")
        if not event_pass.currency_name:
            raise SystemExit(f"{PASS_NAME!r} has no currency, and the whole shop is priced in it.")
        say(f"  pass    : {event_pass.name} ({event_pass.get_status_display().lower()})")
        say(f"  currency: {event_pass.currency_emoji} {event_pass.currency_name}")
        special = Special.objects.filter(name=SPECIAL_NAME).first()
        if special is None:
            warn(f"No special named {SPECIAL_NAME!r}: the cards are sold and given plain until it exists.")
        else:
            say(f"  special : {special.name}")
            if not special.rarity:
                warn(
                    f"{special.name!r} has a rarity of 0: it never drops on a catch, so no quest asking to catch "
                    "one can be done."
                )
        panel = Settings.objects.first()
        if panel is None or not panel.main_server_id:
            warn("No main server is set: everything announced 'on the main server only' goes nowhere.")
        medals = {
            name: Special.objects.filter(name__iexact=name).first()
            for name in ("Gold Medal", "Silver Medal", "Bronze Medal")
        }
        poster_special = Special.objects.filter(name__iexact="Wanted").first()

        # rewards are written like in a pass file and built by the pass loader itself, so a door gives exactly
        # what a quest with the same line would
        loader = PassLoader({"currency_name": event_pass.currency_name})
        loader.card_special = special

        def reward_for(name: str, spec: dict):
            before = len(loader.errors)
            built = loader._reward(name, spec, None)
            for problem in loader.errors[before:]:
                warn(problem)
            return built

        # -- the shop ----------------------------------------------------------------------------------------

        boosts: dict[str, Boost] = {}
        if wanted("shop"):
            say("")
            say("The Christmas shop")
            shop, fresh_shop = GlobalShop.objects.get_or_create(name=SHOP_NAME)
            say(f"  shop {SHOP_NAME!r}: {'created' if fresh_shop else 'already there'}")
            for name, emoji, kind, description, magnitude, minutes, spawns, price, limit in BOOSTS:
                defaults = {
                    "emoji": emoji,
                    "kind": kind,
                    "description": description,
                    "magnitude": magnitude,
                    "duration_minutes": minutes,
                    "enabled": True,
                    "announce": True,
                }
                if spawns:
                    defaults["spawns"] = spawns
                if kind == BoostKind.SPECIAL:
                    defaults["special"] = special
                boost, fresh_boost = Boost.objects.get_or_create(name=name, defaults=defaults)
                boosts[name] = boost
                item, fresh_item = MerchantItem.objects.get_or_create(
                    name=name,
                    defaults={
                        "kind": MerchantItem.Kind.BOOST,
                        "boost": boost,
                        # the merchant's random rotation weighs items by rarity: zero keeps this out of it, so
                        # it is only ever sold from this shop, where everyone sees the same list
                        "rarity": 0,
                        "event_pass": event_pass,
                        "price_currency": price,
                        "per_player_limit": limit or None,
                        "end_date": CLAIMS_END,
                    },
                )
                shop.items.add(item)
                count("boosts", fresh_boost)
                count("shop items", fresh_item)
                state = "created" if fresh_item else "already there, left as it is"
                say(f"  {emoji} {name} — {price} {event_pass.currency_name}: {state}")
            for name, price, limit, stock in CARDS:
                ball = treasure(name)
                if ball is None:
                    continue
                item, fresh_item = MerchantItem.objects.get_or_create(
                    name=f"{name} 🎄"[:64],
                    defaults={
                        "kind": MerchantItem.Kind.TREASURE,
                        "ball": ball,
                        "special": special,
                        "rarity": 0,
                        "event_pass": event_pass,
                        "price_currency": price,
                        "per_player_limit": limit,
                        "stock": stock,
                        "start_date": EVENT_START,
                        "end_date": CLAIMS_END,
                    },
                )
                shop.items.add(item)
                count("shop items", fresh_item)
                limits = f", {limit} per player" + (f", {stock} in all" if stock else "")
                state = "created" if fresh_item else "already there, left as it is"
                say(f"  🎄 {name} — {price} {event_pass.currency_name}{limits}: {state}")
            for name, low, high, price, limit in PACKS:
                if special is None:
                    # a card can be sold plain, a pack cannot: the special is the one thing it promises
                    warn(f"The pack {name!r} was skipped: it needs the special {SPECIAL_NAME!r}, which does not exist.")
                    continue
                item, fresh_item = MerchantItem.objects.get_or_create(
                    name=name,
                    defaults={
                        "kind": MerchantItem.Kind.PACK,
                        "special": special,
                        "pack_min_rarity": low,
                        "pack_max_rarity": high,
                        "rarity": 0,
                        "event_pass": event_pass,
                        "price_currency": price,
                        "per_player_limit": limit,
                        "start_date": EVENT_START,
                        "end_date": CLAIMS_END,
                    },
                )
                shop.items.add(item)
                count("shop items", fresh_item)
                # counted on the item as it stands, so a range retuned in the panel is the one reported
                holds = item.pack_pool().count() if item.is_pack else 0
                if not holds:
                    warn(f"The pack {name!r} holds no treasure in its range: the bot refuses to sell it as it is.")
                state = "created" if fresh_item else "already there, left as it is"
                say(
                    f"  🎁 {name} — {price} {event_pass.currency_name}, {limit} per player, "
                    f"{holds} treasures in its range: {state}"
                )
        else:
            boosts = {boost.name: boost for boost in Boost.objects.filter(name__in=[row[0] for row in BOOSTS])}

        # -- the advent calendar -----------------------------------------------------------------------------

        if wanted("advent"):
            say("")
            say("The advent calendar")
            calendar, fresh_calendar = AdventCalendar.objects.get_or_create(
                event_pass=event_pass,
                name=CALENDAR_NAME,
                defaults={
                    "emoji": "🎄",
                    "description": "Open one door a day with `/advent open`, from 1 to 25 December. Each door gives "
                    "a gift. A door you missed can be opened later with `/advent catchup`, for berries, until "
                    "26 December.",
                    "enabled": True,
                    "starts_on": CALENDAR_START,
                    "door_count": DOORS,
                    "catch_up_price": CATCH_UP_PRICE,
                    "catch_up_until": EVENT_END,
                    "surprise_chance": SURPRISE_CHANCE,
                    "announce_to": AnnouncementScope.MAIN,
                },
            )
            say(f"  {CALENDAR_NAME}: {'created' if fresh_calendar else 'already there, left as it is'}")
            for day in range(1, DOORS + 1):
                spec, line = DOOR_REWARDS[day]
                if AdventDoor.objects.filter(calendar=calendar, day=day).exists():
                    continue
                AdventDoor.objects.create(
                    calendar=calendar, day=day, reward=reward_for(f"Advent 2026 - door {day}", spec), message=line
                )
                count("doors")
            say(
                f"  doors: {made.get('doors', 0)} created, "
                f"{AdventDoor.objects.filter(calendar=calendar).count()} in all"
            )
            for doors, (spec, line) in STREAKS.items():
                if AdventStreak.objects.filter(calendar=calendar, doors=doors).exists():
                    continue
                AdventStreak.objects.create(
                    calendar=calendar,
                    doors=doors,
                    reward=reward_for(f"Advent 2026 - {doors} doors", spec),
                    message=line,
                )
                count("streaks")
            say(f"  streaks: {made.get('streaks', 0)} created (at {', '.join(str(d) for d in STREAKS)} doors)")
            for name, emoji, description, weight, spec, boost_name, once in SURPRISES:
                if AdventSurprise.objects.filter(calendar=calendar, name=name).exists():
                    continue
                boost = boosts.get(boost_name) if boost_name else None
                if boost_name and boost is None:
                    warn(f"The surprise {name!r} wanted the boost {boost_name!r}, which does not exist: skipped.")
                    continue
                AdventSurprise.objects.create(
                    calendar=calendar,
                    name=name,
                    emoji=emoji,
                    description=description,
                    weight=weight,
                    reward=reward_for(f"Advent 2026 - {name}", spec) if spec else None,
                    boost=boost,
                    once_per_player=once,
                    enabled=True,
                )
                count("surprises")
            say(
                f"  surprises: {made.get('surprises', 0)} created, "
                f"one door in {round(1 / SURPRISE_CHANCE)} sets one off"
            )

        # -- the war -------------------------------------------------------------------------------------------

        if wanted("war"):
            say("")
            say("The Winter War")
            others = list(CrewWar.objects.filter(enabled=True).exclude(name=WAR_NAME))
            running = [other for other in others if other.is_live()]
            # scoring reads one war, the enabled one with the latest start. Enabled today, this one would take
            # the place of a war still running and score nothing itself until the 12th
            start_enabled = not running
            for other in running:
                warn(
                    f"{other.name!r} is still running, so this war is created TURNED OFF: enabled now it would "
                    "stop that one scoring at once. Tick Enabled on it once that war is over."
                )
            war, fresh_war = CrewWar.objects.get_or_create(
                name=WAR_NAME,
                defaults={
                    "description": WAR_DESCRIPTION,
                    "enabled": start_enabled,
                    "starts_at": WAR_START,
                    "ends_at": WAR_END,
                    "announce_to": AnnouncementScope.ALL,
                },
            )
            window = f"{WAR_START:%a %d %b %H:%M} -> {WAR_END:%a %d %b %H:%M} UTC"
            say(f"  {war.name}: {'created' if fresh_war else 'already there, left as it is'} ({window})")
            tiers = {level.name: level for level in CollectorTierLevel.objects.all()}
            for source, points, cap, minimum, tier_name in RULES:
                tier = tiers.get(tier_name) if tier_name else None
                if tier_name and tier is None:
                    warn(f"No collector tier level called {tier_name!r}: the {source} rule aimed at it was skipped.")
                    continue
                rule, fresh_rule = CrewWarRule.objects.get_or_create(
                    war=war,
                    source=source,
                    ball=None,
                    special=None,
                    collector=None,
                    tier_level=tier,
                    # named so that a rule asking something of the deck, added by hand in the panel, is never
                    # taken for the plain rule of its deed
                    deck_group=None,
                    deck_min_rarity=None,
                    deck_max_rarity=None,
                    defaults={"points": points, "daily_cap": cap, "minimum_value": minimum},
                )
                if not fresh_rule:
                    continue
                try:
                    rule.clean()
                except ValidationError as error:
                    warn(f"The {source} rule was refused: {error.message_dict}")
                    rule.delete()
                    continue
                count("rules")
            say(f"  scale: {made.get('rules', 0)} rules created, {CrewWarRule.objects.filter(war=war).count()} in all")
            for scope, threshold, name, money, line, card, medal, flakes in LADDER:
                rung, fresh_rung = CrewWarReward.objects.get_or_create(
                    war=war,
                    scope=scope,
                    threshold=threshold,
                    defaults={
                        "name": name,
                        "money": money,
                        "cumulative": True,
                        "message": line,
                        "tokens": flakes,
                        "event_pass": event_pass if flakes else None,
                    },
                )
                count("rungs", fresh_rung)
                # a ladder written before rungs could pay snowflakes: filled in once, and never on a rung
                # somebody already priced by hand or that has already been handed out
                if not fresh_rung and flakes and not rung.tokens and not rung.payouts.exists():
                    rung.tokens, rung.event_pass = flakes, event_pass  # pyright: ignore[reportAttributeAccessIssue]
                    rung.save(update_fields=("tokens", "event_pass"))
                    count("rungs given snowflakes")
                if not card or rung.cards.exists():
                    continue
                ball = treasure(card)
                if ball is None:
                    continue
                if medal and medals.get(medal) is None:
                    warn(f"No special called {medal!r}: the card of {name!r} is handed over without it.")
                CrewWarRewardCard.objects.create(
                    reward=rung, ball=ball, special=medals.get(medal) if medal else None, amount=1, tradeable=True
                )
                count("ladder cards")
            say(f"  ladder: {made.get('rungs', 0)} rungs created, {made.get('ladder cards', 0)} cards attached")

        # -- the posters ---------------------------------------------------------------------------------------

        if wanted("posters"):
            say("")
            say("The wanted posters")
            if poster_special is None:
                say("  no special called 'Wanted': the cards that claim a poster come out plain")
            for starts_at, ends_at, name, berries, text in POSTERS:
                ball = treasure(name)
                if ball is None:
                    continue
                if Bounty.objects.filter(ball=ball, starts_at=starts_at, ends_at=ends_at).exists():
                    say(f"  {name}: already there, left as it is")
                    continue
                Bounty.objects.create(
                    ball=ball,
                    reward=berries,
                    special=poster_special,
                    starts_at=starts_at,
                    ends_at=ends_at,
                    announce_to=AnnouncementScope.MAIN,
                    announcement_text=text,
                )
                count("posters")
                say(f"  {name} — {berries:,} berries, {starts_at:%a %d %b %H:%M} -> {ends_at:%a %d %b %H:%M} UTC")

        # -- the hunt ------------------------------------------------------------------------------------------

        if wanted("hunt"):
            say("")
            say("The hunt")
            hunt, fresh_hunt = Hunt.objects.get_or_create(
                name=HUNT_NAME,
                defaults={
                    "description": HUNT_DESCRIPTION,
                    "mode": Hunt.Mode.CREW,
                    "enabled": True,
                    "starts_at": HUNT_START,
                    "ends_at": HUNT_END,
                    "announce_to": AnnouncementScope.MAIN,
                    "poneglyph_emoji": "🗿",
                    "reward_money": HUNT_REWARD_BERRIES,
                    "reward_ball": treasure(HUNT_REWARD_CARD),
                    "reward_special": special,
                    "crew_share": 20,
                    # one card for whoever finishes, not one per member of every crew
                    "crew_reward_ball": False,
                    "completion_message": "Four stones read under the snow. Drum has no secrets left for your crew.",
                    "announce_completion": True,
                },
            )
            state = "created" if fresh_hunt else "already there, left as it is"
            say(f"  {hunt.name}: {state} ({HUNT_START:%a %d %b %H:%M} -> {HUNT_END:%a %d %b %H:%M} UTC)")
            for name, position, opens_at, announce, hint, requirements in STONES:
                stone, fresh_stone = Poneglyph.objects.get_or_create(
                    hunt=hunt,
                    name=name,
                    defaults={"hint": hint, "position": position, "opens_at": opens_at, "announce_to": announce},
                )
                count("stones", fresh_stone)
                if stone.requirements.exists():
                    say(f"  {name}: already set up, left as it is")
                    continue
                listed = []
                for card, amount, consume in requirements:
                    ball = treasure(card)
                    if ball is None:
                        continue
                    PoneglyphRequirement.objects.create(poneglyph=stone, ball=ball, amount=amount, consume=consume)
                    count("stone treasures")
                    listed.append(f"{card}{'' if consume else ' (shown, not taken)'}")
                when = f"{opens_at:%a %d %b %H:%M} UTC" if opens_at else "with the hunt"
                silent = " — announced nowhere" if announce == AnnouncementScope.NONE else ""
                say(f"  {name}: opens {when}{silent}: {', '.join(listed)}")

        # -- what is left for you ------------------------------------------------------------------------------

        say("")
        say("-" * 78)
        say(
            ", ".join(f"{number} {what}" for what, number in made.items() if number)
            or "Nothing new: all of it was there."
        )
        if notes:
            say("")
            say("Worth reading before you walk away:")
            for note in notes:
                say(f"  ! {note}")
        say("")
        say("Still to do by hand, in the panel:")
        say(f"  - the {SPECIAL_NAME} special: its artwork and a rarity above 0")
        say("  - the same special picked in the Secret Santa and in the sleigh")
        say("  - the pass set to Active when players should see it")
        say("  - the banners: the shop, the war, the hunt and its stones, the calendar's background")
        say("  - read the prices above once more: every one of them is a field of the panel")
        if not APPLY:
            raise Rollback
except Rollback:
    say("")
    say("DRY RUN: nothing was written. Run it again with APPLY=1 to create all of the above.")
