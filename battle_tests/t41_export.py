"""
The event overview export (`scripts/export_event_overview.py`): what it prints, what it holds, and above all
what it leaves alone.

The script is run the way the owner runs it, piped into `python3 -m django shell` in a process of its own, so
what is checked is what really lands on stdout, the line Django's shell prints first included. It is then
run again inside this process, in transactions that are rolled back, for the cases the scratch database does
not hold: a sleigh and a Secret Santa that exist, systems that do not, a table that is not there any more and
a column the database does not have yet.

`scripts/` is not mounted by the harness, so the script is looked for in a few places, the last of them a
copy under `battle_tests/`:

    cp scripts/export_event_overview.py battle_tests/zz_export_event_overview.py
    bash battle_tests/run.sh python3 /work/battle_tests/t41_export.py
    rm battle_tests/zz_export_event_overview.py

One player is created for the run, with an id and a Discord id that can be recognised anywhere, and given
progress in every system that keeps some. Both ids, and those of every other player of the database, must be
nowhere in what comes out.
"""

import contextlib
import io
import json
import os
import re
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, "/work/battle_tests")
import harness as h  # noqa: E402
from advent_app.models import AdventCalendar, AdventDoor, AdventOpening, AdventStreak, AdventSurprise  # noqa: E402
from crew_app.models import Crew, CrewMembership, CrewWar, CrewWarEntry, CrewWarReward, CrewWarRule  # noqa: E402
from django.apps import apps  # noqa: E402
from django.db import connection, transaction  # noqa: E402
from django.utils import timezone  # noqa: E402
from eventpass_app.models import (  # noqa: E402
    EventPass,
    PassTier,
    PassWallet,
    PassWalletEntry,
    PlayerPass,
    PlayerQuest,
    Quest,
    RewardLine,
)
from eventshop_app.models import Boost  # noqa: E402
from hunt_app.models import Hunt, Poneglyph  # noqa: E402
from merchant_app.models import MerchantItem, MerchantPurchase  # noqa: E402
from santa_app.models import SantaEntry, SecretSanta  # noqa: E402
from sleigh_app.models import Sleigh, SleighCard  # noqa: E402

from bd_models.models import Ball, Bounty, Player, Special  # noqa: E402

r = h.Report("t41_export")

BEGIN = "-----BEGIN EVENT OVERVIEW JSON-----"
END = "-----END EVENT OVERVIEW JSON-----"
SCRIPT_NAME = "export_event_overview.py"
PREFIX = "ZZTEST41 "
# far above any real snowflake, like every id of the suite, and a row id no sequence will reach
DISCORD_ID = h.ID_ROOT + 41_007
PARTNER_ID = h.ID_ROOT + 41_008
PLAYER_PK = 414_141_414_141_414
EVENT_APPS = (
    "eventpass_app",
    "advent_app",
    "sleigh_app",
    "santa_app",
    "crew_app",
    "merchant_app",
    "eventshop_app",
    "hunt_app",
)
# table of the export -> the model it has one row of
ONE_ROW_PER = {
    "passes": EventPass,
    "pass_tiers": PassTier,
    "pass_quests": Quest,
    "advent_calendars": AdventCalendar,
    "advent_doors": AdventDoor,
    "advent_streaks": AdventStreak,
    "advent_surprises": AdventSurprise,
    "sleighs": Sleigh,
    "santas": SecretSanta,
    "crew_wars": CrewWar,
    "crew_war_rules": CrewWarRule,
    "crew_war_rewards": CrewWarReward,
    "crews": Crew,
    "shop_items": MerchantItem,
    "shop_boosts": Boost,
    "bounties": Bounty,
    "hunts": Hunt,
    "hunt_stones": Poneglyph,
}
OTHER_TABLES = ("pass_rewards", "stats")
# a column named like this would point at somebody
PERSONAL = re.compile(
    r"(^|_)(player_id|discord_id|user|user_id|username|claimed_by|given_by|bought_by|created_by|giver|receiver)(_id)?$"
    r"|^player$"
)
WRITES = re.compile(
    r"\.save\(|\.delete\(|objects\.create|get_or_create|update_or_create|bulk_create|bulk_update|"
    r"call_command|\bINSERT\b|\bUPDATE\b|\bDELETE\b|\bALTER\b|\bDROP\b|\bTRUNCATE\b"
)


