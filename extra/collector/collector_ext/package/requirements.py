"""
Requirement checks and claims of collector cards. Every function here is synchronous, call them with `sync_to_async`.
"""

import random
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Literal

from collector_app.models import CollectorInstance, CollectorRequirement, CollectorTier, CollectorTierLevel
from currency_app.ledger import adjust_money
from currency_app.models import BerryTransaction
from django.db import transaction
from django.db.models import Case, Count, Max, Q, When
from django.db.models.fields.json import KeyTextTransform
from django.utils import timezone

from ballsdex.core.game_events import Event, EventContext, bus
from bd_models.models import (
    FRAMED,
    BallInstance,
    Player,
    Special,
    balls,
    frame_entry,
    is_frame_special,
    mark_no_frame,
    special_filter,
    wants_no_frame,
)
from bd_models.signals import notify_ownership_change
from settings.models import settings

if TYPE_CHECKING:
    from django.db.models import QuerySet

    from ballsdex.core.bot import BallsDexBot


@dataclass
class RequirementStatus:
    requirement: CollectorRequirement
    owned: int
    # the recipe counts every copy, so it uses nothing up whatever the requirement says
    spared: bool = False

    @property
    def met(self) -> bool:
        return self.owned >= self.requirement.amount

    @property
    def consumed(self) -> bool:
        """Whether claiming uses the treasures up. Ask here rather than reading `delete_balls`."""
        return self.requirement.delete_balls and not self.spared

    @property
    def plain_only(self) -> bool:
        """
        Whether the line asks for copies wearing no special at all. A line naming neither a special nor a
        frame does when the claim uses its treasures up, unless its tier counts every copy, which counts
        everything and uses nothing up. A line the player only has to keep holding counts every copy.

        The same four conditions as `requirement_queryset`, in the same order, so the label never promises
        something other than what is counted.
        """
        return (
            not self.spared
            and not self.requirement.special_id
            and not self.requirement.frame_key
            and self.requirement.delete_balls
        )

    def label(self, bot: "BallsDexBot | None" = None) -> str:
        ball = self.requirement.cached_ball
        special = self.requirement.cached_special
        frame = self.requirement.frame_name or self.requirement.frame_key
        if not frame and is_frame_special(special):
            # "Frame venustoken" reads like a special, "framed venustoken" reads like what it is
            frame, special = "framed", None
        # a line asking for the plain copies has to say so: "18/30 Ratatoskr" reads as a lie to a player
        # holding thirty of them, twelve of which wear a special
        plain = "Plain" if self.plain_only else ""
        parts = (
            frame,
            plain,
            special.name if special else "",
            ball.country if ball else settings.plural_collectible_name,
        )
        name = " ".join(x for x in parts if x)
        emoji = bot.get_emoji(ball.emoji_id) if bot and ball else None
        return f"{f'{emoji} ' if emoji else ''}{name}"

    def describe(self, bot: "BallsDexBot | None" = None, *, show_consumed: bool = True) -> str:
        text = (
            f"{'✅' if self.met else '❌'} {min(self.owned, self.requirement.amount)}/{self.requirement.amount} "
            f"{self.label(bot)}"
        )
        if show_consumed and self.consumed:
            text += " *(used up when claiming)*"
        return text


@dataclass
class ClaimResult:
    status: Literal["claimed", "already_claimed", "unavailable", "missing", "not_enough_money", "locked"]
    card: BallInstance | None = None
    statuses: list[RequirementStatus] = field(default_factory=list)

    @property
    def missing(self) -> list[RequirementStatus]:
        return [status for status in self.statuses if not status.met]


# a collector card: the treasure a collector crafts, and the special one of its tiers puts on it
CardPairs = frozenset[tuple[int, int]]


