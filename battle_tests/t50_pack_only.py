"""
Treasures that never spawn (packs, crafts, staff gifts) in the commands that filter a collection.

`/treasures list`, `last`, `count`, `bulk_give`, `/trade bulk_add`, `/trade history` and the auction house
filters only offered enabled treasures, so a player holding a crew card could not name it. They now take
every treasure a player can own. `/treasures completion` and `compare` keep the main dex by default and
gain a view of the others.
"""

import inspect
import sys

sys.path.insert(0, "/work/battle_tests")
import harness as h  # noqa: E402
from collector_app.models import Collector  # noqa: E402
from currency_app.models import ItemBall  # noqa: E402

from ballsdex.core.utils import transformers  # noqa: E402
from ballsdex.core.utils.transformers import (  # noqa: E402
    BallObtainableTransformer,
    obtainable_ball_ids,
    obtainable_balls,
)
from ballsdex.packages.balls import cog as balls_cog  # noqa: E402
from ballsdex.packages.trade import cog as trade_cog  # noqa: E402
from bd_models.models import Ball, BallGroup, BallInstance, Player, balls, groups  # noqa: E402

BLOCK = 50
r = h.Report("t50_pack_only")
DISCORD_ID = 990_000_000_501


def transformer_of(command, name):
    """The transformer class behind an option of a slash command."""
    return type(command._params[name]._annotation) if hasattr(command._params[name], "_annotation") else None


def annotation_names(command, name):
    """The class of the transformer behind an option of a slash command, as discord.py holds it."""
    parameter = command._params[name]
    return [type(getattr(parameter, "_annotation", None)).__name__]


