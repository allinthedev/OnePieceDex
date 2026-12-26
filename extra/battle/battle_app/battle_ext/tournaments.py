"""
Knockout tournaments the bot runs by itself, from what the panel says.

A tournament is announced at one date, in its channel, with a Join and a Leave button. At its start date the
bracket is drawn and each match gets a thread with a battle plan in it; a player who is not ready when the
time to get ready is over forfeits. Winners meet in the next round until one is left, and every place is
paid what the panel promised it.

Nothing here lives in memory: one loop reads the tables and does what is due, so a restart loses nothing.
A restart does call off every open battle (see the package's `setup`): a match whose battle is gone gets a
new plan and its players their time again.
"""

import logging
import random
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import discord
from asgiref.sync import sync_to_async
from discord.ext import commands, tasks
from django.db import IntegrityError, transaction
from django.utils import timezone

from bd_models.models import BallInstance, Player
from settings.models import settings

from ..models import (
    BattleRecord,
    BattleSession,
    BattleSessionStatus,
    BattleTournament,
    BattleTournamentEntry,
    BattleTournamentMatch,
    BattleTournamentPayout,
    BattleTournamentReward,
    TournamentMatchStatus,
    TournamentPlace,
    TournamentStatus,
)

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot

log = logging.getLogger("ballsdex.packages.battle.tournaments")

CHECK_EVERY_SECONDS = 20
FORFEIT = "forfeit"
BYE = "bye"
PLACE_NAMES = {
    TournamentPlace.WINNER: "Winner",
    TournamentPlace.FINALIST: "Finalist",
    TournamentPlace.SEMI_FINALISTS: "Semi-finalists",
    TournamentPlace.EVERYONE: "Everyone in the bracket",
}


# -- pure rules ---------------------------------------------------------------------------------------------


def pairs(player_ids: list[int]) -> list[tuple[int, int | None]]:
    """The matches of a round, in order: two by two, the odd one out going through on a bye."""
    return [
        (player_ids[index], player_ids[index + 1] if index + 1 < len(player_ids) else None)
        for index in range(0, len(player_ids), 2)
    ]


def places(matches: list[dict], last_round: int, winner_id: int | None) -> dict[int, int]:
    """
    Who finished where, from the matches of a bracket (`round`, `player1`, `player2`, `winner`, `note`).

    The winner, whoever lost the last round (the finalist) and whoever lost the round before (the
    semi-finalists). A player who forfeited has no place: it gets what everyone gets and nothing more.
    """
    found: dict[int, int] = {}
    if winner_id is not None:
        found[winner_id] = TournamentPlace.WINNER
    by_round = {last_round: TournamentPlace.FINALIST, last_round - 1: TournamentPlace.SEMI_FINALISTS}
    for match in matches:
        place = by_round.get(match["round"])
        if place is None or match["player2"] is None or match["note"] == FORFEIT:
            continue
        for player_id in (match["player1"], match["player2"]):
            if player_id != match["winner"] and player_id not in found:
                found[player_id] = place
    return found


def no_show_winner(state: dict) -> str | None:
    """
    Who takes a match whose plan never started: the side that was ready, or failing that the only side
    that put a character in its deck. None when neither stands out: both are out.
    """
    shown = {side: (bool(state.get(f"{side}_ready")), bool(state.get(f"{side}_balls"))) for side in ("p1", "p2")}
    if shown["p1"] == shown["p2"]:
        return None
    return "p1" if shown["p1"] > shown["p2"] else "p2"


async def record_result(match_id: int, winner_id: int) -> bool:
    """A battle of a tournament is over: its match is too. False when the match was already settled."""
    settled = await BattleTournamentMatch.objects.filter(pk=match_id, status=TournamentMatchStatus.OPEN).aupdate(
        status=TournamentMatchStatus.DONE, winner_id=winner_id
    )
    return bool(settled)


# -- rewards ------------------------------------------------------------------------------------------------


def reward_text(reward: BattleTournamentReward, event_pass, currency: str) -> str:
    """What a reward line gives, on one line."""
    parts = []
    if reward.berries:
        parts.append(f"{reward.berries:,} {currency}")
    if reward.pass_currency:
        if event_pass is not None:
            from eventpass_app import wallet

            parts.append(wallet.format_tokens(event_pass, reward.pass_currency))
        else:
            parts.append(f"{reward.pass_currency:,} pass currency")
    if reward.war_points:
        parts.append(f"{reward.war_points:,} crew war points")
    if reward.ball_id:
        special = f"{reward.special.name} " if reward.special_id else ""  # pyright: ignore[reportOptionalMemberAccess]
        copies = f"{reward.amount}× " if reward.amount > 1 else ""
        parts.append(f"{copies}{special}{reward.ball.country}")  # pyright: ignore[reportOptionalMemberAccess]
    return ", ".join(parts)