def collector_cards() -> CardPairs:
    """
    The collector cards, each as a treasure and the special it wears. They are kept out of the lines that
    count a copy whatever special it carries — the frame lines, and the tiers counting every copy — otherwise
    a framed Luffy collector card would count as the framed Luffy required to keep it. So are they out of a
    line naming no special that the player only has to keep holding, which counts every other copy. A line
    naming no special that the claim uses up has no need of this: it counts the plain copies, and every
    collector card wears a special.

    Only the cards themselves are left out. A special used to be left out whole as soon as any tier gave it,
    which held while those specials were worn by collector cards and nothing else. The day an event tier gave
    its card the event's own special, every treasure caught during that event stopped counting as the
    treasure it is: 5,869 Halloween 2026 cards set aside for the sake of 11 collector cards.

    A special ticked "counts for collectors" takes even the cards out of this: they are meant to be spent on
    a further craft, and the safeguard would only stand in the way.
    """
    pairs: set[tuple[int, int]] = set()
    tiers = CollectorTier.objects.filter(no_special=False, collector__ball__isnull=False).values_list(
        "collector__ball_id", "special_id", "level__special_id"
    )
    for ball_id, tier_special, level_special in tiers:
        # the same order as CollectorTier.card_special_id: the tier's own special, else its level's
        special_id = tier_special or level_special
        if special_id:
            pairs.add((ball_id, special_id))
    if not pairs:
        return frozenset()
    kept = set(
        Special.objects.filter(
            pk__in={special_id for _, special_id in pairs}, counts_toward_collectors=True
        ).values_list("pk", flat=True)
    )
    return frozenset(pair for pair in pairs if pair[1] not in kept)


def _are_collector_cards(cards: CardPairs, ball_id: int | None) -> Q | None:
    """
    The condition picking the collector cards out of the copies of one treasure, or out of everything when no
    treasure is named. None when there is nothing to pick out.
    """
    by_special: dict[int, set[int]] = {}
    for card_ball_id, special_id in cards:
        if ball_id is None or card_ball_id == ball_id:
            by_special.setdefault(special_id, set()).add(card_ball_id)
    condition: Q | None = None
    for special_id, ball_ids in by_special.items():
        one = Q(special_id=special_id, ball_id__in=ball_ids)
        condition = one if condition is None else condition | one
    return condition


@dataclass(frozen=True)
class CountingRules:
    """
    What decides which copies count toward a requirement, read once and handed to every count: the collector
    cards, and the recipes of the tiers ticked "count every copy".

    Such a tier only wants to know how many copies of a treasure the player owns. A requirement of it that
    names no special and no frame counts all of them, whatever they wear, the collector cards of other recipes
    included. Two things are kept:

    - the card the recipe itself gives never counts toward it, whatever its special is ticked. Otherwise the
      card would be one of the copies that keep it, and 13 Luffy would hold a card that asked for 14. A recipe
      whose card wears no special has no card to tell apart, exactly as when the option is off.
    - a requirement that names a special or a frame keeps meaning what it says, and is counted as it always
      was: the tier stopped caring what the copies wear, a line asking for a Fire copy did not.

    Nothing is ever used up under such a tier: the copies it counts may be a rare special or another recipe's
    collector card, which nobody agreed to give away.
    """

    cards: CardPairs = frozenset()
    every_copy_levels: frozenset[int] = frozenset()
    # the card each recipe of those tiers gives, by (collector, tier level), as a treasure and its special
    own_cards: dict[tuple[int, int], tuple[int, int]] = field(default_factory=dict)

    def spares(self, requirement: CollectorRequirement) -> bool:
        """Whether the recipe of this requirement counts every copy, and so uses nothing up."""
        return requirement.level_id in self.every_copy_levels

    def counts_every_copy(self, requirement: CollectorRequirement) -> bool:
        return self.spares(requirement) and not requirement.special_id and not requirement.frame_key

    def own_card(self, requirement: CollectorRequirement) -> tuple[int, int] | None:
        """The card of the requirement's own recipe, when it could be among the copies the requirement counts."""
        card = self.own_cards.get((requirement.collector_id, requirement.level_id))
        if card is None or (requirement.ball_id and requirement.ball_id != card[0]):
            return None
        return card


def counting_rules() -> CountingRules:
    own_cards: dict[tuple[int, int], tuple[int, int]] = {}
    tiers = CollectorTier.objects.filter(
        level__count_every_copy=True, no_special=False, collector__ball__isnull=False
    ).values_list("collector_id", "level_id", "collector__ball_id", "special_id", "level__special_id")
    for collector_id, level_id, ball_id, tier_special, level_special in tiers:
        # the same order as CollectorTier.card_special_id: the tier's own special, else its level's
        if special_id := tier_special or level_special:
            own_cards[(collector_id, level_id)] = (ball_id, special_id)
    # the tiers are read on their own: a requirement can belong to a ticked tier its collector has no recipe for
    levels = CollectorTierLevel.objects.filter(count_every_copy=True).values_list("pk", flat=True)
    return CountingRules(collector_cards(), frozenset(levels), own_cards)


