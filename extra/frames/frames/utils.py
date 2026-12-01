"""
Frames live in `Ball.capacity_logic`, under two kinds of key.

A **dated** frame is "MM-DD-YYYY" for every treasure of the ball, "MM-DD-YYYY:<special id>" for the treasures of
that special only, and "MM-DD-YYYY:0" for the treasures without special only. Those are the ones a catch can roll:
on its day, a new treasure may get the art.

A **named** frame is a plain slug, like "haki". It has no day, so nothing ever rolls it — it is only given on
purpose, as a pass reward or by an admin spawn. That is what makes it easy to point at: a reward asks for "haki"
rather than for "09-20-2026:3".

Both kinds can carry a `name`, the label players and staff read, and an `emoji` shown next to it. A dated frame
with a name can be handed out by that name too, so an event does not have to spell out a date.

A dated frame runs for a **period**: its key holds the first day, and `until` the last one, in the same
MM-DD-YYYY. A frame without `until` runs for its one day, which is what every frame written before periods
existed is. One frame for a month is one entry, changed in one go.

A frame also carries an `id`, copied with it onto every treasure that gets it. That is what lets a frame changed
in the panel be written again on the treasures players already hold, see `instance_copy`.

Two more things a frame can say about specials. `gives_special` is the ID of a special a treasure with none
becomes when it gets the frame. `hide_overlays` lists the specials whose art is not drawn on a card wearing the
frame: a frame painted for Christmas does not want the Christmas overlay laid over it.
"""

from __future__ import annotations

import random
import re
import secrets
from datetime import date, datetime
from typing import Any

# a dated frame: the day, optionally the special it is for, optionally the slug of its own name.
# The name is what lets two different frames run on the same day for the same treasure.
FRAME_KEY_RE = re.compile(r"^(\d{2}-\d{2}-\d{4})(?::(\d+))?(?:#([a-z0-9][a-z0-9_-]{0,31}))?$")
# a named frame: lowercase, no spaces, so it is easy to type in a reward
NAME_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
# in place of a special ID: the treasures without special
NO_SPECIAL = 0
DAY_FORMAT = "%m-%d-%Y"
# what a treasure does not keep of its frame: both only matter at the moment the frame is given
NOT_COPIED = frozenset({"chance", "gives_special"})


def new_frame_id() -> str:
    """An ID for a new frame: short, and unique for all practical purposes among the frames of one treasure."""
    return secrets.token_hex(6)


def parse_day(text: Any) -> date | None:
    """A day written MM-DD-YYYY, None for anything else."""
    if not isinstance(text, str):
        return None
    try:
        return datetime.strptime(text, DAY_FORMAT).date()
    except ValueError:
        return None


def frame_period(key: str, entry: Any) -> tuple[date, date] | None:
    """
    The first and last day of a dated frame, None for a named one or for a key that is no frame key.

    An `until` that cannot be read, or that falls before the first day, is ignored: the frame then runs for
    its first day alone rather than for no day at all.
    """
    match = FRAME_KEY_RE.match(key)
    start = parse_day(match.group(1)) if match else None
    if start is None:
        return None
    end = parse_day(entry.get("until")) if isinstance(entry, dict) else None
    return start, end if end is not None and end >= start else start


def runs_on(key: str, entry: Any, day: date) -> bool:
    """Whether this dated frame is inside its period on that day."""
    period = frame_period(key, entry)
    return period is not None and period[0] <= day <= period[1]


def period_label(key: str, entry: Any) -> str:
    """The period as it is read: "12-01-2026", or "12-01-2026 → 12-30-2026". Empty for a named frame."""
    period = frame_period(key, entry)
    if period is None:
        return ""
    start, end = period
    return f"{start:{DAY_FORMAT}}" if start == end else f"{start:{DAY_FORMAT}} → {end:{DAY_FORMAT}}"


