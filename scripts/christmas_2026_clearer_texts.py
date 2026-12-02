"""
Rewrite the lines of the Christmas 2026 advent calendar and of its boosts in plain words.

The first lines were written to be read with a smile, and players did not understand them: a door said "She
was digging under the door. She had the name for it." and nobody knew what they had been given or what to do
next. Each line now says what it is or what the player can do. `setup_christmas_2026.py` carries the new lines
for a fresh install; this file is for a database where the old ones are already stored.

    # what it would change, writing nothing
    docker compose exec -T admin-panel python3 -m django shell < scripts/christmas_2026_clearer_texts.py

    # and for real
    docker compose exec -T -e APPLY=1 admin-panel python3 -m django shell < scripts/christmas_2026_clearer_texts.py

A line is only replaced while it still reads exactly as the setup script wrote it. A line somebody changed in
the panel since is reported and left as it is, and so is a door, a streak, a surprise or a boost that does not
exist. A second run finds nothing left to do.

Environment:
    APPLY=1        write it. Without this nothing is kept.
    CALENDAR=...   the calendar, "Advent Calendar 2026" by default.
"""

import os

from advent_app.models import AdventCalendar, AdventDoor, AdventStreak, AdventSurprise
from django.db import transaction
from eventshop_app.models import Boost

APPLY = os.environ.get("APPLY") == "1"
CALENDAR_NAME = os.environ.get("CALENDAR", "Advent Calendar 2026").strip()

# -- texts: (as the setup script wrote it, as it reads now) ---------------------------------------------------

CALENDAR_DESCRIPTION = (
    "One door a day until Christmas. A door missed can be bought open, for berries, "
    "until the sleigh leaves on the 26th.",
    "Open one door a day with `/advent open`, from 1 to 25 December. Each door gives a gift. A door you missed "
    "can be opened later with `/advent catchup`, for berries, until 26 December.",
)

DOORS = {
    1: (
        "A handful of snow and a few berries. It is only the first.",
        "Welcome to the advent calendar! Come back every day until 25 December: one new door a day.",
    ),
    2: (
        "She was digging under the door. She had the name for it.",
        "A Christmas card today. A new door opens tomorrow.",
    ),
    3: ("Snowflakes. Keep them, the shop takes nothing else.", "Snowflakes are spent in the Christmas shop."),
    4: ("He ate the chocolate. And the door. 😭", "A Christmas card today."),
    5: ("Somebody left their purse behind this one.", "Berries today. Opening 5 doors in total gives a bonus gift."),
    6: ("Saint Nicholas' day. The quack came down the chimney.", "A Christmas card and snowflakes today."),
    7: ("More snow. It is that kind of month.", "Missed a door? Open it later with `/advent catchup`, for berries."),
    8: ("A fruit, slightly frozen.", "A Christmas card today."),
    9: ("Two thousand berries, wrapped badly.", "Berries today."),
    10: (
        "She is 141 and she will hear no remark about it.",
        "A Christmas card today. Opening 10 doors in total gives a bonus gift.",
    ),
    11: ("Twenty flakes, each one different. Allegedly.", "Snowflakes today. Spend them in the Christmas shop."),
    12: (
        "Half the calendar, and the mayor of Water 7 behind the door.",
        "A Christmas card today. You are halfway through the calendar.",
    ),
    13: ("Unlucky for some. Not for you.", "Snowflakes and berries today."),
    14: ("The guardian of Drum, standing where the chocolate should be.", "A Christmas card today."),
    15: ("Ten doors left. Count them.", "Snowflakes today. Opening 15 doors in total gives a bonus card."),
    16: ("It stampeded out the moment you opened.", "A Christmas card today."),
    17: ("Three thousand berries. Buy somebody a present.", "Berries today."),
    18: ("A harpy made of snow, in the one month she blends in.", "A Christmas card today."),
    19: ("Thirty flakes. The shop is getting interesting.", "Snowflakes today."),
    20: (
        "She sings through the whole door. Five to go.",
        "A Christmas card today. Opening 20 doors in total gives a bonus card. 5 doors left.",
    ),
    21: ("The longest night of the year pays double.", "Snowflakes and berries today."),
    22: ("Three days. She cannot sit still either.", "A Christmas card today. 3 doors left."),
    23: (
        "A polar bear, at last somewhere he does not have to apologise for the fur.",
        "A Christmas card today. 2 doors left.",
    ),
    24: (
        "The 24th is his birthday. He says he is not happy at all, you jerk. 🦌",
        "A Christmas card and snowflakes today. It is Chopper's birthday! The last door opens tomorrow. 🦌",
    ),
    25: (
        "Merry Christmas. The last door, and the snow itself was behind it. 🎄",
        "Merry Christmas! This is the last door. Opening all 25 doors gives a final bonus. 🎄",
    ),
}

