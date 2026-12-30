"""
The figures on the panel's home page.

Everything here is read-only and computed from tables the bot already fills. Each block is
built on its own and a block that fails (an optional package that is not installed, a table
that is not migrated yet) is logged and left out, so the home page always loads.

The result is cached for a few minutes: several of these are aggregates over the whole
card table, and staff open the home page far more often than the numbers move.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from typing import Any
from urllib.parse import urlencode

from django.apps import apps
from django.contrib.admin.models import LogEntry
from django.core.cache import cache
from django.db.models import Count, Max, Min, Q, Sum
from django.db.models.functions import TruncDate
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from .birthdays import BIRTHDAY_SPECIAL_NAME, names_on, treasures_of

log = logging.getLogger(__name__)

CACHE_KEY = "opdex:dashboard:v2"
CACHE_SECONDS = 300
CHART_DAYS = 14
SOON = timedelta(hours=48)  # an event ending or starting within this is worth a heads-up
LOOKAHEAD = timedelta(days=14)  # how far ahead "coming up" looks


# ---------------------------------------------------------------- formatting


def compact(value: int | float | None) -> str:
    """1234567 -> "1.23M". Short enough for a headline figure; the exact value goes in a title."""
    n = float(value or 0)
    sign = "-" if n < 0 else ""
    n = abs(n)
    for limit, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "k")):
        if n >= limit:
            scaled = n / limit
            digits = 2 if scaled < 10 else 1 if scaled < 100 else 0
            return f"{sign}{scaled:.{digits}f}".rstrip("0").rstrip(".") + suffix
    return f"{sign}{n:.0f}"


def exact(value: int | float | None) -> str:
    return f"{int(value or 0):,}"


def signed(value: int | float | None) -> str:
    n = int(value or 0)
    return f"+{compact(n)}" if n > 0 else compact(n)


def duration(delta: timedelta) -> str:
    """A span in its two largest units: "3 d 4 h", "5 h 12 min", "8 min"."""
    seconds = max(int(abs(delta.total_seconds())), 0)
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return f"{days} d {hours} h" if hours and days < 10 else f"{days} d"
    if hours:
        return f"{hours} h {minutes} min" if minutes else f"{hours} h"
    return f"{max(minutes, 1)} min"


def change(current: int | float, previous: int | float) -> dict[str, Any] | None:
    """How `current` compares with the same span just before it, or None when there is no baseline."""
    if not previous:
        return None
    pct = (current - previous) / previous * 100
    return {
        "direction": "up" if pct > 0.5 else "down" if pct < -0.5 else "flat",
        "label": f"{pct:+.0f}%" if abs(pct) < 1000 else ("+999%" if pct > 0 else "-999%"),
    }


def admin_url(name: str, *args: Any, query: str = "") -> str:
    try:
        return reverse(f"admin:{name}", args=args) + query
    except NoReverseMatch:
        return ""


def model(label: str) -> Any | None:
    """The model class, or None when its app is not installed on this bot."""
    try:
        return apps.get_model(label)
    except LookupError:
        return None


# ---------------------------------------------------------------- blocks


def birthdays(now: datetime) -> dict[str, Any]:
    """
    Whose birthday it was yesterday, is today and will be tomorrow (UTC days), with what it takes to mark it:
    for each treasure of the character, a link that opens a new bounty and one that opens a new frame, both
    already filled in with the treasure, the day and the Birthday special.
    """
    Ball = model("bd_models.Ball")
    if Ball is None:
        return {}
    Special = model("bd_models.Special")
    Bounty = model("bd_models.Bounty")
    special = Special.objects.filter(name__iexact=BIRTHDAY_SPECIAL_NAME).order_by("pk").first() if Special else None
    bounty_add = admin_url("bd_models_bounty_add") if Bounty is not None else ""
    frame_add = admin_url("frames_frameball_add")
    treasures = list(Ball.objects.values_list("pk", "country", "short_name"))
    today = timezone.localtime(now).date()

    days = []
    for label, offset in (("Yesterday", -1), ("Today", 0), ("Tomorrow", 1)):
        day = today + timedelta(days=offset)
        opens = datetime.combine(day, time.min, tzinfo=timezone.get_current_timezone())
        closes = opens + timedelta(days=1)
        people = [(name, treasures_of(name, treasures)) for name in names_on(day)]
        ids = [pk for _, found in people for pk, _ in found]

        # what is already in place for that day, so two members of staff do not both set it up
        bounty_set: dict[int, int] = {}
        if Bounty is not None and ids:
            running = Bounty.objects.filter(ball_id__in=ids, starts_at__lt=closes, ends_at__gt=opens)
            bounty_set = dict(running.order_by("-pk").values_list("ball_id", "pk"))
        framed = set()
        if frame_add and ids:
            for pk, capacity in Ball.objects.filter(pk__in=ids).values_list("pk", "capacity_logic"):
                # a dated frame is stored under its first day, written MM-DD-YYYY
                if isinstance(capacity, dict) and any(
                    key.startswith(f"{day:%m-%d-%Y}") and isinstance(entry, dict) for key, entry in capacity.items()
                ):
                    framed.add(pk)

        def row(pk: int | None, name: str) -> dict[str, Any]:
            bounty = {"starts_at": opens.isoformat(), "ends_at": closes.isoformat()}
            frame = {"date_from": day.isoformat()}
            if pk is not None:
                bounty["ball"] = frame["ball"] = str(pk)
            if special is not None:
                bounty["special"] = frame["gives_special"] = str(special.pk)
            return {
                "name": name,
                "missing": pk is None,
                "bounty_url": f"{bounty_add}?{urlencode(bounty)}" if bounty_add else "",
                "bounty_set_url": admin_url("bd_models_bounty_change", bounty_set[pk]) if pk in bounty_set else "",
                "frame_url": f"{frame_add}?{urlencode(frame)}" if frame_add else "",
                "frame_set_url": admin_url("frames_frameball_change", pk) if pk in framed else "",
            }

        days.append(
            {
                "label": label,
                "date": day,
                "today": offset == 0,
                "people": [
                    {"name": name, "rows": [row(pk, country) for pk, country in found] or [row(None, "")]}
                    for name, found in people
                ],
            }
        )
    return {
        "days": days,
        "any": any(day["people"] for day in days),
        "special": special.name if special is not None else "",
        "special_wanted": BIRTHDAY_SPECIAL_NAME,
    }


def activity(now: datetime) -> dict[str, Any]:
    BallInstance = apps.get_model("bd_models", "BallInstance")
    Player = apps.get_model("bd_models", "Player")
    GuildConfig = apps.get_model("bd_models", "GuildConfig")
    # deleted cards still count as catches: the catch happened
    cards = BallInstance.all_objects if hasattr(BallInstance, "all_objects") else BallInstance.objects  # pyright: ignore[reportAttributeAccessIssue]
    caught = cards.filter(spawned_time__isnull=False)

    today = now.date()
    first_day = today - timedelta(days=CHART_DAYS - 1)
    chart_start = datetime.combine(first_day, time.min, tzinfo=now.tzinfo)
    per_day = dict(
        caught.filter(catch_date__gte=chart_start, catch_date__lte=now)
        .annotate(day=TruncDate("catch_date"))
        .values_list("day")
        .annotate(n=Count("id"))
    )
    counts = [per_day.get(first_day + timedelta(days=i), 0) for i in range(CHART_DAYS)]
    peak = max(counts) or 1
    # round the scale up to a tidy number so the gridlines read as round figures
    magnitude = 10 ** max(len(str(peak)) - 1, 0)
    scale = next(m * magnitude for m in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10) if m * magnitude >= peak)
    days = []
    for i, n in enumerate(counts):
        day: date = first_day + timedelta(days=i)
        days.append(
            {
                "date": day,
                "count": n,
                "count_exact": exact(n),
                "height": round(n / scale * 100, 2),
                "today": day == today,
                "weekend": day.weekday() >= 5,
                # label the first bar, each Monday and today: enough to place every other bar
                "tick": i == 0 or day.weekday() == 0 or day == today,
            }
        )

    day_ago, week_ago, two_weeks_ago = now - timedelta(days=1), now - timedelta(days=7), now - timedelta(days=14)
    window = caught.filter(catch_date__lte=now)
    stats = window.aggregate(
        catches_24h=Count("id", filter=Q(catch_date__gte=day_ago)),
        catches_7d=Count("id", filter=Q(catch_date__gte=week_ago)),
        catches_prev_7d=Count("id", filter=Q(catch_date__gte=two_weeks_ago, catch_date__lt=week_ago)),
        players_24h=Count("player_id", distinct=True, filter=Q(catch_date__gte=day_ago)),
        players_7d=Count("player_id", distinct=True, filter=Q(catch_date__gte=week_ago)),
        players_prev_7d=Count(
            "player_id", distinct=True, filter=Q(catch_date__gte=two_weeks_ago, catch_date__lt=week_ago)
        ),
        servers_7d=Count("server_id", distinct=True, filter=Q(catch_date__gte=week_ago)),
        servers_prev_7d=Count(
            "server_id", distinct=True, filter=Q(catch_date__gte=two_weeks_ago, catch_date__lt=week_ago)
        ),
    )
    # players have no sign-up date, so a new player is one whose first card is recent
    firsts = cards.values("player_id").annotate(first=Min("catch_date"))
    new_7d = firsts.filter(first__gte=week_ago, first__lte=now).count()
    new_prev_7d = firsts.filter(first__gte=two_weeks_ago, first__lt=week_ago).count()

    return {
        "days": days,
        "scale": [{"label": compact(scale), "at": 100}, {"label": compact(scale / 2), "at": 50}],
        "catches_today": exact(counts[-1]),
        "total_14d": exact(sum(counts)),
        "average": exact(round(sum(counts[:-1]) / max(len(counts) - 1, 1))),
        "tiles": [
            {
                "label": "Players catching, last 24 h",
                "value": exact(stats["players_24h"]),
                "note": f"{exact(stats['catches_24h'])} catches",
            },
            {
                "label": "Players catching, last 7 days",
                "value": exact(stats["players_7d"]),
                "change": change(stats["players_7d"], stats["players_prev_7d"]),
                "note": f"of {exact(Player.objects.count())} registered",
            },
            {
                "label": "New players, last 7 days",
                "value": exact(new_7d),
                "change": change(new_7d, new_prev_7d),
                "note": "first treasure obtained",
            },
            {
                "label": "Servers with a catch, last 7 days",
                "value": exact(stats["servers_7d"]),
                "change": change(stats["servers_7d"], stats["servers_prev_7d"]),
                "note": f"of {exact(GuildConfig.objects.filter(enabled=True).count())} with spawns on",
            },
        ],
        "catches_7d": stats["catches_7d"],
        "catches_change": change(stats["catches_7d"], stats["catches_prev_7d"]),
    }


# Reasons where berries only move between players or in and out of escrow: they net to zero
# across the economy, so they say nothing about where berries are created or destroyed.
TRANSFER_REASONS = {
    "give_sent",
    "give_received",
    "trade",
    "auction_bid_hold",
    "auction_bid_refund",
    "auction_sale_payout",
    "featured_bid_hold",
    "featured_bid_refund",
    "featured_payout",
    "battle_wager_hold",
    "battle_wager_refund",
    "battle_payout",
}


def economy(now: datetime) -> dict[str, Any]:
    Player = apps.get_model("bd_models", "Player")
    Trade = apps.get_model("bd_models", "Trade")
    week_ago, two_weeks_ago = now - timedelta(days=7), now - timedelta(days=14)

    supply = Player.objects.aggregate(total=Sum("money"), holders=Count("id", filter=Q(money__gt=0)))
    total = int(supply["total"] or 0)
    richest = []
    for player in Player.objects.filter(money__gt=0).order_by("-money")[:5]:
        richest.append(
            {
                "discord_id": player.discord_id,  # pyright: ignore[reportAttributeAccessIssue]
                "url": admin_url("bd_models_player_change", player.pk),
                "money": compact(player.money),  # pyright: ignore[reportAttributeAccessIssue]
                "money_exact": exact(player.money),  # pyright: ignore[reportAttributeAccessIssue]
                "share": round(player.money / total * 100, 1) if total else 0,  # pyright: ignore[reportAttributeAccessIssue]
            }
        )
    top_share = round(sum(r["share"] for r in richest), 1)

    out: dict[str, Any] = {
        "supply": compact(total),
        "supply_exact": exact(total),
        "holders": exact(supply["holders"]),
        "richest": richest,
        "top_share": top_share,
        "ledger_url": admin_url("currency_app_berrytransaction_changelist"),
    }

    Ledger = model("currency_app.BerryTransaction")
    if Ledger is not None:
        week = Ledger.objects.filter(created_at__gte=week_ago, created_at__lte=now)
        labels = dict(Ledger.Reason.choices)
        created: list[dict[str, Any]] = []
        destroyed: list[dict[str, Any]] = []
        for row in week.values("reason").annotate(net=Sum("amount"), n=Count("id")):
            if row["reason"] in TRANSFER_REASONS or not row["net"]:
                continue
            entry = {
                "reason": labels.get(row["reason"], row["reason"]),
                "amount": abs(int(row["net"])),
                "count": exact(row["n"]),
                "url": admin_url("currency_app_berrytransaction_changelist", query=f"?reason__exact={row['reason']}"),
            }
            (created if row["net"] > 0 else destroyed).append(entry)
        biggest = max([e["amount"] for e in created + destroyed] or [1])
        for entries in (created, destroyed):
            entries.sort(key=lambda e: -e["amount"])
            for entry in entries:
                entry["width"] = max(round(entry["amount"] / biggest * 100, 1), 1)
                entry["amount_exact"] = exact(entry["amount"])
                entry["amount"] = compact(entry["amount"])
        minted = sum(int(e["amount_exact"].replace(",", "")) for e in created)
        burned = sum(int(e["amount_exact"].replace(",", "")) for e in destroyed)
        out["flows"] = {
            "created": created[:6],
            "destroyed": destroyed[:6],
            "minted": compact(minted),
            "burned": compact(burned),
            "net": signed(minted - burned),
            "net_exact": f"{minted - burned:+,}",
            "net_direction": "up" if minted > burned else "down" if burned > minted else "flat",
            "movements": exact(week.count()),
            "unexplained": week.filter(reason="unknown").count(),
            "unexplained_url": admin_url("currency_app_berrytransaction_changelist", query="?reason__exact=unknown"),
        }

    trades = Trade.objects.aggregate(
        week=Count("id", filter=Q(date__gte=week_ago, date__lte=now)),
        previous=Count("id", filter=Q(date__gte=two_weeks_ago, date__lt=week_ago)),
    )
    market = [
        {
            "label": "Trades, last 7 days",
            "value": exact(trades["week"]),
            "change": change(trades["week"], trades["previous"]),
            "url": admin_url("bd_models_trade_changelist"),
        }
    ]
    Listing = model("auction_house_app.AuctionListing")
    if Listing is not None:
        listings = Listing.objects.aggregate(
            active=Count("id", filter=Q(status="active", expires_at__gt=now)),
            sold=Count("id", filter=Q(status="sold", created_at__gte=week_ago)),
        )
        market.append(
            {
                "label": "Auction listings open now",
                "value": exact(listings["active"]),
                "note": f"{exact(listings['sold'])} sold in the last 7 days",
                "url": admin_url("auction_house_app_auctionlisting_changelist"),
            }
        )
    Sale = model("auction_house_app.DirectSaleRecord")
    if Sale is not None:
        sales = Sale.objects.filter(sold_at__gte=week_ago, sold_at__lte=now).aggregate(n=Count("id"), paid=Sum("price"))
        market.append(
            {
                "label": "Sold to Buggy, last 7 days",
                "value": exact(sales["n"]),
                "note": f"{compact(sales['paid'])} berries paid out",
                "url": admin_url("auction_house_app_directsalerecord_changelist"),
            }
        )
    out["market"] = market
    return out


def _window(now: datetime, starts: datetime | None, ends: datetime | None) -> dict[str, Any] | None:
    """Where `now` sits in an event's run, or None when the event is over or too far off to matter."""
    if ends is not None and ends <= now:
        return None
    if starts is not None and starts > now:
        if starts - now > LOOKAHEAD:
            return None
        return {
            "state": "upcoming",
            "when": f"Starts in {duration(starts - now)}",
            "soon": starts - now <= SOON,
            "progress": 0,
            "sort": starts,
            "ends": ends,
        }
    progress = 0
    if starts is not None and ends is not None and ends > starts:
        progress = round((now - starts) / (ends - starts) * 100, 1)
    return {
        "state": "live",
        "when": f"Ends in {duration(ends - now)}" if ends is not None else "No end date",
        "soon": ends is not None and ends - now <= SOON,
        "progress": progress,
        "sort": ends or now + timedelta(days=3650),
        "ends": ends,
    }


