"""
A read-only export of everything an event is made of, as one JSON document meant to become a spreadsheet:

- the event passes: their steps, quests, reward bundles and the pass currency
- the advent calendar: doors, streaks and surprises
- the sleigh and the Secret Santa
- the crew wars: the scale of points, the reward ladder, the crews and where they stand
- the shops: every merchant item, the shops they sit in and the boosts
- the wanted posters and the poneglyph hunts
- `stats`: how much each of them is used, as totals

Through the panel container's Django shell, which needs nothing rebuilt since the file is piped in:

    docker compose exec -T admin-panel python3 -m django shell < scripts/export_event_overview.py > event-overview.json

STRICTLY READ-ONLY. Nothing is written, saved, created or migrated: the script only ever runs SELECTs, and it
runs them inside one transaction that PostgreSQL itself is told to keep read-only (REPEATABLE READ, READ ONLY),
so a write would be refused by the database even if one slipped into the code. That same transaction makes
every table of the export a picture of the same instant. It is safe to run on production at any time, as
often as wanted.

NO PLAYER IS IDENTIFIED. The export holds no Discord id, no player id and no username: a column pointing at a
player, a staff account or a single card is left out altogether, a column holding a Discord id (a server, a
channel, a role, a user) is replaced by a yes/no column named `<field>_set`, a mention or a Discord id written
inside a text is taken out of it (and counted in `meta.warnings`), and what players did only ever appears as
totals in `stats` and in the count columns. Crews are named: a crew is not a player. The id inside a custom
emoji, as in <:StrawHat:1477078273078067252>, is kept: it is nobody's.

What comes out on stdout: Django's shell prints a line of its own first ("N objects imported automatically"),
so the document is wrapped between two marker lines and is the single line between them:

    -----BEGIN EVENT OVERVIEW JSON-----
    {"meta": {...}, "passes": [...], "pass_tiers": [...], ...}
    -----END EVENT OVERVIEW JSON-----

Progress, warnings and errors go to stderr. The document is UTF-8, dates are ISO 8601 in UTC. `meta` says when
it was exported, the bot's version, whether the database held the transaction read-only, the latest migration of
each app, the tables in order with their row counts
and columns, and `meta.errors`: a table that could not be read (a schema this script does not expect) is
reported there with its error and exported empty, and every other table is still exported. Every other key is
one table: a list of flat rows with the same keys in every row.

Columns follow the models rather than a list written here: every field of a model is exported, a foreign key
as `<field>_id` plus `<field>` (the name), a choice as its value plus `<field>_label` (the words), an image as
its path plus `<field>_url`. A field added to a model tomorrow becomes a column without this file changing, and
a field the database does not have yet (code deployed ahead of its migration) is skipped with a warning
instead of failing the table.
"""

import json
import math
import re
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from datetime import timezone as dt_timezone
from decimal import Decimal

from django.apps import apps
from django.db import connection, models, transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

BEGIN_MARKER = "-----BEGIN EVENT OVERVIEW JSON-----"
END_MARKER = "-----END EVENT OVERVIEW JSON-----"

# the apps whose latest migration is worth knowing when a column looks wrong
APPS = (
    "eventpass_app",
    "advent_app",
    "sleigh_app",
    "santa_app",
    "crew_app",
    "merchant_app",
    "eventshop_app",
    "hunt_app",
    "bd_models",
    "settings",
)

# a column pointing at one of these would identify a player, a staff account or a single card. So would a
# column pointing at any model that itself points at a player, which `is_private` works out.
PRIVATE_MODELS = {"bd_models.player", "bd_models.ballinstance"}

NOW = timezone.now()
WARNINGS: list[str] = []
ERRORS: dict[str, str] = {}
TABLES: dict = {}


