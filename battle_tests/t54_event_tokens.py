"""
Event tokens converted into a pass's currency, the surprise of an advent door that is only told to the servers
when it starts a boost, and what the shop says a boost does.

The real `/merchant convert_token` is called, with the confirmation answered by a stand-in that says yes or no
at once. The merchant settings are the one row of the scratch database: what it held is put back at the end.
"""

import sys
from datetime import date, timedelta

sys.path.insert(0, "/work/battle_tests")
import harness as h  # noqa: E402
from advent_app.models import AdventCalendar, AdventSurprise  # noqa: E402
from advent_app.opening import Opened  # noqa: E402
from advent_app.package import cog as advent_cog  # noqa: E402
from currency_app.models import BerryTransaction  # noqa: E402
from discord import app_commands  # noqa: E402
from django.utils import timezone  # noqa: E402
from eventpass_app import wallet  # noqa: E402
from eventpass_app.models import EventPass, PassWalletEntry  # noqa: E402
from eventshop_app.boosts import describe, duration_text, explain  # noqa: E402
from eventshop_app.models import Boost, BoostKind  # noqa: E402
from merchant_app.models import GlobalShop, MerchantItem, MerchantSettings  # noqa: E402
from merchant_ext.package import cog as merchant_cog  # noqa: E402
from merchant_ext.package.components import BuyItemView  # noqa: E402

from bd_models.enums import AnnouncementScope  # noqa: E402
from bd_models.models import BallInstance  # noqa: E402

BLOCK = 54
r = h.Report("t54_event_tokens")
PREFIX = "ZZTEST "
TOKEN = "Usopp"
XMAS, OTHER = "Shiny", "Boss"
RATE = 150
EVENT = app_commands.Choice(name="Event tokens, into the event currency", value="event")
PLAIN = app_commands.Choice(name="Plain tokens, into berries", value="plain")
FRAME, OTHER_FRAME = "aaaaaaaaaaaa", "bbbbbbbbbbbb"
FRAMES = {
    "12-01-2026": {"id": FRAME, "card": "frames/xmas.png", "name": "Christmas Venus", "until": "12-25-2026"},
    "halloween": {"id": OTHER_FRAME, "card": "frames/boo.png", "name": "Halloween Venus"},
    "old": {"card": "frames/old.png", "name": "A frame from before ids"},
    "attack": {"power": 3},
}
SETTINGS_FIELDS = (
    "token_ball_id",
    "token_conversion_rate",
    "event_token_special_id",
    "event_token_frame",
    "event_token_pass_id",
    "event_token_rate",
)


class Answer:
    """Stands in for the confirmation: answers at once, and can do something first, as a trade would."""

    says = True
    before = None

    def __init__(self, *args, **kwargs):
        self.value = None

    def is_finished(self) -> bool:
        return True

    async def wait(self):
        if Answer.before is not None:
            await Answer.before()
        self.value = Answer.says


def clean_up():
    EventPass.objects.filter(name__startswith=PREFIX).delete()


def make_pass() -> EventPass:
    now = timezone.now()
    return EventPass.objects.create(
        name=PREFIX + "pass of t54",
        status=EventPass.Status.ACTIVE,
        starts_at=now - timedelta(days=1),
        ends_at=now + timedelta(days=10),
        currency_name="Snowflakes",
        currency_emoji="❄️",
    )


def set_settings(**values):
    MerchantSettings.objects.filter(pk=1).update(**values)


