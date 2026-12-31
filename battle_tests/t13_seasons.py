"""
13. special bonuses read from their table, battle seasons, the two scopes of the leaderboard, and
`/battle info` in both its forms.

A season only ever adds to the permanent rules, so most figures here are worked out from what the same fight
gives without a season: the test reads the permanent multiplier the cog itself finds, and checks that the
season's comes on top of it. Seasons and bonus rows made here are named or noted `ZZTEST` and deleted before
and after, so nothing of them is left running under the other test files.
"""

import sys
from datetime import timedelta
from types import SimpleNamespace

sys.path.insert(0, "/work/battle_tests")
import discord  # noqa: E402
import harness as h  # noqa: E402
from battle_app.battle_ext import info as battle_info  # noqa: E402
from battle_app.battle_ext import seasons  # noqa: E402
from django.contrib import admin  # noqa: E402
from django.db import IntegrityError, connection, transaction  # noqa: E402
from django.db.migrations.loader import MigrationLoader  # noqa: E402
from django.test import RequestFactory  # noqa: E402

from settings.models import settings as bot_settings  # noqa: E402

BLOCK = 13
r = h.Report("t13_seasons")
bm = h.bm
engine = h.engine
battle_cog = h.battle_cog
PREFIX = "ZZTEST "
LUFFY = "Monkey D. Luffy"
ZORO = "Roronoa Zoro"
SANJI = "Vinsmoke Sanji"
GOMU = "Gomu Gomu no Mi (Gum Gum)"
WADO = "Wado Ichimonji"
PLAIN_SPECIAL = "Christmas 2025"
NO_SEASON = (
    "No battle season is running right now. `/battle leaderboard scope:All time` shows the ranking since the beginning."
)


def now():
    return h.timezone.now()


def ball(name: str):
    return h.bd.balls[h.BALL[name]]


async def make_season(name: str, start: float = -1, end: float = 1, enabled: bool = True, **more):
    """A season running from `start` to `end` days from now."""
    return await bm.BattleSeason.objects.acreate(
        name=PREFIX + name,
        starts_at=now() + timedelta(days=start),
        ends_at=now() + timedelta(days=end),
        enabled=enabled,
        **more,
    )


async def clear(w: h.World | None = None):
    """No season of the tests left, no bonus row of the tests left, no battle of the tests left open."""
    if w is not None:
        await w.close_everything()
        w.restore_settings()
    await bm.BattleSeason.objects.filter(name__startswith=PREFIX).adelete()
    await bm.BattleSpecialBonus.objects.filter(note__startswith=PREFIX).adelete()
    await h.awipe_marked_rows()


async def entered(w: h.World, card_id: int, a: int = 1, b: int = 2) -> dict:
    """A card as `/battle add` writes it into a deck, the plan being closed again at once."""
    _, fight = await w.propose(a, b)
    added = await w.cmd_card(a, "add", countryball=card_id)
    assert added.said("Added"), added.texts()
    state = await fight.state()
    await w.close_everything()
    return state["p1_balls"][0]


def stats(card: dict) -> tuple:
    return card["attack"], card["max_health"]


async def hit(fight: h.Fight, n: int) -> tuple[int, str]:
    """Player `n` attacks: the damage dealt, and the line the log got for it."""
    before = await fight.state()
    side = "p2" if before["active"] == "p1" else "p1"
    health = next(card for card in before[f"{side}_balls"] if not card["dead"])["health"]
    await fight.act(n, "attack")
    after = await fight.state()
    target = next(card for card in after[f"{side}_balls"] if not card["dead"])
    return health - target["health"], after["log"][-1]


async def plain_hit(attacker: str, defender: str, attack: int, w: h.World, season: float = 1.0) -> int:
    """What the engine deals at the top of its range, with the permanent rules and a season's multiplier."""
    s = await w.cog.get_settings()
    permanent = await battle_cog.get_matchup_multiplier(h.BALL[attacker], h.BALL[defender])
    tier, _ = engine.tier_scaling(ball(attacker).rarity, ball(defender).rarity, s)
    return max(1, round(attack * permanent * season * tier))


def admin_request():
    request = RequestFactory().get("/")
    request.user = SimpleNamespace(
        has_perm=lambda *a, **k: True, is_active=True, is_staff=True, is_superuser=True, pk=1
    )
    return request


def fields_of(embed: discord.Embed) -> dict[str, str]:
    return {field.name: field.value for field in embed.fields}


# -- 1. the migration ---------------------------------------------------------------------------------------


class _Undo(Exception):
    """Raised to leave the transaction the migration is replayed in: nothing of it is kept."""


def replay_migration() -> dict:
    """
    Go back to before the table existed, write three figures of our own in the old columns, and migrate
    forward again: all in one transaction that is rolled back, PostgreSQL undoing a change of schema like
    any other. What the scratch database holds is the same before and after.

    The two migrations are run by hand rather than through `migrate`: going backwards, Django renders the
    models of every app of the project at each step, and that fails here on a reference between two other
    apps that has nothing to do with battles.
    """
    loader = MigrationLoader(connection)
    presets = ("battle_app", "0009_presets")
    bonuses = ("battle_app", "0010_special_bonuses")
    found: dict = {}
    by_emoji = {"⚡": 511, "✨": 1022, "🔮": 1533}
    try:
        with transaction.atomic():
            with connection.schema_editor() as editor:
                loader.graph.nodes["battle_app", "0011_seasons"].unapply(loader.project_state(bonuses), editor)
            with connection.schema_editor() as editor:
                loader.graph.nodes[bonuses].unapply(loader.project_state(presets), editor)
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT haki_special_bonus, shiny_special_bonus, mythical_special_bonus FROM battlesettings "
                    "WHERE id = 1"
                )
                found["put_back"] = cursor.fetchone()
                cursor.execute("SELECT to_regclass('battlespecialbonus'), to_regclass('battleseason')")
                found["tables_gone"] = cursor.fetchone()
                cursor.execute(
                    "UPDATE battlesettings SET haki_special_bonus = 511, shiny_special_bonus = 1022, "
                    "mythical_special_bonus = 1533 WHERE id = 1"
                )
            with connection.schema_editor() as editor:
                loader.graph.nodes[bonuses].apply(loader.project_state(presets), editor)
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT s.emoji, b.bonus FROM battlespecialbonus b JOIN special s ON s.id = b.special_id "
                    "ORDER BY b.bonus"
                )
                found["rows"] = cursor.fetchall()
                cursor.execute(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = 'battlesettings' "
                    "AND column_name LIKE '%%special_bonus'"
                )
                found["columns"] = cursor.fetchall()
                cursor.execute("SELECT emoji FROM special WHERE emoji IN ('⚡', '✨', '🔮')")
                emojis = [row[0] for row in cursor.fetchall()]
            found["wanted"] = sorted(((emoji, by_emoji[emoji]) for emoji in emojis), key=lambda row: row[1])
            raise _Undo
    except _Undo:
        pass
    return found


def bonus_rows() -> list[tuple]:
    rows = bm.BattleSpecialBonus.objects.exclude(note__startswith=PREFIX).order_by("special_id")
    return list(rows.values_list("special_id", "bonus", "note"))


async def migration(w: h.World):
    before = await h.sync_to_async(bonus_rows)()
    old = {emoji: bonus for emoji, bonus in await h.sync_to_async(emoji_bonuses)()}
    found = await h.sync_to_async(replay_migration)()
    r.check(
        "going back, the three columns return with the figures of the rows (haki, shiny, mythical)",
        found.get("put_back"),
        (old.get("⚡", 0), old.get("✨", 0), old.get("🔮", 0)),
    )
    r.ok("the specials wearing one of the three emojis exist in this database", found.get("wanted"), found)
    r.check(
        "forward, each of those specials gets a row carrying the figure of its column",
        [tuple(row) for row in found.get("rows", [])],
        found.get("wanted"),
    )
    r.check("and the three columns are gone from the settings", found.get("columns"), [])
    r.check("going back had dropped the new tables", found.get("tables_gone"), (None, None))
    r.check("the replay left the scratch database as it was", await h.sync_to_async(bonus_rows)(), before)
    applied = await h.sync_to_async(lambda: MigrationLoader(connection).applied_migrations)()
    r.ok("and its migrations applied", ("battle_app", "0011_seasons") in applied, "")
    r.ok(
        "the settings no longer have the three fields",
        not any(hasattr(bm.BattleSettings, name) for name in ("haki_special_bonus", "shiny_special_bonus")),
        "",
    )
    carried = [note for _, _, note in before if note.startswith("Carried over")]
    r.note(f"rows of the scratch database: {before}")
    r.ok("the rows the real migration wrote say where they come from", len(carried) >= 1, carried)


def emoji_bonuses() -> list[tuple]:
    rows = bm.BattleSpecialBonus.objects.filter(special__emoji__in=["⚡", "✨", "🔮"])
    return list(rows.values_list("special__emoji", "bonus"))


# -- 2. a bonus set in the panel ------------------------------------------------------------------------------


def panel_save(model, data: dict, instance=None):
    """Save a row through the form of its admin page. Returns the row, or the form's errors."""
    form_class = admin.site._registry[model].get_form(admin_request(), instance, change=instance is not None)
    form = form_class(data=data, instance=instance)
    if not form.is_valid():
        return dict(form.errors)
    return form.save()


