"""
The roles of the /daily bonus, paying in the currency of the running event pass.

A role of the daily bonus gave berries and nothing else. It can now carry a second figure, paid on every claim
in the currency of each pass running at that moment, on top of what the pass pays daily by itself. The real
`/daily` command is played here, with the roles of the claimer handed to it, since a fake user has none.
"""

import sys
from datetime import timedelta

sys.path.insert(0, "/work/battle_tests")
import harness as h  # noqa: E402
from asgiref.sync import sync_to_async  # noqa: E402
from currency_app.admin import DailyBonusRoleInline  # noqa: E402
from currency_app.models import DailyBonusRole, DailyBonusServer  # noqa: E402
from eventpass_app import wallet as pass_wallet  # noqa: E402
from eventpass_app.models import EventPass, PassWallet, PassWalletEntry  # noqa: E402

from ballsdex.packages.money import cog as money_cog  # noqa: E402
from bd_models.models import Player  # noqa: E402

BLOCK = 51
r = h.Report("t51_role_pass_currency")
PREFIX = "T51 "
DISCORD_ID = h.ID_ROOT + 51_000_001
BERRY_ROLE, SNOW_ROLE, BOTH_ROLE, OTHER_SERVER_ROLE = 5101, 5102, 5103, 5104


def clean_up():
    Player.objects.filter(discord_id=DISCORD_ID).delete()
    EventPass.objects.filter(name__startswith=PREFIX).delete()
    DailyBonusServer.objects.filter(server_id__in=(h.GUILD_ID, h.GUILD_ID + 1)).delete()


def set_up():
    now = h.timezone.now()
    made = {}
    for key, daily, currency, status, starts in (
        ("snow", 5, "Snowflakes", EventPass.Status.ACTIVE, now - timedelta(days=1)),
        ("silent", 0, "Bells", EventPass.Status.ACTIVE, now - timedelta(days=1)),
        ("nameless", 5, "", EventPass.Status.ACTIVE, now - timedelta(days=1)),
        ("draft", 5, "Drafts", EventPass.Status.DRAFT, now - timedelta(days=1)),
        ("later", 5, "Laters", EventPass.Status.ACTIVE, now + timedelta(days=1)),
    ):
        made[key] = EventPass.objects.create(
            name=PREFIX + key,
            status=status,
            starts_at=starts,
            ends_at=now + timedelta(days=10),
            currency_name=currency,
            daily_currency=daily,
        )
    here = DailyBonusServer.objects.create(server_id=h.GUILD_ID)
    DailyBonusRole.objects.create(server=here, role_id=BERRY_ROLE, bonus_amount=700)
    DailyBonusRole.objects.create(server=here, role_id=SNOW_ROLE, bonus_amount=0, pass_currency_amount=10)
    DailyBonusRole.objects.create(server=here, role_id=BOTH_ROLE, bonus_amount=300, pass_currency_amount=4)
    elsewhere = DailyBonusServer.objects.create(server_id=h.GUILD_ID + 1)
    DailyBonusRole.objects.create(server=elsewhere, role_id=OTHER_SERVER_ROLE, pass_currency_amount=1000)
    return made


def held(event_pass) -> int:
    wallet = PassWallet.objects.filter(player__discord_id=DISCORD_ID, event_pass=event_pass).first()
    return wallet.balance if wallet else 0


def last_line(event_pass):
    entry = (
        PassWalletEntry.objects.filter(wallet__player__discord_id=DISCORD_ID, wallet__event_pass=event_pass)
        .order_by("-pk")
        .first()
    )
    return (entry.amount, entry.reason, entry.description) if entry else None


def reset_claim():
    """Give the day and the streak back, and empty the wallets, so that every claim below starts from nothing."""
    player = Player.objects.get(discord_id=DISCORD_ID)
    for key in ("berry_daily_cooldown", "daily_last_claim_at", "daily_streak_day"):
        player.extra_data.pop(key, None)
    player.save(update_fields=("extra_data",))
    PassWallet.objects.filter(player=player).delete()
    Player.objects.filter(pk=player.pk).update(money=0)