class Bench:
    def __init__(self, w: h.World, event_pass: EventPass):
        self.w = w
        self.event_pass = event_pass
        self.cog = merchant_cog.Merchant(w.bot)
        self.n = 100

    async def sailor(self, xmas: int = 0, plain: int = 0, other: int = 0) -> int:
        self.n += 1
        await self.w.player(self.n, money=0)
        for _ in range(xmas):
            await self.w.give(self.n, TOKEN, special=XMAS)
        for _ in range(plain):
            await self.w.give(self.n, TOKEN)
        for _ in range(other):
            await self.w.give(self.n, TOKEN, special=OTHER)
        return self.n

    async def convert(self, n: int, amount: int, token=None) -> str:
        interaction = h.FakeInteraction(self.w, self.w.user(n))
        # the cog keeps the settings it first read: a new cog each time reads them as a restarted bot would
        self.cog = merchant_cog.Merchant(self.w.bot)
        await merchant_cog.Merchant.convert_token.callback(self.cog, interaction, amount, token)
        return "\n".join(interaction.texts())

    async def owns(self, n: int) -> tuple[int, int, int]:
        """(tokens wearing the event's special, plain tokens, tokens wearing another special)"""
        cards = BallInstance.objects.filter(player__discord_id=self.w.user(n).id, ball_id=h.BALL[TOKEN])
        return (
            await cards.filter(special_id=h.SPECIAL[XMAS]).acount(),
            await cards.filter(special_id__isnull=True).acount(),
            await cards.filter(special_id=h.SPECIAL[OTHER]).acount(),
        )

    async def flakes(self, n: int) -> int:
        return await wallet.abalance((await self.w.player(n)).pk, self.event_pass.pk)

    async def ledger(self, n: int) -> list[tuple[int, str, str]]:
        rows = PassWalletEntry.objects.filter(
            wallet__player__discord_id=self.w.user(n).id, wallet__event_pass=self.event_pass
        ).order_by("pk")
        return [(row.amount, row.reason, row.description) async for row in rows]


# -- the conversion -----------------------------------------------------------------------------------------


async def switched_off(b: Bench):
    n = await b.sailor(xmas=2)
    text = await b.convert(n, 1, EVENT)
    r.ok("nothing set in the panel: there is nothing to convert", "no event tokens" in text, text)
    r.check("and nothing was taken", (await b.owns(n), await b.flakes(n)), ((2, 0, 0), 0))
    await h.sync_to_async(set_settings)(event_token_special_id=h.SPECIAL[XMAS], event_token_pass_id=b.event_pass.pk)
    text = await b.convert(n, 1, EVENT)
    r.ok("a special and a pass but a rate of 0: still off", "no event tokens" in text, text)


async def converted(b: Bench):
    n = await b.sailor(xmas=3, plain=2, other=1)
    text = await b.convert(n, 2, EVENT)
    r.ok("the question names the price", "300 ❄️ Snowflakes" in text and "150 ❄️ Snowflakes each" in text, text)
    r.ok(
        "the answer says what was given and the new balance",
        "Converted **2**" in text and "You now have **300" in text,
        text,
    )
    r.check("two tokens of the event are gone, the others are untouched", await b.owns(n), (1, 2, 1))
    r.check("300 snowflakes in the wallet", await b.flakes(n), 300)
    r.check("one ledger line, under its own reason", await b.ledger(n), [(300, "token", f"Converted 2 {XMAS} {TOKEN}")])
    r.check("no berries moved", await b.w.money(n), 0)

    text = await b.convert(n, 5, EVENT)
    r.ok("asking for more than owned is refused", "you have **1**" in text, text)
    r.check("and takes nothing", (await b.owns(n), await b.flakes(n)), ((1, 2, 1), 300))

    Answer.says = False
    text = await b.convert(n, 1, EVENT)
    Answer.says = True
    r.check("saying no takes nothing", (await b.owns(n), await b.flakes(n)), ((1, 2, 1), 300))

    await h.sync_to_async(set_settings)(event_token_rate=40)
    await b.convert(n, 1, EVENT)
    r.check(
        "the rate of the panel is the rate paid, without a restart",
        (await b.owns(n), await b.flakes(n)),
        ((0, 2, 1), 340),
    )
    await h.sync_to_async(set_settings)(event_token_rate=RATE)


async def gone_meanwhile(b: Bench):
    n = await b.sailor(xmas=2)

    async def traded_away():
        card = await BallInstance.objects.filter(
            player__discord_id=b.w.user(n).id, ball_id=h.BALL[TOKEN], special_id=h.SPECIAL[XMAS]
        ).afirst()
        await card.adelete()

    Answer.before = traded_away
    text = await b.convert(n, 2, EVENT)
    Answer.before = None
    r.ok("a token that left while the question was up: nothing is converted", "Nothing was converted" in text, text)
    r.check("the one left is still there and nothing was paid", (await b.owns(n), await b.flakes(n)), ((1, 0, 0), 0))