def find_script() -> Path | None:
    here = Path(__file__).resolve().parent
    places = [
        os.environ.get("EXPORT_SCRIPT", ""),
        f"/work/scripts/{SCRIPT_NAME}",
        str(here.parent / "scripts" / SCRIPT_NAME),
        str(here / f"zz_{SCRIPT_NAME}"),
    ]
    return next((Path(place) for place in places if place and Path(place).is_file()), None)


def cut(text: str) -> dict:
    """The document between the two markers, which is all a reader of the file has to know."""
    lines = text.splitlines()
    return json.loads(lines[lines.index(BEGIN) + 1])


def piped(script: Path) -> subprocess.CompletedProcess:
    """`python3 -m django shell < script`, exactly as in the docstring of the script."""
    with script.open("rb") as source:
        return subprocess.run(
            [sys.executable, "-m", "django", "shell"], stdin=source, capture_output=True, timeout=600, check=False
        )


def inline(source: str) -> tuple[dict, str, str]:
    """The script run in this process, so it reads what the transaction around it has changed."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        exec(compile(source, SCRIPT_NAME, "exec"), {"__name__": "export_event_overview"})
    return cut(out.getvalue()), out.getvalue(), err.getvalue()


def watched_tables() -> list[str]:
    tables = {model._meta.db_table for label in EVENT_APPS for model in apps.get_app_config(label).get_models()}
    for label in EVENT_APPS:
        for model in apps.get_app_config(label).get_models():
            tables.update(field.remote_field.through._meta.db_table for field in model._meta.many_to_many)
    return sorted(tables | {Player._meta.db_table, Bounty._meta.db_table})


def fingerprint() -> dict:
    """Row count and a hash of every row of each table the export reads: the same before and after, or else."""
    found = {}
    with connection.cursor() as cursor:
        for name in watched_tables():
            cursor.execute(
                "SELECT count(*), md5(coalesce(string_agg(md5(t::text), '' ORDER BY md5(t::text)), '')) "
                f'FROM "{name}" t'
            )
            found[name] = tuple(cursor.fetchone())
    return found


def clean_up():
    Player.objects.filter(discord_id__in=(DISCORD_ID, PARTNER_ID)).delete()
    Player.objects.filter(pk=PLAYER_PK).delete()
    Quest.objects.filter(name__startswith=PREFIX).delete()


def make_progress() -> dict:
    """One recognisable player with something in every system of the scratch database that keeps progress."""
    now = timezone.now()
    player = Player.objects.create(pk=PLAYER_PK, discord_id=DISCORD_ID)
    event_pass = EventPass.objects.exclude(currency_name="").order_by("-starts_at").first() or EventPass.objects.first()
    quest = Quest.objects.filter(event_pass=event_pass).order_by("pk").first()
    # the one field of a quest that holds somebody's Discord id
    marked = Quest.objects.create(
        event_pass=event_pass, name=f"{PREFIX}partner", type="trade", target=2, partner_discord_id=PARTNER_ID
    )
    PlayerPass.objects.create(player=player, event_pass=event_pass)
    PlayerQuest.objects.create(player=player, quest=quest, progress=1, completed_at=now, claimed_at=now)
    PlayerQuest.objects.create(player=player, quest=marked, progress=1, seen=[PARTNER_ID])
    wallet = PassWallet.objects.create(event_pass=event_pass, player=player, balance=4_107, earned=5_107)
    PassWalletEntry.objects.create(wallet=wallet, amount=5_107, balance_after=5_107, reason="pass")
    PassWalletEntry.objects.create(wallet=wallet, amount=-1_000, balance_after=4_107, reason="shop")
    made = {"pass": event_pass, "quest": quest, "marked": marked}
    calendar = AdventCalendar.objects.first()
    if calendar is not None:
        AdventOpening.objects.create(calendar=calendar, player=player, day=1, paid=0)
        AdventOpening.objects.create(calendar=calendar, player=player, day=2, paid=2_500)
        made["calendar"] = calendar
    crew, war = Crew.objects.order_by("pk").first(), CrewWar.objects.order_by("-starts_at").first()
    if crew is not None and war is not None:
        CrewMembership.objects.create(player=player, crew=crew)
        CrewWarEntry.objects.create(war=war, crew=crew, player=player, source="manual", points=4_107)
        made["crew"], made["war"] = crew, war
    item = MerchantItem.objects.filter(price_currency__gt=0).order_by("pk").first()
    if item is not None:
        MerchantPurchase.objects.filter(player=player, item=item).delete()
        MerchantPurchase.objects.create(player=player, item=item, count=3)
        made["item"] = item
    return made


def stat(document: dict, system: str, metric: str, **where) -> list:
    return [
        row["value"]
        for row in document["stats"]
        if row["system"] == system
        and row["metric"] == metric
        and all(row[key] == value for key, value in where.items())
    ]


def check_shape(document: dict, label: str) -> None:
    meta = document.get("meta", {})
    wanted = [*ONE_ROW_PER, *OTHER_TABLES]
    r.check(f"{label}: every table asked for is there", [name for name in wanted if name not in document], [])
    r.check(f"{label}: meta lists the tables in order", meta.get("tables"), [key for key in document if key != "meta"])
    ragged, miscounted, misnamed = [], [], []
    for name in meta.get("tables", []):
        rows = document[name]
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            ragged.append(name)
            continue
        if any(list(row) != list(rows[0]) for row in rows):
            ragged.append(name)
        if any(isinstance(value, (dict, list)) for row in rows for value in row.values()):
            ragged.append(f"{name} (nested value)")
        if meta["row_counts"].get(name) != len(rows):
            miscounted.append(name)
        if rows and meta["columns"].get(name) != list(rows[0]):
            misnamed.append(name)
    r.check(f"{label}: every row of a table has the same keys, and only flat values", ragged, [])
    r.check(f"{label}: meta.row_counts is the length of each table", miscounted, [])
    r.check(f"{label}: meta.columns is the keys of each table", misnamed, [])


def check_privacy(document: dict, raw: str, label: str) -> None:
    r.ok(f"{label}: the test player's Discord id is nowhere", str(DISCORD_ID) not in raw)
    r.ok(f"{label}: the Discord id a quest names is nowhere", str(PARTNER_ID) not in raw)
    r.ok(f"{label}: the test player's row id is nowhere", str(PLAYER_PK) not in raw)
    numbers = set(re.findall(r"\d{15,}", raw))
    known = {str(value) for value in Player.objects.values_list("discord_id", flat=True)}
    r.check(f"{label}: no Discord id of any of the {len(known)} players is in the output", sorted(numbers & known), [])
    # the only long numbers left are the ids inside a custom emoji, "<:name:1477078273078067252>"
    loose = sorted(set(re.findall(r"(?<![:.\d])\d{17,}", raw)))
    r.check(f"{label}: no number long enough to be a Discord id outside an emoji", loose, [])
    personal = sorted(
        {
            f"{name}.{key}"
            for name in document["meta"]["tables"]
            for row in document[name][:1]
            for key in row
            if PERSONAL.search(key)
        }
    )
    r.check(f"{label}: no column points at a player or a staff account", personal, [])


def main():
    script = find_script()
    if not r.ok("the export script is found", script is not None, f"{script}"):
        r.note(f"copy it next to this file as zz_{SCRIPT_NAME}: scripts/ is not mounted by the harness")
        return
    source = script.read_text(encoding="utf-8")

    r.section("What the file says about itself")
    r.check("no call that writes anywhere in the source", sorted(set(WRITES.findall(source))), [])
    r.ok("the docstring says it is read-only", "READ-ONLY" in source.split('"""')[1])
    r.ok("the docstring says no player is identified", "no Discord id, no player id" in source.split('"""')[1])
    r.check("line endings are LF", "\r" in source, False)

    made = make_progress()
    before = fingerprint()

    r.section("Piped into the Django shell, as the owner runs it")
    done = piped(script)
    after = fingerprint()
    r.check("it exits with 0", done.returncode, 0)
    if done.returncode:
        r.note(done.stderr.decode("utf-8", "replace")[-2000:])
    raw = done.stdout.decode("utf-8")
    lines = raw.splitlines()
    r.check(
        "one BEGIN marker and one END marker, each on a line of its own", (lines.count(BEGIN), lines.count(END)), (1, 1)
    )
    outside = [line for line in lines[: lines.index(BEGIN)] + lines[lines.index(END) + 1 :] if line.strip()]
    r.note(f"what else is on stdout: {outside!r}")
    r.check("the document is the single line between the markers", lines.index(END) - lines.index(BEGIN), 2)
    document = cut(raw)
    r.ok("it is a JSON object with a meta block", isinstance(document.get("meta"), dict))
    r.ok("non-ASCII text is written as itself, not escaped", "\\u" not in raw and "—" in raw)
    r.check("no table failed", document["meta"]["errors"], {})
    r.note(f"warnings: {document['meta']['warnings']!r}")
    r.ok("progress goes to stderr", b"rows" in done.stderr and b"Done:" in done.stderr)
    meta = document["meta"]
    r.ok(
        "meta says when, with a timezone", str(meta.get("exported_at", "")).endswith("+00:00"), meta.get("exported_at")
    )
    r.ok("meta gives the bot's version", bool(meta.get("bot_version")), meta.get("bot_version"))
    r.check("meta gives the latest migration of every event app", sorted(set(EVENT_APPS) - set(meta["migrations"])), [])
    r.check("PostgreSQL held the transaction read-only", meta.get("transaction_read_only"), "on")
    r.check("and at one instant", meta.get("transaction_isolation"), "repeatable read")
    check_shape(document, "piped")

    r.section("The database is untouched")
    changed = sorted(name for name in before if before[name] != after.get(name))
    r.check(f"{len(before)} tables have the same rows, hash for hash, before and after", changed, [])

    r.section("Row counts match the database")
    for name, model in ONE_ROW_PER.items():
        r.check(f"{name}: one row per {model.__name__}", len(document[name]), model.objects.count())
    exported_lines = {row["id"] for row in document["pass_rewards"]}
    r.check(
        "pass_rewards: every reward line is there at least once",
        exported_lines,
        set(RewardLine.objects.values_list("pk", flat=True)),
    )
    places = {row["belongs_to"] for row in document["pass_rewards"]}
    r.ok("pass_rewards says where each line belongs", {"quest", "step"} <= places, sorted(places))

    r.section("What the rows hold")
    quest_row = next(row for row in document["pass_quests"] if row["id"] == made["quest"].pk)
    r.check("a quest names its pass", quest_row["event_pass"], made["pass"].name)
    r.check("and gives its id next to the name", quest_row["event_pass_id"], made["pass"].pk)
    r.ok(
        "its type comes in words too",
        quest_row["type_label"] == made["quest"].get_type_display(),
        quest_row["type_label"],
    )
    r.ok(
        "it has the description players see",
        bool(quest_row["description_players_see"]),
        quest_row["description_players_see"],
    )
    r.ok(
        "requirement is mandatory, optional or hidden", quest_row["requirement"] in ("mandatory", "optional", "hidden")
    )
    r.ok("repeat is once, daily or weekly", quest_row["repeat"] in ("once", "daily", "weekly"))
    for column in ("reward_summary", "reward_berries", "reward_pass_currency", "shared_with_crew", "announce", "goal"):
        r.ok(f"a quest has the column {column}", column in quest_row)
    marked_row = next(row for row in document["pass_quests"] if row["id"] == made["marked"].pk)
    r.check("a Discord id on a quest is exported as a yes/no", marked_row.get("partner_discord_id_set"), True)
    r.ok("and never as the number", "partner_discord_id" not in marked_row)
    r.ok(
        "the goal the app generates mentions that player, and the mention is taken out",
        "<@player>" in marked_row["description_generated"],
        marked_row["description_generated"],
    )
    r.ok(
        "and the removal is said in meta.warnings",
        any(line.startswith("pass_quests.description_generated") for line in meta["warnings"]),
    )
    r.ok("the id inside a custom emoji is kept", bool(re.search(r"<a?:\w+:\d{17,}>", raw)))
    dated = [row for row in document["passes"] if row["starts_at"]]
    r.ok("dates are ISO strings in UTC", all(row["starts_at"].endswith("+00:00") for row in dated))
    r.check(
        "a pass counts its quests",
        next(row for row in document["passes"] if row["id"] == made["pass"].pk)["quests_count"],
        Quest.objects.filter(event_pass=made["pass"]).count(),
    )
    rung = document["crew_war_rewards"][0] if document["crew_war_rewards"] else {}
    r.ok(
        "a rung of the ladder has scope, cards, medal and the pass currency columns",
        {"scope_label", "cards", "medal", "pass_currency_amount", "pass_currency_name", "money"} <= set(rung),
        sorted(rung),
    )
    item = document["shop_items"][0] if document["shop_items"] else {}
    r.ok(
        "a shop item has its two prices, its limits and what it gives",
        {"price_berries", "price_pass_currency", "per_player_limit", "stock", "gives", "kind_label", "shops"}
        <= set(item),
        sorted(item),
    )
    r.ok(
        "no image is embedded, only its path and URL",
        all(len(str(value)) < 4000 for name in meta["tables"] for row in document[name] for value in row.values()),
    )

    r.section("Nobody is identified")
    check_privacy(document, raw, "piped")

    r.section("The totals count the test player without naming them")
    quest = made["quest"]
    r.ok("players_completed of their quest", stat(document, "pass", "players_completed", subject_id=quest.pk)[0] >= 1)
    r.check(
        "the same number in the quest's own row",
        quest_row["players_completed"],
        stat(document, "pass", "players_completed", subject_id=quest.pk)[0],
    )
    scope = made["pass"].name
    held = sum(PassWallet.objects.filter(event_pass=made["pass"]).values_list("balance", flat=True))
    r.check("currency held by players", stat(document, "currency", "held_by_players", scope=scope), [held])
    r.ok("currency spent, from the ledger", stat(document, "currency", "spent", scope=scope)[0] >= 1_000)
    if "calendar" in made:
        r.ok(
            "the door they opened is counted",
            stat(document, "advent", "door_opened", subject_id=1, scope=made["calendar"].name)[0] >= 1,
        )
        r.ok(
            "doors opened per day",
            len(stat(document, "advent", "doors_opened_that_day", scope=made["calendar"].name)) >= 1,
        )
    if "war" in made:
        by_crew = stat(document, "war", "points_by_crew", scope=made["war"].name, subject=made["crew"].name)
        r.ok("war points per crew", bool(by_crew) and by_crew[0] >= 4_107, by_crew)
        r.ok(
            "war points per source",
            4_107
            <= sum(stat(document, "war", "points_by_source", scope=made["war"].name, subject="Awarded by an admin")),
        )
    if "item" in made:
        r.ok("shop purchases per item", stat(document, "shop", "times_bought", subject_id=made["item"].pk)[0] >= 3)

    r.section("A sleigh and a Secret Santa that exist (rolled back)")
    with transaction.atomic():
        now = timezone.now()
        special = Special.objects.order_by("pk").first()
        sleigh = Sleigh.objects.create(
            name=f"{PREFIX}sleigh", special=special, opens_at=now, closes_at=now + timedelta(days=3)
        )
        ball = Ball.objects.order_by("pk").first()
        SleighCard.objects.create(
            sleigh=sleigh, ball=ball, given_by_id=PLAYER_PK, crew=made.get("crew"), rarity=5, points=41
        )
        santa = SecretSanta.objects.create(
            name=f"{PREFIX}santa",
            event_pass=made["pass"],
            special=special,
            wrap_until=now + timedelta(days=2),
            signup_opens_at=now,
            signup_closes_at=now + timedelta(days=1),
            opens_at=now + timedelta(days=3),
            closes_at=now + timedelta(days=5),
        )
        SantaEntry.objects.create(santa=santa, player_id=PLAYER_PK)
        full, full_raw, _ = inline(source)
        transaction.set_rollback(True)
    r.check("no table failed", full["meta"]["errors"], {})
    r.check("inside a transaction of somebody else, it is read-only too", full["meta"]["transaction_read_only"], "on")
    r.check("sleighs has its row", len(full["sleighs"]), document["meta"]["row_counts"]["sleighs"] + 1)
    r.check("santas has its row", len(full["santas"]), document["meta"]["row_counts"]["santas"] + 1)
    mine = next(row for row in full["sleighs"] if row["name"] == f"{PREFIX}sleigh")
    r.check("the sleigh counts what was given", (mine["treasures_given"], mine["points_scored"]), (1, 41))
    r.check("sleigh gifts per crew", stat(full, "sleigh", "treasures_given_by_crew", scope=f"{PREFIX}sleigh"), [1])
    r.check("Secret Santa sign-ups", stat(full, "santa", "players_signed_up", scope=f"{PREFIX}santa"), [1])
    r.check("Secret Santa parcels wrapped", stat(full, "santa", "parcels_wrapped", scope=f"{PREFIX}santa"), [0])
    check_shape(full, "with a sleigh and a Santa")
    check_privacy(full, full_raw, "with a sleigh and a Santa")
    r.ok(
        "the sleigh and the Santa are gone again",
        not Sleigh.objects.filter(name__startswith=PREFIX).exists()
        and not SecretSanta.objects.filter(name__startswith=PREFIX).exists(),
    )

    r.section("Systems that are not set up (rolled back)")
    emptied = (
        "sleighs",
        "santas",
        "advent_calendars",
        "advent_doors",
        "advent_streaks",
        "advent_surprises",
        "crew_wars",
        "crew_war_rules",
        "crew_war_rewards",
        "hunts",
        "hunt_stones",
        "bounties",
    )
    with transaction.atomic():
        for model in (Sleigh, SecretSanta, AdventCalendar, CrewWar, Hunt, Bounty):
            model.objects.all().delete()
        bare, _, _ = inline(source)
        transaction.set_rollback(True)
    r.check("no table failed", bare["meta"]["errors"], {})
    r.check("each of them is an empty list", {name: len(bare[name]) for name in emptied if bare[name]}, {})
    r.check(
        "and the others are whole",
        (len(bare["passes"]), len(bare["pass_quests"]), len(bare["crews"])),
        (len(document["passes"]), len(document["pass_quests"]), len(document["crews"])),
    )
    check_shape(bare, "with systems missing")
    r.check(
        "the calendar is back after the rollback", AdventCalendar.objects.count(), len(document["advent_calendars"])
    )

    r.section("A table that is not there, a column that is not there yet (rolled back)")
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute('ALTER TABLE "sleigh" RENAME TO "sleigh_gone"')
            cursor.execute('ALTER TABLE "eventshopboost" DROP COLUMN "magnitude"')
        broken, _, broken_err = inline(source)
        transaction.set_rollback(True)
    r.ok(
        "the table that failed is reported in meta.errors",
        "sleighs" in broken["meta"]["errors"],
        broken["meta"]["errors"],
    )
    r.check("and exported empty", broken["sleighs"], [])
    r.check(
        "nothing else failed but the totals of that same table",
        sorted(set(broken["meta"]["errors"]) - {"sleighs", "stats.sleigh"}),
        [],
    )
    r.check(
        "every other table is whole",
        {
            name: len(broken[name])
            for name in ONE_ROW_PER
            if name != "sleighs" and len(broken[name]) != len(document[name])
        },
        {},
    )
    r.ok(
        "the totals of the other systems are still there",
        len(stat(broken, "pass", "players_joined")) == len(document["passes"]),
    )
    r.check(
        "the boosts are exported without the missing column",
        (len(broken["shop_boosts"]), "magnitude" in (broken["shop_boosts"] or [{}])[0]),
        (len(document["shop_boosts"]), False),
    )
    r.ok(
        "and the missing column is said",
        any("eventshopboost.magnitude" in line for line in broken["meta"]["warnings"]),
        broken["meta"]["warnings"],
    )
    r.ok("errors go to stderr", "sleighs failed" in broken_err)
    r.check(
        "the schema is back after the rollback",
        (Sleigh.objects.count(), Boost.objects.filter(magnitude__gte=0).count()),
        (len(document["sleighs"]), len(document["shop_boosts"])),
    )

    r.section("The tables and their columns")
    for name in full["meta"]["tables"]:
        r.note(f"{name} ({document['meta']['row_counts'][name]} rows): {', '.join(full['meta']['columns'][name])}")


h.take_turn()
clean_up()
try:
    main()
except Exception as error:
    r.ok("the test ran to its end", False, f"{type(error).__name__}: {error}")
    raise
finally:
    clean_up()
    r.finish()