async def special_bonuses(w: h.World):
    special_id = h.SPECIAL[PLAIN_SPECIAL]
    taken = await bm.BattleSpecialBonus.objects.filter(special_id=special_id).aexists()
    if taken:
        r.note(f"{PLAIN_SPECIAL} already has a bonus in this database: this scenario needs a special without one")
        return
    nami = ball("Nami")
    card = await w.give(1, "Nami", special=PLAIN_SPECIAL)
    r.check("a special with no row gives nothing", stats(await entered(w, card)), (nami.attack, nami.health))

    row = await h.sync_to_async(panel_save)(
        bm.BattleSpecialBonus, {"special": special_id, "bonus": 250, "note": PREFIX + "panel"}
    )
    r.ok("the panel takes a bonus for any special", isinstance(row, bm.BattleSpecialBonus), row)
    got = await entered(w, card)
    r.check("the next card of that special gets it on both stats", stats(got), (nami.attack + 250, nami.health + 250))
    r.check("and remembers which special it wears", got["special_id"], special_id)
    w.override_settings(health_multiplier=2.0)
    got = await entered(w, card)
    r.check(
        "the bonus is inside what the health multiplier multiplies",
        stats(got),
        (nami.attack + 250, (nami.health + 250) * 2),
    )
    w.restore_settings()

    again = await h.sync_to_async(panel_save)(
        bm.BattleSpecialBonus, {"special": special_id, "bonus": 90, "note": PREFIX + "twice"}
    )
    r.ok("a second line for the same special is refused by the panel", isinstance(again, dict), again)

    def twice():
        try:
            with transaction.atomic():
                bm.BattleSpecialBonus.objects.create(special_id=special_id, bonus=90, note=PREFIX + "twice")
        except IntegrityError:
            return True
        return False

    r.check("and by the database", await h.sync_to_async(twice)(), True)

    await bm.BattleSpecialBonus.objects.filter(pk=row.pk).aupdate(bonus=40)
    r.check("a figure changed in the panel", stats(await entered(w, card)), (nami.attack + 40, nami.health + 40))
    await bm.BattleSpecialBonus.objects.filter(pk=row.pk).adelete()
    r.check("a row deleted: nothing again", stats(await entered(w, card)), (nami.attack, nami.health))

    shiny = await bm.BattleSpecialBonus.objects.filter(special_id=h.SPECIAL["Shiny"]).afirst()
    r.ok("Shiny has its row", shiny is not None, "")
    if shiny is not None:
        card = await w.give(1, "Nami", special="Shiny")
        wanted = (nami.attack + shiny.bonus, nami.health + shiny.bonus)
        r.check(f"and a Shiny is worth what the row says (+{shiny.bonus})", stats(await entered(w, card)), wanted)


# -- 3. which season is running -------------------------------------------------------------------------------


async def running_name(at=None) -> str | None:
    season = await bm.BattleSeason.arunning(at)
    return season.name.removeprefix(PREFIX) if season else None


async def selection(w: h.World):
    foreign = [s.name async for s in bm.BattleSeason.candidates().exclude(name__startswith=PREFIX)]
    if foreign:
        r.note(f"a season that is not the tests' is running ({foreign}): this scenario cannot tell them apart")
        return
    r.check("no season at all", await running_name(), None)
    await make_season("ended", -10, -5)
    await make_season("to come", 8, 10)
    await make_season("off", -1, 1, enabled=False)
    r.check("ended, not started, switched off: none is running", await running_name(), None)
    old = await make_season("old", -6, 6)
    r.check("one season between its dates", await running_name(), "old")
    r.ok("it says so itself", old.in_window(), "")
    recent = await make_season("recent", -2, 2)
    r.check("two overlap: the one that started last", await running_name(), "recent")
    r.check("before the second began, the first was running", await running_name(now() - timedelta(days=4)), "old")
    r.check("and it is again once the second is over", await running_name(now() + timedelta(days=4)), "old")
    r.check("the end date itself is outside", await running_name(old.ends_at), None)
    r.check("the start date itself is inside", await running_name(old.starts_at), "old")
    twin = await bm.BattleSeason.objects.acreate(
        name=PREFIX + "twin", starts_at=recent.starts_at, ends_at=recent.ends_at, enabled=True
    )
    r.check("two started at the same moment: the one entered last", await running_name(), "twin")
    await bm.BattleSeason.objects.filter(pk__in=(twin.pk, recent.pk)).aupdate(enabled=False)
    r.check("switched off, a season gives way to the one under it", await running_name(), "old")

    moment = now()

    def backwards():
        try:
            with transaction.atomic():
                bm.BattleSeason.objects.create(name=PREFIX + "backwards", starts_at=moment, ends_at=moment)
        except IntegrityError:
            return True
        return False

    r.check("the database refuses a season that does not end after it starts", await h.sync_to_async(backwards)(), True)
    try:
        bm.BattleSeason(name="x", starts_at=now(), ends_at=now() - timedelta(days=1)).clean()
        verdict = "taken"
    except Exception as error:
        verdict = str(error)
    r.ok("and the panel says why", "A season ends after it starts." in verdict, verdict)

    page = admin.site._registry[bm.BattleSeason]
    states = {}
    async for season in bm.BattleSeason.objects.filter(name__startswith=PREFIX):
        states[season.name.removeprefix(PREFIX)] = await h.sync_to_async(page.state)(season)
    await bm.BattleSeason.objects.filter(pk=recent.pk).aupdate(enabled=True)
    states["old, outranked"] = await h.sync_to_async(page.state)(old)
    wanted = {
        "ended": "Over",
        "to come": "Not started yet",
        "off": "Switched off",
        "old": "Running",
        "recent": "Switched off",
        "twin": "Switched off",
        "old, outranked": f"Outranked by “{PREFIX}recent”, which started later",
    }
    r.check("the panel tells each season's state", states, wanted)


def pure_rules():
    rule = seasons.SeasonMatchupRule
    sizes = {1: 10, 2: 50, 3: 5}
    pick = seasons.season_matchup_multiplier
    r.check("no line: the hit is left alone", pick([], 7, [1], 8, [2], sizes), 1.0)
    group_on_one = [rule(1.5, attacker_group_id=1, defender_id=8, pk=1)]
    r.check("a group against one character", pick(group_on_one, 7, [1, 2], 8, [2], sizes), 1.5)
    r.check("not the other way round", pick(group_on_one, 8, [2], 7, [1, 2], sizes), 1.0)
    r.check("nor for somebody outside the group", pick(group_on_one, 9, [2], 8, [2], sizes), 1.0)
    layered = [
        rule(2.0, attacker_group_id=2, defender_group_id=2, pk=1),
        rule(1.6, attacker_group_id=1, defender_group_id=2, pk=2),
        rule(1.3, attacker_id=7, defender_group_id=2, pk=3),
        rule(0.5, attacker_id=7, defender_id=8, pk=4),
    ]
    r.check("the line naming both characters wins", pick(layered, 7, [1, 2], 8, [2], sizes), 0.5)
    r.check("then a character against a group", pick(layered, 7, [1, 2], 9, [2], sizes), 1.3)
    r.check("then the smaller of two groups", pick(layered, 6, [1, 2], 9, [2], sizes), 1.6)
    r.check("then the larger", pick(layered, 5, [2], 9, [2], sizes), 2.0)
    r.check("a mirror match is left alone", pick(layered, 9, [2], 9, [2], sizes), 1.0)
    same = [rule(1.2, attacker_group_id=1, defender_id=8, pk=5), rule(1.9, attacker_group_id=1, defender_id=8, pk=2)]
    r.check("two lines alike: the one entered first", pick(same, 7, [1], 8, [], sizes), 1.9)


# -- 4. what a season changes in a fight ---------------------------------------------------------------------


async def stat_modifiers(w: h.World):
    luffy, kaido, zoro = ball(LUFFY), ball("Kaido"), ball(ZORO)
    straw_hats, characters, weapons = h.GROUP["Straw Hats"], h.GROUP["Characters"], h.GROUP["Weapons"]
    in_crew = luffy.pk in h.bd.groups[straw_hats]._ball_ids and kaido.pk not in h.bd.groups[straw_hats]._ball_ids
    r.ok("Luffy is a Straw Hat and Kaido is not", in_crew, "")
    shiny_row = await bm.BattleSpecialBonus.objects.filter(special_id=h.SPECIAL["Shiny"]).afirst()
    shiny = shiny_row.bonus if shiny_row else 0

    plain = await w.give(1, LUFFY)
    shiny_card = await w.give(1, LUFFY, special="Shiny")
    other = await w.give(1, "Kaido")
    before = stats(await entered(w, plain))
    r.check("no season: Luffy as his card says", before, (luffy.attack, luffy.health))

    season = await make_season("stats")
    await bm.BattleSeasonGroupBonus.objects.acreate(season=season, group_id=straw_hats, bonus=200)
    await bm.BattleSeasonGroupBonus.objects.acreate(season=season, group_id=characters, bonus=50)
    await bm.BattleSeasonGroupBonus.objects.acreate(season=season, group_id=weapons, bonus=1000)
    await bm.BattleSeasonSpecialBonus.objects.acreate(season=season, special_id=h.SPECIAL["Shiny"], bonus=300)

    got = await entered(w, plain)
    r.check(
        "a group bonus, and a character in two boosted groups gets both (+200 +50)",
        stats(got),
        (luffy.attack + 250, luffy.health + 250),
    )
    r.check("the fighter remembers what the season gave it", (got["season_bonus"], got["season_health"]), (250, 250))
    got = await entered(w, other)
    r.check(
        "somebody outside the crew only gets the other group's (+50)",
        stats(got),
        (kaido.attack + 50, kaido.health + 50),
    )
    got = await entered(w, shiny_card)
    total = shiny + 300 + 250
    r.check(
        f"a season's bonus for a special stacks on the permanent one ({shiny} + 300, and the groups' 250)",
        stats(got),
        (luffy.attack + total, luffy.health + total),
    )
    w.override_settings(health_multiplier=2.0)
    got = await entered(w, plain)
    r.check(
        "the season's bonus is multiplied on the health side like the rest",
        (*stats(got), got["season_health"]),
        (luffy.attack + 250, luffy.health * 2 + 500, 500),
    )
    w.restore_settings()

    # a group of weapons is boosted like any other: the bonus goes into the weapon's own stats
    _, fight = await w.propose(1, 2)
    swordsman = await w.give(1, ZORO)
    blade = await w.give(1, WADO)
    await w.cmd_card(1, "add", countryball=swordsman)
    await w.cmd_card(1, "equip", item=blade, character=swordsman)
    state = await fight.state()
    held = state["p1_balls"][0]["equipment"][0]
    wado = ball(WADO)
    r.check(
        "a boosted group of weapons adds its bonus to the weapon's own stats",
        (held["attack"], held["health"], held["season_bonus"]),
        (wado.attack + 1000, wado.health + 1000, 1000),
    )
    r.check(
        "its bearer's own stats only carry the bonus of the characters",
        state["p1_balls"][0]["base_attack"],
        zoro.attack + 250,
    )
    await w.close_everything()

    # and the numbers of a fight move with it
    w.override_settings(health_multiplier=5.0)
    fight = await w.fight(1, 2, [plain], ["Kaido"])
    damage, _ = await hit(fight, 1)
    wanted = await plain_hit(LUFFY, "Kaido", luffy.attack + 250, w)
    usual = await plain_hit(LUFFY, "Kaido", luffy.attack, w)
    r.check(f"Luffy's hit on Kaido with the season ({usual} without)", damage, wanted)
    r.ok("which is more than without", wanted > usual, (wanted, usual))