async def plain_as_before(b: Bench):
    n = await b.sailor(xmas=2, plain=3)
    text = await b.convert(n, 2)
    r.ok("no choice: plain tokens into berries, as before", "Converted tokens: **2**" in text, text)
    r.check("two plain tokens gone, the event ones kept", await b.owns(n), (2, 1, 0))
    r.check("berries at the plain rate, no snowflake", (await b.w.money(n), await b.flakes(n)), (2 * 1000, 0))
    await b.convert(n, 1, PLAIN)
    r.check("the plain choice does the same", (await b.owns(n), await b.w.money(n)), ((2, 0, 0), 3000))
    text = await b.convert(n, 1)
    r.ok("event tokens are never taken for berries", "don't have that amount" in text, text)
    r.check("still two of them", await b.owns(n), (2, 0, 0))
    r.check(
        "the berry ledger holds the two plain conversions only",
        [
            reason
            async for reason in BerryTransaction.objects.filter(player__discord_id=b.w.user(n).id).values_list(
                "reason", flat=True
            )
        ],
        ["merchant_token", "merchant_token"],
    )


async def by_frame(b: Bench):
    from merchant_app.admin import MerchantSettingsForm

    from bd_models.models import Ball

    token = await Ball.objects.aget(pk=h.BALL[TOKEN])
    kept = token.capacity_logic
    await Ball.objects.filter(pk=token.pk).aupdate(capacity_logic=FRAMES)

    async def framed(n: int, frame: str | None, special=None) -> int:
        pk = await b.w.give(n, TOKEN, special=special)
        if frame:
            await BallInstance.objects.filter(pk=pk).aupdate(extra_data={"id": frame, "card": "x.png"})
        return pk

    async def count(n: int, **wanted) -> int:
        return await BallInstance.objects.filter(
            player__discord_id=b.w.user(n).id, ball_id=h.BALL[TOKEN], **wanted
        ).acount()

    try:
        settings = await MerchantSettings.aload()
        frames = await h.sync_to_async(settings.token_frames)()
        r.check(
            "the panel offers the frames that have an id, and nothing else stored on the treasure",
            frames,
            [(FRAME, "Christmas Venus (12-01-2026 to 12-25-2026)"), (OTHER_FRAME, "Halloween Venus (halloween)")],
        )
        form = await h.sync_to_async(lambda: MerchantSettingsForm(instance=MerchantSettings.load()))()
        r.check(
            "as a list to pick from",
            [value for value, _ in form.fields["event_token_frame"].choices],
            ["", FRAME, OTHER_FRAME],
        )

        # a frame alone: the special does not matter
        await h.sync_to_async(set_settings)(event_token_special_id=None, event_token_frame=FRAME)
        n = await b.sailor()
        await framed(n, FRAME)
        await framed(n, FRAME, XMAS)
        await framed(n, OTHER_FRAME, XMAS)
        await framed(n, None, XMAS)
        await framed(n, None)
        text = await b.convert(n, 3, EVENT)
        r.ok("three asked, two wear the frame: refused", "you have **2**" in text, text)
        text = await b.convert(n, 2, EVENT)
        r.ok("the tokens are named by their frame", "**2** Christmas Venus Usopp" in text, text)
        r.check("the two wearing the frame are gone", await count(n, extra_data__id=FRAME), 0)
        r.check("the other frame, the special alone and the plain one are kept", await count(n), 3)
        r.check("300 snowflakes", await b.flakes(n), 300)

        # a frame and a special: both are needed
        await h.sync_to_async(set_settings)(event_token_special_id=h.SPECIAL[XMAS])
        n = await b.sailor()
        await framed(n, FRAME)
        await framed(n, FRAME, XMAS)
        await framed(n, None, XMAS)
        text = await b.convert(n, 2, EVENT)
        r.ok("with both set, only the token wearing both counts", "you have **1**" in text, text)
        await b.convert(n, 1, EVENT)
        r.check(
            "it is the one that went",
            (await count(n, extra_data__id=FRAME, special_id=h.SPECIAL[XMAS]), await count(n)),
            (0, 2),
        )

        # a token marked by its frame alone has no special, and still never goes to berries
        await h.sync_to_async(set_settings)(event_token_special_id=None)
        n = await b.sailor(plain=1)
        await framed(n, FRAME)
        text = await b.convert(n, 2)
        r.ok("the framed token is not counted among the plain ones", "Actual amount: **1 tokens**" in text, text)
        await b.convert(n, 1)
        r.check(
            "the plain one went to berries, the framed one stayed",
            (await count(n, extra_data__id=FRAME), await count(n), await b.w.money(n)),
            (1, 1, 1000),
        )

        await h.sync_to_async(set_settings)(event_token_frame="cccccccccccc")
        form = await h.sync_to_async(lambda: MerchantSettingsForm(instance=MerchantSettings.load()))()
        r.check(
            "a frame that left the treasure stays in the list, so saving the page does not drop it",
            [value for value, _ in form.fields["event_token_frame"].choices][-1],
            "cccccccccccc",
        )
    finally:
        await Ball.objects.filter(pk=token.pk).aupdate(capacity_logic=kept)
        await h.sync_to_async(set_settings)(event_token_special_id=h.SPECIAL[XMAS], event_token_frame="")