async def main(w: h.World):
    r.section("what counts as obtainable")
    enabled = {b.pk for b in balls.values() if b.enabled}
    disabled = {b.pk for b in balls.values() if not b.enabled}
    transformers._obtainable = (0.0, frozenset())
    ids = await obtainable_ball_ids()
    held = {
        pk
        async for pk in BallInstance.objects.filter(deleted=False, ball_id__in=disabled)
        .values_list("ball_id", flat=True)
        .distinct()
    }
    packed = {pk async for pk in ItemBall.objects.values_list("ball_id", flat=True)}
    crafted = {pk async for pk in Collector.objects.exclude(ball=None).values_list("ball_id", flat=True)}
    r.check("every enabled treasure is obtainable", enabled <= ids, True)
    r.check("a disabled treasure a player holds is obtainable", held <= ids, True)
    r.check("a disabled treasure sold in a pack is obtainable", (packed & disabled) <= ids, True)
    r.check("a disabled treasure a collector crafts is obtainable", (crafted & disabled) <= ids, True)
    nobody = disabled - held - packed - crafted
    r.check("a disabled treasure nobody was ever given stays out", nobody & ids, set())
    r.check(
        "the scratch dex really has both kinds, or this file proves nothing",
        (len(held) > 50, len(nobody) > 0),
        (True, True),
    )
    r.check(
        "the query and the cached ids agree",
        {pk async for pk in obtainable_balls().values_list("pk", flat=True)} == set(ids),
        True,
    )

    r.section("the lists offered while typing")
    listing = BallObtainableTransformer()
    await listing.maybe_refresh()
    r.check("the list holds exactly the obtainable treasures", set(listing.items) == set(ids), True)
    crew = await Ball.objects.filter(enabled=False, pk__in=held, country__icontains="Pirates").afirst()
    r.check(
        "a crew card, which is only ever crafted, is in the list", crew is not None and crew.pk in listing.items, True
    )

    r.section("the commands take them")
    Balls = (
        balls_cog.Balls
        if hasattr(balls_cog, "Balls")
        else next(v for v in vars(balls_cog).values() if inspect.isclass(v) and hasattr(v, "bulk_give"))
    )
    Trade = next(v for v in vars(trade_cog).values() if inspect.isclass(v) and hasattr(v, "bulk_add"))
    for owner, names in (
        (Balls, ("list", "last", "bulk_give", "count", "collection")),
        (Trade, ("history", "bulk_add")),
    ):
        for name in names:
            command = getattr(owner, name)
            found = annotation_names(command, "countryball")
            r.check(
                f"/{owner.__name__.lower()} {name} offers every obtainable treasure",
                "BallObtainableTransformer" in found,
                True,
            )
    for name in ("completion", "compare"):
        parameters = inspect.signature(getattr(Balls, name).callback).parameters
        r.check(
            f"/{name} has the pack_only option, off by default",
            parameters["pack_only"].default if "pack_only" in parameters else None,
            False,
        )

    r.section("the completion command players really see")
    # an extra package replaces /completion with its own layout; it is kept in this repository so that it
    # follows the same rule as the stock command
    import v2_completion.ui_ext.cog as v2_cog

    r.check("the copy of this repository is the one loaded", "/work/extra/v2_completion" in v2_cog.__file__, True)
    parameters = inspect.signature(v2_cog.V2UI.completion).parameters
    r.check(
        "it has the group filter and the pack_only option, off by default",
        ("group" in parameters, parameters["pack_only"].default if "pack_only" in parameters else None),
        (True, False),
    )
    r.check("it picks its treasures with the same helper", v2_cog.dex_emojis is balls_cog.dex_emojis, True)

    r.section("the main dex and the others, for completion and compare")
    main_dex, flag = await balls_cog.dex_emojis(False)
    r.check("by default: the enabled treasures, and nothing else", (set(main_dex) == enabled, flag), (True, False))
    others, flag = await balls_cog.dex_emojis(True)
    r.check(
        "pack_only: the disabled treasures players can own, and nothing else",
        (set(others) == (set(ids) - enabled), flag),
        (True, True),
    )
    r.check("the two never overlap", set(main_dex) & set(others), set())

    crews = next((g for g in groups.values() if g.name == "Crews"), None)
    r.check("the scratch dex has the Crews group", crews is not None, True)
    if crews is not None:
        group = await BallGroup.objects.aget(pk=crews.pk)
        members = {b.pk for b in crews.balls}
        found, flag = await balls_cog.dex_emojis(False, group=group)
        r.check(
            "a group made only of crafted treasures switches by itself",
            (flag, set(found) == (members & set(ids)), len(found) > 0),
            (True, True, True),
        )
        found_forced, _ = await balls_cog.dex_emojis(True, group=group)
        r.check("and gives what pack_only gives for that group", found == found_forced, True)
    mixed = next(
        (
            g
            for g in groups.values()
            if any(b.enabled for b in g.balls) and any(not b.enabled and b.pk in ids for b in g.balls)
        ),
        None,
    )
    if mixed is not None:
        group = await BallGroup.objects.aget(pk=mixed.pk)
        found, flag = await balls_cog.dex_emojis(False, group=group)
        r.check(
            f"a group with both kinds ({mixed.name}) stays on the main dex",
            (flag, all(balls[x].enabled for x in found), len(found) > 0),
            (False, True, True),
        )
        found, flag = await balls_cog.dex_emojis(True, group=group)
        r.check(
            "and shows its other treasures when asked",
            (flag, all(not balls[x].enabled for x in found), len(found) > 0),
            (True, True, True),
        )
    found, flag = await balls_cog.dex_emojis(False, group=None, regime=None, economy=None)
    r.check("no filter never switches by itself", flag, False)

    r.section("the owned side of a completion")
    await Player.objects.filter(discord_id=DISCORD_ID).adelete()
    player = await Player.objects.acreate(discord_id=DISCORD_ID)
    if crew is not None:
        spawning = await Ball.objects.filter(enabled=True).afirst()
        await BallInstance.objects.acreate(player=player, ball=crew)
        await BallInstance.objects.acreate(player=player, ball=spawning)
        owned_main = {
            x
            async for x in BallInstance.objects.filter(player=player, ball_id__in=list(main_dex)).values_list(
                "ball_id", flat=True
            )
        }
        owned_other = {
            x
            async for x in BallInstance.objects.filter(player=player, ball_id__in=list(others)).values_list(
                "ball_id", flat=True
            )
        }
        r.check("the main dex counts the spawning treasure and not the crew", owned_main, {spawning.pk})
        r.check("the pack-only view counts the crew and not the other", owned_other, {crew.pk})
    await Player.objects.filter(discord_id=DISCORD_ID).adelete()
    r.check("the test left no player behind", await Player.objects.filter(discord_id=DISCORD_ID).aexists(), False)


h.run(BLOCK, main)
r.finish()