async def matchup_modifiers(w: h.World):
    h.script_random()
    w.override_settings(health_multiplier=6.0)
    straw_hats = h.GROUP["Straw Hats"]
    luffy, kaido, sanji, zoro = ball(LUFFY), ball("Kaido"), ball(SANJI), ball(ZORO)
    season = await make_season("matchups")
    await bm.BattleSeasonMatchup.objects.acreate(
        season=season, attacker_group_id=straw_hats, defender=kaido, damage_multiplier=1.5
    )
    await bm.BattleSeasonMatchup.objects.acreate(
        season=season, attacker_group_id=straw_hats, defender_group_id=straw_hats, damage_multiplier=2.0
    )
    await bm.BattleSeasonMatchup.objects.acreate(season=season, attacker=sanji, defender=zoro, damage_multiplier=1.5)
    mark = f"\n-# 🏆 {season.name}: this matchup counts x{{:g}} this season."

    fight = await w.fight(1, 2, [LUFFY], ["Kaido"])
    state = await fight.state()
    r.check("the battle carries its season", (state["season"]["id"], state["season"]["name"]), (season.pk, season.name))
    r.check("and shows it under the board", fight.board.embed.footer.text, f"Season: {season.name}")
    damage, line = await hit(fight, 1)
    usual = await plain_hit(LUFFY, "Kaido", luffy.attack, w)
    r.check(
        f"a group against one character: x1.5 on the usual {usual}",
        damage,
        await plain_hit(LUFFY, "Kaido", luffy.attack, w, 1.5),
    )
    r.ok("the log says the season did it", line.endswith(mark.format(1.5)), line)
    damage, line = await hit(fight, 2)
    r.check("the line is one-way: Kaido hits Luffy as usual", damage, await plain_hit("Kaido", LUFFY, kaido.attack, w))
    r.ok("and the log says nothing of the season", "🏆" not in line, line)
    await w.close_everything()

    permanent = await battle_cog.get_matchup_multiplier(sanji.pk, zoro.pk)
    r.check("Sanji on Zoro is x1.2 all year", permanent, 1.2)
    fight = await w.fight(1, 2, [SANJI], [ZORO])
    damage, line = await hit(fight, 1)
    wanted = await plain_hit(SANJI, ZORO, sanji.attack, w, 1.5)
    r.check(
        "the season's x1.5 multiplies with it (x1.8 in all), the exact pair winning over the crew's x2", damage, wanted
    )
    r.ok(
        "both are told: the rivalry and the season",
        "(lore advantage!)" in line and line.endswith(mark.format(1.5)),
        line,
    )
    damage, line = await hit(fight, 2)
    wanted = await plain_hit(ZORO, SANJI, zoro.attack, w, 2.0)
    r.check("Zoro on Sanji has no line of his own: the crew's x2 on top of his x1.2", damage, wanted)
    await w.close_everything()

    fight = await w.fight(1, 2, [LUFFY], [LUFFY])
    damage, line = await hit(fight, 1)
    r.check("a mirror match is left alone by the season too", damage, await plain_hit(LUFFY, LUFFY, luffy.attack, w))
    await w.close_everything()

    # equipment's part multiplies with the season's
    fight = await w.fight(1, 2, [(LUFFY, [GOMU])], ["Kaido"])
    state = await fight.state()
    attacker, defender = (engine.BattleBall.from_dict(state[f"{side}_balls"][0]) for side in ("p1", "p2"))
    worn = await battle_cog.get_equipment_multiplier(attacker, defender, await w.cog.get_settings())
    damage, _ = await hit(fight, 1)
    s = await w.cog.get_settings()
    tier, _ = engine.tier_scaling(luffy.rarity, kaido.rarity, s)
    relation = await battle_cog.get_matchup_multiplier(luffy.pk, kaido.pk)
    r.check(
        "who they are, what they wear and the season multiply together",
        damage,
        round(attacker.attack * relation * worn * 1.5 * tier),
    )


# -- 4b. a boosted group of items --------------------------------------------------------------------------


class MixedGroup:
    """A group holding a character and a weapon, put in the bot's cache for the time of one check."""

    pk = -13
    name = "ZZTEST Mixed"

    def __init__(self, ball_ids):
        self._ball_ids = frozenset(ball_ids)

    def __str__(self):
        return self.name