def events(now: datetime) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []

    def add(kind: str, name: str, url: str, starts: Any, ends: Any, detail: str = "", warning: str = "") -> None:
        window = _window(now, starts, ends)
        if window is not None:
            rows.append({"kind": kind, "name": name, "url": url, "detail": detail, "warning": warning} | window)

    def each(label: str, build: Callable[[Any], None]) -> None:
        Model = model(label)
        if Model is None:
            return
        try:
            build(Model)
        except Exception:
            log.exception("Dashboard: could not read %s", label)

    def passes(EventPass: Any) -> None:
        for p in EventPass.objects.exclude(status="archived").annotate(joined=Count("players")):
            draft = p.status == "draft"
            add(
                "Event pass",
                p.name,
                admin_url("eventpass_app_eventpass_change", p.pk),
                p.starts_at,
                p.ends_at,
                "Draft, hidden from players" if draft else f"{exact(p.joined)} players joined",
                "Still a draft" if draft and p.starts_at - now <= SOON else "",
            )

    def wars(CrewWar: Any) -> None:
        for war in CrewWar.objects.filter(enabled=True, finished_at__isnull=True):
            leader = war.entries.values("crew__name").annotate(points=Sum("points")).order_by("-points").first()
            detail = (
                f"{leader['crew__name']} leads with {exact(leader['points'])} points" if leader else "No points yet"
            )
            add("Crew war", war.name, admin_url("crew_app_crewwar_change", war.pk), war.starts_at, war.ends_at, detail)

    def hunts(Hunt: Any) -> None:
        for hunt in Hunt.objects.filter(enabled=True).annotate(done=Count("completions")):
            add(
                "Treasure hunt",
                hunt.name,
                admin_url("hunt_app_hunt_change", hunt.pk),
                hunt.starts_at,
                hunt.ends_at,
                f"Finished {exact(hunt.done)} time{'' if hunt.done == 1 else 's'}",
            )

    def advent(AdventCalendar: Any) -> None:
        for cal in AdventCalendar.objects.filter(enabled=True):
            starts = datetime.combine(cal.starts_on, time.min, tzinfo=now.tzinfo)
            ends = starts + timedelta(days=cal.door_count)
            day = (now.date() - cal.starts_on).days + 1
            detail = ""
            if 1 <= day <= cal.door_count:
                opened = cal.openings.filter(day=day).count()
                detail = f"Door {day} of {cal.door_count}, opened by {exact(opened)} players"
            add(
                "Advent calendar", cal.name, admin_url("advent_app_adventcalendar_change", cal.pk), starts, ends, detail
            )

    def sleighs(Sleigh: Any) -> None:
        for sleigh in Sleigh.objects.filter(enabled=True):
            add(
                "Gift box",
                sleigh.name,
                admin_url("sleigh_app_sleigh_change", sleigh.pk),
                sleigh.opens_at,
                sleigh.closes_at,
            )

    def santas(SecretSanta: Any) -> None:
        for santa in SecretSanta.objects.filter(enabled=True):
            if now < santa.signup_closes_at:
                detail = f"Sign-ups close in {duration(santa.signup_closes_at - now)}"
            elif now < santa.opens_at:
                detail = f"Parcels open in {duration(santa.opens_at - now)}"
            else:
                detail = "Parcels can be opened"
            add(
                "Secret Santa",
                santa.name,
                admin_url("santa_app_secretsanta_change", santa.pk),
                santa.signup_opens_at,
                santa.closes_at,
                detail,
            )

    def bounties(Bounty: Any) -> None:
        for bounty in Bounty.objects.filter(claimed_at__isnull=True).select_related("ball"):
            add(
                "Bounty",
                str(bounty.ball),
                admin_url("bd_models_bounty_change", bounty.pk),
                bounty.starts_at,
                bounty.ends_at,
                f"{compact(bounty.reward)} berries, unclaimed",
            )

    def bosses(BossSchedule: Any) -> None:
        for boss in BossSchedule.objects.filter(enabled=True, started_at__isnull=True):
            # a boss has a start, not a run: it stays listed until the bot has opened the fight
            add(
                "Boss",
                boss.name or str(boss.ball),
                admin_url("boss_bossschedule_change", boss.pk),
                boss.starts_at,
                boss.starts_at + timedelta(hours=1),
                f"{compact(boss.hp)} HP",
            )

    each("eventpass_app.EventPass", passes)
    each("crew_app.CrewWar", wars)
    each("hunt_app.Hunt", hunts)
    each("advent_app.AdventCalendar", advent)
    each("sleigh_app.Sleigh", sleighs)
    each("santa_app.SecretSanta", santas)
    each("bd_models.Bounty", bounties)
    each("boss.BossSchedule", bosses)

    live = sorted((r for r in rows if r["state"] == "live"), key=lambda r: r["sort"])
    upcoming = sorted((r for r in rows if r["state"] == "upcoming"), key=lambda r: r["sort"])
    return {"live": live, "upcoming": upcoming}