# -- the surprise of a door ---------------------------------------------------------------------------------


async def surprises(b: Bench):
    told: list = []

    async def announce(bot, embed, scope=None):
        told.append((embed.title, embed.description, scope))
        return 1, 0

    calendar = AdventCalendar(
        pk=987654,
        name="ZZTEST calendar",
        starts_on=date(2026, 12, 1),
        door_count=25,
        announce_to=AnnouncementScope.MAIN,
    )
    boost = Boost(
        name="Christmas spirit", emoji="🎄", kind=BoostKind.SPECIAL, description="For 1 hour, more Christmas."
    )
    for_me = AdventSurprise(name="A snowball", emoji="☃️", description="Extra snowflakes, for you only.")
    for_all = AdventSurprise(name="Cherry blossoms", emoji="🌸", description="You started a boost.", boost=boost)
    results = {
        "none": Opened(day=3, lines=["15 Snowflakes"], opened_total=3),
        "mine": Opened(
            day=3, lines=["15 Snowflakes"], surprise=for_me, surprise_lines=["15 Snowflakes"], opened_total=3
        ),
        "boost": Opened(day=3, lines=["15 Snowflakes"], surprise=for_all, boost=boost.label, opened_total=3),
    }
    real_open, real_announce = advent_cog.open_door, advent_cog.announce_to_spawn_channels
    advent_cog.announce_to_spawn_channels = announce
    cog = advent_cog.AdventCog(b.w.bot)
    n = await b.sailor()

    async def open_with(result: Opened, scope=AnnouncementScope.MAIN) -> str:
        calendar.announce_to = scope
        advent_cog.open_door = lambda *args, **kwargs: result
        interaction = h.FakeInteraction(b.w, b.w.user(n))
        await interaction.response.defer(thinking=True)
        await cog.hand_over(interaction, calendar, 3)
        embed = interaction.sent[-1].embed
        return "\n".join([embed.description or ""] + [f"{field.name}\n{field.value}" for field in embed.fields])

    try:
        await open_with(results["none"])
        r.check("a door with no surprise: nothing is told to the servers", told, [])
        mine = await open_with(results["mine"])
        r.check("a surprise that pays the player: nothing is told to the servers", told, [])
        r.ok(
            "the player reads it in their own answer", "Surprise! ☃️ A snowball" in mine and "for you only" in mine, mine
        )
        own = await open_with(results["boost"])
        r.check("a surprise that starts a boost is told, once", len(told), 1)
        title, description, scope = told[0]
        r.check("to the servers the calendar names", scope, AnnouncementScope.MAIN)
        r.ok(
            "it names the boost and says what it does",
            "🎄 Christmas spirit" in description and "For 1 hour, more Christmas." in description,
            description,
        )
        r.ok("and the player reads it too", "is now running for everyone" in own, own)
        await open_with(results["boost"], AnnouncementScope.NONE)
        r.check("a calendar set to announce nothing announces nothing", len(told), 1)
    finally:
        advent_cog.open_door, advent_cog.announce_to_spawn_channels = real_open, real_announce


# -- what a boost is said to do -----------------------------------------------------------------------------


