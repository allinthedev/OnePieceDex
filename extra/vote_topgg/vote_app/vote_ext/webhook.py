"""
The Top.gg vote webhook: a small web server inside the bot, and the reward a vote earns.

The server is written here rather than borrowed from Top.gg's SDK. That SDK was installed from its `master`
branch, which was rewritten and lost the webhook server this package was built on: the next rebuild of the
image left the package unable to start, and every vote unrewarded. What Top.gg sends is small and documented
(a signed JSON body), so reading it takes less code than following a library around.

A vote is told apart by the id Top.gg gives it. Top.gg sends a webhook again when it gets no answer in time,
so the same vote can arrive twice: the id is written first, under a unique constraint, and whoever writes it
owns the vote. The reward and the DM come after the answer has gone back, since drawing a card takes seconds.
"""

import asyncio
import hashlib
import hmac
import json
import logging
import random
import time
from typing import TYPE_CHECKING

import discord
from aiohttp import web
from django.db import IntegrityError
from django.db.models import Q
from django.utils import timezone

from ballsdex.core.game_events import Event, EventContext, bus
from bd_models.models import Ball, BallInstance, Player, Special
from preview.utils import refresh_cache
from settings.models import settings as bot_settings

from ..models import VoteRecord, VoteSettings

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot

log = logging.getLogger("ballsdex.extra.vote")

# where nginx sends what Top.gg posts (see bd-nginx.conf)
WEBHOOK_PATH = "/webhook/topgg"
WEBHOOK_PORT = 15261
# how old a signed request can be before it is taken for a replay, as Top.gg's own SDK does
SIGNATURE_MAX_AGE = 300


def signature_is_valid(secret: str, header: str, body: str, now: float | None = None) -> bool:
    """
    Whether `header`, the `x-topgg-signature` of a request, was made with our secret for this very body.

    The header reads `t=<unix time>,v1=<hex digest>`, the digest being the HMAC-SHA256 of `<time>.<body>`.
    """
    fields = dict(part.split("=", 1) for part in header.split(",") if "=" in part)
    stamp, received = fields.get("t", ""), fields.get("v1", "")
    if not stamp.isdigit() or not received:
        return False
    if abs((now if now is not None else time.time()) - int(stamp)) > SIGNATURE_MAX_AGE:
        return False
    expected = hmac.new(secret.encode(), f"{stamp}.{body}".encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, received)


async def _get_random_active_special() -> Special | None:
    now = timezone.now()
    population = [
        x
        async for x in Special.objects.filter(hidden=False, rarity__gt=0).filter(
            Q(start_date__isnull=True) | Q(start_date__lte=now), Q(end_date__isnull=True) | Q(end_date__gte=now)
        )
    ]
    if not population:
        return None
    return random.choices(population=population, weights=[x.rarity for x in population], k=1)[0]


async def _send_dm(bot: "BallsDexBot", discord_id: int, instance: BallInstance) -> None:
    try:
        user = await bot.fetch_user(discord_id)

        ball = instance.ball
        special = instance.special
        reward_name = f"{special.name} {ball.country}" if special else ball.country

        await refresh_cache()
        buffer = await asyncio.to_thread(instance.draw_card)

        await user.send(
            content=f"🎉 Thanks for voting! Here's your reward: **{reward_name}**",
            file=discord.File(buffer, "card.webp"),
        )
    except discord.Forbidden:
        log.info("Could not DM player %s their vote reward (DMs closed)", discord_id)
    except Exception:
        log.exception("Failed to DM vote reward to player %s", discord_id)


async def claim_vote(discord_id: int, vote_id: int) -> VoteRecord | None:
    """
    Write the vote down, or return None when it already is: the same webhook sent a second time.
    """
    player, _ = await Player.objects.aget_or_create(discord_id=discord_id)
    try:
        return await VoteRecord.objects.acreate(player=player, vote_id=vote_id)
    except IntegrityError:
        log.info("Vote %s of player %s was already counted, webhook ignored", vote_id, discord_id)
        return None


