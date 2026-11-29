"""
Getting into a crew, out of one, and everybody out at once when a war opens.

A crew holds a limited number of players, one figure for all of them, set in the panel. Whether there is a
seat left is only true for an instant, so it is decided here, under a lock on the crew, rather than by
whatever a menu showed when it was opened: two players reaching for the last seat are taken one after the
other, and the second is told the crew is full.

Emptying the crews is the other half of the same idea. A war that asks for it takes everyone out the moment it
opens, so that the sides are picked again under the limit. It is stamped on the war in the same transaction
that removes the memberships: it happens once, and a bot stopped halfway has done either all of it or none.

Everything that writes is synchronous, because a transaction is, and has an async twin for the bot.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from asgiref.sync import sync_to_async
from django.db import transaction
from django.db.models import Count, Exists, OuterRef

from .models import (
    Crew,
    CrewMembership,
    CrewRolePending,
    CrewSettings,
    CrewWar,
    CrewWarEntry,
    CrewWarPayout,
    CrewWarReward,
)

log = logging.getLogger("ballsdex.crew")


class CrewFull(Exception):
    """The crew a player reached for already holds as many members as a crew can."""

    def __init__(self, crew: Crew, size: int, limit: int):
        super().__init__(f"{crew.name} is full ({size}/{limit})")
        self.crew = crew
        self.size = size
        self.limit = limit

    @property
    def message(self) -> str:
        """What the player is told."""
        return (
            f"**{self.crew.name}** is full: it holds **{self.size}** members and a crew takes "
            f"**{self.limit}** at most. Pick another crew, or try again once a seat is free."
        )


@dataclass(frozen=True)
class Joined:
    """What a pick changed: the crew the player was in the instant before, None when they were in none."""

    crew: Crew
    previous_crew_id: int | None

    @property
    def changed(self) -> bool:
        return self.previous_crew_id != self.crew.pk


@dataclass(frozen=True)
class Seats:
    """How full the crews are, for the places that show it. A picture of one moment, never a promise."""

    limit: int = 0
    sizes: dict[int, int] = field(default_factory=dict)
    # said to a player with no crew when the running war is the reason they have none
    notice: str = ""

    def size(self, crew_id: int) -> int:
        return self.sizes.get(crew_id, 0)

    def is_full(self, crew_id: int) -> bool:
        return bool(self.limit) and self.size(crew_id) >= self.limit

    def count(self, crew_id: int) -> str:
        """The head count as it is written everywhere: "12 / 20", or "12" when crews have no limit."""
        return f"{self.size(crew_id)} / {self.limit}" if self.limit else str(self.size(crew_id))


def join(player_id: int, crew_id: int) -> Joined:
    """
    Put a player in a crew, taking them out of the one they were in. Raises `CrewFull` when there is no seat.

    The crew's row is locked for the length of the count and the write, which is what makes the count worth
    anything: a second player picking the same crew waits here, and counts once the first is in.

    A player already in the crew stays in it whatever the limit says, so lowering the limit under the size
    of a crew turns nobody out. Where they were before is read here too, not taken from the caller: a menu
    left open through a reset still believes the player flies their old flag.
    """
    with transaction.atomic():
        crew = Crew.objects.select_for_update().get(pk=crew_id)
        previous = CrewMembership.objects.filter(player_id=player_id).values_list("crew_id", flat=True).first()
        if previous == crew.pk:
            return Joined(crew, previous)
        limit = CrewSettings.load().max_members
        if limit:
            size = CrewMembership.objects.filter(crew_id=crew.pk).count()
            if size >= limit:
                raise CrewFull(crew, size, limit)
        CrewMembership.objects.update_or_create(player_id=player_id, defaults={"crew": crew})
    return Joined(crew, previous)


def leave(player_id: int) -> bool:
    """Take a player out of their crew. Returns whether they were in one."""
    deleted, _ = CrewMembership.objects.filter(player_id=player_id).delete()
    return bool(deleted)


def seats() -> Seats:
    """The limit and every crew's head count, with the word about a reset when one explains an empty hand."""
    sizes = dict(CrewMembership.objects.values("crew_id").annotate(size=Count("pk")).values_list("crew_id", "size"))
    notice = ""
    emptied = CrewWar.objects.filter(enabled=True, reset_crews=True, crews_reset_at__isnull=False)
    war = next((war for war in emptied.order_by("-crews_reset_at") if war.is_live()), None)
    if war is not None:
        notice = f"Every crew was emptied when **{war.name}** started"
    return Seats(limit=CrewSettings.load().max_members, sizes=sizes, notice=notice)


@dataclass(frozen=True)
class Emptied:
    """What opening a war took away."""

    members: int
    roles: int
    # earlier wars whose crew rungs were never paid: they go by the flag flown at the payout, and
    # there is none left to go by
    unpaid: tuple[str, ...] = ()


def wars_to_open(now) -> list[CrewWar]:
    """
    The wars inside their dates that have yet to empty the crews.

    Read from the two dates and the stamp, never from a clock in memory, so a bot that was down when a war
    started opens it on the first pass after coming back. A war that ran its whole length while the bot was
    away is left alone: emptying the crews for a war that is already over would serve nobody.
    """
    waiting = CrewWar.objects.filter(enabled=True, reset_crews=True, crews_reset_at__isnull=True)
    return [war for war in waiting.order_by("starts_at", "pk") if war.in_window(now)]


def empty_crews(war_id: int, now) -> Emptied | None:
    """
    Take every player out of their crew for a war that opens, once. None when it was already done.

    The stamp is written first and only while the war still has none, so of two passes reaching here
    together one finds nothing to claim. It commits together with the removal, never before it: a war is
    live for scoring from the stamp on, and by then nobody is in a crew.

    Nothing is said on the event bus. Leaving is not an event, and the players did not join anything;
    their next pick is dispatched as a join like any other.

    Only the memberships go. The points of earlier wars are lines of their own, each carrying the crew it
    was scored for, and so are the sleigh's gifts and a hunt's finishes: all of that stays as it was.
    """
    with transaction.atomic():
        claimed = CrewWar.objects.filter(pk=war_id, reset_crews=True, crews_reset_at__isnull=True).update(
            crews_reset_at=now
        )
        if not claimed:
            return None
        # the players wearing a crew's role, written down before the memberships that say so are gone
        carrying = CrewMembership.objects.filter(crew__role_id__isnull=False)
        wearers = [int(discord_id) for discord_id in carrying.values_list("player__discord_id", flat=True)]
        CrewRolePending.objects.bulk_create(
            [CrewRolePending(discord_id=discord_id) for discord_id in wearers], ignore_conflicts=True
        )
        members, _ = CrewMembership.objects.all().delete()
        crew_rungs = CrewWarReward.objects.filter(war=OuterRef("pk"), scope=CrewWarReward.Scope.CREW)
        unpaid = tuple(
            CrewWar.objects.exclude(pk=war_id)
            .filter(Exists(crew_rungs), Exists(CrewWarEntry.objects.filter(war=OuterRef("pk"))))
            .exclude(Exists(CrewWarPayout.objects.filter(reward__war=OuterRef("pk"))))
            .values_list("name", flat=True)
        )
    return Emptied(members=members, roles=len(wearers), unpaid=unpaid)


ajoin = sync_to_async(join)
aleave = sync_to_async(leave)
aseats = sync_to_async(seats)
awars_to_open = sync_to_async(wars_to_open)
aempty_crews = sync_to_async(empty_crews)
