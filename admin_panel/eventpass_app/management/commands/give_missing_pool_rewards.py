"""
Give the treasures that pass rewards announced and never handed over.

Until it was fixed, a bundle set to "Give everything below" gave nothing for a line drawing from a pool ("1x Straw
Hats"): the player got the berries and the currency, and the reward was marked as claimed. Every `RewardGrant` keeps
what was really given in its summary, so the missing treasures can be told from there.

    python3 -m django give_missing_pool_rewards            # lists what is missing, writes nothing
    python3 -m django give_missing_pool_rewards --apply    # gives it

Each grant is locked, checked again and has its summary completed along with the treasure, so running this twice
gives nothing twice. What staff gave by hand in the meantime is not known here: `--skip` leaves those players out.
"""

import re
from collections import Counter, defaultdict

from django.core.management.base import BaseCommand
from django.db import transaction

from bd_models.models import Ball, BallGroup, BallInstance, BlacklistedID, Special, balls, groups, specials
from eventpass_app.models import EventPass, PassTier, Quest, RewardGrant, RewardKind, RewardLine, RewardMode, Source
from eventpass_app.rewards import GrantResult, _give_line, pool_balls

# a treasure as `GrantResult.summary` writes it: "- 1x Christmas 2026 Nami"
TREASURE_LINE = re.compile(r"^- (\d+x .+)$", re.MULTILINE)


def load_caches():
    """What drawing a treasure reads. The bot fills these when it starts, nothing does in a command."""
    balls.clear()
    balls.update({ball.pk: ball for ball in Ball.objects.all()})
    specials.clear()
    specials.update({special.pk: special for special in Special.objects.all()})
    members = defaultdict(set)
    for group_id, ball_id in BallGroup.objects.values_list("pk", "countryballs__pk"):
        if ball_id is not None:
            members[group_id].add(ball_id)
    groups.clear()
    for group in BallGroup.objects.all():
        group._ball_ids = frozenset(members[group.pk])
        groups[group.pk] = group


def missing_lines(grant: RewardGrant) -> list[RewardLine]:
    """The pool lines of this grant that gave nothing: its summary names fewer drawn treasures than it has pools."""
    if grant.reward is None or grant.reward.mode != RewardMode.ALL:
        return []
    lines = [line for line in grant.reward.lines.all() if line.kind == RewardKind.TREASURE]
    pools = [line for line in lines if line.is_pool]
    if not pools:
        return []
    given = Counter(TREASURE_LINE.findall(grant.summary))
    given.subtract(Counter(str(line) for line in lines if not line.is_pool))
    drawn = sum(count for count in given.values() if count > 0)
    return pools[drawn:]


def give_frame_of_the_day(instance: BallInstance):
    """The frame running today, which the bot gives every treasure it creates and a command does not."""
    try:
        from frames.package.cog import frame_of_new_treasure, settle_new_frame
    except ImportError:
        return
    if instance.extra_data:
        return
    frame = frame_of_new_treasure(instance)
    if not frame:
        return
    instance.extra_data = frame
    settle_new_frame(instance)
    instance.save(update_fields=("extra_data", "special"))


class Command(BaseCommand):
    help = "Give the treasures that pass rewards drawing from a pool announced and never handed over."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Give the treasures. Without it, only list them.")
        parser.add_argument("--event-pass", default="", help="Only this pass, by name.")
        parser.add_argument(
            "--skip", type=int, nargs="*", default=[], metavar="DISCORD_ID", help="Players to leave out."
        )

    def handle(self, *args, **options):
        load_caches()
        passes = EventPass.objects.all()
        if options["event_pass"]:
            passes = passes.filter(name=options["event_pass"])
        grants = (
            RewardGrant.objects.filter(event_pass__in=passes, reward__mode=RewardMode.ALL)
            .select_related("event_pass", "reward", "player")
            .prefetch_related("reward__lines__exclude_balls")
            .order_by("pk")
        )
        names = {(Source.QUEST, pk): name for pk, name in Quest.objects.values_list("pk", "name")}
        names.update({(Source.TIER, pk): name for pk, name in PassTier.objects.values_list("pk", "name")})
        left_out = set(options["skip"]) | set(BlacklistedID.objects.values_list("discord_id", flat=True))

        owed, skipped = defaultdict(list), 0
        for grant in grants:
            if not missing_lines(grant):
                continue
            if grant.player.discord_id in left_out:
                skipped += 1
                continue
            name = names.get((grant.source, grant.source_id), "end of the pass")  # pyright: ignore[reportArgumentType, reportCallIssue]
            owed[f"{grant.event_pass.name} / {name}"].append(grant)

        for name, claims in sorted(owed.items()):
            lines = missing_lines(claims[0])
            what = ", ".join(f"{line} ({len(pool_balls(line))} possible)" for line in lines)
            self.stdout.write(f"{name}: {len(claims)} claim(s) without {what}")
            for grant in claims:
                self.stdout.write(f"    {grant.player.discord_id}  claimed {grant.granted_at:%Y-%m-%d %H:%M}")
        total = sum(len(claims) for claims in owed.values())
        players = {grant.player_id for claims in owed.values() for grant in claims}
        self.stdout.write(f"{total} claim(s) of {len(players)} player(s) incomplete, {skipped} left out")
        if not options["apply"]:
            self.stdout.write("DRY RUN, nothing given (--apply to give)")
            return

        given = 0
        for name, claims in sorted(owed.items()):
            for grant in claims:
                for text in self.complete(grant.pk):
                    given += 1
                    self.stdout.write(f"{grant.player.discord_id}  {name}: {text}")
        self.stdout.write(f"{given} reward line(s) given")

    @transaction.atomic
    def complete(self, grant_id: int) -> list[str]:
        """Give what one grant still misses, and write it in its summary."""
        # `of`: the reward is nullable, Postgres refuses to lock the outer side of that join
        grant = (
            RewardGrant.objects.select_for_update(of=("self",)).select_related("event_pass", "reward").get(pk=grant_id)
        )
        result = GrantResult()
        for line in missing_lines(grant):
            _give_line(result, line, grant.player_id, grant.event_pass, grant.reward, None, None)  # pyright: ignore[reportArgumentType]
        if not result.lines:
            return []
        for instance in result.instances:
            give_frame_of_the_day(instance)
        grant.summary = "\n".join(filter(None, (grant.summary, result.summary)))
        grant.save(update_fields=("summary",))
        return result.lines