def given_special(entry: Any) -> int | None:
    """The ID of the special a treasure with none becomes when it gets this frame, None when it gives none."""
    value = entry.get("gives_special") if isinstance(entry, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def hidden_overlays(entry: Any) -> set[int]:
    """The IDs of the specials whose art is not drawn on a card wearing this frame."""
    value = entry.get("hide_overlays") if isinstance(entry, dict) else None
    if not isinstance(value, list):
        return set()
    return {item for item in value if isinstance(item, int) and not isinstance(item, bool)}


def instance_copy(entry: dict) -> dict:
    """
    What a treasure keeps of its frame, in its `extra_data`.

    Everything but the chance and the special it gives, which are only read when the frame is handed out: a
    treasure rebuilt from this copy later, by the sleigh or a Secret Santa, must not be given a special again.
    """
    return {name: value for name, value in entry.items() if name not in NOT_COPIED}


def frame_key(day: date, special_id: int | None = None, variant: str = "") -> str:
    """
    The key of a frame: for every treasure with `special_id` None, else for the treasures of that special, or
    without special with `NO_SPECIAL`.

    `variant` is the slug of the frame's own name, and only has to be given when another frame already
    holds the plain key for that day — which is how two frames can run on the same day.
    """
    key = day.strftime("%m-%d-%Y")
    if special_id is not None:
        key = f"{key}:{special_id}"
    return f"{key}#{variant}" if variant else key


def parse_frame_key(key: str) -> tuple[str, int | None] | None:
    """
    The date (MM-DD-YYYY) and the special ID of a frame key, None if it isn't a frame key.
    """
    match = FRAME_KEY_RE.match(key)
    if match is None:
        return None
    return match.group(1), None if match.group(2) is None else int(match.group(2))


def frame_variant(key: str) -> str:
    """The name slug a dated key carries, empty when it carries none."""
    match = FRAME_KEY_RE.match(key)
    return (match.group(3) or "") if match else ""


def frames_of_day(capacity_logic: Any, day: date, special_id: int | None) -> list[dict]:
    """
    Every frame running on this day for this scope, however many there are: the ones whose period holds it.

    The scope is the whole of it: `None` means the frames of every treasure, a special's ID means the ones
    of that special, `NO_SPECIAL` the ones of the treasures without special. Two frames in the same scope
    on the same day are both returned, which is what makes a draw between them possible.
    """
    if not isinstance(capacity_logic, dict):
        return []
    found = []
    for key, entry in capacity_logic.items():
        if not is_frame_entry(entry):
            continue
        parsed = parse_frame_key(key)
        if parsed is not None and parsed[1] == special_id and runs_on(key, entry, day):
            found.append(entry)
    return found


def is_frame_entry(value: Any) -> bool:
    return isinstance(value, dict) and bool({"card", "spawn", "credits", "catch"} & value.keys())


def slugify_frame_name(name: str) -> str:
    """
    The key a named frame is stored under: "Haki Aura" becomes "haki-aura".
    """
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return slug[:32].rstrip("-")


def is_named_key(key: str) -> bool:
    """
    Whether this key is a named frame rather than a dated one.
    """
    return bool(NAME_KEY_RE.match(key)) and FRAME_KEY_RE.match(key) is None


def iter_frames(capacity_logic: Any):
    """
    Every frame stored on a treasure, as (key, entry) pairs, dated or named.
    """
    if not isinstance(capacity_logic, dict):
        return
    for key, value in capacity_logic.items():
        if is_frame_entry(value) and (parse_frame_key(key) is not None or is_named_key(key)):
            yield key, value


def frame_label(key: str, entry: dict) -> str:
    """
    What a frame is called: its name when it has one, else its key.
    """
    name = entry.get("name")
    return str(name) if name else key


def frame_mark(entry: dict | None, fallback: str = "") -> str:
    """
    The emoji and name shown next to a framed treasure, like "<:Haki:123> Haki".
    """
    if not isinstance(entry, dict):
        return fallback
    parts = [str(entry.get("emoji") or ""), str(entry.get("name") or fallback)]
    return " ".join(part for part in parts if part)


def frames_depend_on_special(capacity_logic: Any, day: date) -> bool:
    """
    Whether some frames of this day only go to the treasures of a special, or to the treasures without special.
    """
    if not isinstance(capacity_logic, dict):
        return False
    for key, value in capacity_logic.items():
        if not is_frame_entry(value):
            continue
        parsed = parse_frame_key(key)
        if parsed is not None and parsed[1] is not None and runs_on(key, value, day):
            return True
    return False


def pick_frame(capacity_logic: Any, special_id: int | None, day: date) -> dict | None:
    """
    The frame a new treasure of this special, None without special, gets on this day.

    The frames of its special, or of the treasures without special, come first; the frames of every
    treasure only get a look in afterwards. Within one of those two groups the order is shuffled, so that
    when several frames run on the same day none of them is quietly favoured by how its key sorts — each
    is then offered its own chance in turn, and the first to land is the one given.
    """
    if not isinstance(capacity_logic, dict):
        return None
    for scope in (NO_SPECIAL if special_id is None else special_id, None):
        candidates = frames_of_day(capacity_logic, day, scope)
        random.shuffle(candidates)
        for entry in candidates:
            if _roll(entry):
                return entry
    return None


def _roll(entry: dict) -> bool:
    chance = entry.get("chance", 100)
    return isinstance(chance, int) and 1 <= chance <= 100 and random.randint(1, 100) <= chance
