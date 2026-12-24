"""
Work a year in review out and write it down.

    python manage.py wrapped_compute --year 2026 --freeze 2026-12-26 --dry-run
    python manage.py wrapped_compute --year 2026 --freeze 2026-12-26

Every module of `wrapped_app.stats` is asked for its blocks, the blocks of a player are put together,
`titles.assign` picks a title, and the edition and one page per player are written in one transaction.
Running it again replaces the figures and keeps the link of every page already there.

A module that is missing or fails is reported and left out, so one broken block does not cost the
rest; `--strict` turns that into a failure, which is what the real run before publishing should use.
"""

from __future__ import annotations

import importlib
import json
import time
import traceback
from argparse import RawDescriptionHelpFormatter
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from anticheat_app.models import Case
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from bd_models.enums import PrivacyPolicy
from bd_models.models import BlacklistedID, Player
from wrapped_app.management.commands.wrapped_names import known_servers, name_servers
from wrapped_app.models import PlayerWrapped, WrappedEdition
from wrapped_app.stats import Context

# the modules of `wrapped_app.stats`, in the order they are asked
MODULES = ("hunt", "collection", "economy", "fights", "franky")

# The house account of the auction house: it owns what players sold to it, and is nobody's rival.
HOUSE_DISCORD_ID = 0

# Blocks that say where a player stands rather than what they did this year. A player holding only
# these did nothing over the period and gets no page.
STANDING_BLOCKS = frozenset({"player", "ship", "franky", "dex", "twin"})

BATCH = 500

# How far from now a freeze can be before the command says so. What a player owns, their crew and their
# wallet have no history: those blocks are read as they stand when the command runs, whatever the freeze.
FREEZE_DRIFT = timedelta(hours=1)

EPILOG = """
The Franky blocks (level, XP, messages, quiz) are read from files, not from the database. Point the
command at the folder holding Franky's levels.json and user_stats.json with the Django setting or the
environment variable WRAPPED_FRANKY_DIR; WRAPPED_FRANKY_GUILD_ID (optional) picks the server when the
files hold several. Without them the Franky screens are simply skipped.

Run it at the real freeze: the dex, the collection twin and the crew are what they are when the command
runs, so a --freeze in the past mixes a past period with today's collections.
"""


@dataclass
class Outcome:
    """What became of one module, for the summary printed at the end."""

    name: str
    status: str = "ok"  # ok, missing, failed
    seconds: float = 0.0
    players: int = 0
    community_keys: int = 0
    errors: list[str] = field(default_factory=list)


def parse_freeze(value: str | None) -> datetime:
    if not value:
        return timezone.now().astimezone(UTC)
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as exc:
        raise CommandError(f"--freeze is not an ISO date: {value!r} (expected 2026-12-26 or 2026-12-26T18:00)") from exc
    # a date alone is midnight; a time without an offset is read as UTC, like everything else here
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def excluded_players() -> frozenset[int]:
    """
    `player.id` of the accounts kept out of ranks and records: the house account, blacklisted accounts,
    and players with a confirmed cheating case.
    """
    ids = set(Player.objects.filter(discord_id=HOUSE_DISCORD_ID).values_list("pk", flat=True))
    ids.update(
        Player.objects.filter(discord_id__in=BlacklistedID.objects.values("discord_id")).values_list("pk", flat=True)
    )
    ids.update(Case.objects.filter(status=Case.Status.CONFIRMED).values_list("player_id", flat=True))
    return frozenset(ids)


def frozen_names(edition: WrappedEdition | None) -> dict[int, str]:
    """
    The Discord names `wrapped_names` froze, for the players who made their profile public. Empty on a
    first run, since names are fetched for the pages a first run writes.
    """
    if edition is None:
        return {}
    rows = (
        PlayerWrapped.objects.filter(edition=edition, player__privacy_policy=PrivacyPolicy.ALLOW)
        .exclude(display_name="")
        .values_list("player_id", "display_name")
    )
    return dict(rows)


