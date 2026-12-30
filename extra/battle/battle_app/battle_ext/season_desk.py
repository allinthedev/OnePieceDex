"""
What happens around a season: the countdown to its start, and the rewards at its end.

Nothing here lives in memory: one loop reads the tables and does what is due, so a restart loses nothing.
"""

import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, NamedTuple

import discord
from asgiref.sync import sync_to_async
from currency_app import battle_coins
from currency_app.models import BattleWalletEntry
from discord.ext import commands, tasks
from discord.ui import MediaGallery, Separator, TextDisplay
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from ballsdex.core.discord import Container, LayoutView
from ballsdex.core.utils import checks
from bd_models.models import Player
from settings.models import settings

from ..models import BattleSeason, BattleSeasonCountdown, BattleSeasonPayout, BattleSeasonReward
from .info import media_url
from .prizes import hand_over, reward_text
from .standings import ranking

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot

log = logging.getLogger("ballsdex.packages.battle.seasons")

CHECK_EVERY_SECONDS = 30
# a battle whose last blow lands right at the end is still being written: the ranking waits for it
SETTLE = timedelta(minutes=2)
BAR_LENGTH = 12
# the most coins staff move in one command
MAX_ADJUST = 1_000_000_000
MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}
# a message holds 2000 characters
MESSAGE_LIMIT = 1900


# -- the rewards --------------------------------------------------------------------------------------------


class Paid(NamedTuple):
    """One player given one line. `war_points` is what was really written, 0 when there was no war or crew."""

    place: int
    player_id: int
    discord_id: int
    summary: str
    war_points: int


def _give_war_points(player_id: int, points: int, label: str) -> int:
    """Write crew war points, in the transaction of the payout. 0 with no war running, or for no crew's player."""
    from crew_app.models import CrewMembership, CrewWar, CrewWarEntry, CrewWarRule

    war = CrewWar.objects.filter(enabled=True).first()
    membership = CrewMembership.objects.filter(player_id=player_id).first()
    if war is None or membership is None or not war.is_live():
        return 0
    CrewWarEntry.objects.create(
        war=war,
        crew_id=membership.crew_id,
        player_id=player_id,
        source=CrewWarRule.Source.MANUAL,
        points=points,
        note=label[:128],
    )
    return points


def close_season(season_id: int, now: datetime | None = None) -> list[Paid] | None:
    """
    Give the rewards of a season that is over, once. None when there is nothing to do.

    Everything is one transaction, with the season's row locked: the rewards, the payouts that remember
    them and the date that closes the season are all written or none is. A bot stopped halfway starts over
    from nothing given, and a second one finds the season closed.
    """
    now = now or timezone.now()
    with transaction.atomic():
        season = BattleSeason.objects.select_for_update().get(pk=season_id)
        if season.rewards_given_at is not None or not season.enabled or season.ends_at > now - SETTLE:
            return None
        rewards = list(BattleSeasonReward.objects.filter(season=season).select_related("ball", "special"))
        if not rewards:
            return None
        table = ranking(season)
        discord_ids = dict(
            Player.objects.filter(pk__in=[row.player_id for row in table]).values_list("pk", "discord_id")
        )
        paid: list[Paid] = []
        for reward in rewards:
            label = f"Season {season.name}: {reward.places.lower()}"
            for place, row in enumerate(table[reward.first_place - 1 : reward.last_place], start=reward.first_place):
                given = BattleSeasonPayout.objects.filter(reward=reward)
                if given.filter(Q(player_id=row.player_id) | Q(place=place)).exists():
                    continue
                points = _give_war_points(row.player_id, reward.war_points, label) if reward.war_points else 0
                summary = reward_text(reward, season.event_pass, settings.currency_plural, points)
                BattleSeasonPayout.objects.create(
                    reward=reward, player_id=row.player_id, place=place, summary=summary[:256]
                )
                hand_over(reward, row.player_id, season.event_pass_id, label)
                paid.append(Paid(place, row.player_id, discord_ids[row.player_id], summary, points))
        BattleSeason.objects.filter(pk=season.pk).update(rewards_given_at=now)
    return sorted(paid, key=lambda line: line.place)


def results_text(name: str, paid: list[Paid]) -> str:
    """The end of a season as its channel reads it: every player paid, best first."""
    lines = [f"🏆 **{name}** is over! Its best fighters are rewarded:"]
    for index, line in enumerate(paid):
        text = f"{MEDALS.get(line.place, f'**{line.place}.**')} <@{line.discord_id}>: {line.summary}"
        if sum(map(len, lines)) + len(lines) + len(text) > MESSAGE_LIMIT:
            lines.append(f"…and {len(paid) - index} more.")
            break
        lines.append(text)
    return "\n".join(lines)


# -- the countdown ------------------------------------------------------------------------------------------