def requirement_queryset(
    player_id: int, requirement: CollectorRequirement, rules: CountingRules
) -> "QuerySet[BallInstance]":
    queryset = BallInstance.objects.filter(player_id=player_id)
    if requirement.ball_id:
        queryset = queryset.filter(ball_id=requirement.ball_id)
    if rules.counts_every_copy(requirement):
        if card := rules.own_card(requirement):
            queryset = queryset.exclude(ball_id=card[0], special_id=card[1])
        return queryset
    cards = rules.cards
    if requirement.frame_key:
        # a frame is kept on the treasure by name: an unknown one must count nothing, not everything
        name = requirement.frame_name
        queryset = queryset.filter(extra_data__name=name) if name else queryset.none()
    if requirement.special_id:
        # the "Frame" special is never given to a treasure, it asks for a framed copy whatever special it carries
        queryset = queryset.filter(special_filter(requirement.cached_special or requirement.special))  # pyright: ignore[reportArgumentType]
    elif requirement.frame_key:
        # a frame line asks for the frame, and a framed copy wears whatever special it was caught with, so it
        # still counts them all. Only the collector cards are kept out.
        if (collector_card := _are_collector_cards(cards, requirement.ball_id)) is not None:
            queryset = queryset.exclude(collector_card)
    elif requirement.delete_balls:
        # a line naming no special, whose treasures the claim uses up, asks for the plain copies. A special is
        # spent only on a line that names it: a recipe can no longer eat the event card a player caught that
        # week, which is what it did when it counted every copy and took the most recent ones first.
        queryset = queryset.filter(special_id__isnull=True)
    elif (collector_card := _are_collector_cards(cards, requirement.ball_id)) is not None:
        # a line the player only has to keep holding spends nothing, so there is no special to protect: every
        # copy counts, whatever it wears. Asking for plain copies here took a crafted card back from a player
        # holding five framed copies out of the twenty-five the line asks for. Only the collector cards are
        # kept out.
        queryset = queryset.exclude(collector_card)
    return queryset


@dataclass
class OwnedCounts:
    """
    How many treasures a player owns, grouped so that any requirement can be answered without another query.
    """

    by_ball_and_special: dict[tuple[int, int | None], int]
    by_ball: dict[int, int]
    by_special: dict[int, int]
    by_ball_and_frame: dict[tuple[int, str], int]
    framed_by_ball: dict[int, int]
    total: int
    framed_total: int
    # for the tiers that count every copy: the collector cards are in these two
    every_by_ball: dict[int, int] = field(default_factory=dict)
    every_total: int = 0
    # for the lines the player only has to keep holding: every copy whatever it wears, collector cards apart
    kept_by_ball: dict[int, int] = field(default_factory=dict)
    kept_total: int = 0
    rules: CountingRules = field(default_factory=CountingRules)

    def count(self, requirement: CollectorRequirement) -> int:
        if self.rules.counts_every_copy(requirement):
            # the same answer as `requirement_queryset`: everything, less the card of the recipe itself
            owned = self.every_by_ball.get(requirement.ball_id, 0) if requirement.ball_id else self.every_total
            if card := self.rules.own_card(requirement):
                owned -= self.by_ball_and_special.get(card, 0)
            return owned
        if requirement.frame_key:
            # one frame in particular, counted by the name the copies carry; an unknown frame counts nothing
            name = requirement.frame_name
            if not name or not requirement.ball_id:
                return 0
            return self.by_ball_and_frame.get((requirement.ball_id, name), 0)
        if is_frame_special(requirement.cached_special):
            # any frame at all
            return self.framed_by_ball.get(requirement.ball_id, 0) if requirement.ball_id else self.framed_total
        if requirement.ball_id and requirement.special_id:
            return self.by_ball_and_special.get((requirement.ball_id, requirement.special_id), 0)
        if requirement.special_id:
            return self.by_special.get(requirement.special_id, 0)
        # a line naming no special: the plain copies when the claim uses them up, every copy otherwise
        by_ball, total = (
            (self.by_ball, self.total) if requirement.delete_balls else (self.kept_by_ball, self.kept_total)
        )
        return by_ball.get(requirement.ball_id, 0) if requirement.ball_id else total