def say(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


def warn(line: str) -> None:
    if line not in WARNINGS:
        WARNINGS.append(line)
        say(f"  ! {line}")


def model(label: str):
    return apps.get_model(label)


def table(name: str):
    """Register a function returning the rows of one table. The tables are exported in the order written."""

    def register(function):
        TABLES[name] = function
        return function

    return register


def attempt(function, default=None):
    """
    Call the app's own code for a value, and settle for `default` if it raises.

    The savepoint is what keeps a failed query from poisoning the transaction: without it PostgreSQL refuses
    everything that follows, and one odd row would cost the whole table.
    """
    try:
        with transaction.atomic():
            return function()
    except Exception as error:
        warn(f"{getattr(function, '__qualname__', function)}: {type(error).__name__}: {error}")
        return default


# ── the generic part: any model row to a flat dict ───────────────────────────────────────────────────────


def plain(value):
    """A value as JSON and a spreadsheet can hold it."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, datetime):
        if timezone.is_naive(value):
            value = timezone.make_aware(value, dt_timezone.utc)
        return value.astimezone(dt_timezone.utc).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, timedelta):
        return value.total_seconds()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)


_private: dict = {}


def is_private(target) -> bool:
    """Whether a row of this model says who a player is, directly or through one of its own foreign keys."""
    label = target._meta.label_lower
    if label not in _private:
        user_model = apps.get_model(django_user_label()) if django_user_label() else None
        _private[label] = (
            label in PRIVATE_MODELS
            or target is user_model
            or any(
                field.is_relation and field.related_model._meta.label_lower in PRIVATE_MODELS
                for field in target._meta.concrete_fields
            )
        )
    return _private[label]


def django_user_label() -> str:
    from django.conf import settings as django_settings

    return getattr(django_settings, "AUTH_USER_MODEL", "")


def is_snowflake(field) -> bool:
    """A Discord id kept as a plain number: a server, a channel, a role, or a user."""
    if field.is_relation or not isinstance(field, models.BigIntegerField):
        return False
    return field.name.endswith("_id") or "discord" in field.name


_missing: dict = {}


def missing_fields(target) -> list:
    """
    The fields of a model the database has no column for: code deployed ahead of its migration.

    Asking for them would fail the whole query, so they are left out of it and of the export, and said.
    """
    label = target._meta.label_lower
    if label not in _missing:
        with connection.cursor() as cursor:
            described = connection.introspection.get_table_description(cursor, target._meta.db_table)
        columns = {column.name for column in described}
        _missing[label] = [field for field in target._meta.concrete_fields if field.column not in columns]
        for field in _missing[label]:
            warn(f"{target._meta.db_table}.{field.column} is in the code but not in the database: left out.")
    return _missing[label]


def rows_of(target):
    """Every row of a model, reading only the columns the database really has."""
    queryset = target._base_manager.all()
    missing = missing_fields(target)
    return queryset.defer(*[field.name for field in missing]) if missing else queryset


_names: dict = {}


def name_of(target, pk) -> str:
    """
    The human name of a row a foreign key points at: its `name`, the `country` of a treasure, or what the
    model calls itself. Read once per model, in one query, rather than once per row.
    """
    if pk is None:
        return ""
    label = target._meta.label_lower
    if label not in _names:
        fields = {field.name for field in target._meta.concrete_fields if field not in missing_fields(target)}
        named = next((name for name in ("name", "country") if name in fields), None)
        if named:
            _names[label] = dict(target._base_manager.values_list("pk", named))
        else:
            _names[label] = {row.pk: attempt(row.__str__, "") for row in rows_of(target)}
    return str(_names[label].get(pk, "") or "")


_links: dict = {}


def linked(field, pk) -> list:
    """The ids on the other side of a many-to-many field, read from its link table in one query."""
    key = (field.model._meta.label_lower, field.name)
    if key not in _links:
        found = defaultdict(list)
        through = field.remote_field.through
        pairs = through._base_manager.values_list(
            f"{field.m2m_field_name()}_id", f"{field.m2m_reverse_field_name()}_id"
        )
        for source, other in pairs.order_by("pk"):
            found[source].append(other)
        _links[key] = found
    return _links[key].get(pk, [])


def media_url(path: str) -> str:
    if not path:
        return ""
    return f"{SITE.rstrip('/')}/media/{path}" if SITE else path


def flat(row, prefix: str = "", skip: tuple = ()) -> dict:
    """
    One model row as a flat dict, every field of the model in it.

    This is what keeps the export from going stale: nothing here names a field, so a field added to a model
    is a new column the day it exists.
    """
    out: dict = {}
    absent = row.get_deferred_fields()
    for field in row._meta.concrete_fields:
        if field.name in skip or field.attname in absent:
            continue
        key = prefix + field.name
        value = getattr(row, field.attname)
        if field.is_relation:
            if is_private(field.related_model):
                continue
            out[f"{key}_id"] = value
            out[key] = name_of(field.related_model, value)
        elif field.primary_key:
            out[f"{prefix}id"] = value
        elif is_snowflake(field):
            out[f"{key}_set"] = bool(value)
        elif isinstance(field, models.FileField):
            out[key] = value.name if value else ""
            out[f"{key}_url"] = media_url(out[key])
        elif field.choices:
            out[key] = plain(value)
            out[f"{key}_label"] = str(dict(field.flatchoices).get(value, value if value is not None else ""))
        else:
            out[key] = plain(value)
    for field in row._meta.many_to_many:
        if field.name in skip or is_private(field.related_model):
            continue
        names = [name_of(field.related_model, pk) for pk in linked(field, row.pk)]
        out[prefix + field.name] = "; ".join(names)
        out[f"{prefix}{field.name}_count"] = len(names)
    return out


def counts(queryset, key: str, **aggregates) -> dict:
    """`{key value: {aggregate: number}}`, computed by the database. Only totals ever leave it."""
    return {
        found[key]: {name: found[name] or 0 for name in aggregates}
        for found in queryset.values(key).annotate(**aggregates).order_by()
    }


def phase(starts_at, ends_at) -> str:
    """Where a window stands today, in a word a filter can use."""
    if starts_at and NOW < starts_at:
        return "upcoming"
    if ends_at and NOW > ends_at:
        return "over"
    return "running"


# ── reward bundles, which the pass, the calendar and its surprises all share ─────────────────────────────

_bundles: dict = {}


def bundles() -> dict:
    """Every reward bundle with its lines, read once."""
    if not _bundles:
        Reward, RewardLine = model("eventpass_app.Reward"), model("eventpass_app.RewardLine")
        lines = defaultdict(list)
        for line in rows_of(RewardLine).order_by("position", "pk"):
            lines[line.reward_id].append(line)
        _bundles["rewards"] = {reward.pk: reward for reward in rows_of(Reward)}
        _bundles["lines"] = lines
    return _bundles


def pool_text(line) -> str:
    """The pool a treasure line draws from, as players read it: "Straw Hats T18-T33"."""
    Group, Regime, Economy = (model(f"bd_models.{name}") for name in ("BallGroup", "Regime", "Economy"))
    parts = [
        name_of(target, getattr(line, attname, None))
        for target, attname in ((Group, "group_id"), (Regime, "regime_id"), (Economy, "economy_id"))
    ]
    low, high = getattr(line, "min_rarity", None), getattr(line, "max_rarity", None)
    if low is not None and high is not None:
        parts.append(f"T{low:g}-T{high:g}")
    elif low is not None:
        parts.append(f"T{low:g} or more common")
    elif high is not None:
        parts.append(f"T{high:g} or rarer")
    return " ".join(part for part in parts if part) or "any treasure"


def line_text(line, currency: str = "") -> str:
    """One line of a bundle in words. Unlike the app's own text it can name the currency: the pass is known."""
    if line.kind == "berries":
        return f"{line.amount:,} {BERRIES}"
    if line.kind == "tokens":
        return f"{line.amount:,} {currency or 'pass currency'}"
    special = name_of(model("bd_models.Special"), line.special_id)
    what = name_of(model("bd_models.Ball"), line.ball_id) if line.ball_id else pool_text(line)
    text = f"{line.quantity}x {special + ' ' if special else ''}{what}"
    frame = (line.frame_key or "").strip()
    return f"{text} (framed)" if frame and frame.lower() != "none" else text


def reward_columns(reward_id, currency: str = "", prefix: str = "reward_") -> dict:
    """What a bundle gives, summed up for one row: in words, and as numbers a sheet can add up."""
    reward = bundles()["rewards"].get(reward_id) if reward_id else None
    lines = bundles()["lines"].get(reward_id, []) if reward else []
    always = [line for line in lines if line.kind in ("berries", "tokens")]
    treasures = [line for line in lines if line.kind not in ("berries", "tokens")]
    parts = [line_text(line, currency) for line in always]
    if treasures:
        texts = [line_text(line, currency) for line in treasures]
        if reward.mode == "all":  # pyright: ignore[reportOptionalMemberAccess]
            parts.extend(texts)
        else:
            verb = "your pick" if reward.mode == "choice" else "at random"  # pyright: ignore[reportOptionalMemberAccess]
            parts.append(f"{reward.pick} of [{' | '.join(texts)}] ({verb})")  # pyright: ignore[reportOptionalMemberAccess]
    copies = sum(line.quantity for line in treasures)
    if reward is not None and reward.mode != "all" and treasures:
        # only `pick` of them are handed over, whatever the number of lines offered
        copies = min(copies, reward.pick)
    return {
        f"{prefix}summary": " + ".join(parts),
        f"{prefix}berries": sum(line.amount for line in always if line.kind == "berries"),
        f"{prefix}pass_currency": sum(line.amount for line in always if line.kind == "tokens"),
        f"{prefix}treasures": copies,
    }


_passes: dict = {}


def passes() -> dict:
    if not _passes:
        _passes.update({row.pk: row for row in rows_of(model("eventpass_app.EventPass"))})
    return _passes


def currency_of(pass_id) -> str:
    """The name of a pass's currency, "" for none."""
    found = passes().get(pass_id) if pass_id else None
    return getattr(found, "currency_name", "") or "" if found else ""


# ── the event pass ───────────────────────────────────────────────────────────────────────────────────────


def required_by_tier(quests) -> dict:
    """
    The quests each step needs to be finished: its mandatory ones, or every visible one when none is
    mandatory. The same rule as `eventpass_app.state`, written again here so that nothing of the bot is run.
    """
    mandatory, visible = defaultdict(set), defaultdict(set)
    for quest in quests:
        if not quest.enabled or quest.tier_id is None:
            continue
        if quest.mandatory:
            mandatory[quest.tier_id].add(quest.pk)
        if not quest.hidden:
            visible[quest.tier_id].add(quest.pk)
    return {tier_id: mandatory.get(tier_id) or visible[tier_id] for tier_id in mandatory.keys() | visible.keys()}


def periods(quest, event_pass) -> int:
    """How many times a quest can be completed over its window: once, once a day or once a week."""
    if quest.reset == "none" or event_pass is None:
        return 1
    starts_at = quest.starts_at or event_pass.starts_at
    ends_at = quest.ends_at or event_pass.ends_at
    if not starts_at or not ends_at or ends_at <= starts_at:
        return 1
    days = (ends_at - starts_at).total_seconds() / 86400
    return max(1, math.ceil(days / (7 if quest.reset == "weekly" else 1)))


def requirement_text(requirement, tiers_before: dict) -> str:
    """A condition to unlock a step, in words. The app's own text is written for Discord, dates included."""
    count = requirement.count
    if requirement.kind == "finish_previous":
        previous = tiers_before.get(requirement.tier_id)
        return f"Finish {previous.name}" if previous else "Finish the previous tier"
    if requirement.kind == "previous_tier":
        previous = tiers_before.get(requirement.tier_id)
        return f"Unlock {previous.name}" if previous else "Unlock the previous tier"
    if requirement.kind == "quests_all":
        field = requirement._meta.get_field("quests")
        names = [name_of(field.related_model, pk) for pk in linked(field, requirement.pk)]
        return f"Complete {', '.join(names)}" if names else "Complete the quests above"
    if requirement.kind == "quests_count":
        return f"Complete {count} quests of this pass"
    if requirement.kind == "own_treasures":
        special = name_of(model("bd_models.Special"), requirement.special_id)
        ball = name_of(model("bd_models.Ball"), requirement.ball_id)
        return f"Own {count} {' '.join(part for part in (special, ball) if part) or 'treasures'}"
    if requirement.kind == "currency":
        return f"Have {count:,} {BERRIES}"
    if requirement.kind == "date":
        return f"Wait until {plain(requirement.date)}" if requirement.date else "Wait"
    return str(requirement.kind)


@table("passes")
def passes_table() -> list:
    Quest, Tier = model("eventpass_app.Quest"), model("eventpass_app.PassTier")
    quests, tiers = defaultdict(list), defaultdict(list)
    for quest in rows_of(Quest):
        quests[quest.event_pass_id].append(quest)
    for tier in rows_of(Tier):
        tiers[tier.event_pass_id].append(tier)
    access = defaultdict(list)
    for condition in rows_of(model("eventpass_app.PassRequirement")).order_by("pk"):
        access[condition.event_pass_id].append(attempt(condition.describe, condition.kind))
    joined = counts(
        model("eventpass_app.PlayerPass").objects,
        "event_pass_id",
        players=Count("pk"),
        finished=Count("pk", filter=Q(final_claimed_at__isnull=False)),
    )
    wallets = counts(
        model("eventpass_app.PassWallet").objects,
        "event_pass_id",
        wallets=Count("pk"),
        held=Sum("balance"),
        earned=Sum("earned"),
    )
    calendars = counts(model("advent_app.AdventCalendar").objects, "event_pass_id", n=Count("pk"))
    items = counts(model("merchant_app.MerchantItem").objects, "event_pass_id", n=Count("pk"))
    out = []
    for event_pass in sorted(passes().values(), key=lambda row: (row.position, row.pk)):
        currency = event_pass.currency_name or ""
        mine = quests[event_pass.pk]
        row = flat(event_pass)
        row["phase"] = phase(event_pass.starts_at, event_pass.ends_at)
        row["access_conditions"] = "; ".join(str(text) for text in access[event_pass.pk])
        row["tiers_count"] = len(tiers[event_pass.pk])
        row["quests_count"] = len(mine)
        row["quests_enabled"] = sum(1 for quest in mine if quest.enabled)
        row["quests_mandatory"] = sum(1 for quest in mine if quest.mandatory)
        row["quests_hidden"] = sum(1 for quest in mine if quest.hidden)
        row["quests_daily"] = sum(1 for quest in mine if quest.reset == "daily")
        row["quests_weekly"] = sum(1 for quest in mine if quest.reset == "weekly")
        row["quests_shared_with_crew"] = sum(1 for quest in mine if quest.shared_with_crew)
        row.update(reward_columns(event_pass.final_reward_id, currency, "final_reward_"))
        # what the whole pass can hand out: every quest once, then every quest as often as it comes back
        once = {"berries": 0, "pass_currency": 0}
        most = {"berries": 0, "pass_currency": 0}
        for quest in mine:
            if not quest.enabled:
                continue
            given = reward_columns(quest.reward_id, currency, "")
            for what in once:
                once[what] += given[what]
                most[what] += given[what] * periods(quest, event_pass)
        for tier in tiers[event_pass.pk]:
            given = reward_columns(tier.reward_id, currency, "")
            for what in once:
                once[what] += given[what]
                most[what] += given[what]
        for what in once:
            final = row[f"final_reward_{what}"]
            row[f"total_{what}_each_reward_once"] = once[what] + final
            row[f"total_{what}_every_repeat"] = most[what] + final
        row["advent_calendars"] = calendars.get(event_pass.pk, {}).get("n", 0)
        row["shop_items_priced_in_its_currency"] = items.get(event_pass.pk, {}).get("n", 0)
        row["players_joined"] = joined.get(event_pass.pk, {}).get("players", 0)
        row["players_claimed_final_reward"] = joined.get(event_pass.pk, {}).get("finished", 0)
        row["wallets"] = wallets.get(event_pass.pk, {}).get("wallets", 0)
        row["currency_held"] = wallets.get(event_pass.pk, {}).get("held", 0)
        row["currency_earned"] = wallets.get(event_pass.pk, {}).get("earned", 0)
        out.append(row)
    return out


@table("pass_access")
def pass_access_table() -> list:
    out = []
    for condition in rows_of(model("eventpass_app.PassRequirement")).order_by("event_pass_id", "pk"):
        row = flat(condition)
        row["in_words"] = attempt(condition.describe, "")
        out.append(row)
    return out


def tier_rows() -> tuple:
    """The steps in order, the one before each of them (a step is often unlocked by it) and their numbers."""
    tiers = sorted(rows_of(model("eventpass_app.PassTier")), key=lambda row: (row.event_pass_id, row.position, row.pk))
    before, number, reached = {}, {}, defaultdict(int)
    for previous, tier in zip([None, *tiers], tiers):
        if previous is not None and previous.event_pass_id == tier.event_pass_id:
            before[tier.pk] = previous
        reached[tier.event_pass_id] += 1
        number[tier.pk] = reached[tier.event_pass_id]
    return tiers, before, number


@table("pass_tiers")
def pass_tiers_table() -> list:
    Quest, PlayerQuest = model("eventpass_app.Quest"), model("eventpass_app.PlayerQuest")
    tiers, before, number = tier_rows()
    requirements = defaultdict(list)
    for requirement in rows_of(model("eventpass_app.TierRequirement")).order_by("pk"):
        requirements[requirement.tier_id].append(requirement)
    quests = defaultdict(list)
    every_quest = list(rows_of(Quest))
    for quest in every_quest:
        quests[quest.tier_id].append(quest)
    required = required_by_tier(every_quest)
    grants = counts(model("eventpass_app.RewardGrant").objects.filter(source="tier"), "source_id", n=Count("player_id"))
    out = []
    for tier in tiers:
        event_pass = passes().get(tier.event_pass_id)
        currency = currency_of(tier.event_pass_id)
        mine, rules = quests[tier.pk], requirements[tier.pk]
        row = flat(tier)
        row["pass_status"] = getattr(event_pass, "status", "")
        row["step_number"] = number[tier.pk]
        glue = " OR " if tier.unlock_logic == "any" else " AND "
        row["unlock_rule"] = glue.join(requirement_text(rule, before) for rule in rules) or "Open from the start"
        row["unlock_kinds"] = "; ".join(rule.kind for rule in rules)
        dates = [rule.date for rule in rules if rule.kind == "date" and rule.date]
        row["unlock_date"] = plain(min(dates)) if dates else None
        thresholds = [rule.count for rule in rules if rule.kind in ("quests_count", "own_treasures", "currency")]
        row["unlock_threshold"] = max(thresholds) if thresholds else None
        row["unlock_requirements"] = len(rules)
        row["quests_count"] = len(mine)
        row["quests_mandatory"] = sum(1 for quest in mine if quest.mandatory)
        row["quests_optional"] = sum(1 for quest in mine if not quest.mandatory and not quest.hidden)
        row["quests_hidden"] = sum(1 for quest in mine if quest.hidden)
        row["quests_needed_to_finish"] = len(required.get(tier.pk, ()))
        row.update(reward_columns(tier.reward_id, currency))
        for what in ("berries", "pass_currency"):
            row[f"quests_{what}_each_once"] = sum(
                reward_columns(quest.reward_id, currency, "")[what] for quest in mine if quest.enabled
            )
        needed = required.get(tier.pk, set())
        finished = 0
        if needed:
            # a player has finished the step once every quest it needs is completed, in any period
            finished = (
                PlayerQuest.objects.filter(quest_id__in=needed, completed_at__isnull=False)
                .values("player_id")
                .annotate(done=Count("quest_id", distinct=True))
                .filter(done__gte=len(needed))
                .count()
            )
        row["players_finished"] = finished
        row["players_paid_step_reward"] = grants.get(tier.pk, {}).get("n", 0)
        out.append(row)
    return out


@table("pass_tier_requirements")
def pass_tier_requirements_table() -> list:
    tiers, before, _ = tier_rows()
    owner = {tier.pk: tier for tier in tiers}
    out = []
    for requirement in rows_of(model("eventpass_app.TierRequirement")).order_by("tier_id", "pk"):
        tier = owner.get(requirement.tier_id)
        row = flat(requirement)
        row["event_pass_id"] = getattr(tier, "event_pass_id", None)
        row["event_pass"] = name_of(model("eventpass_app.EventPass"), row["event_pass_id"])
        row["in_words"] = requirement_text(requirement, before)
        out.append(row)
    return out


@table("pass_quests")
def pass_quests_table() -> list:
    Quest, PlayerQuest = model("eventpass_app.Quest"), model("eventpass_app.PlayerQuest")
    describe = attempt(lambda: __import__("eventpass_app.types", fromlist=["x"]), None)
    if describe is None:
        warn("eventpass_app.types could not be imported: the generated descriptions are left empty.")
    tiers, _, step = tier_rows()
    tier_position = {tier.pk: tier.position for tier in tiers}
    group_sizes = counts(model("bd_models.BallGroup").objects, "pk", n=Count("countryballs"))
    progress = counts(
        PlayerQuest.objects,
        "quest_id",
        players_with_progress=Count("player_id", distinct=True, filter=Q(progress__gt=0)),
        players_completed=Count("player_id", distinct=True, filter=Q(completed_at__isnull=False)),
        completions=Count("pk", filter=Q(completed_at__isnull=False)),
        claims=Count("pk", filter=Q(claimed_at__isnull=False)),
    )
    quests = sorted(
        rows_of(Quest),
        key=lambda row: (row.event_pass_id, tier_position.get(row.tier_id, -1), row.tier_id or 0, row.position, row.pk),
    )
    out = []
    for quest in quests:
        event_pass = passes().get(quest.event_pass_id)
        currency = currency_of(quest.event_pass_id)
        row = flat(quest)
        row["pass_status"] = getattr(event_pass, "status", "")
        row["step_number"] = step.get(quest.tier_id)
        row["requirement"] = "hidden" if quest.hidden else "mandatory" if quest.mandatory else "optional"
        row["repeat"] = {"none": "once", "daily": "daily", "weekly": "weekly"}.get(quest.reset, quest.reset)
        goal = quest.target
        if quest.type == "complete_group" and quest.group_id:
            # the goal of such a quest is the size of its group, whatever the number written in the panel
            goal = group_sizes.get(quest.group_id, {}).get("n") or quest.target
        row["goal"] = goal
        written = quest.description or ""
        row["description_generated"] = attempt(lambda: describe.goal_text(quest), "") if describe else ""
        row["description_players_see"] = (
            attempt(lambda: describe.player_description(quest), written) if describe else written
        )
        row["window_starts_at"] = plain(quest.starts_at or getattr(event_pass, "starts_at", None))
        row["window_ends_at"] = plain(quest.ends_at or getattr(event_pass, "ends_at", None))
        row.update(reward_columns(quest.reward_id, currency))
        times = periods(quest, event_pass)
        row["times_it_can_be_completed"] = times
        row["reward_berries_every_repeat"] = row["reward_berries"] * times
        row["reward_pass_currency_every_repeat"] = row["reward_pass_currency"] * times
        done = progress.get(quest.pk, {})
        for name in ("players_with_progress", "players_completed", "completions", "claims"):
            row[name] = done.get(name, 0)
        out.append(row)
    return out


@table("pass_rewards")
def pass_rewards_table() -> list:
    """
    One row per line of a bundle, for every place the bundle is used: a bundle is reusable, so a line used by
    two quests is two rows. A bundle nothing uses is listed once, as "unused".
    """
    Pass, Tier, Quest = (model(f"eventpass_app.{name}") for name in ("EventPass", "PassTier", "Quest"))
    uses = defaultdict(list)

    def use(reward_id, belongs_to, pass_id, label, tier_id=None, quest_id=None, position=None):
        if reward_id:
            uses[reward_id].append(
                {
                    "belongs_to": belongs_to,
                    "event_pass_id": pass_id,
                    "event_pass": name_of(Pass, pass_id),
                    "tier_id": tier_id,
                    "tier": name_of(Tier, tier_id),
                    "quest_id": quest_id,
                    "quest": name_of(Quest, quest_id),
                    "used_by": label,
                    "used_by_position": position,
                }
            )

    for event_pass in passes().values():
        use(event_pass.final_reward_id, "pass final", event_pass.pk, event_pass.name)
    for tier in rows_of(Tier):
        use(tier.reward_id, "step", tier.event_pass_id, tier.name, tier_id=tier.pk, position=tier.position)
    for quest in rows_of(Quest):
        use(quest.reward_id, "quest", quest.event_pass_id, quest.name, quest.tier_id, quest.pk, quest.position)
    calendars = {calendar.pk: calendar for calendar in rows_of(model("advent_app.AdventCalendar"))}
    for kind, label, what in (
        ("AdventDoor", "advent door", lambda row: f"Door {row.day}"),
        ("AdventStreak", "advent streak", lambda row: f"{row.doors} doors"),
        ("AdventSurprise", "advent surprise", lambda row: row.name),
    ):
        for row in rows_of(model(f"advent_app.{kind}")):
            calendar = calendars.get(row.calendar_id)
            position = getattr(row, "day", getattr(row, "doors", None))
            use(row.reward_id, label, getattr(calendar, "event_pass_id", None), what(row), position=position)

    out = []
    rewards, lines = bundles()["rewards"], bundles()["lines"]
    unused = {
        "belongs_to": "unused",
        "event_pass_id": None,
        "event_pass": "",
        "tier_id": None,
        "tier": "",
        "quest_id": None,
        "quest": "",
        "used_by": "",
        "used_by_position": None,
    }
    for reward in sorted(rewards.values(), key=lambda row: row.name):
        for place in uses.get(reward.pk) or [unused]:
            currency = currency_of(place["event_pass_id"])
            for line in lines.get(reward.pk, []):
                row = dict(place)
                row.update(flat(reward, prefix="bundle_"))
                # a line of a bundle that is picked or drawn is one option among the others of that bundle
                picked = reward.mode != "all" and line.kind not in ("berries", "tokens")
                row["choice_group"] = reward.name if picked else ""
                row["given"] = "one of the options" if picked else "always"
                row.update(flat(line, skip=("reward",)))
                row["is_pool"] = line.kind == "treasure" and not line.ball_id
                row["in_words"] = line_text(line, currency)
                row["pass_currency_name"] = currency if line.kind == "tokens" else ""
                out.append(row)
    return out


# ── the advent calendar ──────────────────────────────────────────────────────────────────────────────────


def calendar_columns(calendar) -> dict:
    return {
        "event_pass_id": getattr(calendar, "event_pass_id", None),
        "event_pass": name_of(model("eventpass_app.EventPass"), getattr(calendar, "event_pass_id", None)),
        "calendar_enabled": getattr(calendar, "enabled", None),
    }


@table("advent_calendars")
def advent_calendars_table() -> list:
    Opening = model("advent_app.AdventOpening")
    opened = counts(
        Opening.objects,
        "calendar_id",
        doors=Count("pk"),
        players=Count("player_id", distinct=True),
        bought=Count("pk", filter=Q(paid__gt=0)),
        berries=Sum("paid"),
        surprises=Count("pk", filter=Q(surprise__isnull=False)),
    )
    sizes = {
        name: counts(model(f"advent_app.{kind}").objects, "calendar_id", n=Count("pk"))
        for name, kind in (("doors", "AdventDoor"), ("streaks", "AdventStreak"), ("surprises", "AdventSurprise"))
    }
    out = []
    for calendar in rows_of(model("advent_app.AdventCalendar")).order_by("starts_on", "pk"):
        row = flat(calendar)
        row["ends_on"] = plain(calendar.starts_on + timedelta(days=calendar.door_count - 1))
        for name, found in sizes.items():
            row[f"{name}_set_up"] = found.get(calendar.pk, {}).get("n", 0)
        mine = opened.get(calendar.pk, {})
        row["doors_opened"] = mine.get("doors", 0)
        row["players_who_opened_a_door"] = mine.get("players", 0)
        row["doors_bought_open"] = mine.get("bought", 0)
        row["berries_paid_to_catch_up"] = mine.get("berries", 0)
        row["surprises_set_off"] = mine.get("surprises", 0)
        out.append(row)
    return out


@table("advent_doors")
def advent_doors_table() -> list:
    calendars = {calendar.pk: calendar for calendar in rows_of(model("advent_app.AdventCalendar"))}
    out = []
    for calendar_id, calendar in calendars.items():
        opened = counts(
            model("advent_app.AdventOpening").objects.filter(calendar_id=calendar_id),
            "day",
            n=Count("pk"),
            bought=Count("pk", filter=Q(paid__gt=0)),
        )
        for door in rows_of(model("advent_app.AdventDoor")).filter(calendar_id=calendar_id).order_by("day"):
            opens_on = calendar.starts_on + timedelta(days=door.day - 1)
            row = flat(door)
            row.update(calendar_columns(calendar))
            row["opens_on"] = plain(opens_on)
            row["weekday"] = opens_on.strftime("%A")
            row.update(reward_columns(door.reward_id, currency_of(calendar.event_pass_id)))
            row["times_opened"] = opened.get(door.day, {}).get("n", 0)
            row["times_bought_open"] = opened.get(door.day, {}).get("bought", 0)
            out.append(row)
    return out


@table("advent_streaks")
def advent_streaks_table() -> list:
    calendars = {calendar.pk: calendar for calendar in rows_of(model("advent_app.AdventCalendar"))}
    given = counts(model("advent_app.AdventStreakGrant").objects, "streak_id", n=Count("pk"))
    out = []
    for streak in rows_of(model("advent_app.AdventStreak")).order_by("calendar_id", "doors"):
        calendar = calendars.get(streak.calendar_id)
        row = flat(streak)
        row.update(calendar_columns(calendar))
        row.update(reward_columns(streak.reward_id, currency_of(getattr(calendar, "event_pass_id", None))))
        row["times_given"] = given.get(streak.pk, {}).get("n", 0)
        out.append(row)
    return out


@table("advent_surprises")
def advent_surprises_table() -> list:
    calendars = {calendar.pk: calendar for calendar in rows_of(model("advent_app.AdventCalendar"))}
    surprises = list(rows_of(model("advent_app.AdventSurprise")).order_by("calendar_id", "pk"))
    fired = counts(
        model("advent_app.AdventOpening").objects.filter(surprise__isnull=False), "surprise_id", n=Count("pk")
    )
    weights = defaultdict(float)
    for surprise in surprises:
        if surprise.enabled:
            weights[surprise.calendar_id] += surprise.weight or 0
    out = []
    for surprise in surprises:
        calendar = calendars.get(surprise.calendar_id)
        row = flat(surprise)
        row.update(calendar_columns(calendar))
        row.update(reward_columns(surprise.reward_id, currency_of(getattr(calendar, "event_pass_id", None))))
        # the chance that a door sets this one off: the calendar's chance of any surprise, shared by weight
        share = (surprise.weight or 0) / weights[surprise.calendar_id] if weights[surprise.calendar_id] else 0
        chance = (getattr(calendar, "surprise_chance", 0) or 0) * share if surprise.enabled else 0
        row["chance_per_door"] = round(chance, 6)
        row["gives"] = " + ".join(part for part in (row["reward_summary"], row.get("boost", "")) if part)
        row["times_set_off"] = fired.get(surprise.pk, {}).get("n", 0)
        out.append(row)
    return out


# ── the sleigh and the Secret Santa ──────────────────────────────────────────────────────────────────────


@table("sleighs")
def sleighs_table() -> list:
    Card = model("sleigh_app.SleighCard")
    cards = counts(
        Card.objects,
        "sleigh_id",
        given=Count("pk"),
        givers=Count("given_by_id", distinct=True),
        crews=Count("crew_id", distinct=True),
        points=Sum("points"),
        inside=Count("pk", filter=Q(released_at__isnull=True, claimed_by__isnull=True)),
        claimed=Count("pk", filter=Q(claimed_by__isnull=False)),
        released=Count("pk", filter=Q(released_at__isnull=False)),
    )
    waves = counts(model("sleigh_app.SleighWave").objects, "sleigh_id", n=Count("pk"), sent=Sum("sent"))
    out = []
    for sleigh in rows_of(model("sleigh_app.Sleigh")).order_by("opens_at", "pk"):
        mine = cards.get(sleigh.pk, {})
        row = flat(sleigh)
        row["phase"] = phase(sleigh.opens_at, sleigh.closes_at)
        row["treasures_given"] = mine.get("given", 0)
        row["goal_reached"] = bool(sleigh.goal) and mine.get("given", 0) >= sleigh.goal
        row["players_who_gave"] = mine.get("givers", 0)
        row["crews_that_gave"] = mine.get("crews", 0)
        row["points_scored"] = mine.get("points", 0)
        row["treasures_still_inside"] = mine.get("inside", 0)
        row["treasures_released"] = mine.get("released", 0)
        row["treasures_caught_back"] = mine.get("claimed", 0)
        row["waves_planned"] = waves.get(sleigh.pk, {}).get("n", 0)
        row["treasures_sent_in_waves"] = waves.get(sleigh.pk, {}).get("sent", 0)
        out.append(row)
    return out


@table("sleigh_waves")
def sleigh_waves_table() -> list:
    return [flat(wave) for wave in rows_of(model("sleigh_app.SleighWave")).order_by("sleigh_id", "position")]


@table("santas")
def santas_table() -> list:
    Entry, Wish, Gift = (model(f"santa_app.{name}") for name in ("SantaEntry", "SantaWish", "SantaGift"))
    entries = counts(
        Entry.objects, "santa_id", signed_up=Count("pk"), drawn=Count("pk", filter=Q(gives_to__isnull=False))
    )
    wishes = counts(Wish.objects, "entry__santa_id", wishes=Count("pk"), lists=Count("entry_id", distinct=True))
    gifts = counts(
        Gift.objects,
        "santa_id",
        wrapped=Count("pk"),
        opened=Count("pk", filter=Q(opened_at__isnull=False)),
        cards=Count("pk", filter=Q(kind="card")),
        paid=Count("pk", filter=Q(kind="paid")),
        filled=Count("pk", filter=Q(kind="filled")),
    )
    out = []
    for santa in rows_of(model("santa_app.SecretSanta")).order_by("signup_opens_at", "pk"):
        row = flat(santa)
        row["pass_currency_name"] = currency_of(santa.event_pass_id)
        row["phase"] = (
            "upcoming"
            if NOW < santa.signup_opens_at
            else "sign-ups"
            if NOW <= santa.signup_closes_at
            else "wrapping"
            if NOW < santa.opens_at
            else "opening"
            if NOW <= santa.closes_at
            else "over"
        )
        row["players_signed_up"] = entries.get(santa.pk, {}).get("signed_up", 0)
        row["players_drawn"] = entries.get(santa.pk, {}).get("drawn", 0)
        row["wishlists_written"] = wishes.get(santa.pk, {}).get("lists", 0)
        row["wishes"] = wishes.get(santa.pk, {}).get("wishes", 0)
        mine = gifts.get(santa.pk, {})
        row["parcels_wrapped"] = mine.get("wrapped", 0)
        row["parcels_opened"] = mine.get("opened", 0)
        row["parcels_a_card_given"] = mine.get("cards", 0)
        row["parcels_paid_in_currency"] = mine.get("paid", 0)
        row["parcels_filled_by_the_bot"] = mine.get("filled", 0)
        out.append(row)
    return out


# ── the crew wars ────────────────────────────────────────────────────────────────────────────────────────


def wars() -> dict:
    return {war.pk: war for war in rows_of(model("crew_app.CrewWar"))}


def war_columns(war) -> dict:
    return {"war_enabled": getattr(war, "enabled", None), "war_starts_at": plain(getattr(war, "starts_at", None))}


@table("crew_wars")
def crew_wars_table() -> list:
    entries = counts(
        model("crew_app.CrewWarEntry").objects,
        "war_id",
        deeds=Count("pk"),
        points=Sum("points"),
        crews=Count("crew_id", distinct=True),
        players=Count("player_id", distinct=True),
    )
    rules = counts(model("crew_app.CrewWarRule").objects, "war_id", n=Count("pk"))
    rungs = counts(model("crew_app.CrewWarReward").objects, "war_id", n=Count("pk"))
    paid = counts(model("crew_app.CrewWarPayout").objects, "reward__war_id", n=Count("pk"))
    out = []
    for war in sorted(wars().values(), key=lambda row: (row.starts_at or NOW, row.pk)):
        mine = entries.get(war.pk, {})
        row = flat(war)
        row["phase"] = "finished" if war.finished_at else phase(war.starts_at, war.ends_at)
        row["rules_count"] = rules.get(war.pk, {}).get("n", 0)
        row["rewards_count"] = rungs.get(war.pk, {}).get("n", 0)
        row["deeds_scored"] = mine.get("deeds", 0)
        row["points_scored"] = mine.get("points", 0)
        row["crews_that_scored"] = mine.get("crews", 0)
        row["players_who_scored"] = mine.get("players", 0)
        row["rewards_paid"] = paid.get(war.pk, {}).get("n", 0)
        out.append(row)
    return out


@table("crew_war_rules")
def crew_war_rules_table() -> list:
    known = wars()
    scored = counts(model("crew_app.CrewWarEntry").objects, "rule_id", deeds=Count("pk"), points=Sum("points"))
    out = []
    for rule in rows_of(model("crew_app.CrewWarRule")).order_by("war_id", "-points", "source", "pk"):
        row = flat(rule)
        row.update(war_columns(known.get(rule.war_id)))
        names = [row.get(name, "") for name in ("special", "ball", "collector", "tier_level")]
        deck = [row.get("deck_group", "")]
        if rule.deck_min_rarity is not None:
            deck.append(f"rarity value {rule.deck_min_rarity:g} or above")
        if rule.deck_max_rarity is not None:
            deck.append(f"rarity value {rule.deck_max_rarity:g} or below")
        row["names"] = " ".join(name for name in names if name)
        row["deck_condition"] = ", ".join(part for part in deck if part)
        row["is_targeted"] = bool(row["names"] or row["deck_condition"])
        row["in_words"] = " — ".join(
            part for part in (row["source_label"], row["names"], row["deck_condition"]) if part
        )
        row["deeds_scored"] = scored.get(rule.pk, {}).get("deeds", 0)
        row["points_scored"] = scored.get(rule.pk, {}).get("points", 0)
        out.append(row)
    return out


def rung_cards() -> dict:
    cards = defaultdict(list)
    for card in rows_of(model("crew_app.CrewWarRewardCard")).order_by("pk"):
        cards[card.reward_id].append(card)
    return cards


def card_text(card) -> str:
    special = name_of(model("bd_models.Special"), card.special_id)
    return f"{card.amount}x {special + ' ' if special else ''}{name_of(model('bd_models.Ball'), card.ball_id)}"


@table("crew_war_rewards")
def crew_war_rewards_table() -> list:
    known, cards = wars(), rung_cards()
    paid = counts(model("crew_app.CrewWarPayout").objects, "reward_id", n=Count("pk"))
    Special = model("bd_models.Special")
    out = []
    for rung in rows_of(model("crew_app.CrewWarReward")).order_by("war_id", "scope", "threshold", "pk"):
        mine = cards.get(rung.pk, [])
        specials = [name_of(Special, card.special_id) for card in mine if card.special_id]
        row = flat(rung)
        row.update(war_columns(known.get(rung.war_id)))
        for_crew = rung.scope == "crew"
        # one number means two things: points to bring for a player's rung, the place to finish at for a crew's
        row["points_needed"] = None if for_crew else rung.threshold
        row["place"] = rung.threshold if for_crew else None
        row["earned_by"] = (
            f"{rung.threshold:,} points brought by the player"
            if not for_crew
            else f"every member of the crew finishing in place {rung.threshold}"
            if rung.threshold
            else "every member of every crew that scored"
        )
        row["cards"] = "; ".join(card_text(card) for card in mine)
        row["cards_count"] = sum(card.amount for card in mine)
        row["card_specials"] = "; ".join(specials)
        row["medal"] = "; ".join(name for name in specials if "medal" in name.lower())
        # the pass currency of a rung, when the model has such a field: read by its name, not relied upon
        pass_id = getattr(rung, "event_pass_id", None)
        row["pass_currency_amount"] = getattr(rung, "tokens", None) if hasattr(rung, "tokens") else None
        row["pass_currency_name"] = currency_of(pass_id)
        row["times_paid"] = paid.get(rung.pk, {}).get("n", 0)
        out.append(row)
    return out


@table("crew_war_reward_cards")
def crew_war_reward_cards_table() -> list:
    rungs = {rung.pk: rung for rung in rows_of(model("crew_app.CrewWarReward"))}
    War = model("crew_app.CrewWar")
    out = []
    for card in rows_of(model("crew_app.CrewWarRewardCard")).order_by("reward_id", "pk"):
        rung = rungs.get(card.reward_id)
        row = {"war_id": getattr(rung, "war_id", None), "war": name_of(War, getattr(rung, "war_id", None))}
        row.update({"rung_scope": getattr(rung, "scope", ""), "rung_threshold": getattr(rung, "threshold", None)})
        row.update(flat(card))
        row["in_words"] = card_text(card)
        out.append(row)
    return out


def standings() -> dict:
    """`{war id: [(crew id, points, deeds, players), ...]}` from the highest score down."""
    found = defaultdict(list)
    scored = (
        model("crew_app.CrewWarEntry")
        .objects.values("war_id", "crew_id")
        .annotate(points=Sum("points"), deeds=Count("pk"), players=Count("player_id", distinct=True))
        .order_by("war_id", "-points", "crew_id")
    )
    for entry in scored:
        found[entry["war_id"]].append((entry["crew_id"], entry["points"] or 0, entry["deeds"], entry["players"]))
    return found


@table("crews")
def crews_table() -> list:
    known, table_of = wars(), standings()
    members = counts(model("crew_app.CrewMembership").objects, "crew_id", n=Count("pk"))
    latest = (
        max(known.values(), key=lambda war: (war.starts_at or datetime.min.replace(tzinfo=dt_timezone.utc), war.pk))
        if known
        else None
    )
    points = defaultdict(dict)
    for war_id, rows in table_of.items():
        for crew_id, scored, _, _ in rows:
            points[crew_id][war_id] = scored
    out = []
    for crew in rows_of(model("crew_app.Crew")).order_by("position", "pk"):
        mine = points.get(crew.pk, {})
        row = flat(crew)
        row["members"] = members.get(crew.pk, {}).get("n", 0)
        row["wars_scored_in"] = len(mine)
        row["points_all_wars"] = sum(mine.values())
        row["latest_war"] = latest.name if latest else ""
        row["points_latest_war"] = mine.get(latest.pk, 0) if latest else 0
        # the detail per war is the `crew_war_standings` table; this is the same thing readable in one cell
        row["points_by_war"] = "; ".join(
            f"{known[war_id].name}: {scored:,}" for war_id, scored in sorted(mine.items()) if war_id in known
        )
        out.append(row)
    return out


@table("crew_war_standings")
def crew_war_standings_table() -> list:
    known, Crew = wars(), model("crew_app.Crew")
    members = counts(model("crew_app.CrewMembership").objects, "crew_id", n=Count("pk"))
    out = []
    for war_id, rows in sorted(standings().items()):
        war = known.get(war_id)
        for place, (crew_id, scored, deeds, players) in enumerate(rows, start=1):
            out.append(
                {
                    "war_id": war_id,
                    "war": getattr(war, "name", ""),
                    "war_enabled": getattr(war, "enabled", None),
                    "crew_id": crew_id,
                    "crew": name_of(Crew, crew_id),
                    "place": place,
                    "points": scored,
                    "deeds_scored": deeds,
                    "members_who_scored": players,
                    "members_today": members.get(crew_id, {}).get("n", 0),
                }
            )
    return out


# ── the shops ────────────────────────────────────────────────────────────────────────────────────────────


@table("shops")
def shops_table() -> list:
    out = []
    for shop in rows_of(model("merchant_app.GlobalShop")).order_by("name"):
        out.append(flat(shop, skip=("items",)) | {"items_count": len(linked(shop._meta.get_field("items"), shop.pk))})
    return out


@table("shop_items")
def shop_items_table() -> list:
    Item, Shop, Ball = model("merchant_app.MerchantItem"), model("merchant_app.GlobalShop"), model("bd_models.Ball")
    shelves = defaultdict(list)
    field = Shop._meta.get_field("items")
    for shop in rows_of(Shop).order_by("name"):
        for item_id in linked(field, shop.pk):
            shelves[item_id].append(shop.name)
    bought = counts(
        model("merchant_app.MerchantPurchase").objects,
        "item_id",
        sold=Sum("count"),
        buyers=Count("player_id", distinct=True),
    )
    rarities = dict(Ball._base_manager.values_list("pk", "rarity"))  # pyright: ignore[reportAttributeAccessIssue]
    out = []
    for item in rows_of(Item).order_by("event_pass_id", "kind", "price_currency", "prize", "pk"):
        row = flat(item)
        low, high = getattr(item, "pack_min_rarity", None), getattr(item, "pack_max_rarity", None)
        special = row.get("special", "")
        if item.kind == "boost":
            gives = f"Boost: {row.get('boost', '')}"
        elif item.ball_id:
            gives = f"{special + ' ' if special else ''}{row.get('ball', '')}"
        else:
            bounds = f"rarity {low:g} to {high:g}" if low is not None and high is not None else ""
            bounds = bounds or (f"rarity {low:g} and above" if low is not None else "")
            bounds = bounds or (f"rarity up to {high:g}" if high is not None else "any rarity")
            gives = f"A random {special + ' ' if special else ''}treasure, {bounds}"
        row["gives"] = gives
        row["treasure_rarity"] = rarities.get(item.ball_id) if item.ball_id else None
        row["price_berries"] = item.prize
        row["price_pass_currency"] = item.price_currency
        row["pass_currency_name"] = currency_of(item.event_pass_id) if item.price_currency else ""
        row["paid_in"] = (
            "battle coins"
            if item.price_battle_coins
            else "pass currency"
            if item.price_currency
            else "berries"
            if item.prize
            else "the merchant's own rate"
        )
        row["shops"] = "; ".join(shelves.get(item.pk, []))
        row["in_a_shop"] = bool(shelves.get(item.pk))
        row["phase"] = phase(item.start_date, item.end_date)
        row["sold_out"] = item.stock is not None and item.stock <= 0
        row["times_bought"] = bought.get(item.pk, {}).get("sold", 0)
        row["players_who_bought"] = bought.get(item.pk, {}).get("buyers", 0)
        out.append(row)
    return out


@table("shop_boosts")
def shop_boosts_table() -> list:
    Item = model("merchant_app.MerchantItem")
    sold_as = defaultdict(list)
    for item in rows_of(Item).filter(boost__isnull=False).order_by("pk"):
        price = (
            f"{item.price_currency:,} {currency_of(item.event_pass_id) or 'pass currency'}"
            if item.price_currency
            else ""
        )
        if item.price_battle_coins:
            price = f"{item.price_battle_coins:,} battle coins"
        price = price or (f"{item.prize:,} {BERRIES}" if item.prize else "no price")
        sold_as[item.boost_id].append(f"{item.name} ({price})")
    runs = counts(model("eventshop_app.ActiveBoost").objects, "boost_id", n=Count("pk"))
    surprises = counts(
        model("advent_app.AdventSurprise").objects.filter(boost__isnull=False), "boost_id", n=Count("pk")
    )
    out = []
    for boost in rows_of(model("eventshop_app.Boost")).order_by("name"):
        row = flat(boost)
        row["sold_as"] = "; ".join(sold_as.get(boost.pk, []))
        row["shop_items"] = len(sold_as.get(boost.pk, []))
        row["advent_surprises_that_start_it"] = surprises.get(boost.pk, {}).get("n", 0)
        row["times_started"] = runs.get(boost.pk, {}).get("n", 0)
        out.append(row)
    return out


# ── the wanted posters and the hunts ─────────────────────────────────────────────────────────────────────


@table("bounties")
def bounties_table() -> list:
    out = []
    for bounty in rows_of(model("bd_models.Bounty")).order_by("starts_at", "pk"):
        row = flat(bounty)
        row["claimed"] = bounty.claimed_at is not None or bounty.claimed_by_id is not None
        row["phase"] = "claimed" if row["claimed"] else phase(bounty.starts_at, bounty.ends_at)
        row["hours_open"] = round((bounty.ends_at - bounty.starts_at).total_seconds() / 3600, 2)
        out.append(row)
    return out


def stone_requirements() -> dict:
    found = defaultdict(list)
    for requirement in rows_of(model("hunt_app.PoneglyphRequirement")).order_by("pk"):
        found[requirement.poneglyph_id].append(requirement)
    return found


def stone_requirement_text(requirement) -> str:
    special = name_of(model("bd_models.Special"), requirement.special_id)
    ball = name_of(model("bd_models.Ball"), requirement.ball_id)
    fate = "handed in" if requirement.consume else "shown, not taken"
    return f"{requirement.amount}x {special + ' ' if special else ''}{ball} ({fate})"


@table("hunts")
def hunts_table() -> list:
    stones = counts(model("hunt_app.Poneglyph").objects, "hunt_id", n=Count("pk"))
    claims = counts(model("hunt_app.PoneglyphClaim").objects, "poneglyph__hunt_id", n=Count("pk"))
    finished = counts(
        model("hunt_app.HuntCompletion").objects, "hunt_id", n=Count("pk"), crews=Count("crew_id", distinct=True)
    )
    out = []
    for hunt in rows_of(model("hunt_app.Hunt")).order_by("starts_at", "pk"):
        row = flat(hunt)
        row["phase"] = phase(hunt.starts_at, hunt.ends_at)
        special = row.get("reward_special", "")
        card = f"1x {special + ' ' if special else ''}{row.get('reward_ball', '')}" if hunt.reward_ball_id else ""
        berries = f"{hunt.reward_money:,} {BERRIES}" if hunt.reward_money else ""
        row["reward_summary"] = " + ".join(part for part in (berries, card) if part)
        row["stones_count"] = stones.get(hunt.pk, {}).get("n", 0)
        row["stones_claimed"] = claims.get(hunt.pk, {}).get("n", 0)
        row["times_finished"] = finished.get(hunt.pk, {}).get("n", 0)
        row["crews_that_finished"] = finished.get(hunt.pk, {}).get("crews", 0)
        out.append(row)
    return out


@table("hunt_stones")
def hunt_stones_table() -> list:
    hunts = {hunt.pk: hunt for hunt in rows_of(model("hunt_app.Hunt"))}
    needs = stone_requirements()
    claims = counts(
        model("hunt_app.PoneglyphClaim").objects, "poneglyph_id", n=Count("pk"), crews=Count("crew_id", distinct=True)
    )
    out = []
    for stone in rows_of(model("hunt_app.Poneglyph")).order_by("hunt_id", "position", "pk"):
        hunt = hunts.get(stone.hunt_id)
        mine = needs.get(stone.pk, [])
        row = flat(stone)
        row["hunt_mode"] = getattr(hunt, "mode", "")
        row["hunt_enabled"] = getattr(hunt, "enabled", None)
        row["opens_with_the_hunt"] = stone.opens_at is None
        row["effective_opens_at"] = plain(stone.opens_at or getattr(hunt, "starts_at", None))
        row["effective_closes_at"] = plain(stone.closes_at or getattr(hunt, "ends_at", None))
        row["asks_for"] = "; ".join(stone_requirement_text(requirement) for requirement in mine)
        row["treasures_asked"] = sum(requirement.amount for requirement in mine)
        row["treasures_handed_in"] = sum(requirement.amount for requirement in mine if requirement.consume)
        row["times_claimed"] = claims.get(stone.pk, {}).get("n", 0)
        row["crews_that_claimed"] = claims.get(stone.pk, {}).get("crews", 0)
        out.append(row)
    return out


@table("hunt_stone_requirements")
def hunt_stone_requirements_table() -> list:
    stones = {stone.pk: stone for stone in rows_of(model("hunt_app.Poneglyph"))}
    Hunt, Ball = model("hunt_app.Hunt"), model("bd_models.Ball")
    rarities = dict(Ball._base_manager.values_list("pk", "rarity"))  # pyright: ignore[reportAttributeAccessIssue]
    out = []
    for stone_id, requirements in stone_requirements().items():
        stone = stones.get(stone_id)
        for requirement in requirements:
            hunt_id = getattr(stone, "hunt_id", None)
            row = {"hunt_id": hunt_id, "hunt": name_of(Hunt, hunt_id)}
            row.update(flat(requirement))
            row["treasure_rarity"] = rarities.get(requirement.ball_id)
            row["in_words"] = stone_requirement_text(requirement)
            out.append(row)
    return sorted(out, key=lambda row: (row["hunt_id"] or 0, row["poneglyph_id"] or 0, row["id"]))


# ── how much all of it is used: totals only, nobody is named ─────────────────────────────────────────────


@table("stats")
def stats_table() -> list:
    """
    One row per number. `system` and `metric` say what is counted, `scope` what it is counted in (a pass, a
    war, a calendar...), `subject_type` / `subject` what it is counted for (a quest, a crew, a day), and
    `value` is the number. Each block is on its own, so one that fails leaves the others in.
    """
    out: list = []

    def add(system, metric, value, *, scope="", subject_type="", subject_id=None, subject="", day=None, note=""):
        out.append(
            {
                "system": system,
                "metric": metric,
                "scope": scope,
                "subject_type": subject_type,
                "subject_id": subject_id,
                "subject": str(subject),
                "date": plain(day),
                "value": value or 0,
                "note": note,
            }
        )

    def block(function):
        try:
            with transaction.atomic():
                function()
        except Exception as error:
            ERRORS[f"stats.{function.__name__}"] = f"{type(error).__name__}: {error}"
            say(f"  ! stats.{function.__name__} failed: {type(error).__name__}: {error}")

    Pass, Quest, Tier = (model(f"eventpass_app.{name}") for name in ("EventPass", "Quest", "PassTier"))
    Crew = model("crew_app.Crew")

    def pass_quests():
        quests = {quest.pk: quest for quest in rows_of(Quest)}
        found = counts(
            model("eventpass_app.PlayerQuest").objects,
            "quest_id",
            progress=Count("player_id", distinct=True, filter=Q(progress__gt=0)),
            completed=Count("player_id", distinct=True, filter=Q(completed_at__isnull=False)),
            completions=Count("pk", filter=Q(completed_at__isnull=False)),
            claims=Count("pk", filter=Q(claimed_at__isnull=False)),
        )
        for quest_id, quest in sorted(quests.items(), key=lambda pair: (pair[1].event_pass_id, pair[0])):
            mine = found.get(quest_id, {})
            where = {"scope": name_of(Pass, quest.event_pass_id), "subject_type": "quest", "subject_id": quest_id}
            add("pass", "players_with_progress", mine.get("progress", 0), subject=quest.name, **where)
            add("pass", "players_completed", mine.get("completed", 0), subject=quest.name, **where)
            add(
                "pass",
                "completions",
                mine.get("completions", 0),
                subject=quest.name,
                note="A quest that comes back is counted once per day or week it was completed.",
                **where,
            )
            add("pass", "rewards_claimed", mine.get("claims", 0), subject=quest.name, **where)

    def pass_tiers():
        quests = list(rows_of(Quest))
        required = required_by_tier(quests)
        grants = counts(
            model("eventpass_app.RewardGrant").objects.filter(source="tier"), "source_id", n=Count("player_id")
        )
        PlayerQuest = model("eventpass_app.PlayerQuest")
        for tier in sorted(rows_of(Tier), key=lambda row: (row.event_pass_id, row.position, row.pk)):
            needed = required.get(tier.pk, set())
            finished = 0
            if needed:
                finished = (
                    PlayerQuest.objects.filter(quest_id__in=needed, completed_at__isnull=False)
                    .values("player_id")
                    .annotate(done=Count("quest_id", distinct=True))
                    .filter(done__gte=len(needed))
                    .count()
                )
            where = {"scope": name_of(Pass, tier.event_pass_id), "subject_type": "step", "subject_id": tier.pk}
            add(
                "pass",
                "players_finished_step",
                finished,
                subject=tier.name,
                note="Players who completed every quest the step needs.",
                **where,
            )
            add("pass", "step_rewards_paid", grants.get(tier.pk, {}).get("n", 0), subject=tier.name, **where)

    def pass_players():
        joined = counts(
            model("eventpass_app.PlayerPass").objects,
            "event_pass_id",
            players=Count("pk"),
            finished=Count("pk", filter=Q(final_claimed_at__isnull=False)),
            barred=Count("pk", filter=Q(eligible=False)),
        )
        grants = defaultdict(dict)
        for found in (
            model("eventpass_app.RewardGrant")
            .objects.values("event_pass_id", "source")
            .annotate(n=Count("pk"))
            .order_by()
        ):
            grants[found["event_pass_id"]][found["source"]] = found["n"]
        waiting = counts(
            model("eventpass_app.RewardChoice").objects.filter(resolved_at__isnull=True), "event_pass_id", n=Count("pk")
        )
        for pass_id, event_pass in sorted(passes().items()):
            where = {
                "scope": event_pass.name,
                "subject_type": "pass",
                "subject_id": pass_id,
                "subject": event_pass.name,
            }
            add("pass", "players_joined", joined.get(pass_id, {}).get("players", 0), **where)
            add("pass", "players_claimed_final_reward", joined.get(pass_id, {}).get("finished", 0), **where)
            add("pass", "players_no_longer_eligible", joined.get(pass_id, {}).get("barred", 0), **where)
            for source in ("quest", "tier", "final"):
                add("pass", f"rewards_given_{source}", grants.get(pass_id, {}).get(source, 0), **where)
            add("pass", "choices_waiting_to_be_picked", waiting.get(pass_id, {}).get("n", 0), **where)

    def currency():
        Entry = model("eventpass_app.PassWalletEntry")
        held = counts(
            model("eventpass_app.PassWallet").objects,
            "event_pass_id",
            wallets=Count("pk"),
            holding=Count("pk", filter=Q(balance__gt=0)),
            balance=Sum("balance"),
            earned=Sum("earned"),
        )
        pots = counts(
            model("eventpass_app.CrewPassWallet").objects,
            "event_pass_id",
            pots=Count("pk"),
            balance=Sum("balance"),
            received=Sum("received"),
        )
        reasons = dict(Entry._meta.get_field("reason").flatchoices)  # pyright: ignore[reportAttributeAccessIssue]
        for pass_id, event_pass in sorted(passes().items()):
            if not event_pass.currency_name and pass_id not in held and pass_id not in pots:
                continue
            name = event_pass.currency_name or "pass currency"
            where = {"scope": event_pass.name, "subject_type": "pass", "subject_id": pass_id, "subject": name}
            mine, pot = held.get(pass_id, {}), pots.get(pass_id, {})
            add("currency", "wallets", mine.get("wallets", 0), **where)
            add("currency", "wallets_holding_some", mine.get("holding", 0), **where)
            add("currency", "held_by_players", mine.get("balance", 0), **where)
            add("currency", "earned_by_players", mine.get("earned", 0), note="Everything ever credited.", **where)
            add("currency", "crew_pots", pot.get("pots", 0), **where)
            add("currency", "held_by_crews", pot.get("balance", 0), **where)
            add("currency", "given_to_crews", pot.get("received", 0), **where)
            add(
                "currency",
                "in_circulation",
                mine.get("balance", 0) + pot.get("balance", 0),
                note="Held by players plus held in the crew pots.",
                **where,
            )
            spent = 0
            for side, wallet in (("players", "wallet"), ("crews", "crew_wallet")):
                moved = (
                    Entry.objects.filter(**{f"{wallet}__event_pass_id": pass_id})
                    .values("reason")
                    .annotate(
                        credited=Sum("amount", filter=Q(amount__gt=0)),
                        debited=Sum("amount", filter=Q(amount__lt=0)),
                        moves=Count("pk"),
                    )
                    .order_by("reason")
                )
                for found in moved:
                    reason = {**where, "subject_type": "ledger reason", "subject_id": None}
                    reason["subject"] = f"{reasons.get(found['reason'], found['reason'])} ({side})"
                    add("currency", "ledger_credited", found["credited"] or 0, **reason)
                    add("currency", "ledger_debited", -(found["debited"] or 0), **reason)
                    add("currency", "ledger_movements", found["moves"], **reason)
                    if found["reason"] in ("shop", "crew_spend"):
                        spent += -(found["debited"] or 0)
            add("currency", "spent", spent, note="Ledger: spent in the shop, by players and out of crew pots.", **where)

    def advent():
        Opening = model("advent_app.AdventOpening")
        for calendar in rows_of(model("advent_app.AdventCalendar")).order_by("pk"):
            where = {"scope": calendar.name}
            mine = Opening.objects.filter(calendar_id=calendar.pk)
            totals = mine.aggregate(
                doors=Count("pk"),
                players=Count("player_id", distinct=True),
                bought=Count("pk", filter=Q(paid__gt=0)),
                berries=Sum("paid"),
                surprises=Count("pk", filter=Q(surprise__isnull=False)),
            )
            calendar_subject = {"subject_type": "calendar", "subject_id": calendar.pk, "subject": calendar.name}
            add("advent", "doors_opened", totals["doors"], **where, **calendar_subject)
            add("advent", "players_who_opened_a_door", totals["players"], **where, **calendar_subject)
            add("advent", "doors_bought_open", totals["bought"], **where, **calendar_subject)
            add("advent", "berries_paid_to_catch_up", totals["berries"], **where, **calendar_subject)
            add("advent", "surprises_set_off", totals["surprises"], **where, **calendar_subject)
            every_door = (
                mine.values("player_id").annotate(n=Count("day", distinct=True)).filter(n__gte=calendar.door_count)
            )
            add("advent", "players_with_every_door", every_door.count(), **where, **calendar_subject)
            by_door = counts(mine, "day", n=Count("pk"), bought=Count("pk", filter=Q(paid__gt=0)))
            for day in range(1, calendar.door_count + 1):
                door = {"subject_type": "door", "subject_id": day, "subject": f"Door {day}"}
                door["day"] = calendar.starts_on + timedelta(days=day - 1)
                add("advent", "door_opened", by_door.get(day, {}).get("n", 0), **where, **door)
                add("advent", "door_bought_open", by_door.get(day, {}).get("bought", 0), **where, **door)
            by_date = counts(mine, "opened_at__date", n=Count("pk"))
            for opened_on, found in sorted(by_date.items(), key=lambda pair: str(pair[0])):
                add(
                    "advent",
                    "doors_opened_that_day",
                    found["n"],
                    subject_type="day",
                    subject=plain(opened_on),  # pyright: ignore[reportArgumentType]
                    day=opened_on,
                    note="Every door opened on that date (UTC), whichever door it was.",
                    **where,
                )
        given = counts(model("advent_app.AdventStreakGrant").objects, "streak_id", n=Count("pk"))
        Calendar = model("advent_app.AdventCalendar")
        for streak in rows_of(model("advent_app.AdventStreak")).order_by("calendar_id", "doors"):
            add(
                "advent",
                "streak_rewards_given",
                given.get(streak.pk, {}).get("n", 0),
                scope=name_of(Calendar, streak.calendar_id),
                subject_type="streak",
                subject_id=streak.pk,
                subject=f"{streak.doors} doors",
            )
        fired = counts(
            model("advent_app.AdventOpening").objects.filter(surprise__isnull=False), "surprise_id", n=Count("pk")
        )
        for surprise in rows_of(model("advent_app.AdventSurprise")).order_by("calendar_id", "pk"):
            add(
                "advent",
                "surprise_set_off",
                fired.get(surprise.pk, {}).get("n", 0),
                scope=name_of(Calendar, surprise.calendar_id),
                subject_type="surprise",
                subject_id=surprise.pk,
                subject=surprise.name,
            )

    def sleigh():
        Card = model("sleigh_app.SleighCard")
        for one in rows_of(model("sleigh_app.Sleigh")).order_by("pk"):
            where = {"scope": one.name}
            subject = {"subject_type": "sleigh", "subject_id": one.pk, "subject": one.name}
            mine = Card.objects.filter(sleigh_id=one.pk)
            totals = mine.aggregate(
                given=Count("pk"),
                givers=Count("given_by_id", distinct=True),
                points=Sum("points"),
                inside=Count("pk", filter=Q(released_at__isnull=True, claimed_by__isnull=True)),
                released=Count("pk", filter=Q(released_at__isnull=False)),
                claimed=Count("pk", filter=Q(claimed_by__isnull=False)),
            )
            add("sleigh", "treasures_given", totals["given"], **where, **subject)
            add("sleigh", "players_who_gave", totals["givers"], **where, **subject)
            add("sleigh", "points_scored", totals["points"], **where, **subject)
            add("sleigh", "treasures_still_inside", totals["inside"], **where, **subject)
            add("sleigh", "treasures_released", totals["released"], **where, **subject)
            add("sleigh", "treasures_caught_back", totals["claimed"], **where, **subject)
            by_crew = counts(mine, "crew_id", n=Count("pk"), points=Sum("points"))
            for crew_id, found in sorted(by_crew.items(), key=lambda pair: -pair[1]["n"]):
                crew = {"subject_type": "crew", "subject_id": crew_id, "subject": name_of(Crew, crew_id) or "No crew"}
                add("sleigh", "treasures_given_by_crew", found["n"], **where, **crew)
                add("sleigh", "points_scored_by_crew", found["points"], **where, **crew)
            by_date = counts(mine, "given_at__date", n=Count("pk"))
            for given_on, found in sorted(by_date.items(), key=lambda pair: str(pair[0])):
                add("sleigh", "treasures_given_that_day", found["n"], subject_type="day", day=given_on, **where)

    def santa():
        Entry, Wish, Gift = (model(f"santa_app.{name}") for name in ("SantaEntry", "SantaWish", "SantaGift"))
        kinds = dict(Gift._meta.get_field("kind").flatchoices)  # pyright: ignore[reportAttributeAccessIssue]
        for one in rows_of(model("santa_app.SecretSanta")).order_by("pk"):
            where = {"scope": one.name, "subject_type": "santa", "subject_id": one.pk, "subject": one.name}
            entries = Entry.objects.filter(santa_id=one.pk)
            add("santa", "players_signed_up", entries.count(), **where)
            add("santa", "players_drawn", entries.filter(gives_to__isnull=False).count(), **where)
            wishes = Wish.objects.filter(entry__santa_id=one.pk)
            add("santa", "wishlists_written", wishes.values("entry_id").distinct().count(), **where)
            add("santa", "wishes", wishes.count(), **where)
            gifts = Gift.objects.filter(santa_id=one.pk)
            add("santa", "parcels_wrapped", gifts.count(), **where)
            add("santa", "parcels_opened", gifts.filter(opened_at__isnull=False).count(), **where)
            add("santa", "parcels_not_opened", gifts.filter(opened_at__isnull=True).count(), **where)
            for kind, found in sorted(counts(gifts, "kind", n=Count("pk")).items()):
                kind_subject = {**where, "subject_type": "kind of parcel", "subject_id": None}
                add(
                    "santa", "parcels_wrapped_by_kind", found["n"], **{**kind_subject, "subject": kinds.get(kind, kind)}
                )

    def war():
        Entry, Rule = model("crew_app.CrewWarEntry"), model("crew_app.CrewWarRule")
        sources = dict(Rule._meta.get_field("source").flatchoices)  # pyright: ignore[reportAttributeAccessIssue]
        payouts = counts(model("crew_app.CrewWarPayout").objects, "reward_id", n=Count("pk"))
        rungs = defaultdict(list)
        for rung in rows_of(model("crew_app.CrewWarReward")).order_by("scope", "threshold"):
            rungs[rung.war_id].append(rung)
        for war_id, one in sorted(wars().items()):
            where = {"scope": one.name}
            mine = Entry.objects.filter(war_id=war_id)
            totals = mine.aggregate(
                points=Sum("points"),
                deeds=Count("pk"),
                players=Count("player_id", distinct=True),
                crews=Count("crew_id", distinct=True),
            )
            subject = {"subject_type": "war", "subject_id": war_id, "subject": one.name}
            add("war", "points_scored", totals["points"], **where, **subject)
            add("war", "deeds_scored", totals["deeds"], **where, **subject)
            add("war", "players_who_scored", totals["players"], **where, **subject)
            add("war", "crews_that_scored", totals["crews"], **where, **subject)
            by_crew = counts(mine, "crew_id", points=Sum("points"), deeds=Count("pk"))
            for crew_id, found in sorted(by_crew.items(), key=lambda pair: -pair[1]["points"]):
                crew = {"subject_type": "crew", "subject_id": crew_id, "subject": name_of(Crew, crew_id)}
                add("war", "points_by_crew", found["points"], **where, **crew)
                add("war", "deeds_by_crew", found["deeds"], **where, **crew)
            by_source = counts(mine, "source", points=Sum("points"), deeds=Count("pk"))
            for source, found in sorted(by_source.items(), key=lambda pair: -pair[1]["points"]):
                deed = {"subject_type": "source", "subject": sources.get(source, source)}
                add("war", "points_by_source", found["points"], **where, **deed)
                add("war", "deeds_by_source", found["deeds"], **where, **deed)
            by_date = counts(mine, "created_at__date", points=Sum("points"))
            for scored_on, found in sorted(by_date.items(), key=lambda pair: str(pair[0])):
                add("war", "points_scored_that_day", found["points"], subject_type="day", day=scored_on, **where)
            for rung in rungs.get(war_id, []):
                add(
                    "war",
                    "reward_paid",
                    payouts.get(rung.pk, {}).get("n", 0),
                    subject_type=f"{rung.scope} reward",
                    subject_id=rung.pk,
                    subject=rung.name,
                    **where,
                )

    def shop():
        Item = model("merchant_app.MerchantItem")
        bought = counts(
            model("merchant_app.MerchantPurchase").objects,
            "item_id",
            sold=Sum("count"),
            buyers=Count("player_id", distinct=True),
        )
        for item in rows_of(Item).order_by("event_pass_id", "pk"):
            if item.pk not in bought:
                continue
            where = {"scope": name_of(Pass, item.event_pass_id) or "Merchant"}
            subject = {"subject_type": "shop item", "subject_id": item.pk, "subject": item.name}
            sold = bought[item.pk]["sold"]
            add("shop", "times_bought", sold, **where, **subject)
            add("shop", "players_who_bought", bought[item.pk]["buyers"], **where, **subject)
            if item.price_currency:
                add(
                    "shop",
                    "pass_currency_at_list_price",
                    sold * item.price_currency,
                    note="Purchases times today's price: the ledger in `currency` is the real figure.",
                    **where,
                    **subject,
                )
        runs = counts(model("eventshop_app.ActiveBoost").objects, "boost_id", n=Count("pk"))
        for boost in rows_of(model("eventshop_app.Boost")).order_by("name"):
            add(
                "shop",
                "boost_started",
                runs.get(boost.pk, {}).get("n", 0),
                subject_type="boost",
                subject_id=boost.pk,
                subject=boost.name,
            )

    def hunt_and_posters():
        Bounty = model("bd_models.Bounty")
        totals = Bounty.objects.aggregate(
            posters=Count("pk"), claimed=Count("pk", filter=Q(claimed_at__isnull=False)), berries=Sum("reward")
        )
        paid = Bounty.objects.filter(claimed_at__isnull=False).aggregate(berries=Sum("reward"))
        add("posters", "posters", totals["posters"])
        add("posters", "posters_claimed", totals["claimed"])
        add("posters", "berries_on_offer", totals["berries"])
        add("posters", "berries_paid", paid["berries"])
        Stone = model("hunt_app.Poneglyph")
        stones = {stone.pk: stone for stone in rows_of(Stone)}
        hunts = {one.pk: one for one in rows_of(model("hunt_app.Hunt"))}
        claims = counts(
            model("hunt_app.PoneglyphClaim").objects,
            "poneglyph_id",
            n=Count("pk"),
            crews=Count("crew_id", distinct=True),
        )
        for stone_id, stone in sorted(stones.items(), key=lambda pair: (pair[1].hunt_id, pair[1].position, pair[0])):
            where = {"scope": getattr(hunts.get(stone.hunt_id), "name", "")}
            subject = {"subject_type": "stone", "subject_id": stone_id, "subject": stone.name}
            add("hunt", "stone_claimed", claims.get(stone_id, {}).get("n", 0), **where, **subject)
        finished = counts(
            model("hunt_app.HuntCompletion").objects, "hunt_id", n=Count("pk"), crews=Count("crew_id", distinct=True)
        )
        for hunt_id, one in sorted(hunts.items()):
            where = {"scope": one.name, "subject_type": "hunt", "subject_id": hunt_id, "subject": one.name}
            add("hunt", "times_finished", finished.get(hunt_id, {}).get("n", 0), **where)
            add("hunt", "crews_that_finished", finished.get(hunt_id, {}).get("crews", 0), **where)
        by_crew = (
            model("hunt_app.PoneglyphClaim")
            .objects.filter(crew__isnull=False)
            .values("poneglyph__hunt_id", "crew_id")
            .annotate(n=Count("pk"))
            .order_by("poneglyph__hunt_id", "crew_id")
        )
        for found in by_crew:
            add(
                "hunt",
                "stones_claimed_by_crew",
                found["n"],
                scope=getattr(hunts.get(found["poneglyph__hunt_id"]), "name", ""),
                subject_type="crew",
                subject_id=found["crew_id"],
                subject=name_of(Crew, found["crew_id"]),
            )

    for one in (pass_players, pass_tiers, pass_quests, currency, advent, sleigh, santa, war, shop, hunt_and_posters):
        block(one)
    return out


# ── running it ───────────────────────────────────────────────────────────────────────────────────────────


def migrations() -> dict:
    """The latest migration applied for each app of the event, read from Django's own table."""
    from django.db.migrations.recorder import MigrationRecorder

    latest: dict = {}
    applied = MigrationRecorder.Migration.objects.filter(app__in=APPS).order_by("applied", "pk")
    for app, name, when in applied.values_list("app", "name", "applied"):
        latest[app] = {"latest": name, "applied_at": plain(when), "count": latest.get(app, {}).get("count", 0) + 1}
    return latest


# a custom emoji carries an id of its own, which is nobody's: it is kept. A mention, or any other number long
# enough to be a Discord id, is not.
DISCORD_IDS = re.compile(r"(<a?:\w+:\d+>)|<(@&|@!?|#)\d{15,}>|(?<!\d)\d{17,20}(?!\d)")
MENTIONS = {"@": "<@player>", "@!": "<@player>", "@&": "<@role>", "#": "<#channel>"}


def scrub(text: str) -> tuple:
    """
    A text with the Discord ids taken out of it, and how many there were.

    The columns are already chosen so that none of them holds one. The texts are another matter: the goal the
    app generates for a quest asking to trade with one given player mentions that player, and nothing stops a
    note or a description written in the panel from naming somebody.
    """
    removed = 0

    def swap(match):
        nonlocal removed
        if match.group(1):
            return match.group(1)
        removed += 1
        return MENTIONS.get(match.group(2), "<id removed>")

    return DISCORD_IDS.sub(swap, text), removed


def uniform(name: str, rows: list) -> tuple:
    """
    Give every row of a table the same keys, in the order they were first seen, so it is a sheet, and take
    the Discord ids out of its texts on the way.
    """
    columns: list = []
    seen = set()
    for row in rows:
        for key in row:
            if key not in seen:
                seen.add(key)
                columns.append(key)
    removed: dict = defaultdict(int)
    out = []
    for row in rows:
        clean = {}
        for key in columns:
            value = row.get(key)
            if isinstance(value, str) and value:
                value, found = scrub(value)
                if found:
                    removed[key] += found
            clean[key] = value
        out.append(clean)
    for key, found in removed.items():
        warn(f"{name}.{key}: {found} Discord id(s) or mention(s) were written in the text and have been removed.")
    return out, columns


def show(setting: str) -> str:
    with connection.cursor() as cursor:
        cursor.execute(f"SHOW {setting}")
        return str(cursor.fetchone()[0])  # pyright: ignore[reportOptionalSubscript]


def export() -> dict:
    document: dict = {"meta": {}}
    row_counts, columns = {}, {}
    for name, function in TABLES.items():
        try:
            # a savepoint per table: one that fails is undone on its own and the next one starts clean
            with transaction.atomic():
                rows, columns[name] = uniform(name, function())
        except Exception as error:
            rows, columns[name] = [], []
            ERRORS[name] = f"{type(error).__name__}: {error}"
            say(f"  ! {name} failed and is exported empty: {ERRORS[name]}")
        document[name] = rows
        row_counts[name] = len(rows)
        say(f"  {name}: {len(rows)} rows")
    version = attempt(lambda: __import__("ballsdex").__version__, "")
    document["meta"] = {
        "exported_at": plain(NOW),
        "bot_version": version or "",
        "django_version": __import__("django").get_version(),
        "berries_name": BERRIES,
        "site": SITE,
        # asked from the database itself once everything is read: "on" is PostgreSQL saying it would have
        # refused a write
        "transaction_read_only": attempt(lambda: show("transaction_read_only"), ""),
        "transaction_isolation": attempt(lambda: show("transaction_isolation"), ""),
        "privacy": "No Discord id, no player id, no username. What players did is only ever given as totals.",
        "migrations": attempt(migrations, {}) or {},
        "tables": list(TABLES),
        "row_counts": row_counts,
        "columns": columns,
        "warnings": WARNINGS,
        "errors": ERRORS,
    }
    return document


def read_only_export() -> dict:
    """
    Run the export in one transaction PostgreSQL keeps read-only, so that nothing here could write even by
    mistake, and every table is read from the same instant.
    """
    nested = connection.in_atomic_block
    with transaction.atomic():
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                if nested:
                    # already inside somebody's transaction (a test): its isolation level is settled, but
                    # this block of it can still be closed to writes. PostgreSQL lifts that when the block ends
                    cursor.execute("SET LOCAL transaction_read_only = on")
                else:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        return export()


def write_out(document: dict) -> None:
    """The document between its two markers, as UTF-8 bytes whatever the locale of the container says."""
    body = json.dumps(document, ensure_ascii=False, default=str)
    text = f"\n{BEGIN_MARKER}\n{body}\n{END_MARKER}\n"
    sys.stdout.flush()
    raw = getattr(sys.stdout, "buffer", None)
    if raw is not None:
        raw.write(text.encode("utf-8"))
        raw.flush()
    else:
        sys.stdout.write(text)
        sys.stdout.flush()


def site_settings() -> tuple:
    """The name of the berries and the address of the panel, from the settings row. Neither is needed."""
    try:
        from settings.models import settings as panel

        return str(panel.currency_plural or "berries"), str(panel.site_base_url or "")
    except Exception as error:
        warn(f"The settings could not be read ({type(error).__name__}: {error}): berries are called 'berries'.")
        return "berries", ""


say("Event overview: reading, writing nothing.")
BERRIES, SITE = site_settings()
DOCUMENT = read_only_export()
write_out(DOCUMENT)
say(
    f"Done: {len(TABLES)} tables, {sum(DOCUMENT['meta']['row_counts'].values())} rows, "
    f"{len(WARNINGS)} warnings, {len(ERRORS)} errors."
)