def moderation(now: datetime) -> dict[str, Any]:
    week_ago = now - timedelta(days=7)
    out: dict[str, Any] = {}

    History = model("bd_models.BlacklistHistory")
    Blacklisted = model("bd_models.BlacklistedID")
    if History is not None and Blacklisted is not None:
        out["blacklisted"] = exact(Blacklisted.objects.count())
        out["blacklist_7d"] = History.objects.filter(date__gte=week_ago, date__lte=now, action_type="blacklist").count()
        out["blacklist_log"] = [
            {
                "discord_id": entry.discord_id,
                "action": "Removed from blacklist" if "un" in entry.action_type else "Blacklisted",
                "lifted": "un" in entry.action_type,
                "target": "server" if entry.id_type == "guild" else "player",
                "reason": (entry.reason or "").strip() or "No reason given",
                "ago": duration(now - entry.date),
            }
            for entry in History.objects.filter(date__lte=now).order_by("-date")[:5]
        ]

    Deletion = model("bd_models.PlayerDataDeletion")
    if Deletion is not None:
        month_ago = now - timedelta(days=30)
        recent = Deletion.objects.filter(deleted_at__gte=month_ago, deleted_at__lte=now)
        out["deletions_7d"] = recent.filter(deleted_at__gte=week_ago).count()
        # deleting your data wipes your cooldowns, so doing it repeatedly is worth a look
        out["repeat_deleters"] = (
            recent.values("discord_id").annotate(n=Count("id"), last=Max("deleted_at")).filter(n__gt=1).count()
        )

    Ledger = model("currency_app.BerryTransaction")
    if Ledger is not None:
        out["gifts"] = [
            {
                "discord_id": gift.player.discord_id,
                "url": admin_url("bd_models_player_change", gift.player_id),
                "amount": compact(-gift.amount),
                "amount_exact": exact(-gift.amount),
                "description": gift.description,
                "ago": duration(now - gift.created_at),
            }
            for gift in Ledger.objects.filter(reason="give_sent", created_at__gte=week_ago, created_at__lte=now)
            .select_related("player")
            .order_by("amount")[:5]
        ]
        out["gifts_url"] = admin_url("currency_app_berrytransaction_changelist", query="?reason__exact=give_sent")
    return out


