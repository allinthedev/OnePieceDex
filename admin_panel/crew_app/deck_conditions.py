"""
What can be asked of the deck a player fought a battle with, written once for the two systems that ask it.

A quest of an event pass and a rule of a crew war both want to say "a win with this character", "with a team
made up entirely of this group", "with nothing rarer than T20 in the team". The test lives here so that the two
can never drift apart, and so do the words players read for it, because the rarity scale runs backwards (a
LOWER number is a RARER treasure) and every sentence about it has to say which way it goes.

Everything is read from the battle events of `ballsdex.core.game_events`: `instances` holds the characters of
the player's own deck, `deck_size` how many there were, `opponent_ball_ids` the dex ids of the other deck.
Rarities and groups come from the caches the bot fills at startup, so nothing here ever queries the database.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from bd_models.models import balls, groups

if TYPE_CHECKING:
    from bd_models.models import BallInstance

__all__ = ("RARITY_SCALE", "DeckConditions", "deck_matches", "describe", "faced_rarer_deck", "rarity_range_text")

# said next to every rarity threshold a player reads
RARITY_SCALE = "the lower the rarity number, the rarer"


@dataclass(frozen=True)
class DeckConditions:
    """
    The conditions a deck has to meet. Every one left empty asks for nothing.

    `ball_id` is met by one character of the deck. The other three are about the whole team: every character
    has to belong to the group, and every character's rarity has to be at or above `min_rarity` (as common or
    more common) and at or below `max_rarity` (as rare or rarer).
    """

    ball_id: int | None = None
    group_id: int | None = None
    min_rarity: float | None = None
    max_rarity: float | None = None

    @property
    def whole_deck(self) -> bool:
        """Whether anything is asked of every character rather than of one of them."""
        return bool(self.group_id) or self.min_rarity is not None or self.max_rarity is not None

    @property
    def named(self) -> int:
        """How many conditions are set, which is how specific a war rule carrying them is."""
        return sum((bool(self.ball_id), bool(self.group_id), self.min_rarity is not None, self.max_rarity is not None))

    def __bool__(self) -> bool:
        return bool(self.named)


def _rarity(ball_id: int) -> float | None:
    ball = balls.get(ball_id)
    return ball.rarity if ball is not None else None


def deck_matches(conditions: DeckConditions, instances: Sequence[BallInstance], deck_size: int = 0) -> bool:
    """
    Whether the deck a player fought with meets the conditions.

    A condition on the whole team is never met by an empty deck: "all of nothing" is true in logic and wrong in
    a game, and an event whose cards could not be read must not hand out a reward for a team nobody saw. For
    the same reason a deck with fewer cards left than it was played with (a card deleted since) fails those
    conditions, since the missing card cannot be vouched for.
    """
    if not conditions:
        return True
    if conditions.ball_id and not any(instance.ball_id == conditions.ball_id for instance in instances):
        return False
    if not conditions.whole_deck:
        return True
    if not instances or len(instances) < deck_size:
        return False
    group = groups.get(conditions.group_id) if conditions.group_id else None
    if conditions.group_id and group is None:
        return False
    for instance in instances:
        if group is not None and instance.ball_id not in group._ball_ids:
            return False
        if conditions.min_rarity is None and conditions.max_rarity is None:
            continue
        rarity = _rarity(instance.ball_id)
        if rarity is None:
            return False
        if conditions.min_rarity is not None and rarity < conditions.min_rarity:
            return False
        if conditions.max_rarity is not None and rarity > conditions.max_rarity:
            return False
    return True


def average_rarity(ball_ids: Iterable[int]) -> float | None:
    """The mean rarity value of these characters, None when there are none or one of them is unknown."""
    rarities = [_rarity(ball_id) for ball_id in ball_ids]
    if not rarities or any(rarity is None for rarity in rarities):
        return None
    return sum(rarities) / len(rarities)  # type: ignore[arg-type]


def faced_rarer_deck(instances: Sequence[BallInstance], opponent_ball_ids: Iterable[int]) -> bool:
    """
    Whether the opponent's deck was rarer than the player's own.

    The two decks are compared on the average rarity value of their characters, and the opponent's has to be
    strictly lower, a lower value being rarer. The average rather than the rarest card: one legend carried by
    four commons is not a rare deck, and a single card should not decide for the whole team. It also compares
    decks of different sizes fairly. Two decks of the same average are equals, and beating an equal is not
    beating a rarer deck. Either deck being empty or unreadable means there is nothing to compare.
    """
    own = average_rarity(instance.ball_id for instance in instances)
    theirs = average_rarity(opponent_ball_ids)
    if own is None or theirs is None:
        return False
    return theirs < own


def rarity_range_text(min_rarity: float | None, max_rarity: float | None) -> str:
    """
    A rarity threshold in the words players use, with the direction of the scale spelled out.

    Players call a treasure of rarity 20 a "T20". "T20 or more common" is rarity 20 and above, "T20 or rarer"
    is rarity 20 and below.
    """
    if min_rarity is not None and max_rarity is not None:
        if min_rarity == max_rarity:
            return f"exactly T{min_rarity:g}"
        return f"between T{max_rarity:g} and T{min_rarity:g} (rarity {min_rarity:g} to {max_rarity:g}; {RARITY_SCALE})"
    if min_rarity is not None:
        return f"T{min_rarity:g} or more common (rarity {min_rarity:g} or above; {RARITY_SCALE})"
    if max_rarity is not None:
        return f"T{max_rarity:g} or rarer (rarity {max_rarity:g} or below; {RARITY_SCALE})"
    return ""


def describe(conditions: DeckConditions, *, ball_name: str = "", group_name: str = "") -> list[str]:
    """
    The conditions as phrases that follow "Win a battle": "with Nami in your deck", "with a team made up
    entirely of Straw Hats characters". The caller joins them, and names the character and the group, since it
    is the one holding the rows they are read from.
    """
    phrases = []
    if conditions.ball_id:
        phrases.append(f"with {ball_name or 'a given character'} in your deck")
    if conditions.group_id:
        phrases.append(f"with a team made up entirely of {group_name or 'one group'} characters")
    if conditions.min_rarity is not None or conditions.max_rarity is not None:
        phrases.append(
            f"with every character of your team {rarity_range_text(conditions.min_rarity, conditions.max_rarity)}"
        )
    return phrases
