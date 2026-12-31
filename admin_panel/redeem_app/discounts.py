"""Spending the shop discounts won with a code."""

from __future__ import annotations

from django.db.models import F, Q
from django.utils import timezone

from .models import ShopDiscount


def _usable():
    return ShopDiscount.objects.filter(items_left__gt=0, expires_at__gt=timezone.now())


async def best_discount(discord_id: int, shop_id: int) -> ShopDiscount | None:
    """The biggest discount this player can use in this shop, the one ending first when several are as big."""
    mine = _usable().filter(Q(shop__isnull=True) | Q(shop_id=shop_id), player__discord_id=discord_id)
    return await mine.order_by("-percent", "expires_at").afirst()


async def take(discount: ShopDiscount, quantity: int) -> bool:
    """Spend it on `quantity` items. One conditional update, so two purchases can never share the last item."""
    mine = _usable().filter(pk=discount.pk, items_left__gte=quantity)
    return await mine.aupdate(items_left=F("items_left") - quantity) > 0


async def give_back(discount: ShopDiscount, quantity: int) -> None:
    """The purchase did not go through."""
    await ShopDiscount.objects.filter(pk=discount.pk).aupdate(items_left=F("items_left") + quantity)
