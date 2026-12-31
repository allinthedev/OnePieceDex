"""
Bring the frames written before periods existed to the way they are stored now.

A frame for a month used to be one entry a day, each with its own copy of the art. This reads every treasure
and, for each run of days that follow one another and hold the very same frame, keeps one entry with a first
and a last day. It also gives every frame the `id` its cards are found by, and writes the frame again on the
cards that already wear it, so that changing the frame in the panel reaches them.

Nothing is written unless `--apply` is given: without it, the command only says what it would do.

    python3 manage.py merge_frames                    # what would change
    python3 manage.py merge_frames --apply            # do it
    python3 manage.py merge_frames --treasure 12      # one treasure only, by its id

Two days are the same frame when they have the same name, emoji, credits, catch phrase, chance, layout and
settings about specials, and when their art is the same picture: the files are compared by content, since
every day was saved as a file of its own. A file that cannot be read only equals itself, so a doubt never
merges two frames. Run it where the media folder is, which is the admin panel's container.

A card is linked to a frame through the path of its card art, which is what it kept of it. A card whose art
matches no frame of its treasure, because that frame was deleted or its art uploaded again since, is left
exactly as it is.

It can be run again at any time: a second run finds nothing left to do.
"""

from __future__ import annotations

import hashlib
from datetime import timedelta
from typing import Any

from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models.expressions import RawSQL

from bd_models.models import Ball, BallInstance

from ...utils import (
    DAY_FORMAT,
    frame_period,
    instance_copy,
    is_frame_entry,
    is_named_key,
    new_frame_id,
    parse_frame_key,
    slugify_frame_name,
)

HAS_FRAME_SQL = "EXISTS (SELECT 1 FROM jsonb_each(capacity_logic) e WHERE e.value ? 'card' OR e.value ? 'spawn')"
# what has to be equal, besides the art, for two days to be one frame
SAME_FIELDS = ("name", "emoji", "credits", "catch", "chance", "full_art", "gives_special", "hide_overlays")


class Fingerprints:
    """The content of each art file, read once. A file that cannot be read is known by its path alone."""

    def __init__(self):
        self.known: dict[str, str] = {}

    def of(self, path: Any) -> str:
        if not path or not isinstance(path, str):
            return ""
        if path not in self.known:
            try:
                with default_storage.open(path, "rb") as handle:
                    self.known[path] = "sha256:" + hashlib.sha256(handle.read()).hexdigest()
            except Exception:
                self.known[path] = "path:" + path
        return self.known[path]


def signature(entry: dict, prints: Fingerprints) -> tuple:
    return tuple(repr(entry.get(name)) for name in SAME_FIELDS) + (
        prints.of(entry.get("card")),
        prints.of(entry.get("spawn")),
        prints.of(entry.get("animation")),
    )


def plan_for(capacity: dict[str, Any], prints: Fingerprints) -> tuple[dict[str, Any], list[dict], int]:
    """
    The new `capacity_logic` of one treasure, the frames it holds afterwards with the card art each stands
    for, and how many entries were merged away.

    Each frame of the result is {"key", "entry", "cards"}: `cards` is every card art path a card may carry
    for that frame, the ones of the days merged into it included.
    """
    result = dict(capacity)
    groups: dict[tuple, list[tuple]] = {}
    frames: list[dict] = []
    for key, entry in capacity.items():
        if not is_frame_entry(entry):
            continue
        parsed = parse_frame_key(key)
        period = frame_period(key, entry)
        if parsed is None or period is None:
            if is_named_key(key):
                frames.append({"key": key, "entry": dict(entry), "cards": {entry.get("card")}})
            continue
        # the same frame sits under the plain key on some days and under a key carrying its name on others,
        # depending on what else ran that day: it is known by who it is for and by its name
        identity = (parsed[1], slugify_frame_name(str(entry.get("name") or "")))
        groups.setdefault(identity, []).append((period[0], period[1], key, entry))

    merged_away = 0
    for rows in groups.values():
        rows.sort(key=lambda row: (row[0], row[2]))
        run: list[tuple] = []
        for row in rows + [None]:  # type: ignore[list-item]
            follows = (
                row is not None
                and run
                and row[0] == run[-1][1] + timedelta(days=1)
                and signature(row[3], prints) == signature(run[0][3], prints)
            )
            if follows:
                run.append(row)  # pyright: ignore[reportArgumentType]
                continue
            if run:
                first_key, entry = run[0][2], dict(run[0][3])
                last_day = run[-1][1]
                if last_day > run[0][0]:
                    entry["until"] = last_day.strftime(DAY_FORMAT)
                for _, _, key, _ in run[1:]:
                    result.pop(key, None)
                    merged_away += 1
                frames.append({"key": first_key, "entry": entry, "cards": {r[3].get("card") for r in run}})
            run = [row] if row is not None else []

    for frame in frames:
        frame["entry"].setdefault("id", new_frame_id())
        frame["cards"].discard(None)
        frame["cards"].discard("")
        result[frame["key"]] = frame["entry"]
    return result, frames, merged_away


