"""
Pure calculation helpers for the Augment feature.

Kept separate from models.py and the cog so the price and the stats an augment gives can be read (and
adjusted) in one place, independently of Discord or Django plumbing. Every figure comes from
`AugmentSettings`: nothing here is a tuning constant.

The rule: an augment adds a fixed number of points to a treasure's attack and health bonuses, a treasure
takes a limited number of them, and each one costs more than the one before. A special the panel lists
(`AugmentSpecialSurcharge`) adds the same flat number of berries to every one of them.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bd_models.models import Ball

    from .models import AugmentSettings


def stat_points(ball: "Ball") -> int:
    """A treasure's own attack and health added together, as the dex lists them."""
    return max(0, ball.attack) + max(0, ball.health)


def first_cost(settings: "AugmentSettings", ball: "Ball") -> int:
    """
    Berry cost of a treasure's first augment.

    It follows the treasure's own stats because that is what an augment multiplies: one more percent on
    700 points weighs seven times what it does on 100, and is priced seven times as much.
    """
    return max(1, settings.min_first_cost, round(settings.cost_per_stat_point * stat_points(ball)))


def cost(settings: "AugmentSettings", ball: "Ball", level: int) -> int:
    """
    Berry cost of the next augment of a treasure that has already taken `level` of them.

    This is the price every treasure of that kind pays. What a special adds on top is not in it: see
    `with_surcharge`.
    """
    return max(1, round(first_cost(settings, ball) * (1 + settings.cost_growth_percent / 100) ** level))


def with_surcharge(price: int, surcharge: int) -> int:
    """
    What a treasure pays for an augment priced `price` when its special carries a surcharge.

    The surcharge is added to the price as it stands, growth included: it is the same number of berries on
    the first augment and on the last, which is what the panel is told it enters.
    """
    return price + max(0, surcharge)


def total_cost(settings: "AugmentSettings", ball: "Ball", level: int = 0, surcharge: int = 0) -> int:
    """
    What it costs to take a treasure from `level` augments to as many as one can hold.

    `surcharge` is what the treasure's special adds to each of them.
    """
    return sum(with_surcharge(cost(settings, ball, step), surcharge) for step in range(level, settings.max_augments))


def raised(bonus: int, step: int, ceiling: int) -> int:
    """
    A stat bonus after one augment: `step` points higher, without passing `ceiling`.

    A bonus already at or above the ceiling is returned as it is. An augment never lowers anything, so a
    treasure staff made stronger than the ceiling is not cut down to it.
    """
    return max(bonus, min(ceiling, bonus + step))