async def grant_reward(bot: "BallsDexBot", vote_settings: VoteSettings, record: VoteRecord, discord_id: int) -> None:
    """
    Hand out the card a recorded vote earns, tell the player, and tell the rest of the bot there was a vote.
    """
    balls = [
        x
        async for x in Ball.objects.filter(
            enabled=True,
            tradeable=True,
            rarity__gt=0,
            rarity__range=(vote_settings.min_rarity, vote_settings.max_rarity),
        )
    ]
    reward = None
    if balls:
        ball = random.choices(population=balls, weights=[x.rarity for x in balls], k=1)[0]
        special = None
        if random.random() < vote_settings.special_chance:
            special = await _get_random_active_special()
        reward = await BallInstance.objects.acreate(
            player_id=record.player_id,
            ball=ball,
            special=special,
            health_bonus=random.randint(-bot_settings.max_health_bonus, bot_settings.max_health_bonus),
            attack_bonus=random.randint(-bot_settings.max_attack_bonus, bot_settings.max_attack_bonus),
        )
        record.reward = reward
        await record.asave(update_fields=("reward",))
        await _send_dm(bot, discord_id, reward)
    else:
        log.warning("No ball available in the configured vote rarity range, no reward granted for %s", discord_id)

    # the vote counts whether or not a card could be drawn for it: the player did their bit either way
    await bus.dispatch(
        record.player_id, Event.VOTE, context=EventContext(instances=[reward] if reward is not None else [])
    )


class VoteWebhook:
    """
    The web server Top.gg posts votes to. One per bot; `stop` frees the port, so the package can be reloaded.
    """

    def __init__(self, bot: "BallsDexBot", vote_settings: VoteSettings, port: int = WEBHOOK_PORT):
        self.bot = bot
        self.vote_settings = vote_settings
        self.port = port
        self.runner: web.AppRunner | None = None
        # kept so a reward being drawn is not garbage collected half way, and can be waited for in tests
        self.rewards: set[asyncio.Task] = set()

    async def start(self) -> None:
        app = web.Application()
        app.router.add_post(WEBHOOK_PATH, self.handle)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        await web.TCPSite(self.runner, "0.0.0.0", self.port).start()
        log.info("Vote webhook server started on port %s", self.port)

    async def stop(self) -> None:
        if self.runner is not None:
            await self.runner.cleanup()
            self.runner = None

    async def handle(self, request: web.Request) -> web.Response:
        body = await request.text()
        header = request.headers.get("x-topgg-signature", "")
        if not signature_is_valid(self.vote_settings.webhook_secret, header, body):
            log.warning("Vote webhook refused: bad or missing signature (is the secret the one set on Top.gg?)")
            return web.Response(status=401)
        try:
            payload = json.loads(body)
            kind, data = payload["type"], payload["data"]
        except (ValueError, KeyError, TypeError):
            log.warning("Vote webhook refused: the body is not what Top.gg sends")
            return web.Response(status=400)

        if kind == "webhook.test":
            log.info("Top.gg sent a test webhook: the endpoint is reachable and the secret is right")
            return web.Response(status=204)
        if kind != "vote.create":
            # integrations and whatever Top.gg adds later: acknowledged, so it is not sent again and again
            return web.Response(status=204)

        try:
            discord_id, vote_id = int(data["user"]["platform_id"]), int(data["id"])
        except (ValueError, KeyError, TypeError):
            log.warning("Vote webhook refused: no voter or no vote id in %s", data)
            return web.Response(status=400)

        record = await claim_vote(discord_id, vote_id)
        if record is not None:
            task = asyncio.create_task(self._reward(record, discord_id))
            self.rewards.add(task)
            task.add_done_callback(self.rewards.discard)
        return web.Response(status=204)

    async def _reward(self, record: VoteRecord, discord_id: int) -> None:
        try:
            await grant_reward(self.bot, self.vote_settings, record, discord_id)
        except Exception:
            log.exception("Vote %s of player %s is recorded but its reward failed", record.vote_id, discord_id)


async def start_webhook_server(bot: "BallsDexBot", vote_settings: VoteSettings) -> VoteWebhook | None:
    if not vote_settings.webhook_secret:
        log.info("No vote webhook secret configured, the vote webhook server stays disabled.")
        return None
    server = VoteWebhook(bot, vote_settings)
    await server.start()
    return server