async def wording(b: Bench):
    r.check(
        "a special, named",
        describe(BoostKind.SPECIAL, 50, 0, "Christmas 2026"),
        "+50% chance that a catch is a Christmas 2026 treasure",
    )
    r.check(
        "a special, not named", describe(BoostKind.SPECIAL, 50, 0), "+50% chance that a catch is a special treasure"
    )
    r.check("rarity", describe(BoostKind.RARITY, 30, 0), "rare treasures spawn more often (strength 30%)")
    r.check("berries", describe(BoostKind.BERRIES, 50, 0), "every catch pays +50% berries")
    r.check(
        "a burst", describe(BoostKind.SPAWN_PARTY, 0, 5), "5 treasures spawn one after another, first come first served"
    )
    r.check(
        "durations",
        [duration_text(m) for m in (1, 20, 60, 90, 120)],
        ["1 minute", "20 minutes", "1 hour", "1 h 30", "2 hours"],
    )

    blizzard = Boost(name="Blizzard", kind=BoostKind.RARITY, magnitude=30, duration_minutes=60)
    rain = Boost(name="Gift rain", kind=BoostKind.SPAWN_PARTY, spawns=5, duration_minutes=20)
    r.check(
        "the shop's line for an hour of rarity",
        explain(blizzard),
        "Rare treasures spawn more often (strength 30%), for 1 hour. For everyone, on the main server.",
    )
    r.check(
        "and for a burst, which has no duration to read",
        explain(rain),
        "5 treasures spawn one after another, first come first served. For everyone, on the main server.",
    )

    item = MerchantItem(
        name="Blizzard", kind=MerchantItem.Kind.BOOST, boost=blizzard, price_currency=250, event_pass=b.event_pass
    )
    listed = b.cog._price_text(item)
    r.ok(
        "the shop list says what the boost does under its price",
        explain(blizzard) in listed and "250" in listed,
        listed,
    )
    bare = MerchantItem(
        name="Blizzard", kind=MerchantItem.Kind.BOOST, boost_id=1, price_currency=250, event_pass=b.event_pass
    )
    r.ok("a boost that was not loaded with its item is not fetched", "For everyone" not in b.cog._price_text(bare))

    long_rain = Boost(name="x", kind=BoostKind.SPECIAL, magnitude=50, duration_minutes=60)
    view = BuyItemView.__new__(BuyItemView)
    view.shop = GlobalShop(name="ZZTEST shop")
    view.buy_item_select = type("Select", (), {"options": []})()
    BuyItemView.set_options(
        view,
        [
            item,
            MerchantItem(
                name="Spirit",
                kind=MerchantItem.Kind.BOOST,
                boost=long_rain,
                price_currency=200,
                event_pass=b.event_pass,
                stock=12,
            ),
        ],
    )
    options = view.buy_item_select.options
    r.ok(
        "the buying menu says it too",
        "rare treasures spawn more often" in options[0].description,
        options[0].description,
    )
    r.check(
        "and never goes past what a menu line holds", all(len(option.description) <= 100 for option in options), True
    )


async def main(w: h.World):
    await h.sync_to_async(clean_up)()
    before = await MerchantSettings.objects.filter(pk=1).values(*SETTINGS_FIELDS).afirst()
    if before is None:
        await MerchantSettings.aload()
        before = await MerchantSettings.objects.filter(pk=1).values(*SETTINGS_FIELDS).afirst()
    real_confirm = merchant_cog.ConfirmChoiceView
    merchant_cog.ConfirmChoiceView = Answer
    try:
        event_pass = await h.sync_to_async(make_pass)()
        await h.sync_to_async(set_settings)(
            token_ball_id=h.BALL[TOKEN],
            token_conversion_rate=1000,
            event_token_special_id=None,
            event_token_frame="",
            event_token_pass_id=None,
            event_token_rate=0,
        )
        bench = Bench(w, event_pass)
        await r.scenario("switched off until the panel says otherwise", switched_off, bench)
        await h.sync_to_async(set_settings)(event_token_rate=RATE)
        await r.scenario("event tokens into the pass's currency", converted, bench)
        await r.scenario("a token that leaves while the question is up", gone_meanwhile, bench)
        await r.scenario("plain tokens convert as before", plain_as_before, bench)
        await r.scenario("event tokens told apart by their frame", by_frame, bench)
        await r.scenario("the surprise of a door", surprises, bench)
        await r.scenario("what a boost is said to do", wording, bench)
    finally:
        merchant_cog.ConfirmChoiceView = real_confirm
        await h.sync_to_async(set_settings)(**before)
        await h.sync_to_async(clean_up)()
    r.check(
        "the merchant settings are as they were",
        await MerchantSettings.objects.filter(pk=1).values(*SETTINGS_FIELDS).afirst(),
        before,
    )
    r.check("nothing of the test is left", await EventPass.objects.filter(name__startswith=PREFIX).acount(), 0)
    r.check("no callback raised along the way", [repr(e) for e in w.errors], [])


h.run(BLOCK, main)
r.finish()
