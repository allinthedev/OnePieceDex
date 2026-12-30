"""
What a reward line gives, whether a tournament or a season pays it. Both kinds of line have the same prizes:
berries, pass currency, crew war points and a card. A season also pays battle coins, and is alone in that.
"""

import logging
import random

from currency_app import battle_coins

from bd_models.models import BallInstance
from settings.models import settings

from ..models import BattleSeasonReward, BattleTournamentReward

log = logging.getLogger("ballsdex.packages.battle.prizes")

type Reward = BattleTournamentReward | BattleSeasonReward


def reward_text(reward: Reward, event_pass, currency: str, war_points: int | None = None) -> str:
    """
    What a reward line gives, on one line. `war_points` is what a player was really given of them, for the
    ones who had no crew or no war to score for.
    """
    parts = []
    if reward.berries:
        parts.append(f"{reward.berries:,} {currency}")
    if isinstance(reward, BattleSeasonReward) and reward.battle_coins:
        parts.append(battle_coins.format_coins(reward.battle_coins))
    if reward.pass_currency:
        if event_pass is not None:
            from eventpass_app import wallet

            parts.append(wallet.format_tokens(event_pass, reward.pass_currency))
        else:
            parts.append(f"{reward.pass_currency:,} pass currency")
    points = reward.war_points if war_points is None else war_points
    if points:
        parts.append(f"{points:,} crew war points")
    if reward.ball_id:
        special = f"{reward.special.name} " if reward.special_id else ""  # pyright: ignore[reportOptionalMemberAccess]
        copies = f"{reward.amount}× " if reward.amount > 1 else ""
        parts.append(f"{copies}{special}{reward.ball.country}")  # pyright: ignore[reportOptionalMemberAccess]
    return ", ".join(parts)


def hand_over(reward: Reward, player_id: int, event_pass_id: int | None, label: str) -> None:
    """
    Give a player the currencies and the cards of a line. Called in the transaction that
    writes the payout. The crew war points are the caller's: they go through the war's own ledger.
    """
    from currency_app.ledger import adjust_money
    from currency_app.models import BattleWalletEntry, BerryTransaction
    from eventpass_app import wallet
    from eventpass_app.models import PassWalletEntry

    if reward.berries:
        adjust_money(
            player_id,
            reward.berries,
            reason=BerryTransaction.Reason.BATTLE_PAYOUT,
            description=label[: BerryTransaction.DESCRIPTION_MAX_LENGTH],
        )
    if isinstance(reward, BattleSeasonReward) and reward.battle_coins:
        battle_coins.adjust(player_id, reward.battle_coins, reason=BattleWalletEntry.Reason.SEASON, description=label)
    if reward.pass_currency:
        if event_pass_id is None:
            log.warning("%s pays a pass currency and names no pass: that part is not paid", label)
        else:
            wallet.adjust(
                player_id,
                event_pass_id,
                reward.pass_currency,
                reason=PassWalletEntry.Reason.ADMIN,
                description=label[: PassWalletEntry.DESCRIPTION_MAX_LENGTH],
            )
    if reward.ball_id:
        for _ in range(max(reward.amount, 1)):
            BallInstance(
                player_id=player_id,
                ball_id=reward.ball_id,
                special_id=reward.special_id,
                attack_bonus=random.randint(-settings.max_attack_bonus, settings.max_attack_bonus),
                health_bonus=random.randint(-settings.max_health_bonus, settings.max_health_bonus),
            ).save()
