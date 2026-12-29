"""
Who is ahead in battles: the ranking `/battle leaderboard` shows, and the one the rewards of a season are
given from. One function for both, so that nobody is shown a place and given another.
"""

from typing import NamedTuple

from asgiref.sync import sync_to_async

from bd_models.models import BlacklistedID, Player

from ..models import BattleRecord, BattleSeason


class Standing(NamedTuple):
    player_id: int
    wins: int
    losses: int


def ranking(season: BattleSeason | None = None) -> list[Standing]:
    """
    Every player with a win, best first, over the battles of a season or over all of them.

    Most wins first; between two players on as many, the one who lost less, then the one who got there
    first. A blacklisted player is not in it and holds no place: whoever is behind moves up. Their battles
    still count for the players they fought.
    """
    records = BattleRecord.objects.filter(winner__isnull=False)
    if season is not None:
        # the battles finished between the season's two dates: a record is written when a battle ends, and
        # carries no season of its own
        records = records.filter(created_at__gte=season.starts_at, created_at__lt=season.ends_at)
    wins: dict[int, int] = {}
    losses: dict[int, int] = {}
    last_win: dict[int, int] = {}
    # a battle whose winner has since left the dex has nobody to credit, and so nobody to charge with the
    # loss either: the filter above leaves it out
    rows = records.order_by("created_at", "pk").values_list("player1_id", "player2_id", "winner_id")
    for position, (player1_id, player2_id, winner_id) in enumerate(rows):
        loser_id = player2_id if winner_id == player1_id else player1_id
        wins[winner_id] = wins.get(winner_id, 0) + 1
        losses[loser_id] = losses.get(loser_id, 0) + 1
        last_win[winner_id] = position
    banned = Player.objects.filter(discord_id__in=BlacklistedID.objects.values("discord_id"))
    for player_id in banned.filter(pk__in=list(wins)).values_list("pk", flat=True):
        del wins[player_id]
    order = sorted(wins, key=lambda player_id: (-wins[player_id], losses.get(player_id, 0), last_win[player_id]))
    return [Standing(player_id, wins[player_id], losses.get(player_id, 0)) for player_id in order]


aranking = sync_to_async(ranking)
