"""
Selling an augment, as one database transaction.

A player agrees to an offer shown in a prompt that stays open for a minute and a half. In that time the
treasure can be given away, sold, put in a trade or augmented from a second prompt, the berries can be
spent, and the prices can be changed in the panel. So nothing here trusts what the prompt showed: `buy`
locks the treasure's row, works the offer out again from what the database really holds, and goes
through only if it is the very offer the player agreed to. The berries, the stats and the count of
augments then change together or not at all.

The price of an offer has two parts: what the augment costs any treasure of that kind (`formulas.cost`),
and what the special the treasure wears adds to it (`AugmentSpecialSurcharge`). Both are in the offer, so
a surcharge edited in the panel while the prompt is open makes a different offer, and is refused like any
other change.

The functions are plain synchronous Django, because a transaction is; the cog calls the `a...` wrappers.
Nothing here writes a sentence for the player: a refusal says why, and the cog puts it into words.
"""

from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum

from asgiref.sync import sync_to_async
from currency_app.ledger import adjust_money
from currency_app.models import BerryTransaction
from django.db import transaction
from django.utils import timezone

from bd_models.models import BallInstance, Player

from . import formulas
from .models import AugmentedCard, AugmentSettings, AugmentSpecialSurcharge

# how long a treasure stays locked once a trade or a listing has taken it: what `BallInstance.is_locked` uses
LOCK_DURATION = timedelta(minutes=30)


class Refusal(StrEnum):
    CLOSED = "closed"
    NOT_OWNED = "not_owned"
    LOCKED = "locked"
    NO_AUGMENT_LEFT = "no_augment_left"
    AT_CEILING = "at_ceiling"
    CANNOT_AFFORD = "cannot_afford"
    CHANGED = "changed"


class Refused(Exception):
    """An augment that cannot be sold. Nothing was charged and nothing was changed."""

    def __init__(
        self,
        reason: Refusal,
        config: AugmentSettings,
        *,
        price: int = 0,
        balance: int = 0,
        offer: "Offer | None" = None,
    ):
        super().__init__(reason)
        self.reason = reason
        # the settings the refusal was decided on, for the figures a message quotes
        self.config = config
        self.price = price
        self.balance = balance
        # the offer the player could not pay for, so the message can say what its price is made of
        self.offer = offer


@dataclass(frozen=True)
class Offer:
    """What the next augment of a treasure does and costs. Two offers are equal when nothing differs."""

    # augments the treasure has already taken, and how many one can hold
    level: int
    max_level: int
    # what the player pays: `base_price + surcharge`
    price: int
    # the price of the one after, surcharge included, None when this is the last the treasure can take
    next_price: int | None
    attack_before: int
    attack_after: int
    health_before: int
    health_after: int
    # what this augment costs a treasure with no special, and what this treasure's special adds to it
    base_price: int
    surcharge: int
    # the special the surcharge comes from, None when there is no surcharge
    surcharge_special: str | None
    # this augment and every one the treasure can still be sold after it, surcharges included
    total_cost: int


@dataclass(frozen=True)
class Receipt:
    offer: Offer
    balance: int


def _open_settings() -> AugmentSettings:
    config = AugmentSettings.load()
    if not config.enabled:
        raise Refused(Refusal.CLOSED, config)
    return config


def _owned(cards, instance_id: int, player_id: int, config: AugmentSettings) -> BallInstance:
    """The treasure, if it is still this player's. `cards` is the queryset to read it with."""
    card = cards.select_related("ball").filter(pk=instance_id).first()
    if card is None or card.deleted or card.player_id != player_id:
        raise Refused(Refusal.NOT_OWNED, config)
    return card


def _surcharge(card: BallInstance) -> tuple[int, str | None]:
    """
    What the special this treasure wears adds to each of its augments, and the name of that special.

    A row at 0 is read as no row at all: the offer is then the same before and after the panel removes it,
    and the player is not told of a surcharge of nothing.
    """
    if card.special_id is None:
        return 0, None
    row = AugmentSpecialSurcharge.objects.select_related("special").filter(special_id=card.special_id).first()
    if row is None or row.extra_berries == 0:
        return 0, None
    return row.extra_berries, row.special.name


