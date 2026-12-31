"""
Using a code, and making the hidden ones.

Everything a code gives goes out in the transaction that writes its `Redemption`, with the code's row locked: a
code with one use is used once however many players type it together, and a prize that fails leaves the code unused.
"""

from __future__ import annotations

import logging
import random
from dataclasses import dataclass, field
from datetime import timedelta

from currency_app.ledger import adjust_money
from currency_app.models import BerryTransaction
from discord.utils import format_dt
from django.db import IntegrityError, transaction
from django.db.models import Count, Q, QuerySet
from django.utils import timezone
from eventpass_app.models import EventPass
from eventpass_app.rewards import give_bundle

from settings.models import settings
from settings.utils import format_currency

from .models import Prize, RedeemCode, RedeemSettings, Redemption, ShopDiscount

log = logging.getLogger("redeem")


class Refused(Exception):
    """A code that cannot be used, carrying the line to show the player."""


class UnknownCode(Refused):
    """No such code: the one refusal that counts as a wrong try."""


@dataclass
class Redeemed:
    code: RedeemCode
    lines: list[str] = field(default_factory=list)


def redeem(typed: str, player_id: int, *, server_id: int | None = None, channel_id: int | None = None) -> Redeemed:
    """Use a code for a player and hand its prize over. Raises `Refused` with nothing given."""
    now = timezone.now()
    with transaction.atomic():
        code = (
            RedeemCode.objects.select_for_update(of=("self",))
            .select_related("prize__reward", "prize__event_pass", "prize__discount_shop")
            .filter(code__iexact=typed.strip())
            .first()
        )
        if code is None or (code.starts_at and now < code.starts_at):
            raise UnknownCode("That code does not exist. Check the spelling.")
        mine = code.redemptions.filter(player_id=player_id).count()
        if mine >= code.uses_per_player:
            raise Refused("You have already used that code" + (f" {mine} times." if mine > 1 else "."))
        if code.max_uses is not None and code.redemptions.count() >= code.max_uses:
            raise Refused(
                "Too late, somebody got that code before you."
                if code.hidden and code.max_uses == 1
                else "That code is used up."
            )
        if not code.enabled or (code.expires_at and now >= code.expires_at):
            raise Refused("That code has expired.")
        redemption = Redemption.objects.create(code=code, player_id=player_id)
        lines = _give(code, player_id, server_id, channel_id)
        if not lines:
            log.error("the prize %s of code %s gave nothing", code.prize, code)
            raise Refused("That code has nothing behind it right now. It is not used up: tell the staff.")
        redemption.summary = "\n".join(lines)
        redemption.save(update_fields=("summary",))
    return Redeemed(code, lines)


def _give(code: RedeemCode, player_id: int, server_id: int | None, channel_id: int | None) -> list[str]:
    prize = code.prize
    lines: list[str] = []
    if amount := random.randint(prize.berries_min, prize.berries_max):
        adjust_money(
            player_id,
            amount,
            reason=BerryTransaction.Reason.REDEEM_CODE,
            description=f"Code {code.code}",
            server_id=server_id,
        )
        lines.append(format_currency(amount, False))
    if prize.reward is not None:
        # a bundle only needs a pass for its currency; without one it still wants a name for the ledger
        event_pass = prize.event_pass or EventPass(name=f"Code {code.code}")
        given = give_bundle(player_id, event_pass, prize.reward, server_id=server_id, channel_id=channel_id)
        lines.extend(given.lines)
    if prize.discount_percent:
        discount = ShopDiscount.from_prize(prize, player_id)
        where = prize.discount_shop.name if prize.discount_shop else "any global shop"
        count = f"{discount.items_left} items" if discount.items_left > 1 else "one item"
        lines.append(
            f"{discount.percent}% off {count} in {where}, until {format_dt(discount.expires_at)}. "
            "Turn it on with the button in `/merchant global buy`"
        )
    return lines


def _prizes_on(ball_id: int, special_id: int | None) -> QuerySet[Prize]:
    """The prizes whose codes may appear on this treasure, caught with this special."""
    anywhere = Q(only_balls__isnull=True, only_groups__isnull=True)
    here = Prize.objects.filter(anywhere | Q(only_balls=ball_id) | Q(only_groups__countryballs=ball_id))
    with_special = Q(only_specials__isnull=True)
    if special_id is not None:
        with_special |= Q(only_specials=special_id)
    return here.filter(with_special).distinct()


