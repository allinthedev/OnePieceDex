"""
Single entry point for every movement of the battle coins, the currency the battle seasons pay.

Every change goes through `adjust` (or `aadjust`), which locks the wallet, moves the balance and writes the
matching `BattleWalletEntry` in one transaction. Nothing lets a player give coins to another, and a season is
the only way to win some: staff can put a mistake right with `/shop admin tokens`.
"""

from asgiref.sync import sync_to_async
from django.db import transaction

from settings.models import settings


class NotEnough(Exception):
    """A wallet was asked for more than it holds."""

    def __init__(self, held: int, asked: int):
        self.held = held
        self.asked = asked
        super().__init__(f"holds {held}, asked for {asked}")


async def abalance(player_id: int) -> int:
    from .models import BattleWallet

    held = await BattleWallet.objects.filter(player_id=player_id).values_list("balance", flat=True).afirst()
    return held or 0


def adjust(player_id: int, amount: int, *, reason: str, description: str = "") -> int:
    """
    Apply a signed change to a player's wallet and record it. Returns the new balance.

    Raises `NotEnough` on a debit the wallet cannot cover, with nothing moved.
    """
    from .models import BattleWallet, BattleWalletEntry

    with transaction.atomic():
        BattleWallet.objects.get_or_create(player_id=player_id)
        wallet = BattleWallet.objects.select_for_update().get(player_id=player_id)
        balance = wallet.balance + amount
        if balance < 0:
            raise NotEnough(wallet.balance, -amount)
        wallet.balance = balance
        if reason == BattleWalletEntry.Reason.SEASON:
            wallet.earned += amount
        wallet.save(update_fields=("balance", "earned", "updated_at"))
        BattleWalletEntry.objects.create(
            wallet=wallet,
            amount=amount,
            balance_after=balance,
            reason=reason,
            description=description[: BattleWalletEntry.DESCRIPTION_MAX_LENGTH],
        )
    return balance


async def aadjust(player_id: int, amount: int, *, reason: str, description: str = "") -> int:
    """Async wrapper around [`adjust`][]."""
    return await sync_to_async(adjust)(player_id, amount, reason=reason, description=description)


def coin_name(amount: int) -> str:
    if amount == 1:
        return settings.battle_coin_name
    return settings.battle_coin_plural_name or f"{settings.battle_coin_name}s"


def format_coins(amount: int) -> str:
    """An amount as players read it: "1,200 🪙 Wapocoins"."""
    return " ".join(part for part in (f"{amount:,}", settings.battle_coin_emoji.strip(), coin_name(amount)) if part)