def owned_counts(player_id: int, rules: CountingRules | None = None) -> OwnedCounts:
    if rules is None:
        rules = counting_rules()
    cards = rules.cards
    counts = OwnedCounts({}, {}, {}, {}, {}, 0, 0, rules=rules)
    rows = (
        BallInstance.objects.filter(player_id=player_id)
        # the frame a treasure carries is kept in its extra_data, under the name staff gave it
        .annotate(frame=KeyTextTransform("name", "extra_data"), framed=Case(When(FRAMED, then=1), default=0))
        .values("ball_id", "special_id", "frame", "framed")
        .annotate(n=Count("id"))
    )
    for row in rows:
        ball_id, special_id, amount = row["ball_id"], row["special_id"], row["n"]
        counts.by_ball_and_special[(ball_id, special_id)] = (
            counts.by_ball_and_special.get((ball_id, special_id), 0) + amount
        )
        if special_id is not None:
            counts.by_special[special_id] = counts.by_special.get(special_id, 0) + amount
        counts.every_by_ball[ball_id] = counts.every_by_ball.get(ball_id, 0) + amount
        counts.every_total += amount
        # the same answer as `requirement_queryset`: a line naming no special, whose treasures the claim uses
        # up, counts the plain copies. That leaves the collector cards out by itself, since every one of them
        # wears a special.
        if special_id is None:
            counts.by_ball[ball_id] = counts.by_ball.get(ball_id, 0) + amount
            counts.total += amount
        # and such a line the player only has to keep holding counts every copy, collector cards apart
        if (ball_id, special_id) not in cards:
            counts.kept_by_ball[ball_id] = counts.kept_by_ball.get(ball_id, 0) + amount
            counts.kept_total += amount
        # a frame line counts every copy wearing the frame, whatever special it carries, collector cards apart
        if row["framed"] and (ball_id, special_id) not in cards:
            counts.framed_by_ball[ball_id] = counts.framed_by_ball.get(ball_id, 0) + amount
            counts.framed_total += amount
            if frame := row["frame"]:
                key = (ball_id, frame)
                counts.by_ball_and_frame[key] = counts.by_ball_and_frame.get(key, 0) + amount
    return counts


def evaluate_with_counts(counts: OwnedCounts, requirements: list[CollectorRequirement]) -> list[RequirementStatus]:
    return [
        RequirementStatus(requirement, counts.count(requirement), counts.rules.spares(requirement))
        for requirement in requirements
    ]


def evaluate_requirements(
    player_id: int, requirements: list[CollectorRequirement], rules: CountingRules | None = None
) -> list[RequirementStatus]:
    if rules is None:
        rules = counting_rules()
    return [
        RequirementStatus(
            requirement, requirement_queryset(player_id, requirement, rules).count(), rules.spares(requirement)
        )
        for requirement in requirements
    ]


def tier_requirements(tier: CollectorTier | CollectorInstance, *, include_consumed: bool = True):
    """
    The requirements of a recipe. `include_consumed=False` leaves out what the claim used up, for the callers
    watching a claimed card, which need the level loaded (`select_related`).
    """
    queryset = CollectorRequirement.objects.filter(
        collector_id=tier.collector_id, level_id=tier.level_id
    ).select_related("ball", "special")
    # a tier counting every copy used nothing up, whatever its requirements say: all of them are still watched
    if not include_consumed and not tier.level.count_every_copy:
        queryset = queryset.filter(delete_balls=False)
    return list(queryset.order_by("amount", "pk"))


def claimed_copies(player_id: int, tier: CollectorTier) -> int:
    """How many of this tier the player holds right now, revoked ones left out."""
    return CollectorInstance.objects.filter(
        player_id=player_id, collector_id=tier.collector_id, level_id=tier.level_id, revoked_at__isnull=True
    ).count()


def held_tiers(player_id: int) -> set[tuple[int, int]]:
    """
    The (collector, tier level) of every card the player holds right now, revoked ones left out. For a caller going
    through every recipe at once, which can't afford a query for each.
    """
    return set(
        CollectorInstance.objects.filter(player_id=player_id, revoked_at__isnull=True).values_list(
            "collector_id", "level_id"
        )
    )


def is_claimed(player_id: int, tier: CollectorTier, held: set[tuple[int, int]] | None = None) -> bool:
    """
    Whether this tier is closed to the player. A repeatable tier never is: what stops them is running
    out of the treasures it asks for, not having claimed it before.

    `held` is what `held_tiers` returned, to answer without a query. Every list of recipes asks here, so that
    they all agree: the browse menu used to read the claimed cards on its own, and a repeatable recipe claimed
    once never came back among the ones ready to claim.
    """
    if tier.level.repeatable:
        return False
    if held is not None:
        return (tier.collector_id, tier.level_id) in held
    return claimed_copies(player_id, tier) > 0


