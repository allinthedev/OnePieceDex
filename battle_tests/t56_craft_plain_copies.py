"""
A collector recipe naming no special asks for the plain copies.

A line naming neither a special nor a frame used to count every copy of the treasure, and the claim spent
them most recent first, so a special caught during a running event was the first thing a craft ate. A player
lost a Christmas 2026 Ratatoskr (Squirrel) to the Ratatoskr recipe on 2026-12-07.

The scenario below is that loss: a recipe asking for three copies, a player holding two plain ones and two
specials, and the specials deliberately the most recent of the four. The specials must not be counted, must
not be spent, and the browse count must give the same answer as the claim.

Not covered here: a line naming a frame, which still counts every copy wearing that frame whatever special
it carries, and only spends the plain ones first.
"""

import sys
from datetime import timedelta

sys.path.insert(0, "/work/battle_tests")
import harness as h  # noqa: E402
from collector_app.models import (  # noqa: E402
    Collector,
    CollectorInstance,
    CollectorRequirement,
    CollectorTier,
    CollectorTierLevel,
)
from collector_ext.package.requirements import (  # noqa: E402
    claim_tier,
    counting_rules,
    evaluate_requirements,
    owned_counts,
    tier_requirements,
)
from django.utils import timezone  # noqa: E402

from bd_models.models import BallInstance, Player  # noqa: E402

BLOCK = 56
r = h.Report("t56_craft_plain_copies")
BASE = h.ID_ROOT + BLOCK * 1000
PREFIX = "ZZTEST56 "
NAME = f"{PREFIX}collector"
LEVEL = f"{PREFIX}tier"


def a_special_no_card_wears() -> int | None:
    """
    A special that no tier hands out, so `collector_cards()` holds no pair of it and the copies wearing it are
    plain copies of the treasure as far as every recipe is concerned.
    """
    taken = set(CollectorTier.objects.filter(no_special=False).values_list("special_id", flat=True))
    taken |= set(CollectorTierLevel.objects.values_list("special_id", flat=True))
    return next((pk for pk in sorted(h.SPECIAL.values()) if pk not in taken), None)


def clean_up():
    CollectorInstance.objects.filter(collector__name=NAME).delete()
    CollectorRequirement.objects.filter(collector__name=NAME).delete()
    CollectorTier.objects.filter(collector__name=NAME).delete()
    Collector.objects.filter(name=NAME).delete()
    CollectorTierLevel.objects.filter(name=LEVEL).delete()
    BallInstance.all_objects.filter(player__discord_id__gte=BASE).delete()
    Player.objects.filter(discord_id__gte=BASE).delete()


def scenario() -> dict:
    out: dict = {}
    ball_id = min(h.BALL.values())
    special_id = a_special_no_card_wears()
    out["special_found"] = special_id is not None
    if special_id is None:
        return out

    player = Player.objects.create(discord_id=BASE + 1)
    level = CollectorTierLevel.objects.create(
        name=LEVEL, position=1, claimable=True, monitored=False, repeatable=False, count_every_copy=False
    )
    collector = Collector.objects.create(name=NAME, ball_id=ball_id)
    tier = CollectorTier.objects.create(collector=collector, level=level, no_special=True, tradeable=True, enabled=True)
    requirement = CollectorRequirement.objects.create(
        collector=collector, level=level, ball_id=ball_id, special=None, amount=3, delete_balls=True
    )

    def give(count: int, special_pk: int | None = None) -> list[int]:
        return [
            BallInstance.objects.create(player=player, ball_id=ball_id, special_id=special_pk).pk for _ in range(count)
        ]

    plain = give(2)
    specials = give(2, special_id)
    now = timezone.now()
    # the trap: the specials are the most recent copies, which is what `-catch_date` used to pick first
    BallInstance.objects.filter(pk__in=plain).update(catch_date=now - timedelta(days=2))
    BallInstance.objects.filter(pk__in=specials).update(catch_date=now)
    out["plain"], out["specials"] = sorted(plain), sorted(specials)

    rules = counting_rules()
    requirements = tier_requirements(tier)
    status = evaluate_requirements(player.pk, requirements, rules)[0]
    out["owned_two_of_four"] = status.owned
    out["met_with_two"] = status.met
    out["browse_count"] = owned_counts(player.pk, rules).count(requirement)
    out["label"] = status.label()
    out["claim_with_two"] = claim_tier(player.pk, tier.pk, None).status

    third = BallInstance.objects.create(player=player, ball_id=ball_id, special=None)
    BallInstance.objects.filter(pk=third.pk).update(catch_date=now - timedelta(days=1))
    out["plain"] = sorted(plain + [third.pk])
    status = evaluate_requirements(player.pk, requirements, counting_rules())[0]
    out["owned_three_plain"] = status.owned
    out["browse_count_three"] = owned_counts(player.pk).count(requirement)

    result = claim_tier(player.pk, tier.pk, None)
    out["claim_with_three"] = result.status
    out["card_is_plain"] = result.card is not None and result.card.special_id is None
    spent = BallInstance.all_objects.filter(pk__in=out["plain"], deleted=True)
    out["spent"] = sorted(spent.values_list("pk", flat=True))
    out["specials_spent"] = BallInstance.all_objects.filter(pk__in=out["specials"], deleted=True).count()
    out["specials_alive"] = BallInstance.objects.filter(pk__in=out["specials"]).count()
    return out


async def main(w: h.World):
    try:
        out = await h.sync_to_async(scenario)()
    finally:
        await h.sync_to_async(clean_up)()

    r.section("the scratch dex can prove something")
    r.check("a special no collector card wears was found", out.get("special_found"), True)
    if not out.get("special_found"):
        r.finish()
        return

    r.section("a line naming no special counts the plain copies")
    r.check("two plain and two specials count as two", out["owned_two_of_four"], 2)
    r.check("two is not the three the recipe asks for", out["met_with_two"], False)
    r.check("the browse count gives the same answer as the claim", out["browse_count"], 2)
    r.check("the line says which copies it wants", "plain" in out["label"], True)
    r.check("the claim refuses, the specials do not fill the gap", out["claim_with_two"], "missing")

    r.section("the claim spends the plain copies and spares the specials")
    r.check("a third plain copy meets the recipe", out["owned_three_plain"], 3)
    r.check("the browse count follows", out["browse_count_three"], 3)
    r.check("the card is claimed", out["claim_with_three"], "claimed")
    r.check("the card itself wears no special", out["card_is_plain"], True)
    r.check("the three plain copies are the ones spent", out["spent"], out["plain"])
    r.check("no special was spent, newest though they were", out["specials_spent"], 0)
    r.check("both specials are still in the inventory", out["specials_alive"], 2)

    r.check("no callback raised along the way", [repr(e) for e in w.errors], [])
    r.finish()


h.run(BLOCK, main)
