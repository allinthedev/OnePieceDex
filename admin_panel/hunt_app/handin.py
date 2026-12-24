"""
Which treasures a hand-in costs, and the hand-in itself.

A stone that consumes its set destroys cards, and that is the one thing in a hunt nobody can take
back. So the copies that go are named before the player agrees, the player may swap them for other
copies they hold, and what is consumed is exactly what was agreed to or nothing at all: the claim
and the cards are written in one transaction, after everything has been read again under a lock.

Kept apart from the cog because a transaction cannot be held open across an await. This is the
half that talks to the database in one go; the cog calls it from a thread.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from crew_app.models import CrewMembership
from django.db import IntegrityError, models, transaction
from django.db.models import Case, IntegerField, Q, Value, When
from django.utils import timezone

from bd_models.models import FRAMED, BallInstance, Player
from hunt_app import headstart
from hunt_app.models import Poneglyph, PoneglyphClaim, PoneglyphRequirement
from settings.models import settings

# how long a card stays locked by a trade before the lock is treated as stale, as the trade package does.
# An auction listing holds its card with the same lock, and renews it for as long as it runs
TRADE_LOCK = timedelta(minutes=30)
# how many copies of one treasure are fetched to choose from. A menu lists 25 at a time, so this is
# ten pages of it: past that nobody is choosing any more, they are scrolling
LISTED = 250


class Refused(Exception):
    """A hand-in that cannot be made, carrying the line to show the player."""


@dataclass
class Line:
    """One consumed line of a stone's set, as this player meets it."""

    requirement: PoneglyphRequirement
    label: str
    # the copies that are free to go, in the order the bot takes them, cut at LISTED
    cards: list[BallInstance]
    # the ids of the ones that will go: the bot's pick until the player changes it
    chosen: list[int]
    # how many copies are free to go in all, which can be more than are listed
    spare: int

    @property
    def needed(self) -> int:
        return self.requirement.amount

    @property
    def has_choice(self) -> bool:
        """Whether there is anything to choose: more copies on offer than the line takes."""
        return len(self.cards) > self.needed

    def going(self) -> list[BallInstance]:
        """The chosen copies themselves, in the order they are listed."""
        chosen = set(self.chosen)
        return [card for card in self.cards if card.pk in chosen]

    def prized(self) -> list[BallInstance]:
        """
        The chosen copies that carry more than this line asks for: a special it did not name, or a frame.

        These are the ones the player is asked about a second time. A line that names a special
        can only be met with copies wearing it, and the stone said so before anything was
        chosen, so that special is not counted here: asking twice about what could not have
        gone otherwise would teach people to click through the question that matters. A frame
        is never asked for by a stone, so it always counts, on its own or on top of a special.
        A favourite does not: it is the player's own mark, and the first question flags it.
        """
        asked_for = self.requirement.special_id
        return [card for card in self.going() if (card.special_id and card.special_id != asked_for) or card.framed]


def held_elsewhere(card: BallInstance, at: datetime) -> bool:
    """Whether a trade or an auction is holding this card right now."""
    return card.locked is not None and card.locked > at - TRADE_LOCK


def free_to_go(copies: models.QuerySet[BallInstance], at: datetime) -> models.QuerySet[BallInstance]:
    """
    The copies nothing else is holding: no trade, no auction.

    A card sitting in a trade proposal or listed for sale has been promised to somebody.
    Destroying it under them would leave them paying for nothing, so it is never offered and
    never taken.
    """
    return copies.filter(Q(locked__isnull=True) | Q(locked__lte=at - TRADE_LOCK))


def in_pick_order(copies: models.QuerySet[BallInstance]) -> models.QuerySet[BallInstance]:
    """
    The order the bot takes copies in when the player does not choose.

    The oldest copy first, which is what the unordered query used here before returned most of
    the time, with two exceptions that only matter when there is a copy to spare: a favourite
    goes after everything else, and so does a copy carrying a special or a frame. Nobody who
    answers with one click meant to lose those to a line a plain copy would have met.
    """
    kept_for_last = Case(
        When(Q(special__isnull=False) | FRAMED, then=Value(1)), default=Value(0), output_field=IntegerField()
    )
    return copies.alias(kept_for_last=kept_for_last).order_by("favorite", "kept_for_last", "pk")


def label_of(requirement: PoneglyphRequirement) -> str:
    label = requirement.cached_ball.country
    if special := requirement.cached_special:
        label += f" ({special.name})"
    return label


def lines_of(poneglyph: Poneglyph, player: Player) -> list[Line]:
    """
    What handing this stone's set in would cost the player right now, the bot's pick already made.

    Only the lines that consume are returned: the others cost nothing, so there is nothing to
    choose. Raises `Refused` when a line cannot be met with copies that are free to go.
    """
    now = timezone.now()
    lines: list[Line] = []
    for requirement in poneglyph.requirements.all():
        if not requirement.consume or not requirement.amount:
            continue
        label = label_of(requirement)
        owned = requirement.matching(player)
        free = free_to_go(owned, now)
        limit = max(LISTED, requirement.amount)
        cards = list(in_pick_order(free)[:limit])
        for card in cards:
            # every copy of a line is the same treasure, so it is set on them here rather than
            # joined in once per row. The cog reads names and stats off these cards from async
            # code, where a card fetching its own treasure would not be allowed to
            card.ball = requirement.cached_ball
        if len(cards) < requirement.amount:
            held = owned.count() - len(cards)
            if held and len(cards) + held >= requirement.amount:
                raise Refused(
                    f"You are short on {label}: {held} of your copies are held by a trade or an auction right "
                    "now, and a card promised to somebody else cannot be handed in."
                )
            raise Refused(f"You are short on {label}.")
        lines.append(
            Line(
                requirement=requirement,
                label=label,
                cards=cards,
                chosen=[card.pk for card in cards[: requirement.amount]],
                spare=len(cards) if len(cards) < limit else free.count(),
            )
        )
    return lines