def claim_tier(player_id: int, tier_id: int, server_id: int | None) -> ClaimResult:
    """
    Claim a collector tier for a player: check the requirements, take the price and the used up treasures, then give
    the card. The player row is locked so a double click can't claim twice.
    """
    now = timezone.now()
    with transaction.atomic():
        player = Player.objects.select_for_update().get(pk=player_id)
        tier = CollectorTier.objects.select_related("collector", "level").get(pk=tier_id)
        if not tier.enabled or not tier.level.claimable or not tier.collector.active or not tier.collector.ball_id:
            return ClaimResult("unavailable")
        if is_claimed(player_id, tier):
            return ClaimResult("already_claimed")

        requirements = tier_requirements(tier)
        rules = counting_rules()
        statuses = evaluate_requirements(player_id, requirements, rules)
        if any(not status.met for status in statuses):
            return ClaimResult("missing", statuses=statuses)
        if tier.price and player.money < tier.price:
            return ClaimResult("not_enough_money", statuses=statuses)

        # pick the treasures used up first, favorites last, so nothing changes if some are locked in a trade
        # a frame line is the only one left that can take a special, since it asks for the frame and not for
        # what the copy wears: it spends the plain copies first, and a special only if it runs out of them
        plain_first = Case(When(special_id__isnull=True, then=0), default=1)
        consumed: list[int] = []
        for requirement in requirements:
            # a tier counting every copy never uses any up, even if a requirement saved before the admin
            # refused it still says so: what it counts may be a rare special or another collector card
            if not requirement.delete_balls or rules.spares(requirement):
                continue
            ids = list(
                requirement_queryset(player_id, requirement, rules)
                .exclude(pk__in=consumed)
                .filter(Q(locked__isnull=True) | Q(locked__lt=now - timedelta(minutes=30)))
                .order_by("favorite", plain_first, "-catch_date")
                .values_list("pk", flat=True)[: requirement.amount]
            )
            if len(ids) < requirement.amount:
                return ClaimResult("locked", statuses=statuses)
            consumed.extend(ids)

        if tier.price:
            adjust_money(
                player,
                -tier.price,
                reason=BerryTransaction.Reason.COLLECTOR_CLAIM,
                description=f"Claimed {tier.collector.name} ({tier.level.name})",
                server_id=server_id,
            )
        if consumed:
            BallInstance.objects.filter(pk__in=consumed).update(deleted=True)
            notify_ownership_change(lost={player_id: consumed})

        # a tier can give its card another illustration, like the anniversary craft turning tokens into a frame
        no_frame = wants_no_frame(tier.frame_key)
        treasure = balls.get(tier.collector.ball_id) or tier.collector.ball
        frame = None if no_frame else frame_entry(treasure, tier.frame_key)  # pyright: ignore[reportArgumentType]
        card = BallInstance(
            player_id=player_id,
            ball_id=tier.collector.ball_id,
            special_id=tier.card_special_id,
            tradeable=tier.tradeable,
            health_bonus=random.randint(-settings.max_health_bonus, settings.max_health_bonus),
            attack_bonus=random.randint(-settings.max_attack_bonus, settings.max_attack_bonus),
            catch_date=now,
            server_id=server_id,
            extra_data=dict(frame) if frame else {},
        )
        if no_frame:
            # without this, the frames package would give it the frame running today, like it does for a catch
            mark_no_frame(card)
        card.save(force_insert=True)
        # a repeatable tier numbers its claims, so several can sit side by side under the unique
        # constraint that stops a tier claimed once from being claimed twice
        taken = (
            CollectorInstance.objects.filter(
                player_id=player_id, collector_id=tier.collector_id, level_id=tier.level_id
            ).aggregate(highest=Max("copy"))["highest"]
            or 0
        )
        CollectorInstance.objects.create(
            player_id=player_id,
            collector_id=tier.collector_id,
            level_id=tier.level_id,
            copy=taken + 1 if tier.level.repeatable else 1,
            ball_instance=card,
            claimed_at=now,
            monitored=tier.level.monitored,
        )
        # claiming a tier is what crafting is: the goals counting crafts read the collector and its tier level
        context = EventContext(
            instances=[card],
            collector_id=tier.collector_id,
            tier_level_id=tier.level_id,
            price=tier.price or 0,
            amount=-(tier.price or 0),
            server_id=server_id,
        )
        transaction.on_commit(lambda: bus.dispatch_soon(player_id, Event.CRAFT, context=context))
    return ClaimResult("claimed", card=card, statuses=statuses)