def pay(tournament_id: int) -> list[tuple[int, int]]:
    """
    Hand every reward line to the players of its place, once. Returns the crew war points still to be
    written, as (player id, points): those go through the war's own ledger, which is asynchronous.
    """
    from currency_app.ledger import adjust_money
    from currency_app.models import BerryTransaction
    from eventpass_app import wallet
    from eventpass_app.models import PassWalletEntry

    tournament = BattleTournament.objects.select_related("event_pass").get(pk=tournament_id)
    entries = list(BattleTournamentEntry.objects.filter(tournament=tournament))
    points: list[tuple[int, int]] = []
    for reward in tournament.rewards.select_related("ball", "special"):
        label = f"Tournament {tournament.name}: {PLACE_NAMES[reward.place]}"  # pyright: ignore[reportArgumentType]
        for entry in entries:
            if reward.place != TournamentPlace.EVERYONE and entry.place != reward.place:
                continue
            with transaction.atomic():
                try:
                    with transaction.atomic():
                        row = BattleTournamentPayout.objects.create(reward=reward, player_id=entry.player_id)
                except IntegrityError:
                    continue
                if reward.berries:
                    adjust_money(
                        entry.player_id,
                        reward.berries,
                        reason=BerryTransaction.Reason.BATTLE_PAYOUT,
                        description=label[: BerryTransaction.DESCRIPTION_MAX_LENGTH],
                    )
                if reward.pass_currency:
                    if tournament.event_pass_id is None:
                        log.warning("%s pays a pass currency and names no pass: that part is not paid", label)
                    else:
                        wallet.adjust(
                            entry.player_id,
                            tournament.event_pass_id,
                            reward.pass_currency,
                            reason=PassWalletEntry.Reason.ADMIN,
                            description=label[: PassWalletEntry.DESCRIPTION_MAX_LENGTH],
                        )
                if reward.ball_id:
                    for _ in range(max(reward.amount, 1)):
                        BallInstance(
                            player_id=entry.player_id,
                            ball_id=reward.ball_id,
                            special_id=reward.special_id,
                            attack_bonus=random.randint(-settings.max_attack_bonus, settings.max_attack_bonus),
                            health_bonus=random.randint(-settings.max_health_bonus, settings.max_health_bonus),
                        ).save()
                if reward.war_points:
                    points.append((entry.player_id, reward.war_points))
                row.summary = reward_text(reward, tournament.event_pass, "berries")[:256]
                row.save(update_fields=("summary",))
    return points


async def give_war_points(tournament: BattleTournament, points: list[tuple[int, int]]) -> None:
    """Write the crew war points of a tournament. Skipped for a player with no crew, and with no war running."""
    if not points:
        return
    from crew_app import scoring
    from crew_app.models import CrewMembership

    live = await scoring.live_war()
    if live is None:
        log.info("Tournament %s: no crew war is running, its war points are not given", tournament.name)
        return
    war = live[0]
    for player_id, amount in points:
        membership = await CrewMembership.objects.filter(player_id=player_id).afirst()
        if membership is not None:
            await scoring.award(war, player_id, membership.crew_id, amount, note=f"Tournament {tournament.name}")


# -- the announcement ---------------------------------------------------------------------------------------


def stamp(moment: datetime, style: str = "F") -> str:
    return f"<t:{int(moment.timestamp())}:{style}>"


class TournamentView(discord.ui.View):
    """Join and Leave, under the announcement. Its buttons carry the tournament: they survive a restart."""

    def __init__(self, cog: "Tournaments", tournament_id: int):
        super().__init__(timeout=None)
        self.cog = cog
        self.tournament_id = tournament_id
        join = discord.ui.Button(
            label="Join", style=discord.ButtonStyle.success, custom_id=f"battle_tournament_join:{tournament_id}"
        )
        leave = discord.ui.Button(
            label="Leave", style=discord.ButtonStyle.secondary, custom_id=f"battle_tournament_leave:{tournament_id}"
        )
        join.callback = self.join  # type: ignore[method-assign]
        leave.callback = self.leave  # type: ignore[method-assign]
        self.add_item(join)
        self.add_item(leave)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await interaction.client.blacklist_check(interaction)  # type: ignore[attr-defined]

    async def join(self, interaction: discord.Interaction):
        await self.cog.on_join(interaction, self.tournament_id)

    async def leave(self, interaction: discord.Interaction):
        await self.cog.on_leave(interaction, self.tournament_id)