# doors opened: (old, new)
STREAKS = {
    5: ("Five doors. You are getting the hang of this.", "Bonus for opening 5 doors. The next bonus is at 10 doors."),
    10: ("Ten doors, not one forgotten.", "Bonus for opening 10 doors. The next bonus is at 15 doors."),
    15: ("Fifteen doors. Try not to eat the calendar.", "Bonus for opening 15 doors. The next bonus is at 20 doors."),
    20: (
        "Twenty doors, and the fruit that made a doctor.",
        "Bonus for opening 20 doors. The last bonus is at 25 doors.",
    ),
    25: (
        "Every single door. The sword is cold to the touch.",
        "Bonus for opening all 25 doors. Thank you for playing every day!",
    ),
}

# name of the surprise: (old, new)
SURPRISES = {
    "A snowball to the face": (
        "Somebody on the yard threw it. You found flakes in your collar.",
        "A bonus on top of today's gift: extra snowflakes, for you only.",
    ),
    "Lapahn tracks": (
        "Big rabbit prints lead to a purse dropped in the snow.",
        "A bonus on top of today's gift: extra berries, for you only.",
    ),
    "Cherry blossoms in the snow": (
        "The sky over Drum turns pink for an hour.",
        "You started a boost for everyone on the main server: for 1 hour, catches have more chance to be a "
        "Christmas treasure.",
    ),
    "A parcel fell off the sleigh": (
        "It burst open on the spawn channel.",
        "You started a boost for everyone on the main server: treasures spawn one after another in the spawn channel.",
    ),
}

# name of the boost: (old, new)
BOOSTS = {
    "Blizzard": (
        "Rarer treasures across the whole server for an hour.",
        "For 1 hour, rare treasures spawn more often on the main server.",
    ),
    "Christmas spirit": (
        "The Christmas special turns up more often for an hour.",
        "For 1 hour, catches on the main server have more chance to be a Christmas treasure.",
    ),
    "Gift rain": (
        "Five treasures spawn one after another in the spawn channel.",
        "Treasures spawn one after another in the main server's spawn channel. The first player to catch one keeps it.",
    ),
    "Full purse": (
        "Catches pay more berries for an hour.",
        "For 1 hour, every catch on the main server pays more berries.",
    ),
}

# -- end of texts ---------------------------------------------------------------------------------------------

counts = {"changed": 0, "already": 0, "by hand": 0, "missing": 0}


def settle(what: str, row, field: str, old: str, new: str):
    """Replace one line if it is still the one the setup script wrote, and say what happened to it."""
    if row is None:
        counts["missing"] += 1
        print(f"  MISSING   {what}: does not exist, nothing to do")
        return
    now = (getattr(row, field) or "").strip()
    if now == new.strip():
        counts["already"] += 1
        return
    if now != old.strip():
        counts["by hand"] += 1
        print(f"  KEPT      {what}: changed by hand, left as it is -> {now!r}")
        return
    setattr(row, field, new)
    row.save(update_fields=(field,))
    counts["changed"] += 1
    print(f"  CHANGED   {what}: {new!r}")


with transaction.atomic():
    calendar = AdventCalendar.objects.filter(name=CALENDAR_NAME).first()
    if calendar is None:
        print(f"No calendar named {CALENDAR_NAME!r}: the doors, streaks and surprises are skipped.")
    else:
        print(f"{calendar.name}")
        settle("the description of the calendar", calendar, "description", *CALENDAR_DESCRIPTION)
        doors = {door.day: door for door in AdventDoor.objects.filter(calendar=calendar)}
        for day, (old, new) in DOORS.items():
            settle(f"door {day}", doors.get(day), "message", old, new)
        streaks = {streak.doors: streak for streak in AdventStreak.objects.filter(calendar=calendar)}
        for reached, (old, new) in STREAKS.items():
            settle(f"the bonus at {reached} doors", streaks.get(reached), "message", old, new)
        surprises = {surprise.name: surprise for surprise in AdventSurprise.objects.filter(calendar=calendar)}
        for name, (old, new) in SURPRISES.items():
            settle(f"the surprise {name!r}", surprises.get(name), "description", old, new)
    print("Boosts")
    boosts = {boost.name: boost for boost in Boost.objects.filter(name__in=list(BOOSTS))}
    for name, (old, new) in BOOSTS.items():
        settle(f"the boost {name!r}", boosts.get(name), "description", old, new)

    print()
    print(
        f"Changed: {counts['changed']}   already clear: {counts['already']}   "
        f"changed by hand, kept: {counts['by hand']}   missing: {counts['missing']}"
    )
    if APPLY:
        print("Done.")
    else:
        transaction.set_rollback(True)
        print("DRY RUN: nothing was written. Run again with APPLY=1 to keep it.")
