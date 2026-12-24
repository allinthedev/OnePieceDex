"""
The head start a hunt gives to the players who did not claim anything in the one before it.

Whoever took a stone in the previous hunt waits when the next one opens: 24 hours by default,
counted from the start of the new hunt, so the wait ends at the same moment for all of them. A
hunt too short to carry that wait holds them back for a share of its own length instead.

Three notions decide who waits and for how long, and each is read off what the hunts hold:

- the previous hunt is the one that began last before this one starts, among the hunts in which
  a stone had been claimed by then. Dates decide, never ids: a hunt created early and scheduled
  late is not older than one created after it and run first. A hunt nobody claimed anything in
  is passed over, which also keeps a draft with a date on it from standing in for the real one;
- having claimed means having handed a set in oneself, in that hunt, before this one started.
  In a crew hunt that is the member who handed the set in, not the whole crew the stone went to;
- the wait counts from this hunt's start date. A hunt with no start date was never launched at a
  moment anybody could count from, so it holds nobody back.

Reading a hunt, opening a stone and seeing what it asks for are untouched: only the hand-in is.
"""

from datetime import datetime, timedelta

from django.db.models import Exists, OuterRef
from django.db.models.functions import Coalesce
from django.utils import timezone

from bd_models.models import Player
from hunt_app.models import Hunt, PoneglyphClaim


def wait_of(hunt: Hunt) -> timedelta | None:
    """
    How long this hunt holds previous claimers back from its start, or None when it does not.

    A hunt that ends before the full wait is over, or at that very moment, would shut them out
    altogether. That one uses its percentage: 30% of a 10-hour hunt is a 3-hour wait.
    """
    if not hunt.previous_claimers_wait_hours or hunt.starts_at is None:
        return None
    wait = timedelta(hours=hunt.previous_claimers_wait_hours)
    if hunt.ends_at is not None:
        span = hunt.ends_at - hunt.starts_at
        if span <= wait:
            wait = span * hunt.short_hunt_wait_percent / 100
    return wait if wait > timedelta(0) else None


def wait_ends_at(hunt: Hunt) -> datetime | None:
    """The moment previous claimers may hand a set in, the same for all of them."""
    wait = wait_of(hunt)
    return hunt.starts_at + wait if wait is not None and hunt.starts_at is not None else None


def previous_hunt(hunt: Hunt) -> Hunt | None:
    """The hunt that began last before this one starts, among those a stone was claimed in by then."""
    if hunt.starts_at is None:
        return None
    claimed = PoneglyphClaim.objects.filter(poneglyph__hunt=OuterRef("pk"), claimed_at__lt=hunt.starts_at)
    return (
        Hunt.objects.exclude(pk=hunt.pk)
        # a hunt left without a start date began, as far as anybody can tell, when it was created
        .annotate(began=Coalesce("starts_at", "created_at"))
        .filter(Exists(claimed), began__lt=hunt.starts_at)
        .order_by("-began", "-pk")
        .first()
    )


def previous_claims(hunt: Hunt, previous: Hunt):
    """The claims of the previous hunt that count: the ones made before this hunt started."""
    return PoneglyphClaim.objects.filter(poneglyph__hunt=previous, claimed_at__lt=hunt.starts_at)


def held_back(hunt: Hunt, player: Player, at: datetime | None = None) -> tuple[datetime, Hunt] | None:
    """
    Until when this player has to wait before handing a set in, and the hunt that earned them the
    wait. None when they are free to claim, which is everybody once the wait is over.
    """
    until = wait_ends_at(hunt)
    if until is None or (at or timezone.now()) >= until:
        return None
    previous = previous_hunt(hunt)
    if previous is None or not previous_claims(hunt, previous).filter(player=player).exists():
        return None
    return until, previous


def refusal(until: datetime, previous: Hunt) -> str:
    """What a player still in their wait is told, with the moment it ends as Discord counts it down."""
    return (
        f"You claimed a stone in **{previous.name}**, so the other players get a head start on this "
        f"hunt. You can hand a set in <t:{int(until.timestamp())}:R>. Nothing was handed in."
    )