class Tournaments(commands.Cog):
    def __init__(self, bot: "BallsDexBot"):
        self.bot = bot
        self._unreachable: set[int] = set()

    async def cog_load(self):
        self.check.start()

    async def cog_unload(self):
        self.check.cancel()

    @tasks.loop(seconds=CHECK_EVERY_SECONDS)
    async def check(self):
        try:
            await self.tick()
        except Exception:
            log.exception("The round of checks on tournaments failed")

    @check.before_loop
    async def before_check(self):
        await self.bot.wait_until_ready()
        await self.register_views()

    async def register_views(self):
        """Put the buttons back under the announcements still open for registration."""
        waiting = BattleTournament.objects.filter(status=TournamentStatus.ANNOUNCED, message_id__isnull=False)
        async for tournament in waiting:
            self.bot.add_view(TournamentView(self, tournament.pk), message_id=tournament.message_id)

    # -- helpers --------------------------------------------------------------------------

    async def _channel(self, channel_id: int | None):
        if channel_id is None:
            return None
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException:
                channel = None
        if channel is None and channel_id not in self._unreachable:
            self._unreachable.add(channel_id)
            log.warning("Tournaments: the channel %s cannot be reached", channel_id)
        return channel

    async def _say(self, channel_id: int | None, text: str) -> None:
        channel = await self._channel(channel_id)
        if channel is None:
            return
        try:
            await channel.send(text)  # pyright: ignore[reportAttributeAccessIssue]
        except discord.HTTPException:
            log.warning("Tournaments: could not write in %s", channel_id)

    async def _name(self, player: Player) -> str:
        user = self.bot.get_user(player.discord_id)
        return user.display_name if user is not None else f"Player {player.discord_id}"

    async def announcement(self, tournament: BattleTournament, closing: str = "") -> discord.Embed:
        count = await BattleTournamentEntry.objects.filter(tournament=tournament).acount()
        embed = discord.Embed(title=f"🏆 {tournament.name}", color=settings.embed_colour)
        lines = [tournament.description] if tournament.description else []
        lines.append(f"**Starts** {stamp(tournament.starts_at)} ({stamp(tournament.starts_at, 'R')})")
        lines.append(
            f"**Format** knockout, decks of {tournament.deck_size}, one thread per match. Once a match opens "
            f"you have **{tournament.pick_minutes} minutes** to build your deck and press Ready, or you forfeit."
        )
        embed.description = "\n".join(lines)
        currency = settings.currency_display_plural(self.bot)
        rewards = BattleTournamentReward.objects.filter(tournament=tournament).select_related("ball", "special")
        event_pass = None
        if tournament.event_pass_id:
            event_pass = await sync_to_async(lambda: tournament.event_pass)()
        prizes: dict[int, list[str]] = {}
        async for reward in rewards:
            told = reward_text(reward, event_pass, currency)
            if told:
                prizes.setdefault(reward.place, []).append(told)
        order = (
            TournamentPlace.WINNER,
            TournamentPlace.FINALIST,
            TournamentPlace.SEMI_FINALISTS,
            TournamentPlace.EVERYONE,
        )
        told_all = [f"**{PLACE_NAMES[place]}**: {', '.join(prizes[place])}" for place in order if place in prizes]
        if told_all:
            embed.add_field(name="Prizes", value="\n".join(told_all)[:1024], inline=False)
        limit = f" / {tournament.max_players}" if tournament.max_players else ""
        embed.add_field(name="Players", value=f"{count}{limit}", inline=False)
        if closing:
            embed.set_footer(text=closing)
        return embed

    async def _edit_announcement(self, tournament: BattleTournament, closing: str = "", *, keep_buttons: bool):
        channel = await self._channel(tournament.channel_id)
        if channel is None or not tournament.message_id:
            return
        try:
            message = await channel.fetch_message(tournament.message_id)  # pyright: ignore[reportAttributeAccessIssue]
            embed = await self.announcement(tournament, closing)
            if keep_buttons:
                await message.edit(embed=embed)
            else:
                await message.edit(embed=embed, view=None)
        except discord.HTTPException:
            pass

    # -- Join and Leave -------------------------------------------------------------------

    async def _open_for(self, tournament_id: int) -> BattleTournament | None:
        tournament = await BattleTournament.objects.filter(pk=tournament_id).afirst()
        if tournament is None or tournament.status != TournamentStatus.ANNOUNCED:
            return None
        return tournament if timezone.now() < tournament.starts_at else None

    async def on_join(self, interaction: discord.Interaction, tournament_id: int):
        tournament = await self._open_for(tournament_id)
        if tournament is None:
            await interaction.response.send_message("Registration for this tournament is closed.", ephemeral=True)
            return
        player, _ = await Player.objects.aget_or_create(discord_id=interaction.user.id)
        entries = BattleTournamentEntry.objects.filter(tournament=tournament)
        if await entries.filter(player=player).aexists():
            await interaction.response.send_message("You are already in.", ephemeral=True)
            return
        if tournament.max_players and await entries.acount() >= tournament.max_players:
            await interaction.response.send_message("This tournament is full.", ephemeral=True)
            return
        try:
            await BattleTournamentEntry.objects.acreate(tournament=tournament, player=player)
        except IntegrityError:
            pass
        await interaction.response.send_message(
            f"You are in **{tournament.name}**. Be there {stamp(tournament.starts_at, 'R')}: your match opens in "
            "a thread of this channel.",
            ephemeral=True,
        )
        await self._edit_announcement(tournament, keep_buttons=True)

    async def on_leave(self, interaction: discord.Interaction, tournament_id: int):
        tournament = await self._open_for(tournament_id)
        if tournament is None:
            await interaction.response.send_message("Registration for this tournament is closed.", ephemeral=True)
            return
        gone, _ = await BattleTournamentEntry.objects.filter(
            tournament=tournament, player__discord_id=interaction.user.id
        ).adelete()
        await interaction.response.send_message(
            f"You left **{tournament.name}**." if gone else "You were not in.", ephemeral=True
        )
        if gone:
            await self._edit_announcement(tournament, keep_buttons=True)

    # -- what is due ----------------------------------------------------------------------

    async def tick(self, now: datetime | None = None) -> None:
        """Do everything that is due: announce, start, open and settle matches, move on, pay."""
        now = now or timezone.now()
        due = BattleTournament.objects.filter(enabled=True)
        async for tournament in due.filter(status=TournamentStatus.DRAFT, announce_at__lte=now):
            await self._announce(tournament)
        async for tournament in due.filter(status=TournamentStatus.ANNOUNCED, starts_at__lte=now):
            await self._start(tournament, now)
        async for tournament in due.filter(status=TournamentStatus.RUNNING):
            await self._advance(tournament, now)

    async def _announce(self, tournament: BattleTournament) -> None:
        channel = await self._channel(tournament.channel_id)
        if channel is None:
            return
        claimed = await BattleTournament.objects.filter(pk=tournament.pk, status=TournamentStatus.DRAFT).aupdate(
            status=TournamentStatus.ANNOUNCED
        )
        if not claimed:
            return
        tournament.status = TournamentStatus.ANNOUNCED
        view = TournamentView(self, tournament.pk)
        try:
            message = await channel.send(embed=await self.announcement(tournament), view=view)  # pyright: ignore[reportAttributeAccessIssue]
        except discord.HTTPException:
            # given back: the next round of checks tries again
            await BattleTournament.objects.filter(pk=tournament.pk).aupdate(status=TournamentStatus.DRAFT)
            log.warning("Tournament %s could not be announced in %s", tournament.name, tournament.channel_id)
            return
        tournament.message_id = message.id
        await BattleTournament.objects.filter(pk=tournament.pk).aupdate(message_id=message.id)

    async def _start(self, tournament: BattleTournament, now: datetime) -> None:
        claimed = await BattleTournament.objects.filter(pk=tournament.pk, status=TournamentStatus.ANNOUNCED).aupdate(
            status=TournamentStatus.RUNNING, round=1
        )
        if not claimed:
            return
        tournament.status, tournament.round = TournamentStatus.RUNNING, 1
        entries = BattleTournamentEntry.objects.filter(tournament=tournament).select_related("player")
        players = [entry.player async for entry in entries]
        if len(players) < 2:
            await BattleTournament.objects.filter(pk=tournament.pk).aupdate(
                status=TournamentStatus.CANCELLED, finished_at=now
            )
            await self._edit_announcement(tournament, "Called off: not enough players.", keep_buttons=False)
            await self._say(tournament.channel_id, f"**{tournament.name}** is called off: not enough players joined.")
            return
        random.shuffle(players)
        await self._edit_announcement(tournament, "Registration is closed.", keep_buttons=False)
        await self._draw_round(tournament, 1, players)

    async def _draw_round(self, tournament: BattleTournament, number: int, players: list[Player]) -> None:
        by_id = {player.pk: player for player in players}
        lines = []
        for position, (first, second) in enumerate(pairs([player.pk for player in players])):
            await BattleTournamentMatch.objects.acreate(
                tournament=tournament,
                round=number,
                position=position,
                player1_id=first,
                player2_id=second,
                # a bye is over before it began
                status=TournamentMatchStatus.DONE if second is None else TournamentMatchStatus.PENDING,
                winner_id=first if second is None else None,
                note=BYE if second is None else "",
            )
            if second is None:
                lines.append(f"- <@{by_id[first].discord_id}> goes through without a match")
            else:
                lines.append(f"- <@{by_id[first].discord_id}> vs <@{by_id[second].discord_id}>")
        title = "the final" if len(players) == 2 else f"round {number}"
        await self._say(tournament.channel_id, f"🏆 **{tournament.name}**: {title}\n" + "\n".join(lines))

    async def _advance(self, tournament: BattleTournament, now: datetime) -> None:
        battle = self.bot.get_cog("Battle")
        if battle is None:
            return
        matches = BattleTournamentMatch.objects.filter(tournament=tournament, round=tournament.round)
        async for match in matches.select_related("player1", "player2"):
            try:
                if match.status == TournamentMatchStatus.OPEN:
                    await self._watch(tournament, match, battle, now)
                if match.status == TournamentMatchStatus.PENDING:
                    await self._open(tournament, match, battle, now)
            except Exception:
                log.exception("Tournament %s: match %s could not be looked after", tournament.name, match.pk)
        if not await matches.exclude(status=TournamentMatchStatus.DONE).aexists():
            await self._next_round(tournament, now)

    async def _settle(self, match: BattleTournamentMatch, winner: Player | None, note: str, text: str) -> None:
        settled = await BattleTournamentMatch.objects.filter(
            pk=match.pk, status__in=(TournamentMatchStatus.PENDING, TournamentMatchStatus.OPEN)
        ).aupdate(status=TournamentMatchStatus.DONE, winner=winner, note=note)
        if settled:
            match.status = TournamentMatchStatus.DONE
            await self._say(match.thread_id, text)

    async def _open(self, tournament: BattleTournament, match: BattleTournamentMatch, battle, now: datetime):
        first, second = match.player1, match.player2
        minutes = timedelta(minutes=tournament.pick_minutes)
        if match.thread_id is None:
            channel = await self._channel(tournament.channel_id)
            if channel is None:
                return
            name1, name2 = await self._name(first), await self._name(second)  # pyright: ignore[reportArgumentType]
            thread = await channel.create_thread(  # pyright: ignore[reportAttributeAccessIssue, reportCallIssue]
                name=f"{tournament.name} · R{match.round} · {name1} vs {name2}"[:100],
                type=discord.ChannelType.public_thread,
                auto_archive_duration=1440,
            )
            match.thread_id, match.deadline = thread.id, now + minutes
            await match.asave(update_fields=("thread_id", "deadline"))
            await thread.send(
                f"🏆 **{tournament.name}**, round {match.round}: <@{first.discord_id}> vs <@{second.discord_id}>\n"  # pyright: ignore[reportOptionalMemberAccess]
                f"Be ready {stamp(match.deadline, 'R')}: whoever is not forfeits."  # pyright: ignore[reportArgumentType]
            )
        else:
            thread = await self._channel(match.thread_id)
            if thread is None:
                return
        session, busy = await battle.open_tournament_plan(first, second, thread, tournament.deck_size, match.pk)
        if session is not None:
            match.status, match.session_id = TournamentMatchStatus.OPEN, session.pk
            await match.asave(update_fields=("status", "session_id"))
            return
        if match.deadline is None or now < match.deadline:
            return
        # still in a battle of their own when the time ran out
        winner = None if len(busy) > 1 else (second if busy[0] == first.pk else first)
        if winner is None:
            text = "Neither player was free in time: both forfeit."
        else:
            text = f"<@{winner.discord_id}> goes through: the other player was not free in time."
        await self._settle(match, winner, FORFEIT, text)

    async def _watch(self, tournament: BattleTournament, match: BattleTournamentMatch, battle, now: datetime):
        session = await BattleSession.objects.filter(pk=match.session_id).afirst()
        if session is None or session.status == BattleSessionStatus.CANCELLED:
            # a restart called the battle off: the match is played again, with its time again
            match.status, match.session_id = TournamentMatchStatus.PENDING, None
            match.deadline = now + timedelta(minutes=tournament.pick_minutes)
            await match.asave(update_fields=("status", "session_id", "deadline"))
            await self._say(
                match.thread_id,
                f"This battle was interrupted. A new plan is open: be ready {stamp(match.deadline, 'R')}.",  # pyright: ignore[reportArgumentType]
            )
        elif session.status == BattleSessionStatus.FINISHED:
            # the battle told its match as it ended; this is for the one that could not
            record = (
                await BattleRecord.objects.filter(player1_id=session.player1_id, player2_id=session.player2_id)
                .order_by("-pk")
                .afirst()
            )
            if record is not None and record.winner_id:
                winner = match.player1 if record.winner_id == match.player1_id else match.player2
                await self._settle(match, winner, "", f"<@{winner.discord_id}> goes through.")  # pyright: ignore[reportOptionalMemberAccess]
        elif session.status == BattleSessionStatus.PROPOSED and match.deadline and now >= match.deadline:
            side = no_show_winner(session.state)
            await battle.close_tournament_plan(session.pk)
            if side is None:
                await self._settle(match, None, FORFEIT, "Time is up and neither player was ready: both forfeit.")
            else:
                winner = match.player1 if side == "p1" else match.player2
                await self._settle(
                    match,
                    winner,
                    FORFEIT,
                    f"Time is up: <@{winner.discord_id}> goes through, the other player was not ready.",  # pyright: ignore[reportOptionalMemberAccess]
                )

    async def _next_round(self, tournament: BattleTournament, now: datetime) -> None:
        matches = BattleTournamentMatch.objects.filter(tournament=tournament, round=tournament.round)
        winners = [match.winner async for match in matches.select_related("winner").order_by("position")]
        through = [player for player in winners if player is not None]
        if len(through) <= 1:
            await self._finish(tournament, through[0] if through else None, now)
            return
        number = tournament.round + 1
        moved = await BattleTournament.objects.filter(pk=tournament.pk, round=tournament.round).aupdate(round=number)
        if moved:
            tournament.round = number
            await self._draw_round(tournament, number, through)

    async def _finish(self, tournament: BattleTournament, winner: Player | None, now: datetime) -> None:
        closed = await BattleTournament.objects.filter(pk=tournament.pk, status=TournamentStatus.RUNNING).aupdate(
            status=TournamentStatus.FINISHED, winner=winner, finished_at=now
        )
        if not closed:
            return
        rows = BattleTournamentMatch.objects.filter(tournament=tournament)
        matches = [
            {
                "round": match.round,
                "player1": match.player1_id,
                "player2": match.player2_id,
                "winner": match.winner_id,
                "note": match.note,
            }
            async for match in rows
        ]
        found = places(matches, tournament.round, winner.pk if winner else None)
        for player_id, place in found.items():
            await BattleTournamentEntry.objects.filter(tournament=tournament, player_id=player_id).aupdate(place=place)
        try:
            points = await sync_to_async(pay)(tournament.pk)
            await give_war_points(tournament, points)
        except Exception:
            log.exception("Tournament %s: its rewards could not all be given", tournament.name)

        entries = BattleTournamentEntry.objects.filter(tournament=tournament, place__isnull=False)
        podium: dict[int, list[str]] = {}
        async for entry in entries.select_related("player"):
            podium.setdefault(entry.place, []).append(f"<@{entry.player.discord_id}>")  # pyright: ignore[reportArgumentType]
        lines = [f"🏆 **{tournament.name}** is over!"]
        if winner is None:
            lines.append("Nobody was left standing: there is no winner.")
        for place in (TournamentPlace.WINNER, TournamentPlace.FINALIST, TournamentPlace.SEMI_FINALISTS):
            if place in podium:
                lines.append(f"**{PLACE_NAMES[place]}**: {', '.join(podium[place])}")
        if await BattleTournamentReward.objects.filter(tournament=tournament).aexists():
            lines.append("The prizes have been handed out.")
        await self._say(tournament.channel_id, "\n".join(lines))