def check_blocks(result: Any) -> dict[int, dict[str, Any]]:
    """
    Make sure what a module returned is `{player.id: {block name: block}}` and can be stored as JSON.
    Raises with the first thing that is wrong, named, rather than failing later in the middle of the write.
    """
    if not isinstance(result, dict):
        raise TypeError(f"compute() returned {type(result).__name__}, expected a dict keyed by player.id")
    for player_id, blocks in result.items():
        if not isinstance(player_id, int) or isinstance(player_id, bool):
            raise TypeError(f"compute() has a key that is not a player.id: {player_id!r}")
        if not isinstance(blocks, dict):
            raise TypeError(f"player {player_id}: expected a dict of blocks, got {type(blocks).__name__}")
    try:
        json.dumps(result)
    except (TypeError, ValueError):
        # say which block of which player it is: the whole dict failing says nothing
        for player_id, blocks in result.items():
            for name, block in blocks.items():
                if not isinstance(name, str):
                    raise TypeError(f"player {player_id}: block name {name!r} is not a string") from None
                try:
                    json.dumps(block)
                except (TypeError, ValueError) as exc:
                    raise TypeError(f"player {player_id}, block {name!r} cannot be stored as JSON: {exc}") from None
        raise
    return result


class Command(BaseCommand):
    help = "Work the year in review out and write the edition and one page per player."

    def add_arguments(self, parser) -> None:
        parser.epilog = EPILOG
        parser.formatter_class = RawDescriptionHelpFormatter
        parser.add_argument("--year", type=int, default=None, help="The edition. Defaults to the year of the freeze.")
        parser.add_argument(
            "--freeze",
            default=None,
            help="End of the period, excluded, as an ISO date or date and time in UTC. Defaults to now.",
        )
        parser.add_argument("--dry-run", action="store_true", help="Work everything out, write nothing.")
        parser.add_argument(
            "--only",
            type=int,
            default=None,
            metavar="DISCORD_ID",
            help="Debugging: everything is still worked out (ranks need everyone), but only this player's page "
            "is written, and it is printed. The edition and the other pages are left as they are. Without "
            "--freeze, the freeze of the edition is used when it has one.",
        )
        parser.add_argument(
            "--strict", action="store_true", help="Stop, and write nothing, if a module is missing or fails."
        )

    def handle(self, *args, **options) -> None:
        freeze = parse_freeze(options["freeze"])
        year: int = options["year"] or freeze.year
        start = datetime(year, 1, 1, tzinfo=UTC)
        if freeze <= start:
            raise CommandError(f"The freeze ({freeze.isoformat()}) is not after the start of {year}.")
        dry_run: bool = options["dry_run"]
        strict: bool = options["strict"]

        only: Player | None = None
        if options["only"] is not None:
            only = Player.objects.filter(discord_id=options["only"]).first()
            if only is None:
                raise CommandError(f"No player with Discord ID {options['only']}.")

        edition = WrappedEdition.objects.filter(year=year).first()
        if only is not None and not options["freeze"] and edition is not None and edition.frozen_at is not None:
            # one page worked out at another freeze than its edition would not match the others
            freeze = edition.frozen_at.astimezone(UTC)
        ctx = Context(year=year, start=start, freeze=freeze, excluded=excluded_players(), names=frozen_names(edition))
        self.stdout.write(
            f"Wrapped {year}: {start.isoformat()} to {freeze.isoformat()} (excluded), "
            f"{len(ctx.excluded)} account(s) kept out of ranks, {len(ctx.names)} public name(s) frozen."
        )
        drift = abs(timezone.now() - freeze)
        if drift > FREEZE_DRIFT:
            self.stdout.write(
                self.style.WARNING(
                    f"  The freeze is {drift.total_seconds() / 3600:.1f} h away from now. The dex, the collection "
                    "twin, the crew and other blocks without a history are read as they stand right now, not as "
                    "they stood at the freeze: for the real run, freeze at the moment the command runs."
                )
            )
        if not ctx.names:
            self.stdout.write("  No name is frozen yet: other players are shown anonymously (see wrapped_names).")

        pages: dict[int, dict[str, Any]] = {}
        community: dict[str, Any] = {}
        outcomes: list[Outcome] = []
        notes: list[str] = []
        for name in MODULES:
            outcome = self.run_module(name, ctx, pages, community, notes)
            outcomes.append(outcome)
            if strict and outcome.status != "ok":
                raise CommandError(f"--strict: module {name} is {outcome.status}. Nothing was written.")

        # a page needs something that happened over the period; a block left at None is no block at all
        for player_id in list(pages):
            blocks = {name: block for name, block in pages[player_id].items() if block is not None}
            if blocks.keys() - STANDING_BLOCKS:
                pages[player_id] = blocks
            else:
                del pages[player_id]

        titles = self.run_titles(ctx, pages)
        outcomes.append(titles)
        if strict and titles.status != "ok":
            raise CommandError(f"--strict: titles are {titles.status}. Nothing was written.")

        written = None
        if only is not None:
            page = pages.get(only.pk)
            if page is None:
                self.stdout.write(self.style.WARNING(f"Player {only.discord_id} has no page: nothing over the period."))
            else:
                self.stdout.write(json.dumps(page, indent=2, ensure_ascii=False))
            if not dry_run and page is not None:
                written = self.write(year, start, freeze, {only.pk: page}, community=None, replace=False)
        elif not dry_run:
            # with a module left out, a player may be missing only because of it: no page is removed then
            complete = all(outcome.status == "ok" for outcome in outcomes)
            written = self.write(year, start, freeze, pages, community=community, replace=complete)

        self.summary(pages, community, outcomes, notes)
        if dry_run:
            self.stdout.write(self.style.WARNING("Dry run: nothing was written."))
        elif written is not None:
            created, updated, removed, kept = written
            self.stdout.write(
                self.style.SUCCESS(
                    f"Written: {created} new page(s), {updated} replaced (links kept), {removed} removed"
                    + (f", {kept} page(s) with nothing to show any more kept (see below)" if kept else "")
                    + "."
                )
            )
            if kept:
                self.stdout.write(
                    "  Pages are only removed from an edition that is not published, by a run where every module "
                    "answered: their links may already be in someone's hands."
                )
        failed = [outcome.name for outcome in outcomes if outcome.status != "ok"]
        if failed:
            self.stdout.write(self.style.ERROR(f"Left out: {', '.join(failed)}. See above; --strict refuses to write."))

    # --- asking the modules ---

    def run_module(
        self, name: str, ctx: Context, pages: dict[int, dict[str, Any]], community: dict[str, Any], notes: list[str]
    ) -> Outcome:
        outcome = Outcome(name)
        started = time.monotonic()
        try:
            module = importlib.import_module(f"wrapped_app.stats.{name}")
        except ModuleNotFoundError as exc:
            if exc.name == f"wrapped_app.stats.{name}":
                outcome.status = "missing"
                self.stdout.write(self.style.WARNING(f"[{name}] MISSING: wrapped_app/stats/{name}.py does not exist."))
                return outcome
            self.fail(outcome, "import", exc)
            return outcome
        except Exception as exc:
            self.fail(outcome, "import", exc)
            return outcome

        blocks = None
        if hasattr(module, "compute"):
            blocks = self.call(outcome, "compute", module.compute, ctx, check_blocks)
        else:
            outcome.status = "failed"
            outcome.errors.append("no compute(ctx) function")
            self.stdout.write(self.style.ERROR(f"[{name}] FAILED: the module has no compute(ctx) function."))
        if blocks is not None:
            outcome.players = len(blocks)
            for player_id, player_blocks in blocks.items():
                page = pages.setdefault(player_id, {})
                for block_name, block in player_blocks.items():
                    if block is None:
                        continue
                    known = page.get(block_name)
                    if isinstance(known, dict) and isinstance(block, dict):
                        # two modules may each own a few fields of one block, like `player`
                        page[block_name] = {**known, **block}
                    else:
                        if known is not None:
                            note = f"block {block_name!r} is given by two modules; {name} wins"
                            if note not in notes:
                                notes.append(note)
                        page[block_name] = block

        if hasattr(module, "community"):

            def check_community(result: Any) -> dict[str, Any]:
                if not isinstance(result, dict):
                    raise TypeError(f"community() returned {type(result).__name__}, expected a dict")
                json.dumps(result)
                return result

            figures = self.call(outcome, "community", module.community, ctx, check_community)
            if figures is not None:
                outcome.community_keys = len(figures)
                for key in figures.keys() & community.keys():
                    notes.append(f"community figure {key!r} is given by two modules; {name} wins")
                community.update(figures)

        outcome.seconds = time.monotonic() - started
        return outcome

    def call(self, outcome: Outcome, what: str, function, ctx: Context, check) -> Any | None:
        """
        Call one function of a module in its own transaction, so one that fails half-way leaves nothing
        behind and the next module starts clean. The transaction is not read-only: a module may keep
        temporary tables of its own, and PostgreSQL refuses to drop even those in a read-only one.
        """
        try:
            with transaction.atomic():
                return check(function(ctx))
        except Exception as exc:
            self.fail(outcome, what, exc)
            return None

    def fail(self, outcome: Outcome, what: str, exc: Exception) -> None:
        outcome.status = "failed"
        outcome.errors.append(f"{what}: {type(exc).__name__}: {exc}")
        self.stdout.write(self.style.ERROR(f"[{outcome.name}] FAILED in {what}: {type(exc).__name__}: {exc}"))
        self.stdout.write("".join(traceback.format_exception(exc)[-6:]))

    def run_titles(self, ctx: Context, pages: dict[int, dict[str, Any]]) -> Outcome:
        """
        `titles.assign(ctx, pages)` returns `{player.id: title block}`; each lands in the page as `title`.
        """
        outcome = Outcome("titles")
        started = time.monotonic()
        try:
            module = importlib.import_module("wrapped_app.titles")
        except ModuleNotFoundError as exc:
            if exc.name == "wrapped_app.titles":
                outcome.status = "missing"
                self.stdout.write(self.style.WARNING("[titles] MISSING: wrapped_app/titles.py does not exist."))
                return outcome
            self.fail(outcome, "import", exc)
            return outcome
        except Exception as exc:
            self.fail(outcome, "import", exc)
            return outcome

        def check(result: Any) -> dict[int, dict[str, Any]]:
            if not isinstance(result, dict):
                raise TypeError(f"assign() returned {type(result).__name__}, expected a dict keyed by player.id")
            for player_id, title in result.items():
                if title is not None and not (isinstance(title, dict) and isinstance(title.get("name"), str)):
                    raise TypeError(f"player {player_id}: a title is a dict with at least a name, got {title!r}")
            json.dumps(result)
            return result

        try:
            titles = check(module.assign(ctx, pages))
        except Exception as exc:
            self.fail(outcome, "assign", exc)
            return outcome
        for player_id, title in titles.items():
            if title is not None and player_id in pages:
                pages[player_id]["title"] = title
                outcome.players += 1
        outcome.seconds = time.monotonic() - started
        return outcome

    # --- writing ---

    def write(
        self,
        year: int,
        start: datetime,
        freeze: datetime,
        pages: dict[int, dict[str, Any]],
        *,
        community: dict[str, Any] | None,
        replace: bool,
    ) -> tuple[int, int, int, int]:
        """
        Write the edition and the pages in one transaction. A page already there keeps its row, so its
        token, name and avatar; only its figures and its title change. With `replace`, a page whose
        player has nothing to show any more is removed, unless the edition is published: its link may
        already be in someone's hands. `community` left at None is the run for one player, which touches
        neither the edition nor anybody else's page.
        """
        now = timezone.now()
        with transaction.atomic():
            edition, _ = WrappedEdition.objects.select_for_update().get_or_create(
                year=year, defaults={"starts_at": start}
            )
            if community is not None:
                edition.starts_at = start
                edition.frozen_at = freeze
                edition.community = community
                edition.computed_at = now
                edition.save(update_fields=["starts_at", "frozen_at", "community", "computed_at"])

            existing = {row.player_id: row for row in PlayerWrapped.objects.filter(edition=edition)}
            # the names of servers `wrapped_names` found live in the blocks it filled: carry them over
            servers = known_servers(row.data for row in existing.values())
            if servers:
                for data in pages.values():
                    name_servers(data, servers)
            to_create: list[PlayerWrapped] = []
            to_update: list[PlayerWrapped] = []
            for player_id, data in pages.items():
                title = data.get("title") or {}
                row = existing.get(player_id)
                if row is None:
                    row = PlayerWrapped(edition=edition, player_id=player_id)
                    to_create.append(row)
                else:
                    to_update.append(row)
                row.data = data
                row.title_name = str(title.get("name") or "")[:64]
                row.title_rarity = str(title.get("rarity") or "")[:16]
                row.updated_at = now
            PlayerWrapped.objects.bulk_create(to_create, batch_size=BATCH)
            PlayerWrapped.objects.bulk_update(
                to_update, ["data", "title_name", "title_rarity", "updated_at"], batch_size=BATCH
            )

            removed = kept = 0
            if community is not None:
                stale = [row.pk for player_id, row in existing.items() if player_id not in pages]
                if stale and (edition.published or not replace):
                    kept = len(stale)
                elif stale:
                    removed = len(stale)
                    PlayerWrapped.objects.filter(pk__in=stale).delete()
        return len(to_create), len(to_update), removed, kept

    # --- telling what happened ---

    def summary(
        self, pages: dict[int, dict[str, Any]], community: dict[str, Any], outcomes: list[Outcome], notes: list[str]
    ) -> None:
        write = self.stdout.write
        write("")
        write(self.style.MIGRATE_HEADING("Modules"))
        for outcome in outcomes:
            line = f"  {outcome.name:<12} {outcome.status:<8} {outcome.seconds:7.1f} s  {outcome.players:>6} player(s)"
            if outcome.community_keys:
                line += f"  {outcome.community_keys} community figure(s)"
            style = self.style.SUCCESS if outcome.status == "ok" else self.style.ERROR
            write(style(line))
            for error in outcome.errors:
                write(f"      {error}")
        for note in notes:
            write(self.style.WARNING(f"  note: {note}"))

        write("")
        write(self.style.MIGRATE_HEADING(f"Pages: {len(pages)}"))
        per_block = Counter(name for blocks in pages.values() for name in blocks)
        for name, count in sorted(per_block.items(), key=lambda item: (-item[1], item[0])):
            write(f"  {name:<16} {count:>6}")

        write("")
        write(self.style.MIGRATE_HEADING(f"Community: {len(community)} figure(s)"))
        if community:
            write("  " + ", ".join(sorted(community)))

        titled = [blocks["title"] for blocks in pages.values() if blocks.get("title")]
        write("")
        write(self.style.MIGRATE_HEADING(f"Titles: {len(titled)} of {len(pages)} page(s)"))
        by_rarity = Counter(str(title.get("rarity") or "?") for title in titled)
        for rarity, count in by_rarity.most_common():
            write(f"  {rarity:<12} {count:>6}  {100 * count / len(titled):5.1f} %")
        by_name = Counter((str(title.get("rarity") or "?"), str(title.get("name"))) for title in titled)
        for (rarity, name), count in sorted(by_name.items(), key=lambda item: -item[1]):
            write(f"    {name:<32} {rarity:<10} {count:>6}")
        write("")
