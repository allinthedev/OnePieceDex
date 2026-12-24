from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from django.db import connection

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

TREASURE_TYPES = ("fruit", "character", "ship", "weapon")


@dataclass(frozen=True)
class Context:
    """
    What every stats module is given.

    Attributes
    ----------
    year: int
        The edition.
    start: datetime
        Start of the period, inclusive, timezone-aware (UTC).
    freeze: datetime
        End of the period, exclusive, timezone-aware (UTC).
    excluded: frozenset[int]
        `player.id` of accounts kept out of ranks and records.
    names: dict[int, str]
        `player.id` to the Discord name frozen for the page, for players whose profile is public.
        A player missing from it is shown anonymously.
    """

    year: int
    start: "datetime"
    freeze: "datetime"
    excluded: frozenset[int] = frozenset()
    names: dict[int, str] = field(default_factory=dict)

    def rows(self, sql: str, params: "Sequence[Any] | dict[str, Any] | None" = None) -> list[tuple]:
        """
        Run a read-only query and return its rows. `%(start)s` and `%(freeze)s` are always available
        when `params` is a dict or left out.
        """
        if params is None or isinstance(params, dict):
            params = {"start": self.start, "freeze": self.freeze, **(params or {})}
        with connection.cursor() as cursor:
            cursor.execute(sql, params)
            return cursor.fetchall()

    def name_of(self, player_id: int | None) -> str | None:
        return self.names.get(player_id) if player_id is not None else None


def treasure(ball_id: int, name: str, kind: str | None, rarity: str | None, image: str | None) -> dict[str, Any]:
    """
    The shape the page expects for a treasure. `image` is the spawn art path under MEDIA, or None.
    """
    return {"ball_id": ball_id, "name": name, "type": kind, "rarity": rarity, "image": image}