def _offer(config: AugmentSettings, card: BallInstance, level: int) -> Offer:
    """The next augment of a treasure that has taken `level` of them, or the reason there is none."""
    # a treasure in a trade or up for sale has been shown to somebody else with the stats it has now
    if card.locked is not None and card.locked + LOCK_DURATION > timezone.now():
        raise Refused(Refusal.LOCKED, config)
    if level >= config.max_augments:
        raise Refused(Refusal.NO_AUGMENT_LEFT, config)
    attack = formulas.raised(card.attack_bonus, config.attack_step, config.attack_ceiling)
    health = formulas.raised(card.health_bonus, config.health_step, config.health_ceiling)
    if (attack, health) == (card.attack_bonus, card.health_bonus):
        # both stats are at their ceiling: there is nothing to sell, and nothing is ever sold for nothing
        raise Refused(Refusal.AT_CEILING, config)
    surcharge, special = _surcharge(card)
    base_price = formulas.cost(config, card.ball, level)
    # This augment and the ones that can follow it, each at the price it will be sold at: the surcharge is
    # added to every one of them as it stands, after the growth. The list stops where the sale would, at
    # the last augment the treasure can hold or at the one that takes both stats to their ceiling.
    prices = [formulas.with_surcharge(base_price, surcharge)]
    reached = (attack, health)
    for step in range(level + 1, config.max_augments):
        further = (
            formulas.raised(reached[0], config.attack_step, config.attack_ceiling),
            formulas.raised(reached[1], config.health_step, config.health_ceiling),
        )
        if further == reached:
            break
        prices.append(formulas.with_surcharge(formulas.cost(config, card.ball, step), surcharge))
        reached = further
    return Offer(
        level=level,
        max_level=config.max_augments,
        price=prices[0],
        next_price=prices[1] if len(prices) > 1 else None,
        attack_before=card.attack_bonus,
        attack_after=attack,
        health_before=card.health_bonus,
        health_after=health,
        base_price=base_price,
        surcharge=surcharge,
        surcharge_special=special,
        total_cost=sum(prices),
    )


def _ledger_line(offer: Offer, card: BallInstance) -> str:
    """What the berry ledger keeps of a purchase: which augment, of which treasure, and any surcharge in it."""
    line = f"Augment {offer.level + 1} of #{card.pk:0X} {card.ball.country}"
    if offer.surcharge:
        line += f" ({offer.base_price:,} + {offer.surcharge:,} {offer.surcharge_special} surcharge)"
    return line


def quote(player_id: int, instance_id: int) -> tuple[Offer, int]:
    """
    The offer to show a player for one of their treasures, and their balance. Changes nothing.

    Raises `Refused` when there is nothing to offer, or when the player cannot pay for it: better said
    before the prompt than after the confirmation.
    """
    config = _open_settings()
    card = _owned(BallInstance.all_objects, instance_id, player_id, config)
    level = AugmentedCard.objects.filter(instance_id=instance_id).values_list("level", flat=True).first() or 0
    offer = _offer(config, card, level)
    balance = Player.objects.values_list("money", flat=True).get(pk=player_id)
    if balance < offer.price:
        raise Refused(Refusal.CANNOT_AFFORD, config, price=offer.price, balance=balance, offer=offer)
    return offer, balance


def buy(player_id: int, instance_id: int, agreed: Offer, server_id: int | None = None) -> Receipt:
    """
    Sell the augment the player agreed to: take the berries, raise the stats, count the augment.

    Raises `Refused`, with `Refusal.CHANGED` when the offer is no longer the one that was shown. That is
    what the second of two confirmations landing together gets: the first one moved the count, so the
    second is not charged and adds nothing. It is also what a surcharge added, edited or removed in the
    panel since the prompt gets, whichever way the price moved.
    """
    with transaction.atomic():
        config = _open_settings()
        # The treasure's row is the lock of the whole purchase. It is taken before the player's, the
        # order trades and the auction house use, so the two cannot wait on each other for ever.
        card = _owned(BallInstance.all_objects.select_for_update(of=("self",)), instance_id, player_id, config)
        record = AugmentedCard.objects.filter(instance_id=instance_id).first()
        offer = _offer(config, card, record.level if record is not None else 0)
        if offer != agreed:
            raise Refused(Refusal.CHANGED, config)
        try:
            balance = adjust_money(
                player_id,
                -offer.price,
                reason=BerryTransaction.Reason.AUGMENT_BUY,
                description=_ledger_line(offer, card),
                server_id=server_id,
            )
        except ValueError:
            # the ledger refuses a debit the balance does not cover, and has changed nothing
            balance = Player.objects.values_list("money", flat=True).get(pk=player_id)
            raise Refused(Refusal.CANNOT_AFFORD, config, price=offer.price, balance=balance, offer=offer) from None
        card.attack_bonus = offer.attack_after
        card.health_bonus = offer.health_after
        card.save(update_fields=("attack_bonus", "health_bonus"))
        if record is None:
            record = AugmentedCard(instance_id=instance_id)
        record.level = offer.level + 1
        record.attack_added += offer.attack_after - offer.attack_before
        record.health_added += offer.health_after - offer.health_before
        record.berries_spent += offer.price
        record.save()
    return Receipt(offer=offer, balance=balance)


aquote = sync_to_async(quote)
abuy = sync_to_async(buy)