class Command(BaseCommand):
    help = "Merge the frames stored one entry a day into one frame per period, and link the cards to their frame."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Write the changes. Without it, nothing is written.")
        parser.add_argument("--treasure", type=int, default=None, help="Only this treasure, by its id.")

    def handle(self, *args, apply: bool = False, treasure: int | None = None, **options):
        prints = Fingerprints()
        totals = {"treasures": 0, "frames": 0, "merged": 0, "ids": 0, "cards": 0, "unreadable": 0}
        balls = Ball.objects.annotate(has_frames=RawSQL(HAS_FRAME_SQL, ())).filter(has_frames=True).order_by("country")
        if treasure is not None:
            balls = balls.filter(pk=treasure)
        with transaction.atomic():
            for ball in balls.select_for_update() if apply else balls:
                if not isinstance(ball.capacity_logic, dict):
                    continue
                before = ball.capacity_logic
                after, frames, merged = plan_for(before, prints)
                new_ids = sum(1 for frame in frames if "id" not in (before.get(frame["key"]) or {}))
                # one art path can only stand for one frame: shared by two, it says nothing about which
                seen: dict[str, int] = {}
                for frame in frames:
                    for path in frame["cards"]:
                        seen[path] = seen.get(path, 0) + 1
                cards = 0
                for frame in frames:
                    paths = [path for path in frame["cards"] if seen[path] == 1]
                    if not paths:
                        continue
                    wanted = instance_copy(frame["entry"])
                    wearing = BallInstance.objects.filter(ball_id=ball.pk, extra_data__card__in=paths).exclude(
                        extra_data=wanted
                    )
                    cards += wearing.update(extra_data=wanted) if apply else wearing.count()
                if after != before or cards:
                    totals["treasures"] += 1
                    line = f"{ball.country}: {len(frames)} frame(s)"
                    if merged:
                        line += f", {merged} day entr{'y' if merged == 1 else 'ies'} merged away"
                    if new_ids:
                        line += f", {new_ids} given an id"
                    if cards:
                        line += f", {cards} card(s) linked"
                    self.stdout.write("  " + line)
                    if apply and after != before:
                        ball.capacity_logic = after
                        ball.save(update_fields=["capacity_logic"])
                totals["frames"] += len(frames)
                totals["merged"] += merged
                totals["ids"] += new_ids
                totals["cards"] += cards
        totals["unreadable"] = sum(1 for value in prints.known.values() if value.startswith("path:"))

        self.stdout.write("")
        self.stdout.write(f"Treasures changed       : {totals['treasures']}")
        self.stdout.write(f"Frames after the merge  : {totals['frames']}")
        self.stdout.write(f"Day entries merged away : {totals['merged']}")
        self.stdout.write(f"Frames given an id      : {totals['ids']}")
        self.stdout.write(f"Cards linked or updated : {totals['cards']}")
        if totals["unreadable"]:
            self.stdout.write(
                f"Art files not readable  : {totals['unreadable']} (the days using them were not merged with others)"
            )
        if apply:
            self.stdout.write(
                self.style.SUCCESS("Done. Run `reloadcache` on the bot so that it reads the frames again.")
            )
        else:
            self.stdout.write(self.style.WARNING("DRY RUN: nothing was written. Add --apply to do it."))