def staff_log(now: datetime) -> list[dict[str, Any]]:
    verbs = {1: "added", 2: "changed", 3: "deleted"}
    rows = []
    entries = LogEntry.objects.filter(action_time__lte=now).select_related("user", "content_type")
    for entry in entries.order_by("-action_time")[:8]:
        rows.append(
            {
                "user": entry.user.get_username(),  # pyright: ignore[reportAttributeAccessIssue]
                "verb": verbs.get(entry.action_flag, "changed"),
                "deleted": entry.action_flag == 3,
                "what": entry.content_type.name if entry.content_type else "object",
                "object": entry.object_repr,
                "url": "" if entry.action_flag == 3 else (entry.get_admin_url() or ""),
                "ago": duration(now - entry.action_time),
                "time": entry.action_time,
            }
        )
    return rows


def attention(data: dict[str, Any], suspicion_count: int) -> list[dict[str, Any]]:
    """The few things on the page that want a decision, pulled to the top."""
    items: list[dict[str, Any]] = []
    if suspicion_count:
        items.append(
            {
                "level": "alert",
                "text": f"{suspicion_count} cheating suspicion{'s' if suspicion_count != 1 else ''} to review",
                "url": admin_url("suspicions"),
                "action": "Review suspicions",
            }
        )
    for row in data.get("events", {}).get("upcoming", []):
        if row["warning"]:
            items.append(
                {
                    "level": "alert",
                    "text": f"{row['name']} starts in {row['when'].removeprefix('Starts in ')} and is still a draft",
                    "url": row["url"],
                    "action": "Open the pass",
                }
            )
    for row in data.get("events", {}).get("live", []):
        if row["soon"]:
            items.append(
                {
                    "level": "notice",
                    "text": f"{row['kind']} “{row['name']}” {row['when'].lower()}",
                    "url": row["url"],
                    "action": "Open",
                }
            )
    for row in data.get("events", {}).get("upcoming", []):
        if row["soon"] and not row["warning"]:
            items.append(
                {
                    "level": "notice",
                    "text": f"{row['kind']} “{row['name']}” {row['when'].lower()}",
                    "url": row["url"],
                    "action": "Open",
                }
            )
    flows = data.get("economy", {}).get("flows")
    if flows and flows["unexplained"]:
        n = flows["unexplained"]
        items.append(
            {
                "level": "notice",
                "text": f"{n} berry movement{'s' if n != 1 else ''} this week with no reason recorded",
                "url": flows["unexplained_url"],
                "action": "See them in the ledger",
            }
        )
    repeats = data.get("moderation", {}).get("repeat_deleters")
    if repeats:
        items.append(
            {
                "level": "notice",
                "text": f"{repeats} account{'s' if repeats != 1 else ''} deleted their data more than once in 30 days",
                "url": "",
                "action": "",
            }
        )
    return items


BLOCKS: dict[str, Callable[[datetime], Any]] = {
    "birthdays": birthdays,
    "activity": activity,
    "economy": economy,
    "events": events,
    "moderation": moderation,
    "staff_log": staff_log,
}


def build(now: datetime | None = None, *, refresh: bool = False) -> dict[str, Any]:
    """
    Every block of the home page. Pass `now` to see the page as of another moment (not cached),
    which is how a restored database dump can be looked at.
    """
    pinned = now is not None
    if not pinned and not refresh:
        cached = cache.get(CACHE_KEY)
        if cached is not None:
            return cached
    now = now or timezone.now()
    data: dict[str, Any] = {"generated_at": now, "pinned": pinned, "failed": []}
    for name, block in BLOCKS.items():
        try:
            data[name] = block(now)
        except Exception:
            log.exception("Dashboard: the %s block failed", name)
            data["failed"].append(name)
    if not pinned:
        cache.set(CACHE_KEY, data, CACHE_SECONDS)
    return data