async def item_modifiers(w: h.World):
    h.script_random()
    contribution = h.loadout.contribution
    zoro, kaido, wado, gomu = ball(ZORO), ball("Kaido"), ball(WADO), ball(GOMU)
    weapons, katanas = h.GROUP["Weapons"], h.GROUP["Katanas"]
    r.ok("the blade is a weapon and a katana", {weapons, katanas} <= set(bm.group_ids_of(wado.pk)))

    async def armed(character: str, item: str, n: int = 1) -> tuple[h.Fight, h.FakeInteraction]:
        """A plan in which player `n` has added one character and handed it one item."""
        _, fight = await w.propose(1, 2)
        bearer = await w.give(n, character)
        await w.cmd_card(n, "add", countryball=bearer)
        told = await w.cmd_card(n, "equip", item=await w.give(n, item), character=bearer)
        return fight, told

    def shape(state: dict, side: str = "p1") -> tuple:
        card = state[f"{side}_balls"][0]
        held = card["equipment"][0]
        return card["attack"], card["max_health"], card["health"], held["attack"], held["health"]

    def given(state: dict, side: str = "p1") -> tuple:
        held = state[f"{side}_balls"][0]["equipment"][0]
        return held.get("season_bonus"), held.get("season_health")

    fight, told = await armed(ZORO, WADO)
    state = await fight.state()
    without = shape(state)
    own = state["p1_balls"][0]["equipment"][0]["percent"]
    r.check(
        "no season: the blade as its card says, and nothing given",
        (without[3:], given(state)),
        ((wado.attack, wado.health), (0, 0)),
    )
    r.ok("and no word of a season when it is handed over", not told.said("🏆"), told.texts())
    await w.close_everything()
    fight, _ = await armed("Kaido", WADO)
    state = await fight.state()
    plain_other = shape(state)
    default = state["p1_balls"][0]["equipment"][0]["percent"]
    r.ok(f"Zoro holds his blade at {own}%, Kaido at {default}%", own > default > 0, (own, default))
    await w.close_everything()

    season = await make_season("items")
    await bm.BattleSeasonGroupBonus.objects.acreate(season=season, group_id=weapons, bonus=100)
    fight, told = await armed(ZORO, WADO)
    state = await fight.state()
    within = shape(state)
    r.check(
        "in season the bonus is in the blade's own stats, and remembered",
        (within[3:], given(state)),
        ((wado.attack + 100, wado.health + 100), (100, 100)),
    )
    gain = contribution(wado.attack + 100, own) - contribution(wado.attack, own)
    r.check(
        f"its rightful owner gets it at {own}%: +{gain} on attack and on health",
        (within[0] - without[0], within[1] - without[1], within[2] - without[2]),
        (gain, gain, gain),
    )
    r.check("which is the bonus times the percent", gain, 100 * own // 100)
    line = f"-# 🏆 {season.name}: this item counts +100 ATK and +100 HP more this season, before that percent."
    r.ok("/battle equip says what the season adds", told.said(line), told.texts())
    r.ok(
        "and counts it in what the character gains",
        told.said(f"+{contribution(wado.attack + 100, own)} ATK, +{contribution(wado.health + 100, own)} HP"),
        told.texts(),
    )
    r.check(
        "the bearer's own stats are left alone: no character group is boosted", state["p1_balls"][0]["season_bonus"], 0
    )
    await w.close_everything()

    fight, _ = await armed("Kaido", WADO)
    other = shape(await fight.state())
    less = contribution(wado.attack + 100, default) - contribution(wado.attack, default)
    r.check(
        f"somebody holding it at {default}% gets the same bonus at {default}%: +{less}",
        (other[0] - plain_other[0], other[1] - plain_other[1]),
        (less, less),
    )
    r.ok("less than its owner does", less < gain, (less, gain))
    await w.close_everything()

    fight, told = await armed(LUFFY, GOMU)
    state = await fight.state()
    held = state["p1_balls"][0]["equipment"][0]
    r.check(
        "an item outside the boosted group gets nothing",
        (held["attack"], held["health"], held["season_bonus"], told.said("🏆")),
        (gomu.attack, gomu.health, 0, False),
    )
    await w.close_everything()

    await bm.BattleSeasonGroupBonus.objects.acreate(season=season, group_id=katanas, bonus=30)
    fight, _ = await armed(ZORO, WADO)
    r.check("an item in two boosted groups gets both (+100 +30)", given(await fight.state()), (130, 130))
    await w.close_everything()
    await bm.BattleSeasonGroupBonus.objects.filter(season=season, group_id=katanas).adelete()

    await bm.BattleSeasonSpecialBonus.objects.acreate(season=season, special_id=h.SPECIAL["Shiny"], bonus=300)
    _, fight = await w.propose(1, 2)
    bearer = await w.give(1, ZORO)
    await w.cmd_card(1, "add", countryball=bearer)
    await w.cmd_card(1, "equip", item=await w.give(1, WADO, special="Shiny"), character=bearer)
    share = h.loadout.special_share(300, (await w.cog.get_settings()).item_special_percent)
    r.check(
        "the special an item wears adds its share of the season's bonus to the one of the group",
        given(await fight.state()),
        (100 + share, 100 + share),
    )
    await w.close_everything()
    await bm.BattleSeasonSpecialBonus.objects.filter(season=season).adelete()

    w.override_settings(health_multiplier=2.0)
    fight, _ = await armed(ZORO, WADO)
    state = await fight.state()
    held = state["p1_balls"][0]["equipment"][0]
    r.check(
        "the item's season bonus is multiplied on the health side like the item's own health",
        (held["attack"], held["health"], held["season_health"]),
        (wado.attack + 100, wado.health * 2 + 200, 200),
    )
    await w.close_everything()
    w.restore_settings()

    # handed over before the season, fought in it, and the other way round: settled when the fight begins
    await bm.BattleSeason.objects.filter(pk=season.pk).aupdate(enabled=False)
    fight, _ = await armed(ZORO, WADO)
    await w.cmd_card(2, "add", countryball=await w.give(2, "Kaido"))
    r.check("handed over out of season", shape(await fight.state()), without)
    await bm.BattleSeason.objects.filter(pk=season.pk).aupdate(enabled=True)
    await fight.ready(1)
    await fight.ready(2)
    state = await fight.state()
    r.check(
        "begun in season: the item and its bearer are what they would be had it been handed over in season",
        (shape(state), given(state), state["season"]["id"]),
        (within, (100, 100), season.pk),
    )
    await w.close_everything()

    fight, _ = await armed(ZORO, WADO)
    await w.cmd_card(2, "add", countryball=await w.give(2, "Kaido"))
    r.check("handed over in season", shape(await fight.state()), within)
    await bm.BattleSeason.objects.filter(pk=season.pk).aupdate(enabled=False)
    await fight.ready(1)
    await fight.ready(2)
    state = await fight.state()
    r.check(
        "begun out of season: the bonus is taken back, to the figure",
        (shape(state), given(state), state["season"]),
        (without, (0, 0), None),
    )
    await w.close_everything()

    # the same when the figure of the season changed in between, and for the other player's deck
    await bm.BattleSeason.objects.filter(pk=season.pk).aupdate(enabled=True)
    _, fight = await w.propose(1, 2)
    await w.cmd_card(1, "add", countryball=await w.give(1, "Kaido"))
    bearer = await w.give(2, ZORO)
    await w.cmd_card(2, "add", countryball=bearer)
    await w.cmd_card(2, "equip", item=await w.give(2, WADO), character=bearer)
    await bm.BattleSeasonGroupBonus.objects.filter(season=season).aupdate(bonus=40)
    await fight.ready(1)
    await fight.ready(2)
    state = await fight.state()
    edited = contribution(wado.attack + 40, own) - contribution(wado.attack, own)
    r.check(
        "a bonus edited between the hand-over and the fight is replaced by the one of the fight",
        (given(state, "p2"), shape(state, "p2")[0] - without[0]),
        ((40, 40), edited),
    )
    await w.close_everything()
    await bm.BattleSeasonGroupBonus.objects.filter(season=season).aupdate(bonus=100)

    # an item written into a plan before seasons reached equipment remembers nothing
    fight, _ = await armed(ZORO, WADO)
    state = await fight.state()
    old = state["p1_balls"][0]
    for key in ("season_bonus", "season_health"):
        del old["equipment"][0][key]
    old["equipment"][0].update(attack=wado.attack, health=wado.health)
    old.update(attack=without[0], max_health=without[1], health=without[2])
    s = await w.cog.get_settings()
    seasons.enter(state, await seasons.running_snapshot(), s.health_multiplier, s.full_set_bonus_percent)
    r.check(
        "an item of an older plan is given the bonus when its fight begins",
        (shape(state), given(state)),
        (within, (100, 100)),
    )
    await w.close_everything()

    # a weapon and a fruit together: the full set bonus counts on the boosted figures
    _, fight = await w.propose(1, 2)
    captain = await w.give(1, LUFFY)
    await w.cmd_card(1, "add", countryball=captain)
    for item in (GOMU, WADO):
        await w.cmd_card(1, "equip", item=await w.give(1, item), character=captain)
    card = (await fight.state())["p1_balls"][0]
    parts = {entry["slot"]: entry for entry in card["equipment"]}
    attack = card["base_attack"] + sum(contribution(entry["attack"], entry["percent"]) for entry in parts.values())
    r.check(
        "the full set bonus is taken on figures that hold the item's season bonus",
        (card["attack"], parts["weapon"]["attack"], parts["fruit"]["season_bonus"]),
        (round(attack * (1 + s.full_set_bonus_percent / 100)), wado.attack + 100, 0),
    )
    await w.close_everything()

    # a season ending in the middle of a fight changes nothing for the items either
    w.override_settings(health_multiplier=8.0)
    fight = await w.fight(1, 2, [(ZORO, [WADO])], ["Kaido"])
    before = (await fight.state())["p1_balls"][0]
    first, _ = await hit(fight, 1)
    await bm.BattleSeason.objects.filter(pk=season.pk).aupdate(ends_at=now() - timedelta(seconds=1))
    await bm.BattleSeasonGroupBonus.objects.filter(season=season).aupdate(bonus=999)
    r.check("the season is over", await bm.BattleSeason.arunning(), None)
    await hit(fight, 2)
    third, _ = await hit(fight, 1)
    after = (await fight.state())["p1_balls"][0]
    r.check(
        "the blade keeps the bonus of the season the battle began in, and hits the same",
        (after["attack"], after["equipment"][0]["attack"], after["equipment"][0]["season_bonus"], third),
        (before["attack"], wado.attack + 100, 100, first),
    )
    r.ok(
        "which is more than the blade gives out of season",
        before["attack"] - before["base_attack"] > without[0] - zoro.attack,
    )
    await w.close_everything()
    w.restore_settings()

    # what the panel and /battle info say of it
    help_text = bm.BattleSeasonGroupBonus._meta.get_field("bonus").help_text
    r.ok(
        "the panel says a group bonus reaches items, and at what percent",
        "weapon or a devil fruit" in help_text and "percent" in help_text and "gives nothing" not in help_text,
        help_text,
    )
    inline = next(
        i
        for i in admin.site._registry[bm.BattleSeason].get_inline_instances(admin_request())
        if i.model is bm.BattleSeasonGroupBonus
    )
    r.ok("and so does the heading of its table", "characters and items alike" in inline.verbose_name_plural, "")

    await bm.BattleSeason.objects.filter(name__startswith=PREFIX).adelete()
    season = await make_season("told")
    await bm.BattleSeasonGroupBonus.objects.acreate(season=season, group_id=h.GROUP["Straw Hats"], bonus=200)
    text = await battle_info.season_modifiers(season, s)
    r.ok(
        "the season page: a group of characters is told as before, with no word of items",
        "- Every character of **Straw Hats**: **+200 ATK and +200 HP**." in text and "item" not in text,
        text,
    )
    await bm.BattleSeasonGroupBonus.objects.acreate(season=season, group_id=weapons, bonus=100)
    text = await battle_info.season_modifiers(season, s)
    wanted = (
        "**Groups**\n"
        "- Every character of **Straw Hats**: **+200 ATK and +200 HP**.\n"
        "- Every item of **Weapons**: **+100 ATK and +100 HP**, for whoever holds it.\n"
        "-# An item's bonus is added to its own stats: whoever holds it gets it at the percent they hold "
        "that item at."
    )
    r.ok("a group of items is told as reaching whoever holds one, at their percent", wanted in text, text)
    mixed = MixedGroup({zoro.pk, wado.pk})
    h.bd.groups[mixed.pk] = mixed
    try:
        r.check(
            "a group holding both is told as both",
            battle_info.group_bonus_line(mixed, 50, s),
            "- Everything in **ZZTEST Mixed**, characters and items: **+50 ATK and +50 HP**.",
        )
    finally:
        del h.bd.groups[mixed.pk]
    await w.player(31)
    i = await w.cmd(31, "info", character=zoro)
    field = fields_of(i.sent[0].embed)[f"Season: {season.name}"]
    wanted = (
        "- As one of the **Straw Hats**: **+200 ATK and +200 HP**.\n"
        "- Holding an item of **Weapons**: the item counts **+100 ATK and +100 HP** more, which it gets at the "
        "percent it holds that item at.\n"
        "-# On top of everything above, for battles started while the season runs."
    )
    r.check("/battle info character: its own group, then what a boosted item brings it", field, wanted)
    i = await w.cmd(31, "info", character=kaido)
    field = fields_of(i.sent[0].embed)[f"Season: {season.name}"]
    r.ok(
        "a character outside every boosted group is still told of the items",
        field.startswith("- Holding an item of **Weapons**") and "As one of" not in field,
        field,
    )
    i = await w.cmd(31, "info", character=wado)
    r.ok("and the command still answers for characters only", i.first.startswith(f"**{WADO}** is a weapon"), i.first)


# -- 5. a battle keeps the season it began in ----------------------------------------------------------------


async def item_specials(w: h.World):
    """What a weapon or a devil fruit gets for the special it wears, all year and in a season."""
    h.script_random()
    contribution = h.loadout.contribution
    zoro, wado, gomu = ball(ZORO), ball(WADO), ball(GOMU)
    special_id = h.SPECIAL[PLAIN_SPECIAL]
    if await bm.BattleSpecialBonus.objects.filter(special_id=special_id).aexists():
        r.note(f"{PLAIN_SPECIAL} already has a bonus in this database: this scenario needs a special without one")
        return
    r.check("a quarter of a special's bonus by default", bm.BattleSettings().item_special_percent, 25)
    w.override_settings(item_special_percent=25, health_multiplier=3.0)
    s = await w.cog.get_settings()

    async def armed(special: str | None, bearer_special: str | None = None, items=(WADO,)):
        """Zoro in the deck of player 1 with these items, all wearing the same special."""
        _, fight = await w.propose(1, 2)
        bearer = await w.give(1, ZORO, special=bearer_special)
        await w.cmd_card(1, "add", countryball=bearer)
        told = None
        for item in items:
            told = await w.cmd_card(1, "equip", item=await w.give(1, item, special=special), character=bearer)
        return fight, told

    def held(state: dict) -> tuple:
        entry = state["p1_balls"][0]["equipment"][0]
        return entry["attack"], entry["health"]

    plain = (wado.attack, wado.health * 3)
    fight, told = await armed(None)
    state = await fight.state()
    bare, own = stats(state["p1_balls"][0]), state["p1_balls"][0]["equipment"][0]["percent"]
    r.check("a plain blade is worth what its card says", held(state), plain)
    r.ok("and nothing is said of a special", not told.said("for its special"), told.texts())
    await w.close_everything()
    fight, _ = await armed(PLAIN_SPECIAL)
    state = await fight.state()
    r.check("a special with no bonus gives its item nothing", (held(state), stats(state["p1_balls"][0])), (plain, bare))
    await w.close_everything()

    row = await bm.BattleSpecialBonus.objects.acreate(special_id=special_id, bonus=1000, note=PREFIX + "items")
    fight, told = await armed(None)
    state = await fight.state()
    r.check("with a bonus on the special, a plain blade has not moved", held(state), plain)
    r.check("nor has its bearer", stats(state["p1_balls"][0]), bare)
    await w.close_everything()

    fight, told = await armed(PLAIN_SPECIAL)
    state = await fight.state()
    boosted = (wado.attack + 250, (wado.health + 250) * 3)
    r.check("+1000 on the special: +250 on the blade, before the health multiplier", held(state), boosted)
    wanted = (zoro.attack + contribution(boosted[0], own), zoro.health * 3 + contribution(boosted[1], own))
    r.check(f"its bearer gets it at {own}%", stats(state["p1_balls"][0]), wanted)
    r.check("and nothing for himself", state["p1_balls"][0]["base_attack"], zoro.attack)
    line = f"**{PLAIN_SPECIAL}**: this item counts +250 ATK and +750 HP more for its special, before that percent."
    r.ok("/battle equip says it", told.said(line), told.texts())
    await w.cmd_card(2, "add", countryball=await w.give(2, "Kaido"))
    await fight.ready(1)
    await fight.ready(2)
    state = await fight.state()
    r.check("the fight begins on the same figures: nothing counted twice", stats(state["p1_balls"][0]), wanted)
    await w.close_everything()

    fight, _ = await armed(PLAIN_SPECIAL, bearer_special=PLAIN_SPECIAL)
    r.check(
        "a special on the character too: all of it for him, on top of the blade's share",
        stats((await fight.state())["p1_balls"][0]),
        (wanted[0] + 1000, wanted[1] + 3000),
    )
    await w.close_everything()

    fight, _ = await armed(PLAIN_SPECIAL, items=(WADO, GOMU))
    card = (await fight.state())["p1_balls"][0]
    fruit = next(entry for entry in card["equipment"] if entry["slot"] == "fruit")
    r.check(
        "a devil fruit gets it like a weapon",
        (fruit["attack"], fruit["health"]),
        (gomu.attack + 250, (gomu.health + 250) * 3),
    )
    await w.close_everything()

    # a preset hands its items over the same way
    bearer = await w.give(1, ZORO)
    blade = await w.give(1, WADO, special=PLAIN_SPECIAL)
    await w.cmd_with(
        1,
        "preset_save",
        {
            "name": "zz special",
            "character": await w.arg(1, bearer, "preset_save", "character"),
            "weapon": await w.arg(1, blade, "preset_save", "weapon"),
        },
    )
    _, fight = await w.propose(1, 2)
    await w.cmd(1, "add", preset="zz special")
    r.check("a preset gives the same figures", stats((await fight.state())["p1_balls"][0]), wanted)
    await w.close_everything()
    await w.cmd_with(1, "preset_delete", {"name": "zz special"})

    w.override_settings(item_special_percent=0, health_multiplier=3.0)
    fight, told = await armed(PLAIN_SPECIAL)
    r.check("0% in the settings turns it off", held(await fight.state()), plain)
    r.ok("and nothing is said of it", not told.said("for its special"), told.texts())
    r.check("nor in /battle info", battle_info.item_special_note(await w.cog.get_settings()), "")
    await w.close_everything()
    w.override_settings(item_special_percent=25, health_multiplier=3.0)

    # a season's bonus for the special, on top of the year-round one, settled when the fight begins
    season = await make_season("item specials")
    await bm.BattleSeasonSpecialBonus.objects.acreate(season=season, special_id=special_id, bonus=400)
    in_season = (wado.attack + 350, (wado.health + 350) * 3)
    fight, _ = await armed(PLAIN_SPECIAL)
    r.check("a season's +400 adds +100 to the +250", held(await fight.state()), in_season)
    await w.close_everything()
    fight, _ = await armed(None)
    r.check("a plain blade gets nothing of the season's either", held(await fight.state()), plain)
    await w.close_everything()

    for enabled, before, after in ((False, boosted, in_season), (True, in_season, boosted)):
        await bm.BattleSeason.objects.filter(pk=season.pk).aupdate(enabled=enabled)
        fight, _ = await armed(PLAIN_SPECIAL)
        await w.cmd_card(2, "add", countryball=await w.give(2, "Kaido"))
        r.check(f"handed over with the season {'on' if enabled else 'off'}", held(await fight.state()), before)
        await bm.BattleSeason.objects.filter(pk=season.pk).aupdate(enabled=not enabled)
        await fight.ready(1)
        await fight.ready(2)
        state = await fight.state()
        r.check("and settled on the season of the fight", held(state), after)
        r.check(
            "its bearer with it",
            stats(state["p1_balls"][0]),
            (zoro.attack + contribution(after[0], own), zoro.health * 3 + contribution(after[1], own)),
        )
        await w.close_everything()

    # what /battle info says of it
    await bm.BattleSeason.objects.filter(pk=season.pk).aupdate(enabled=True)
    await w.player(31)
    i = await w.cmd(31, "info", character=zoro)
    fields = fields_of(i.sent[0].embed)
    note = battle_info.item_special_note(s)
    r.ok("the note gives the share", "counts 25% of that bonus" in note, note)
    r.ok("/battle info character: under the special cards", fields["Special cards"].endswith(note), fields)
    told = fields[f"Season: {season.name}"]
    r.ok(
        "and what an item of the season's special brings",
        "- Holding an item wearing" in told and "the item counts **+100 ATK and +100 HP** more" in told,
        told,
    )
    r.ok("no field too long for Discord", all(len(value) <= 1024 for value in fields.values()), fields)
    r.ok("the season page says it too", note in await battle_info.season_modifiers(season, s), "")
    await bm.BattleSeason.objects.filter(pk=season.pk).adelete()
    text = (await w.cmd(31, "info")).sent[0].text()
    r.ok("and so does the page shown between two seasons", note in text, text)
    await bm.BattleSpecialBonus.objects.filter(pk=row.pk).adelete()
    w.restore_settings()


async def mid_battle(w: h.World):
    h.script_random()
    w.override_settings(health_multiplier=8.0)
    luffy, kaido = ball(LUFFY), ball("Kaido")
    straw_hats = h.GROUP["Straw Hats"]

    async def open_season(name: str):
        season = await make_season(name)
        await bm.BattleSeasonGroupBonus.objects.acreate(season=season, group_id=straw_hats, bonus=200)
        await bm.BattleSeasonMatchup.objects.acreate(
            season=season, attacker_group_id=straw_hats, defender=kaido, damage_multiplier=1.5
        )
        return season

    season = await open_season("ending")
    fight = await w.fight(1, 2, [LUFFY], ["Kaido"])
    wanted = await plain_hit(LUFFY, "Kaido", luffy.attack + 200, w, 1.5)
    first, _ = await hit(fight, 1)
    r.check("in season: +200 attack and x1.5 on Kaido", first, wanted)
    # the season ends, and what is left of it in the panel is changed for good measure
    await bm.BattleSeason.objects.filter(pk=season.pk).aupdate(ends_at=now() - timedelta(seconds=1))
    await bm.BattleSeasonMatchup.objects.filter(season=season).aupdate(damage_multiplier=4.0)
    await bm.BattleSeasonGroupBonus.objects.filter(season=season).aupdate(bonus=999)
    r.check("the season is over", await bm.BattleSeason.arunning(), None)
    await hit(fight, 2)
    third, line = await hit(fight, 1)
    r.check("the battle it began in is played by it to the end", third, wanted)
    r.ok(
        "and still says so",
        f"🏆 {season.name}" in line and fight.board.embed.footer.text == f"Season: {season.name}",
        line,
    )
    state = await fight.state()
    r.check("the fighter keeps the stats it entered with", state["p1_balls"][0]["attack"], luffy.attack + 200)
    await w.close_everything()

    fight = await w.fight(1, 2, [LUFFY], ["Kaido"])
    damage, line = await hit(fight, 1)
    r.check("a battle begun after the end has none of it", damage, await plain_hit(LUFFY, "Kaido", luffy.attack, w))
    r.check("and no season in its state", (await fight.state())["season"], None)
    r.check("nor under its board", fight.board.embed.footer.text, None)
    # a season that opens while a battle is being played does not reach it either
    await bm.BattleSeason.objects.filter(pk=season.pk).adelete()
    await open_season("late")
    await hit(fight, 2)
    damage, line = await hit(fight, 1)
    r.check(
        "a season opening mid-battle changes nothing for it", damage, await plain_hit(LUFFY, "Kaido", luffy.attack, w)
    )
    r.ok("and is not mentioned", "🏆" not in line, line)
    await w.close_everything()
    await bm.BattleSeason.objects.filter(name__startswith=PREFIX).adelete()

    # the deck is built before the season, the fight begins in it: the bonus arrives when the fight begins
    async def build(with_wager: int = 0):
        _, fight = await w.propose(1, 2, wager=with_wager)
        captain = await w.give(1, LUFFY)
        await w.cmd_card(1, "add", countryball=captain)
        for item in (GOMU, "Wado Ichimonji"):
            await w.cmd_card(1, "equip", item=await w.give(1, item), character=captain)
        await w.cmd_card(2, "add", countryball=await w.give(2, "Kaido"))
        return fight

    def shape(state: dict) -> tuple:
        card = state["p1_balls"][0]
        return card["attack"], card["max_health"], card["health"], card["base_attack"], card["base_health"]

    fight = await build()
    without = shape(await fight.state())
    await w.close_everything()
    season = await open_season("between")
    fight = await build()
    within = shape(await fight.state())
    await w.close_everything()
    r.ok(
        "the Battle Plan shows the season's bonus while a deck is built in it",
        within[3] == without[3] + 200,
        (without, within),
    )
    await bm.BattleSeason.objects.filter(pk=season.pk).aupdate(enabled=False)

    fight = await build()
    r.check("built out of season", shape(await fight.state()), without)
    await bm.BattleSeason.objects.filter(pk=season.pk).aupdate(enabled=True)
    await fight.ready(1)
    await fight.ready(2)
    state = await fight.state()
    r.check(
        "begun in season: the fighter is what it would be had it been added in season, equipment included",
        shape(state),
        within,
    )
    r.check("and the battle belongs to the season", state["season"]["id"], season.pk)
    await w.close_everything()

    fight = await build()
    r.check("built in season", shape(await fight.state()), within)
    await bm.BattleSeason.objects.filter(pk=season.pk).aupdate(enabled=False)
    await fight.ready(1)
    await fight.ready(2)
    state = await fight.state()
    r.check("begun out of season: the bonus is taken back, to the figure", shape(state), without)
    r.check("and the battle belongs to none", state["season"], None)
    await w.close_everything()

    # a start that fails on the wager leaves no season behind, and the next one takes it again
    await bm.BattleSeason.objects.filter(pk=season.pk).aupdate(enabled=True)
    await w.player(1, money=100)
    await w.player(2, money=0)
    fight = await build(with_wager=50)
    await fight.ready(1)
    i = await fight.ready(2)
    state = await fight.state()
    r.ok("a wager that cannot be paid: not started", i.said("can no longer afford"), i.texts())
    r.check("and no season, turn or log left in the plan", [k for k in ("season", "turn", "log") if k in state], [])
    await w.player(2, money=100)
    await fight.ready(1)
    await fight.ready(2)
    state = await fight.state()
    r.check(
        "paid, it starts in the season, with the same figures",
        (state["season"]["id"], shape(state)),
        (season.pk, within),
    )


# -- 6. the leaderboard ---------------------------------------------------------------------------------------


async def leaderboard(w: h.World):
    scope = w.parameter("leaderboard", "scope")
    choices = [(c.name, c.value) for c in await w.cog.leaderboard_scope(None, "")]
    r.check("the two scopes come first", choices[:2], [("Current season", "season"), ("All time", "all")])
    r.check("the scope is optional, with suggestions", (scope.required, bool(scope.autocomplete)), (False, True))
    foreign = (await h.aforeign_rows())["records"]
    mine_only = foreign == 0 and await bm.BattleRecord.objects.acount() == 0
    if not mine_only:
        r.note("battle records that are not this scenario's: the exact tables are not checked")

    i = await w.cmd(21, "leaderboard", scope="season")
    r.check("the season's ranking with no season running", i.first, NO_SEASON)
    r.ok("said to the one who asked only", i.sent[0].ephemeral, "")

    players = {n: await w.player(n) for n in range(21, 25)}

    async def record(p1: int, p2: int, winner: int, days_ago: float):
        row = await bm.BattleRecord.objects.acreate(
            player1=players[p1], player2=players[p2], winner=players[winner], turns=3
        )
        await bm.BattleRecord.objects.filter(pk=row.pk).aupdate(created_at=now() - timedelta(days=days_ago))

    # before the season: 21 wins three times. In it: 22 beats 21 twice, 23 beats 22 once
    for _ in range(3):
        await record(21, 22, 21, 30)
    for _ in range(2):
        await record(22, 21, 22, 1)
    await record(23, 22, 23, 2)

    i = await w.cmd(21, "leaderboard")
    text = i.sent[0].text()
    r.ok("no season: the default is all time", "Battle Leaderboard" in text and "Season:" not in text, text[:80])
    if mine_only:
        r.ok("all time, 21 leads with the wins of before", "### 🥇\n> Tester21\n> **3W - 2L**" in text, text)

    season = await make_season("ranked", -10, 10)
    i = await w.cmd(21, "leaderboard")
    text = i.sent[0].text()
    r.ok("a season is running: it is the default, and named", f"-# Season: **{season.name}**" in text, text[:160])
    if mine_only:
        first = "### 🥇\n> Tester22\n> **2W - 1L** • Win rate: 66.7%" in text
        second = "### 🥈\n> Tester23\n> **1W - 0L** • Win rate: 100.0%" in text
        r.ok("only the battles finished between its dates count", first and second, text)
        r.ok("somebody who only won before it is not ranked", "Tester21" not in text, text)
    i = await w.cmd(21, "leaderboard", scope="season")
    r.check("asked for by name, the same table", i.sent[0].text(), text)
    i = await w.cmd(21, "leaderboard", scope="all")
    text = i.sent[0].text()
    r.ok("all time is still there for the asking", "-# All time" in text and "Season:" not in text, text[:80])
    if mine_only:
        r.ok("with every battle", "> Tester21\n> **3W - 2L**" in text and "> Tester22\n> **2W - 4L**" in text, text)

    # a battle is ranked by when it ended: one finished on the very end date is outside
    await bm.BattleRecord.objects.filter(winner=players[23]).aupdate(created_at=season.ends_at)
    i = await w.cmd(21, "leaderboard")
    r.ok("a battle finished at the end date is no longer the season's", "Tester23" not in i.sent[0].text(), "")

    await bm.BattleSeason.objects.filter(pk=season.pk).adelete()
    empty = await make_season("empty", -0.01, 5)
    i = await w.cmd(21, "leaderboard")
    wanted = (
        f"No battles have been recorded in **{empty.name}** yet. `/battle leaderboard scope:All time` shows the "
        "ranking since the beginning."
    )
    r.check("a season nobody has fought in yet", i.first, wanted)
    await bm.BattleRecord.objects.filter(player1__in=list(players.values())).adelete()


# -- 7. /battle info character --------------------------------------------------------------------------------


def nothing_special():
    """A character of the dex no table says anything about: no item, no matchup, no bond, no buff."""
    bonded = set(bm.GroupMatchup.objects.values_list("group_id", flat=True))
    named = set(bm.Matchup.objects.values_list("attacker_id", flat=True))
    named |= set(bm.Matchup.objects.values_list("defender_id", flat=True))
    named |= set(bm.EquipAffinity.objects.exclude(character=None).values_list("character_id", flat=True))
    named |= set(bm.EquipResistance.objects.exclude(character=None).values_list("character_id", flat=True))
    named |= set(bm.Buff.objects.exclude(ball=None).values_list("ball_id", flat=True))
    characters = h.bd.groups[h.GROUP["Characters"]].balls
    for candidate in sorted(characters, key=lambda b: (-b.rarity, b.country)):
        if candidate.enabled and candidate.pk not in named and not (set(bm.group_ids_of(candidate.pk)) & bonded):
            return candidate
    return None


async def info_character(w: h.World):
    parameter = w.parameter("info", "character")
    r.check(
        "the character argument: its own list, and optional",
        (type(parameter._annotation).__name__, parameter.required),
        ("DexCharacterTransformer", False),
    )
    await w.player(31)
    listed = await w.options(31, "info", "character")
    characters = {b.pk: b for b in h.bd.groups[h.GROUP["Characters"]].balls}
    listed_balls = [characters.get(int(value)) for _, value in listed]
    r.check("25 choices, as many as Discord takes", len(listed), 25)
    r.ok("characters only", all(b is not None for b in listed_balls), "")
    rarities = [b.rarity for b in listed_balls if b]
    r.check("the rarest first", rarities, sorted(rarities))
    owned = await h.BallInstance.objects.filter(player__discord_id=w.user(31).id).acount()
    r.check("offered to somebody who owns no card at all", owned, 0)
    found = await w.options(31, "info", "character", "Monkey D. Luffy")
    r.check("a name with a dot typed in full", found, [(LUFFY, str(h.BALL[LUFFY]))])
    r.check("no weapon in the list", await w.options(31, "info", "character", "wado ichi"), [])
    transformer = parameter._annotation
    interaction = h.FakeInteraction(w, w.user(31))
    picked = await transformer.transform(interaction, str(h.BALL[ZORO]))
    typed = await transformer.transform(interaction, "roronoa zoro")
    r.check("picked from the list or typed by hand: the treasure", (picked.country, typed.country), (ZORO, ZORO))
    try:
        await transformer.transform(interaction, "nobody at all")
        verdict = "taken"
    except h.commands.BadArgument as error:
        verdict = str(error)
    r.check("a name nobody bears", verdict, "That character could not be found. Pick one from the list.")

    s = await w.cog.get_settings()
    luffy = ball(LUFFY)
    i = await w.cmd(31, "info", character=luffy)
    card = i.sent[0]
    r.ok("the answer is an embed for the one who asked", card.embed is not None and card.ephemeral, i.texts())
    got = fields_of(card.embed)
    r.check(
        "no season: no field for one, and the footer says so",
        ([n for n in got if n.startswith("Season")], card.embed.footer.text),
        ([], "No battle season is running right now."),
    )
    r.ok(
        "its rarity and its band",
        f"**T{luffy.rarity:g}**, in the band T1 to T15 (band 1 of 6" in got["Rarity"],
        got["Rarity"],
    )
    lines = got["Rarity"].split("\n")[1:]
    wanted = [
        f"- same band: **x{s.tier_same_multiplier:g}**",
        f"- one band more common: **x{s.tier_enemy_1_lower_multiplier:g}**",
        f"- two bands or more: **x{s.tier_enemy_2plus_lower_multiplier:g}**",
    ]
    r.check("what the band changes; the rarest band has nobody rarer to list", lines, wanted)
    health = round(luffy.health * s.health_multiplier)
    told = (
        f"**{luffy.attack} ATK** and **{luffy.health} HP** on its card.\n"
        f"Health counts **x{s.health_multiplier:g}** in a battle: it enters the fight with **{luffy.attack} ATK** "
        f"and **{health} HP**.\n-# Before the % bonuses of your own card, its special and what it holds."
    )
    r.check("attack, health and the health multiplier", got["Attack and health"], told)
    r.check(
        "the Capacity under its own name, with what it does",
        got[f"Capacity: {luffy.capacity_name}"],
        f"A special attack at **x{s.default_capacity_multiplier:g}**. Usable once per battle.",
    )

    equipment = got["Equipment"]
    rows = [row async for row in bm.EquipAffinity.objects.filter(character=luffy).select_related("item", "item_group")]
    own = [row for row in rows if row.item_id and row.percent >= s.default_equip_percent]
    badly = [row for row in rows if row.percent < s.default_equip_percent]
    kinds = [row for row in rows if row.item_group_id and row.percent >= s.default_equip_percent]
    r.ok("Luffy has items of his own, and things he cannot use", own and badly, (len(own), len(kinds), len(badly)))
    r.ok(f"his own: the Gomu Gomu at {own[0].percent}%", f"- **{GOMU}**: **200%**" in equipment, equipment)
    named = all(
        f"**{row.item.country if row.item_id else row.item_group}**: **{row.percent}%**" in equipment for row in rows
    )
    r.ok(f"every line of the affinity table about him is there ({len(rows)})", named, equipment)
    r.ok(
        "under the heading it belongs to",
        equipment.index("**Its own items**") < equipment.index("**What it cannot really use**"),
        equipment,
    )
    closing = (
        f"-# Anything else: {s.default_equip_percent}% of the item's stats, unless that kind of item has a rate "
        f"of its own. A weapon and a devil fruit together: +{s.full_set_bonus_percent}% on top."
    )
    r.ok("and the default, with the full set", equipment.endswith(closing), equipment[-200:])
    own_rules = await bm.EquipResistance.objects.filter(character=luffy).exclude(multiplier=1).acount()
    fruit_rules = (
        await bm.EquipResistance.objects.filter(character=None, equipped_item_id=h.BALL[GOMU])
        .exclude(multiplier=1)
        .acount()
    )
    r.ok("Luffy has rules of his own, and so has the Gomu Gomu for whoever wears it", own_rules and fruit_rules, "")
    changes = got.get("What its equipment changes", "")
    listed = changes.count("\n") + 1 if changes else 0
    r.check("his resistances and those of his own fruit, one line each", listed, own_rules + fruit_rules)
    worded = "- Whatever it holds: takes **x" in changes and f"- Holding **{GOMU}**: takes **x" in changes
    r.ok("worded as what he takes, and under what condition", worded, changes)
    bond = await bm.GroupMatchup.objects.aget(group_id=h.GROUP["Straw Hats"])
    r.ok(
        "the bond of his crew",
        f"**Among the Straw Hats:** they hold back, x{bond.damage_multiplier:g} both ways" in got["Matchups"],
        got["Matchups"],
    )
    shiny = await bm.BattleSpecialBonus.objects.filter(special_id=h.SPECIAL["Shiny"]).afirst()
    if shiny is not None:
        line = f"- ✨ **Shiny**: **+{shiny.bonus} ATK and +{shiny.bonus} HP**"
        r.ok("special bonuses, as what a card wearing one gets", line in got["Special cards"], got["Special cards"])

    i = await w.cmd(31, "info", character=ball(ZORO))
    matchups = fields_of(i.sent[0].embed)["Matchups"]
    r.ok("who he hits harder", "**Hits harder:** **Vinsmoke Sanji** (x1.2)" in matchups, matchups)
    r.ok("and who hits him harder", "**Is hit harder by:** **Vinsmoke Sanji** (x1.2)" in matchups, matchups)
    rarity = fields_of(i.sent[0].embed)["Rarity"]
    r.ok(
        "a band with rarer ones above it lists them",
        "- one band rarer: **x" in rarity and "T16 to T35" in rarity,
        rarity,
    )

    # a Buff: on the treasure, and on a special for the treasures that have none
    nami = ball("Nami")
    await bm.Buff.objects.acreate(
        special_id=h.SPECIAL[PLAIN_SPECIAL],
        health=7,
        attack=9,
        capacity_effect="heal_percent",
        capacity_value=30 + h.BUFF_MARK,
    )
    i = await w.cmd(31, "info", character=nami)
    specials = fields_of(i.sent[0].embed)["Special cards"]
    line = "**+9 ATK and +7 HP** and a Capacity of its own (heals **30.0625%** of its own max health)"
    r.ok(
        "a special's Buff reaches a character with none of its own",
        f"**{PLAIN_SPECIAL}**: {line}" in specials,
        specials,
    )
    await bm.Buff.objects.acreate(
        ball=nami, health=20, attack=10, capacity_effect="flat_damage", capacity_value=3 + h.BUFF_MARK
    )
    i = await w.cmd(31, "info", character=nami)
    got = fields_of(i.sent[0].embed)
    r.ok(
        "her own Buff: the flat bonus",
        "Its battle buff adds **+10 ATK** and **+20 HP**." in got["Attack and health"],
        got["Attack and health"],
    )
    r.ok(
        "counted in what she enters with",
        f"**{nami.attack + 10} ATK** and **{round((nami.health + 20) * s.health_multiplier)} HP**"
        in got["Attack and health"],
        "",
    )
    capacity = got[f"Capacity: {nami.capacity_name}"]
    r.check(
        "and what her Capacity does",
        capacity,
        "Deals **3.0625** damage whatever its attack (rarity and matchups still count). Usable once per battle.",
    )
    r.ok(
        "the special's Buff no longer reaches her",
        PLAIN_SPECIAL not in got.get("Special cards", ""),
        got.get("Special cards"),
    )
    await h.awipe_marked_rows()

    # nothing special, no season
    quiet = await h.sync_to_async(nothing_special)()
    r.ok("a character no table names exists in this dex", quiet is not None, "")
    if quiet is not None:
        i = await w.cmd(31, "info", character=quiet)
        embed = i.sent[0].embed
        got = fields_of(embed)
        r.note(f"the character with nothing special: {quiet.country} (T{quiet.rarity:g})")
        r.ok(
            "no item of its own",
            got["Equipment"].startswith("No item of its own and no kind it masters.\n-# Anything else:"),
            got["Equipment"],
        )
        r.check("no matchup", got["Matchups"], "None on record: it fights everybody as they come.")
        r.ok("no resistance field", "What its equipment changes" not in got, list(got))
        r.check("no season", embed.footer.text, "No battle season is running right now.")
        r.ok("and still its rarity, stats and Capacity", {"Rarity", "Attack and health"} <= set(got), list(got))

    # what the command will not answer for
    i = await w.cmd(31, "info", character=ball("Wado Ichimonji"))
    r.ok("a weapon is no character", i.first.startswith("**Wado Ichimonji** is a weapon, not a character"), i.first)
    i = await w.cmd(31, "info", character=ball(GOMU))
    r.ok("nor is a devil fruit", f"**{GOMU}** is a devil fruit, not a character" in i.first, i.first)
    i = await w.cmd(31, "info", character=ball("Shark Superb"))
    r.check("nor a ship", i.first, "Only characters can fight: ships, crews and the like sit battles out for now.")
    retired = next((b for b in characters.values() if not b.enabled), None)
    if retired is not None:
        i = await w.cmd(31, "info", character=retired)
        r.ok("a character off the dex has its page like any other", "sits battles out" not in str(i.first), i.first)

    # with a season
    season = await make_season("touching")
    straw_hats = h.GROUP["Straw Hats"]
    await bm.BattleSeasonGroupBonus.objects.acreate(season=season, group_id=straw_hats, bonus=200)
    await bm.BattleSeasonSpecialBonus.objects.acreate(season=season, special_id=h.SPECIAL["Shiny"], bonus=300)
    await bm.BattleSeasonMatchup.objects.acreate(
        season=season, attacker_group_id=straw_hats, defender=ball("Kaido"), damage_multiplier=1.5
    )
    await bm.BattleSeasonMatchup.objects.acreate(
        season=season, attacker=ball("Kaido"), defender=luffy, damage_multiplier=0.8
    )
    i = await w.cmd(31, "info", character=luffy)
    embed = i.sent[0].embed
    field = fields_of(embed)[f"Season: {season.name}"]
    wanted = (
        "- As one of the **Straw Hats**: **+200 ATK and +200 HP**.\n"
        "- A card of this character wearing ✨ **Shiny**: **+300 ATK and +300 HP** more.\n"
        "- Holding an item wearing ✨ **Shiny**: the item counts **+75 ATK and +75 HP** more, which it gets at the "
        "percent it holds that item at.\n"
        "- Hits **Kaido** harder: **x1.5** damage.\n"
        "- **Kaido** holds back against it: **x0.8** damage.\n"
        "-# On top of everything above, for battles started while the season runs."
    )
    r.check("every modifier of the season that touches Luffy", field, wanted)
    r.check(
        "and where to read about the season",
        embed.footer.text,
        "/battle info with no character tells about the season.",
    )
    i = await w.cmd(31, "info", character=ball("Kaido"))
    field = fields_of(i.sent[0].embed)[f"Season: {season.name}"]
    wanted = (
        "- A card of this character wearing ✨ **Shiny**: **+300 ATK and +300 HP** more.\n"
        "- Holding an item wearing ✨ **Shiny**: the item counts **+75 ATK and +75 HP** more, which it gets at the "
        "percent it holds that item at.\n"
        "- The **Straw Hats** group hits it harder: **x1.5** damage.\n"
        "- Holds back against **Monkey D. Luffy**: **x0.8** damage.\n"
        "-# On top of everything above, for battles started while the season runs."
    )
    r.check("the same season seen from Kaido's side", field, wanted)
    await bm.BattleSeasonSpecialBonus.objects.filter(season=season).adelete()
    if quiet is not None and h.GROUP["Straw Hats"] not in bm.group_ids_of(quiet.pk):
        i = await w.cmd(31, "info", character=quiet)
        field = fields_of(i.sent[0].embed)[f"Season: {season.name}"]
        r.ok(
            "a season that leaves a character alone says so",
            field.startswith("Nothing in this season touches this character."),
            field,
        )

    # every character of the dex gets a card Discord takes
    worst = (0, "")
    too_long = []
    for character in characters.values():
        if not character.enabled:
            continue
        embed = await battle_info.character_embed(w.bot, character, s)
        longest = max(len(field.value) for field in embed.fields)
        if longest > 1024 or len(embed) > 6000 or len(embed.fields) > 25:
            too_long.append(character.country)
        worst = max(worst, (longest, character.country))
    r.check("no card of any active character goes over an embed's limits", too_long, [])
    r.note(f"the longest field of all: {worst[0]} characters, on {worst[1]}")


# -- 8. /battle info with no character ------------------------------------------------------------------------


def galleries(view) -> list[str]:
    found = [item for item in view.walk_children() if isinstance(item, discord.ui.MediaGallery)]
    return [entry.media.url for gallery in found for entry in gallery.items]


def page_buttons(view) -> dict:
    return {item.label: item for item in view.walk_children() if getattr(item, "label", None)}


async def info_season(w: h.World):
    await w.player(41)
    s = await w.cog.get_settings()
    i = await w.cmd(41, "info")
    message = i.sent[0]
    text = message.text()
    r.ok(
        "no season: said plainly, to the one who asked",
        text.startswith("# Battles\nNo battle season is running right now") and message.ephemeral,
        text[:120],
    )
    shiny = await bm.BattleSpecialBonus.objects.filter(special_id=h.SPECIAL["Shiny"]).afirst()
    if shiny is not None:
        r.ok(
            "then the permanent special bonuses",
            "## Special cards\n" in text
            and f"- ✨ **Shiny** cards: **+{shiny.bonus} ATK and +{shiny.bonus} HP**." in text,
            text,
        )
    rules = text[text.index("## The rules") :]
    wanted = [
        f"- Health counts **x{s.health_multiplier:g}** in a battle",
        f"is dodged {s.dodge_chance * 100:g}% of the time",
        f"Crit Gamble: {s.crit_chance * 100:g}% of the time **x{s.crit_multiplier:g}**, "
        f"otherwise x{s.crit_fail_multiplier:g}",
        f"Heal: {s.heal_percent_min:g}% to {s.heal_percent_max:g}% of max health",
        "Rarity bands: T1 to T15, T16 to T35, T36 to T85, T86 to T140, T141 to T180, past T180.",
        f"A character gets {s.default_equip_percent}% of an item's stats",
        f"- A turn lasts {s.turn_timeout_seconds} seconds",
        "`/battle info character:` shows what one character gets.",
    ]
    r.check(
        "and the general rules, with the figures of the settings", [line for line in wanted if line not in rules], []
    )
    r.ok("nothing to turn: no page buttons", not page_buttons(message.view), "")
    r.ok("the whole of it fits a message", len(text) < 4000, len(text))
    coming = await make_season("coming", 3, 9)
    i = await w.cmd(41, "info")
    r.ok(
        "a season to come is announced",
        f"-# Next: **{coming.name}**, starting <t:" in i.sent[0].text(),
        i.sent[0].text()[:200],
    )
    await bm.BattleSeason.objects.filter(pk=coming.pk).adelete()

    season = await make_season("the card", -2, 5, description="Marineford is burning.", image="battle/zz_banner.gif")
    await bm.BattleSeasonPage.objects.acreate(season=season, position=2, title="The second page", text="Later.")
    await bm.BattleSeasonPage.objects.acreate(
        season=season, position=1, title="The story so far", text="Ace is to be executed.", image="battle/zz_page.png"
    )
    straw_hats = h.GROUP["Straw Hats"]
    await bm.BattleSeasonSpecialBonus.objects.acreate(season=season, special_id=h.SPECIAL["Shiny"], bonus=300)
    await bm.BattleSeasonGroupBonus.objects.acreate(season=season, group_id=straw_hats, bonus=200)
    await bm.BattleSeasonMatchup.objects.acreate(
        season=season, attacker_group_id=straw_hats, defender=ball("Kaido"), damage_multiplier=1.5
    )
    await bm.BattleSeasonMatchup.objects.acreate(
        season=season, attacker=ball(SANJI), defender_group_id=straw_hats, damage_multiplier=0.8
    )

    i = await w.cmd(41, "info")
    message = i.sent[0]
    text = message.text()
    start, end = int(season.starts_at.timestamp()), int(season.ends_at.timestamp())
    header = f"# {season.name}\nMarineford is burning.\n-# From <t:{start}:D> to <t:{end}:D> · ends <t:{end}:R>"
    r.ok("a season: its name, its description and its dates", text.startswith(header), text[:200])
    base = bot_settings.site_base_url
    r.check(
        "its banner, and the picture of the page shown",
        galleries(message.view),
        [f"{base}/media/battle/zz_banner.gif", f"{base}/media/battle/zz_page.png"],
    )
    r.ok(
        "its first page, by position and not by order of entry",
        "## The story so far\nAce is to be executed." in text and "The second page" not in text,
        text,
    )
    r.ok("three pages: the two of the panel and the modifiers", "-# Page 1/3" in text, text[-40:])
    r.ok("for the one who asked only", message.ephemeral, "")

    buttons = page_buttons(message.view)
    await w.dispatch(41, message.view, buttons["2"], message=message)
    text = message.text()
    r.ok(
        "page 2",
        "## The second page\nLater." in text and "The story so far" not in text and "-# Page 2/3" in text,
        text,
    )
    r.check(
        "the banner stays, the first page's picture goes",
        galleries(message.view),
        [f"{base}/media/battle/zz_banner.gif"],
    )
    r.ok("the header stays on every page", text.startswith(header), text[:80])
    last = page_buttons(message.view)["≫"]
    await w.dispatch(41, message.view, last, message=message)
    text = message.text()
    wanted = (
        "## What this season changes\n"
        "**Special cards**\n"
        "- ✨ **Shiny** cards: **+300 ATK and +300 HP**, on top of what that special gives all year.\n"
        f"{battle_info.item_special_note(await w.cog.get_settings())}\n"
        "\n"
        "**Groups**\n"
        "- Every character of **Straw Hats**: **+200 ATK and +200 HP**.\n"
        "\n"
        "**Matchups**\n"
        "- The **Straw Hats** group hits **Kaido** harder: **x1.5** damage.\n"
        "- **Vinsmoke Sanji** holds back against the **Straw Hats** group: **x0.8** damage.\n"
        "-# All of it comes on top of the usual rules. A battle keeps the season it started in until it is over.\n"
        "-# `/battle info character:` shows what touches one character."
    )
    r.ok("the last page: its modifiers in plain words", wanted in text and "-# Page 3/3" in text, text)

    await bm.BattleSeason.objects.filter(pk=season.pk).adelete()
    bare = await make_season("bare")
    i = await w.cmd(41, "info")
    message = i.sent[0]
    text = message.text()
    quiet = (
        "## What this season changes\n"
        "This season changes nothing in the fights themselves: battles are played by the usual rules."
    )
    r.ok("a season with no page and no modifier", text.startswith(f"# {bare.name}\n-# From") and quiet in text, text)
    r.ok(
        "has one page and nothing to turn",
        not page_buttons(message.view) and "-# Page" not in text and not galleries(message.view),
        "",
    )

    # the longest a season can be still fits one message
    await bm.BattleSeason.objects.filter(pk=bare.pk).aupdate(description="d" * 1000)
    await bm.BattleSeasonPage.objects.acreate(season=bare, title="t" * 100, text="x" * 2500)
    i = await w.cmd(41, "info")
    r.ok(
        "a full description and a full page fit Discord's 4000 characters",
        len(i.sent[0].text()) <= 4000,
        len(i.sent[0].text()),
    )


# -- 9. the panel ---------------------------------------------------------------------------------------------


def panel():
    registry = admin.site._registry
    r.ok(
        "special bonuses and seasons have their page",
        bm.BattleSpecialBonus in registry and bm.BattleSeason in registry,
        "",
    )
    page = registry[bm.BattleSeason]
    inlines = [inline.model.__name__ for inline in page.get_inline_instances(admin_request())]
    wanted = [
        "BattleSeasonReward",
        "BattleSeasonPage",
        "BattleSeasonSpecialBonus",
        "BattleSeasonGroupBonus",
        "BattleSeasonBallBonus",
        "BattleSeasonMatchup",
        "BattleSeasonDodge",
        "BattleSeasonSynergy",
        "BattleSeasonAbility",
    ]
    r.check("a season is set up on one page: its tables are inlines", inlines, wanted)
    described = [
        name
        for name, options in registry[bm.BattleSettings].fieldsets
        for field in options["fields"]
        if "special_bonus" in field
    ]
    r.check("the settings page no longer lists the three old bonuses", described, [])
    explained = {
        model.__name__: [
            f.name
            for f in model._meta.get_fields()
            if f.name in ("bonus", "damage_multiplier") and "Example" not in f.help_text
        ]
        for model in (
            bm.BattleSpecialBonus,
            bm.BattleSeasonSpecialBonus,
            bm.BattleSeasonGroupBonus,
            bm.BattleSeasonMatchup,
        )
    }
    r.check(
        "every figure of a modifier comes with an example", [name for name, missing in explained.items() if missing], []
    )

    luffy, kaido = h.BALL[LUFFY], h.BALL["Kaido"]
    group = h.GROUP["Straw Hats"]
    season = bm.BattleSeason.objects.create(name=PREFIX + "panel", starts_at=now(), ends_at=now() + timedelta(days=1))
    inline = next(i for i in page.get_inline_instances(admin_request(), season) if i.model is bm.BattleSeasonMatchup)
    form_class = inline.get_formset(admin_request(), season).form

    def verdict(**data) -> str:
        form = form_class(data={"damage_multiplier": 1.5, "note": "", **data})
        form.instance.season = season
        return "taken" if form.is_valid() else " ".join(str(e) for errors in form.errors.values() for e in errors)

    r.check("a matchup: one character against one group", verdict(attacker=luffy, defender_group=group), "taken")
    r.check("a group against a group", verdict(attacker_group=group, defender_group=group), "taken")
    r.ok(
        "both a character and a group on one side is refused",
        "only one of the two" in verdict(attacker=luffy, attacker_group=group, defender=kaido),
        "",
    )
    r.ok("and so is a side left empty", "Set either one defender or a defending group" in verdict(attacker=luffy), "")
    r.ok("a character against itself too", "no matchup against itself" in verdict(attacker=luffy, defender=luffy), "")

    def refused(**fields) -> bool:
        try:
            with transaction.atomic():
                bm.BattleSeasonMatchup.objects.bulk_create([bm.BattleSeasonMatchup(season=season, **fields)])
        except IntegrityError:
            return True
        return False

    r.check(
        "the database holds each side to one of the two",
        refused(attacker_id=luffy, attacker_group_id=group, defender_id=kaido),
        True,
    )
    r.check(
        "and the multiplier to its bounds", refused(attacker_id=luffy, defender_id=kaido, damage_multiplier=6), True
    )
    r.check("a well-formed line goes in", refused(attacker_id=luffy, defender_id=kaido, damage_multiplier=5), False)

    def twice(model, **fields) -> bool:
        model.objects.create(season=season, **fields)
        try:
            with transaction.atomic():
                model.objects.create(season=season, **fields)
        except IntegrityError:
            return True
        return False

    r.check(
        "one bonus per special and per season", twice(bm.BattleSeasonSpecialBonus, special_id=h.SPECIAL["Shiny"]), True
    )
    r.check("one bonus per group and per season", twice(bm.BattleSeasonGroupBonus, group_id=group), True)
    season_id = season.pk
    season.delete()
    left = bm.BattleSeasonMatchup.objects.filter(season_id=season_id).count()
    r.check("deleting a season takes its lines with it", left, 0)


async def main(w: h.World):
    await clear()
    h.script_random()
    scenarios = [
        ("the migration carries the three old bonuses over", migration),
        ("a special bonus set in the panel", special_bonuses),
        ("which season is running", selection),
        ("a season's bonuses change the figures of a fight", stat_modifiers),
        ("a season's matchups stack on the permanent ones", matchup_modifiers),
        ("a season's group bonus reaches the items of the group", item_modifiers),
        ("an item gets a share of the bonus of its special", item_specials),
        ("a battle keeps the season it began in", mid_battle),
        ("the leaderboard: season and all time", leaderboard),
        ("/battle info character", info_character),
        ("/battle info with no character", info_season),
    ]
    try:
        r.section("the rules of a season's matchups, on their own")
        pure_rules()
        for title, scenario in scenarios:
            await r.scenario(title, scenario, w)
            await clear(w)
        r.section("the panel")
        await h.sync_to_async(panel)()
        names = sorted(command.name for command in w.cog.walk_app_commands())
        r.ok("the two commands are in the cog", "info" in names and "leaderboard" in names, names)
        r.check("no callback raised along the way", [repr(e) for e in w.errors], [])
    finally:
        await clear(w)


h.run(BLOCK, main)
r.finish()
