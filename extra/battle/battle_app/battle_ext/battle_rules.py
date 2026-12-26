"""
The rules a battle is proposed with: what may be put in a deck, characters and what they are handed alike.

They are set once, by `/battle start`, and kept in the battle's state under `rules`: a small dict holding
only what the challenger asked for, so a battle proposed without any carries nothing and behaves as battles
always did. Both players are bound by them, the challenger included.

Everything that has to know whether a treasure may come in asks `refusal`, and gets either None or the
sentence to tell the player. One place decides, so the list offered while typing, the commands, a preset
and the last check at Ready cannot disagree. A new rule is a new key in the dict, a few lines in `refusal`
and a line in `summary`: nothing that calls them has to change.

Only rarity is ruled on for now. In this dex a treasure's rarity is a rank: 1 is the rarest there is, and the
number goes up as treasures get more common. So `min_rarity` is the RAREST treasure allowed and `max_rarity`
the most common one, which is the wrong way round for anybody reading "minimum" as "weakest": every sentence
written here for a player says which way the scale goes.

Plain values in, plain values out, and no import from Django: the state is JSON, and this can be read and
tested on its own.
"""

from typing import Any, Protocol

MIN_RARITY = "min_rarity"
MAX_RARITY = "max_rarity"
# said wherever a range of rarities is shown to a player
SCALE = "the lower the number, the rarer the treasure"


class Treasure(Protocol):
    """What is read of a treasure to rule on it: `Ball` has both."""

    country: str
    rarity: float


def number(value: float) -> str:
    """A rarity as a player reads it: 5 rather than 5.0, and 12.5 left as it is."""
    return f"{value:g}"


def make(min_rarity: float | None = None, max_rarity: float | None = None) -> dict[str, Any]:
    """The rules as they are kept in a battle's state: only the ones that were asked for."""
    rules: dict[str, Any] = {}
    if min_rarity is not None:
        rules[MIN_RARITY] = min_rarity
    if max_rarity is not None:
        rules[MAX_RARITY] = max_rarity
    return rules


def of(state: dict) -> dict[str, Any]:
    """The rules of a battle, read from its state. Empty for a battle proposed without any."""
    return state.get("rules") or {}


def contradiction(rules: dict[str, Any]) -> str | None:
    """Why these rules cannot be played by, None when they can: said to whoever proposes them."""
    low, high = rules.get(MIN_RARITY), rules.get(MAX_RARITY)
    if low is not None and high is not None and low > high:
        return (
            f"These rules leave nothing to play with: `min_rarity` ({number(low)}) is the rarest treasure "
            f"allowed and `max_rarity` ({number(high)}) the most common one, so `min_rarity` cannot be the "
            f"higher of the two. Remember, {SCALE}."
        )
    return None


def rarity_range(rules: dict[str, Any]) -> str | None:
    """
    The rarities these rules take, in words that follow "the rules take". None when they say nothing
    about rarity.
    """
    low, high = rules.get(MIN_RARITY), rules.get(MAX_RARITY)
    if low is None and high is None:
        return None
    if low is None:
        return f"nothing more common than rarity **{number(high)}**"  # pyright: ignore[reportArgumentType]
    if high is None:
        return f"nothing rarer than rarity **{number(low)}**"
    if low == high:
        return f"only rarity **{number(low)}**"
    return f"only rarities from **{number(low)}** to **{number(high)}**"


def refusal(rules: dict[str, Any], treasure: Treasure) -> str | None:
    """
    Why this treasure may not be put in a deck under these rules, None when it may.

    The one question every way into a deck asks, for a character, a weapon and a devil fruit alike.
    """
    low, high = rules.get(MIN_RARITY), rules.get(MAX_RARITY)
    rarity = treasure.rarity
    if low is not None and rarity < low:
        fault = "too rare"
    elif high is not None and rarity > high:
        fault = "too common"
    else:
        return None
    return (
        f"**{treasure.country}** is {fault} for this battle: its rarity is **{number(rarity)}**, and the rules "
        f"take {rarity_range(rules)} ({SCALE})."
    )


def summary(rules: dict[str, Any]) -> list[str]:
    """The rules as the Battle Plan shows them, one line each. Empty when there are none."""
    lines = []
    allowed = rarity_range(rules)
    if allowed is not None:
        lines.append(f"{allowed}, for characters, weapons and devil fruits alike ({SCALE})")
    return lines


def lookups(rules: dict[str, Any], prefix: str = "ball__") -> dict[str, Any]:
    """
    The same rules as filters on a queryset of cards, for the lists offered while typing.

    Only ever a convenience: what is picked or typed by hand past the list is still put to `refusal`.
    """
    filters: dict[str, Any] = {}
    if rules.get(MIN_RARITY) is not None:
        filters[f"{prefix}rarity__gte"] = rules[MIN_RARITY]
    if rules.get(MAX_RARITY) is not None:
        filters[f"{prefix}rarity__lte"] = rules[MAX_RARITY]
    return filters
