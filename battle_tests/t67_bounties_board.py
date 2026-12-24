"""
`/bounties` shows players which bounties can be collected right now, and who collected one in the last 24 hours.

Until now a wanted poster was only ever seen once, when it went up in the spawn channels: a player who was
not there had no way to know what was still wanted, nor whether somebody had already taken it.

What is checked here, through the real command on the fake Discord of the harness:

- a live bounty is listed with its treasure, its reward, its special and when it ends, soonest to end first;
- a bounty that has not opened yet, and one that ran out unclaimed, are not shown;
- a bounty collected in the last 24 hours is listed with the player who took it, most recent first, and has
  left the live list; one collected before that is not shown;
- a claim that staff undid in the panel (player cleared) is live again and not in the collected list;
- with nothing to show, each list says so instead of being empty;
- a list too long for the embed is cut at a whole line and says how many it left out;
- the answer is ephemeral, mentions nobody, and the command writes nothing.

The rows of the scratch database that are not this file's are left alone and filtered out of what is read:
every treasure name asserted on is one of this file's own bounties, told apart by a reward no real bounty has.
"""

import sys
from datetime import timedelta

sys.path.insert(0, "/work/battle_tests")
import harness as h  # noqa: E402
from django.utils import timezone  # noqa: E402

from ballsdex.packages.bounty.cog import BOARD_ROOM, Bounties  # noqa: E402
from bd_models.models import Bounty, Player  # noqa: E402

BLOCK = 67
r = h.Report("t67_bounties_board")
BASE = h.ID_ROOT + BLOCK * 1000
# rewards nobody would set by hand: they are how this file's rows are found again, and cleaned up
MARK = 987_650_000
CALLER, FIRST, SECOND = 1, 2, 3


def clean_up():
    Bounty.objects.filter(reward__gte=MARK, reward__lt=MARK + 10_000).delete()
    Player.objects.filter(discord_id__gte=BASE, discord_id__lt=BASE + 1000).delete()


def set_up() -> dict:
    clean_up()
    now = timezone.now()
    names = sorted(h.BALL)[:8]
    special = sorted(h.SPECIAL)[0] if h.SPECIAL else None
    players = {n: Player.objects.create(discord_id=BASE + n) for n in (FIRST, SECOND)}

    def bounty(index: int, mark: int, starts: timedelta, ends: timedelta, **more) -> Bounty:
        return Bounty.objects.create(
            ball_id=h.BALL[names[index]],
            reward=MARK + mark,
            starts_at=now + starts,
            ends_at=now + ends,
            announce_to="none",
            announced_at=now,
            **more,
        )

    hour = timedelta(hours=1)
    rows = {
        "late": bounty(0, 1, -hour, 30 * hour, special_id=h.SPECIAL[special] if special else None),
        "soon": bounty(1, 2, -hour, 2 * hour),
        "future": bounty(2, 3, hour, 5 * hour),
        "expired": bounty(3, 4, -9 * hour, -hour),
        "fresh": bounty(4, 5, -20 * hour, 20 * hour, claimed_by=players[FIRST], claimed_at=now - hour),
        "older": bounty(5, 6, -30 * hour, 20 * hour, claimed_by=players[SECOND], claimed_at=now - 23 * hour),
        "stale": bounty(6, 7, -40 * hour, 20 * hour, claimed_by=players[FIRST], claimed_at=now - 25 * hour),
        # what clearing the player in the panel leaves behind: the date stays, the bounty is up again
        "undone": bounty(7, 8, -3 * hour, 10 * hour, claimed_by=None, claimed_at=now - 2 * hour),
    }
    return {"rows": rows, "names": names, "special": special, "count": Bounty.objects.count()}


def lines_of(text: str) -> tuple[list[str], list[str]]:
    """The two lists of the board, each as its lines, headings left out."""
    live, collected = text.split("### Collected in the last 24 hours")
    return (
        [line for line in live.splitlines() if "·" in line],
        [line for line in collected.splitlines() if "·" in line],
    )


def mine(lines: list[str]) -> list[str]:
    """Only this file's bounties: the scratch database may hold others."""
    return [line for line in lines if "987,65" in line]