def take(poneglyph_id: int, player: Player, crew_id: int | None, picks: dict[int, list[int]]) -> int:
    """
    Claim a stone and consume the copies picked for it, all of it or none of it. Returns how
    many cards went.

    `picks` maps each consumed line of the set to the ids of the copies to take for it, as the
    player agreed to them. Nothing of what the buttons showed is trusted: the hunt, the stone,
    its set and every card are read again here, and the cards are locked while they are, so a
    trade or a second click landing at the same moment waits and then finds them gone.

    Raises `Refused` with the reason when the hand-in cannot be made. Nothing is written then.
    """
    now = timezone.now()
    with transaction.atomic():
        stone = Poneglyph.objects.select_related("hunt").filter(pk=poneglyph_id).first()
        if stone is None:
            raise Refused("That stone is gone.")
        hunt = stone.hunt
        if not hunt.is_live(now):
            raise Refused("This hunt is closed.")
        if not stone.has_surfaced(now):
            raise Refused("That stone has not surfaced yet.")
        if stone.has_closed(now):
            raise Refused("That stone has closed, and is no longer taking anything.")
        # asked here and not only by the button: this is the one place a claim is written, and a
        # player who claimed in the previous hunt writes none until the others have had their start
        if waiting := headstart.held_back(hunt, player, now):
            raise Refused(headstart.refusal(*waiting))

        held = PoneglyphClaim.objects.filter(poneglyph=stone)
        if hunt.is_crew_hunt:
            if crew_id is None:
                raise Refused("Pick a crew in `/player settings` first.")
            # the crew was read when the hunt was opened, and a player can change flag in between
            if not CrewMembership.objects.filter(player=player, crew_id=crew_id).exists():
                raise Refused("You are no longer in that crew. Open the hunt again.")
            held = held.filter(crew_id=crew_id)
        else:
            held = held.filter(player=player, crew__isnull=True)

        requirements = list(stone.requirements.all())
        if not requirements:
            # the button is greyed out on a stone with no set, but the button is not what decides:
            # a set being redrawn in the panel is empty for a moment, and must not be free then
            raise Refused("Nothing has been set for this stone yet.")
        consumed = {requirement.pk: requirement.amount for requirement in requirements if requirement.consume}
        agreed = {line: len(set(ids)) for line, ids in picks.items() if ids}
        if agreed != {line: amount for line, amount in consumed.items() if amount}:
            raise Refused("This stone no longer asks for what you were shown. Nothing was handed in: open it again.")

        # locked in the order of their ids, so two hand-ins after the same cards queue up behind
        # each other instead of each holding what the other one is waiting for
        wanted = sorted({pk for ids in picks.values() for pk in ids})
        cards = {
            card.pk: card
            for card in BallInstance.objects.select_for_update().filter(pk__in=wanted, player=player).order_by("pk")
        }

        # asked only once the cards are locked: a second click that waited for the first one
        # to finish is told the stone is held, rather than that its cards have vanished
        if held.exists():
            raise Refused("That stone is already held.")

        for requirement in requirements:
            if not requirement.amount:
                continue
            if not requirement.consume:
                if requirement.matching(player).count() < requirement.amount:
                    raise Refused(f"You are short on {label_of(requirement)}.")
                continue
            for pk in picks[requirement.pk]:
                card = cards.get(pk)
                if (
                    card is None
                    or card.ball_id != requirement.ball_id
                    or (requirement.special_id and card.special_id != requirement.special_id)
                ):
                    raise Refused(
                        f"One of the {settings.plural_collectible_name} you were about to hand in for "
                        f"{label_of(requirement)} is no longer yours to give. Nothing was handed in: open the "
                        "stone again."
                    )
                if held_elsewhere(card, now):
                    raise Refused(
                        f"`#{card.pk:0X}` {label_of(requirement)} is held by a trade or an auction right now. "
                        "Nothing was handed in."
                    )

        try:
            # on its own savepoint, so that losing the race for the stone can be told apart from
            # anything else going wrong and still leaves the transaction in a state to be undone
            with transaction.atomic():
                PoneglyphClaim.objects.create(
                    poneglyph=stone, player=player, crew_id=crew_id if hunt.is_crew_hunt else None
                )
        except IntegrityError:
            # the unique constraint is what actually stops a second claim, not the button
            raise Refused("That stone is already held.") from None

        if wanted:
            # marked deleted rather than removed, as everywhere else a card is taken from a player (the
            # sleigh, the Secret Santa, a collector recipe). Removing the row took with it every trade the
            # card had ever been part of, which is other players' history and not this one's to erase
            gone = BallInstance.objects.filter(pk__in=wanted).update(deleted=True, favorite=False)
            if gone != len(wanted):
                # cannot happen while the rows are locked, and if it ever does the claim must not
                # stand: a set is consumed whole or not at all
                raise RuntimeError(f"hunt: {gone} of {len(wanted)} cards consumed for poneglyph {stone.pk}")
    return len(wanted)