async def claim(w: h.World, roles: list[int]):
    """Play /daily as a member holding `roles`. Returns what they were told and what they hold in berries."""
    await sync_to_async(reset_claim)()
    real = money_cog.member_role_ids
    money_cog.member_role_ids = lambda user: list(roles)
    try:
        interaction = h.FakeInteraction(w, h.FakeUser(DISCORD_ID, "claimer"))
        await money_cog.Money.daily.callback(money_cog.Money(w.bot), interaction)
    finally:
        money_cog.member_role_ids = real
    text = "\n".join(interaction.texts())
    player = await Player.objects.aget(discord_id=DISCORD_ID)
    return text, player.money


async def main(w: h.World):
    await sync_to_async(clean_up)()
    passes = await sync_to_async(set_up)()
    await Player.objects.acreate(discord_id=DISCORD_ID)
    snow, silent = passes["snow"], passes["silent"]
    aheld, aline = sync_to_async(held), sync_to_async(last_line)
    try:
        r.section("the panel")
        r.check(
            "the role line of the panel shows the new figure next to the berries",
            DailyBonusRoleInline.fields,
            ("role_id", "bonus_amount", "pass_currency_amount"),
        )
        r.check(
            "a role is worth nothing in pass currency until a figure is typed",
            DailyBonusRole._meta.get_field("pass_currency_amount").default,
            0,
        )

        r.section("no role: as before")
        _, base = await claim(w, [])
        r.check("the pass pays its own daily amount", await aheld(snow), 5)
        r.check("a pass that pays nothing daily still pays nothing", await aheld(silent), 0)
        r.check("the ledger line is the one it always wrote", await aline(snow), (5, "daily", "Daily claim, day 1/7"))

        r.section("a role that only pays berries: as before")
        text, money = await claim(w, [BERRY_ROLE])
        r.check("the berries of the role are added", money - base, 700)
        r.check("and the pass currency does not move", (await aheld(snow), await aheld(silent)), (5, 0))
        r.check("the player is told about the berries", "+700 bonus applied" in text, True)
        r.check("and about no role on the pass line", "for your roles" in text, False)

        r.section("a role that only pays pass currency")
        text, money = await claim(w, [SNOW_ROLE])
        r.check("no berry is added", money - base, 0)
        r.check("the running pass pays its daily amount and the role's", await aheld(snow), 15)
        r.check("a pass that pays nothing daily pays the role's amount", await aheld(silent), 10)
        r.check(
            "one ledger line, saying what the roles added",
            await aline(snow),
            (15, "daily", "Daily claim, day 1/7 (+10 roles)"),
        )
        r.check("the player reads it on the line of the pass", "(+10 for your roles)" in text, True)
        r.check("a role worth 0 berries is not announced as a berry bonus", "+0 bonus" in text, False)
        for key in ("nameless", "draft", "later"):
            r.check(f"the pass '{key}' still pays nobody", await aheld(passes[key]), 0)

        r.section("several roles")
        text, money = await claim(w, [BERRY_ROLE, SNOW_ROLE, BOTH_ROLE])
        r.check("the berries of every role are added together", money - base, 1000)
        r.check("and so is the pass currency", (await aheld(snow), await aheld(silent)), (19, 14))
        r.check("the total of the roles is what the player reads", "(+14 for your roles)" in text, True)

        r.section("where it does not count")
        _, money = await claim(w, [OTHER_SERVER_ROLE])
        r.check("a role set up for another server pays nothing here", (money - base, await aheld(snow)), (0, 5))
        given = await pass_wallet.adaily_grant((await Player.objects.aget(discord_id=DISCORD_ID)).pk, bonus=-50)
        ours = {p.name: amount for p, amount in given if p.name.startswith(PREFIX)}
        r.check("a negative bonus can take nothing away", ours, {PREFIX + "snow": 5})
    finally:
        await sync_to_async(clean_up)()
    r.check(
        "the test left nothing behind",
        (
            await Player.objects.filter(discord_id=DISCORD_ID).aexists(),
            await EventPass.objects.filter(name__startswith=PREFIX).aexists(),
            await DailyBonusServer.objects.filter(server_id=h.GUILD_ID).aexists(),
        ),
        (False, False, False),
    )


h.run(BLOCK, main)
r.finish()