async def main(w: h.World):
    try:
        world = await h.sync_to_async(set_up)()
        rows, names, special = world["rows"], world["names"], world["special"]
        cog = Bounties(w.bot)

        async def ask():
            interaction = h.FakeInteraction(w, w.user(CALLER))
            await Bounties.bounties.callback(cog, interaction)
            return interaction

        r.section("the board")
        interaction = await ask()
        message = interaction.sent[0]
        text = message.text()
        r.check("the answer is ephemeral", message.ephemeral, True)
        r.ok("it is titled", "Wanted posters" in text, text)
        live, collected = lines_of(message.embed.description)
        live, collected = mine(live), mine(collected)

        r.check("two live bounties plus the one whose claim was undone", len(live), 3)
        r.ok("soonest to end first", names[1] in live[0] and names[7] in live[1] and names[0] in live[2], live)
        r.ok("with the reward", "987,650,002" in live[0], live[0])
        r.ok("and when it ends", f"ends <t:{int(rows['soon'].ends_at.timestamp())}:R>" in live[0], live[0])
        if special:
            r.ok("and the special the card comes out with", special in live[2], live[2])
            r.ok("a bounty with no special names none", special not in live[0], live[0])
        r.ok("one that has not opened is not shown", not any(names[2] in line for line in live + collected))
        r.ok("one that ran out unclaimed is not shown", not any(names[3] in line for line in live + collected))

        r.check("two collected in the last 24 hours", len(collected), 2)
        r.ok("most recent first", names[4] in collected[0] and names[5] in collected[1], collected)
        r.ok("with who took it", f"<@{BASE + FIRST}>" in collected[0], collected[0])
        r.ok("each their own", f"<@{BASE + SECOND}>" in collected[1], collected[1])
        r.ok("and when", f"<t:{int(rows['fresh'].claimed_at.timestamp())}:R>" in collected[0], collected[0])
        r.ok("one collected 25 hours ago is not shown", not any(names[6] in line for line in live + collected))
        r.ok("a collected bounty has left the live list", not any(names[4] in line for line in live))
        r.ok("an undone claim is not in the collected list", not any(names[7] in line for line in collected))
        r.check("nothing was written", await Bounty.objects.acount(), world["count"])
        r.check(
            "and no player row was made for the caller",
            await Player.objects.filter(discord_id=BASE + 1).aexists(),
            False,
        )

        r.section("a list too long for the embed")
        many = [f"line {n} " + "x" * 80 for n in range(60)]
        section = Bounties.section("Up for grabs (60)", many, "nothing", BOARD_ROOM // 2)
        body = section.splitlines()
        r.ok("fits in its half of the embed", len(section) <= BOARD_ROOM // 2 + 60, len(section))
        shown = [line for line in body if line.startswith("line ")]
        r.ok("is cut at a whole line", all(line in many for line in shown) and 0 < len(shown) < 60, len(shown))
        r.check("and says how many it left out", body[-1], f"… and {60 - len(shown)} more")
        r.check(
            "a short list is shown whole",
            Bounties.section("Up for grabs (2)", ["a", "b"], "nothing", 100),
            "### Up for grabs (2)\na\nb",
        )

        r.section("nothing to show")
        r.check(
            "an empty list says so",
            Bounties.section("Up for grabs (0)", [], "No bounty is running right now.", 100),
            "### Up for grabs (0)\nNo bounty is running right now.",
        )
        await h.sync_to_async(clean_up)()
        others = await Bounty.objects.acount()
        if others == 0:
            text = (await ask()).sent[0].text()
            r.ok("no bounty at all: the live list says so", "No bounty is running right now." in text, text)
            r.ok("and so does the collected one", "Nobody collected a bounty in the last 24 hours." in text, text)
        else:
            r.note(f"{others} bounties that are not this file's are in the scratch database: empty board not asked")
    finally:
        await h.sync_to_async(clean_up)()

    r.check("no callback raised along the way", [repr(e) for e in w.errors], [])
    r.finish()


h.run(BLOCK, main)