def time_left(starts_at: datetime, now: datetime) -> tuple[int, int, int]:
    """Days, hours and minutes to go. Rounded up, so that it never reads zero before the start."""
    minutes = max(0, -int((now - starts_at).total_seconds() // 60))
    return minutes // 1440, minutes % 1440 // 60, minutes % 60


def dial(days: int, hours: int, minutes: int) -> str:
    """The three figures as the plates of a departure board. Narrow enough for a phone."""
    cells = [f"{days:02}", f"{hours:02}", f"{minutes:02}"]
    names = ["DAYS", "HOURS", "MINS"]
    rows = [
        " ".join("╔══════╗" for _ in cells),
        " ".join(f"║{cell:^6}║" for cell in cells),
        " ".join("╚══════╝" for _ in cells),
        " ".join(f"{name:^8}" for name in names).rstrip(),
    ]
    return "```\n" + "\n".join(rows) + "\n```"


def progress(posted_at: datetime, starts_at: datetime, now: datetime) -> str:
    """How much of the wait is behind, counted from when the countdown was posted."""
    whole = (starts_at - posted_at).total_seconds()
    done = min(1.0, max(0.0, (now - posted_at).total_seconds() / whole)) if whole > 0 else 1.0
    filled = int(done * BAR_LENGTH)
    return f"⛵ {'▰' * filled}{'▱' * (BAR_LENGTH - filled)} 🏝️ **{int(done * 100)}%**"


def countdown_view(season: BattleSeason, posted_at: datetime, now: datetime, last_place: int = 0) -> LayoutView:
    """The countdown as it stands: ticking, on hold while the season is switched off, or over."""
    began = now >= season.starts_at
    if not season.enabled:
        title = "# ⏸️ The next battle season is on hold"
    elif began:
        title = "# 🔥 The new battle season has begun!"
    else:
        title = "# ⏳ The next battle season is coming"
    header = f"{title}\n## {season.name}"
    if season.description:
        header += f"\n{season.description[:1000]}"
    container = Container(TextDisplay(header), accent_colour=settings.embed_colour)
    if url := media_url(season.image):
        container.add_item(MediaGallery(discord.MediaGalleryItem(url)))
    container.add_item(Separator())
    if not season.enabled:
        container.add_item(TextDisplay("A new date will be announced."))
    elif began:
        container.add_item(
            TextDisplay(
                f"### ⚔️ Fight until {discord.utils.format_dt(season.ends_at, 'F')}\n"
                "`/battle info` tells what this season changes, `/battle start` opens a fight."
            )
        )
    else:
        container.add_item(TextDisplay(dial(*time_left(season.starts_at, now))))
        container.add_item(TextDisplay(progress(posted_at, season.starts_at, now)))
        container.add_item(Separator())
        container.add_item(
            TextDisplay(
                f"### 🗓️ {discord.utils.format_dt(season.starts_at, 'F')}\n"
                f"Starting {discord.utils.format_dt(season.starts_at, 'R')}"
            )
        )
    if season.enabled and last_place:
        who = "The best player" if last_place == 1 else f"The top {last_place}"
        container.add_item(TextDisplay(f"🎁 **{who}** of the season will be rewarded when it ends."))
    # nothing to click: the message is moved by the loop below, and no view has to be kept for it
    view = LayoutView(timeout=None)
    view.add_item(container)
    return view


def view_text(view: LayoutView) -> str:
    return "\n".join(item.content for item in view.walk_children() if isinstance(item, TextDisplay))


class SeasonDesk(commands.Cog):
    def __init__(self, bot: "BallsDexBot"):
        self.bot = bot
        # what each countdown last showed, so that a message is only edited when it reads differently
        self._shown: dict[int, str] = {}

    async def cog_load(self):
        self.check.start()

    async def cog_unload(self):
        self.check.cancel()

    @tasks.loop(seconds=CHECK_EVERY_SECONDS)
    async def check(self):
        await self.tick()

    @check.before_loop
    async def before_check(self):
        await self.bot.wait_until_ready()

    async def tick(self, now: datetime | None = None) -> None:
        """Do everything that is due: give the rewards of the seasons that ended, move the countdowns."""
        now = now or timezone.now()
        try:
            due = BattleSeason.objects.filter(
                enabled=True, ends_at__lte=now - SETTLE, rewards_given_at__isnull=True, rewards__isnull=False
            ).distinct()
            seasons = [season async for season in due]
            countdowns = [row async for row in BattleSeasonCountdown.objects.select_related("season")]
        except Exception:
            log.exception("Seasons: what is due could not be read")
            return
        for season in seasons:
            try:
                await self._close(season, now)
            except Exception:
                # nothing was given: the next round of checks tries again
                log.exception("Season %s: its rewards could not be given", season.name)
        for row in countdowns:
            try:
                await self._move(row, now)
            except Exception:
                log.exception("Season %s: its countdown in %s could not be moved", row.season.name, row.channel_id)

    async def _channel(self, channel_id: int):
        channel = self.bot.get_channel(channel_id)
        return channel if channel is not None else await self.bot.fetch_channel(channel_id)

    # -- the end of a season --------------------------------------------------------------

    async def _close(self, season: BattleSeason, now: datetime) -> None:
        paid = await sync_to_async(close_season)(season.pk, now)
        if paid is None:
            return
        log.info("Season %s is over: %s reward(s) given", season.name, len(paid))
        for line in paid:
            if line.war_points:
                from crew_app import scoring

                await scoring.announce(line.player_id, line.war_points, f"Season {season.name}")
        paid = [line for line in paid if line.summary]
        if not paid or season.rewards_channel_id is None:
            return
        try:
            channel = await self._channel(season.rewards_channel_id)
            await channel.send(results_text(season.name, paid))  # pyright: ignore[reportAttributeAccessIssue]
        except discord.HTTPException:
            log.warning("Season %s: its results could not be posted in %s", season.name, season.rewards_channel_id)

    # -- the countdown --------------------------------------------------------------------

    @staticmethod
    async def _last_place(season: BattleSeason) -> int:
        """The last place of this season that is given something, 0 when none is."""
        places = BattleSeasonReward.objects.filter(season=season).order_by("-last_place")
        return await places.values_list("last_place", flat=True).afirst() or 0

    async def _move(self, row: BattleSeasonCountdown, now: datetime) -> None:
        season = row.season
        if now < season.ends_at:
            view = countdown_view(season, row.posted_at, now, await self._last_place(season))
            text = view_text(view)
            if self._shown.get(row.pk) != text:
                try:
                    channel = await self._channel(row.channel_id)
                    message = channel.get_partial_message(row.message_id)  # pyright: ignore[reportAttributeAccessIssue]
                    await message.edit(view=view)
                except (discord.NotFound, discord.Forbidden):
                    # the message was deleted, or the channel is closed to the bot: nothing left to move
                    await self._forget(row)
                    return
                self._shown[row.pk] = text
        if now >= season.ends_at or (season.enabled and now >= season.starts_at):
            await self._forget(row)

    async def _forget(self, row: BattleSeasonCountdown) -> None:
        # by message: a new countdown posted in this channel meanwhile has taken the row over
        await BattleSeasonCountdown.objects.filter(pk=row.pk, message_id=row.message_id).adelete()
        self._shown.pop(row.pk, None)

    @commands.command(name="seasoncountdown", aliases=["countdown"])
    @commands.guild_only()
    @checks.has_permissions("battle_app.change_battleseason")
    async def seasoncountdown(self, ctx: commands.Context["BallsDexBot"]):
        """
        Post a live countdown to the next battle season in this channel.

        The season and its date are the ones of the admin panel. The bot keeps the message up to date until
        the season starts, and a new countdown in the same channel takes the place of the one before.
        """
        now = timezone.now()
        season = await BattleSeason.upcoming(now).afirst()
        if season is None:
            text = (
                "No battle season is scheduled. Create one in the admin panel with a start date to come and "
                "**enabled** ticked: the countdown is read from it."
            )
            off = await BattleSeason.objects.filter(enabled=False, starts_at__gt=now).order_by("starts_at").afirst()
            if off is not None:
                text += f"\n**{off.name}** has a date to come but is switched off."
            await ctx.send(text)
            return
        view = countdown_view(season, now, now, await self._last_place(season))
        message = await ctx.send(view=view)
        row, _ = await BattleSeasonCountdown.objects.aupdate_or_create(
            channel_id=ctx.channel.id, defaults={"season": season, "message_id": message.id, "posted_at": now}
        )
        self._shown[row.pk] = view_text(view)

    @commands.command(name="battlecoins")
    @checks.has_permissions("currency_app.change_battlewallet")
    async def battlecoins(
        self, ctx: commands.Context["BallsDexBot"], user: discord.User, amount: int, *, note: str = ""
    ):
        """
        Give a player battle coins, or take some back with a negative amount.

        Meant to put a mistake right: players win them with the rewards of a season. The note is kept in the
        history, and the player reads it in `/battle coins`.
        """
        player = await Player.objects.aget_or_none(discord_id=user.id)
        if player is None:
            await ctx.send(f"{user} does not play {settings.bot_name}.")
            return
        # a wallet, like any number of the database, stops somewhere
        if not amount or abs(amount) > MAX_ADJUST:
            await ctx.send(f"Give an amount other than 0, of {MAX_ADJUST:,} at most.")
            return
        try:
            balance = await battle_coins.aadjust(
                player.pk, amount, reason=BattleWalletEntry.Reason.ADMIN, description=note or "Set by the staff"
            )
        except battle_coins.NotEnough as error:
            await ctx.send(f"{user} only holds {battle_coins.format_coins(error.held)}. Nothing was taken.")
            return
        log.info(
            "%s (%s) moved %+d battle coins of %s (%s): %s",
            ctx.author,
            ctx.author.id,
            amount,
            user,
            user.id,
            note,
            extra={"webhook": True},
        )
        await ctx.send(f"{amount:+,} for {user}, who now holds {battle_coins.format_coins(balance)}.")