def _prize_for(chance: float, ball_id: int, special_id: int | None) -> Prize | None:
    """
    Roll for the prize to hide on this treasure, None most of the time.

    The prizes with a chance of their own are rolled one by one, in no fixed order. Then the chance of the settings
    decides for all the others together, and their weights say which.
    """
    prizes = list(_prizes_on(ball_id, special_id))
    own = [prize for prize in prizes if prize.hidden_chance is not None]
    random.shuffle(own)
    for prize in own:
        if random.random() * 100 < prize.hidden_chance:  # pyright: ignore[reportOperatorIssue]
            return prize
    shared = [prize for prize in prizes if prize.hidden_chance is None and prize.hidden_weight]
    if not shared or random.random() * 100 >= chance:
        return None
    return random.choices(shared, weights=[prize.hidden_weight for prize in shared])[0]


def _staff_code(origin: str, ball_id: int, special_id: int | None) -> RedeemCode | None:
    """
    Roll for a code written by staff to show as it is. Only one that still works is ever shown.

    Nothing is made here, so the limit of codes per day has no say in it.
    """
    now = timezone.now()
    spawn = origin == RedeemCode.Origin.SPAWN
    shown = (
        RedeemCode.objects.filter(
            Q(starts_at__isnull=True) | Q(starts_at__lte=now),
            Q(expires_at__isnull=True) | Q(expires_at__gt=now),
            **{"show_spawn_chance__gt" if spawn else "show_catch_chance__gt": 0},
            enabled=True,
            origin=RedeemCode.Origin.STAFF,
            prize__in=_prizes_on(ball_id, special_id).order_by().values("pk"),
        )
        .select_related("prize")
        .annotate(used=Count("redemptions"))
    )
    codes = [code for code in shown if code.max_uses is None or code.used < code.max_uses]  # pyright: ignore[reportAttributeAccessIssue]
    random.shuffle(codes)
    for code in codes:
        if random.random() * 100 < (code.show_spawn_chance if spawn else code.show_catch_chance):
            return code
    return None


def _line(config: RedeemSettings, prize: Prize, code: str) -> str:
    # replaced rather than formatted: a stray brace typed in the panel must not break a spawn
    return config.text.replace("{prize}", prize.announced_as).replace("{code}", code)


def hide(origin: str, guild_id: int | None, ball_id: int, special_id: int | None = None) -> str | None:
    """
    Roll for a code to put in a message. Returns the line to add, or None, which is nearly always.

    A code staff asked to show comes first; a message never carries two.
    """
    config = RedeemSettings.load()
    if config.main_server_only and (guild_id is None or guild_id != settings.main_server_id):
        return None
    if staff_code := _staff_code(origin, ball_id, special_id):
        return _line(config, staff_code.prize, staff_code.code)
    words = config.word_list()
    if not config.hidden_enabled or not words:
        return None
    now = timezone.now()
    today = RedeemCode.objects.exclude(origin=RedeemCode.Origin.STAFF).filter(created_at__gt=now - timedelta(days=1))
    if today.count() >= config.max_per_day:
        return None
    chance = config.spawn_chance if origin == RedeemCode.Origin.SPAWN else config.catch_chance
    prize = _prize_for(chance, ball_id, special_id)
    if prize is None:
        return None
    for attempt in range(30):
        # every code ever made keeps its row, so a digit is added when the short ones start running out
        digits = config.digits + attempt // 10
        name = f"{random.choice(words)}{random.randrange(10**digits):0{digits}}"
        try:
            with transaction.atomic():
                RedeemCode.objects.create(
                    code=name,
                    prize=prize,
                    max_uses=prize.hidden_uses,
                    uses_per_player=prize.hidden_uses_per_player,
                    expires_at=now + timedelta(minutes=config.valid_minutes),
                    origin=origin,
                    guild_id=guild_id,
                )
        except IntegrityError:
            continue
        log.info("code %s hidden in a %s of server %s, for %s", name, origin, guild_id, prize)
        return _line(config, prize, name)
    log.warning("no free name left for a hidden code: add words or digits in the panel")
    return None
