"""
The door Franky knocks on.

`GET  /api/franky`           its lists, its lines and its triggers; 304 when nothing changed
`GET  /api/franky/art/<id>`  the picture of a treasure whose emoji cannot be copied
`POST /api/franky/lines`     the lines it had before the panel held them, taken once
`POST /api/franky/quizzes`   its quizzes, the same way

It has a port of its own rather than a path of the Royale bridge, so that neither can be broken or switched off
by the other. Like that one, the port is published on the host's loopback only (`127.0.0.1:15263`), and every
request carries the shared secret.
"""

import hashlib
import json
import logging
import secrets
from typing import TYPE_CHECKING, Any, Awaitable, Callable

import discord
from aiohttp import web

from .. import feed
from ..models import FrankySettings

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot

log = logging.getLogger("ballsdex.franky_bridge")

PORT = 15263

type Copy = Callable[[Any], Awaitable[tuple[int, int]]]


class FrankyDoor:
    def __init__(self, bot: "BallsDexBot"):
        self.bot = bot
        self.runner: web.AppRunner | None = None
        # emojis a treasure names and this bot does not have, so that Discord is asked once about each
        self._missing: set[int] = set()

    def application(self) -> web.Application:
        app = web.Application(middlewares=[self._guard])
        app.router.add_get("/api/franky", self.read)
        app.router.add_get(r"/api/franky/art/{ball_id:\d{1,18}}", self.picture)
        app.router.add_post("/api/franky/lines", self.take_lines)
        app.router.add_post("/api/franky/quizzes", self.take_quizzes)
        return app

    async def open(self, port: int = PORT) -> None:
        runner = web.AppRunner(self.application(), access_log=None)
        await runner.setup()
        try:
            # every interface inside the container: the host only publishes this on its loopback
            await web.TCPSite(runner, host="0.0.0.0", port=port).start()
        except OSError:
            # Franky keeps its last lists; the dex must not stay down for it
            log.exception("franky bridge: port %s could not be opened", port)
            await runner.cleanup()
            return
        self.runner = runner
        log.info("Franky bridge listening on port %s", port)

    async def close(self) -> None:
        if self.runner is not None:
            await self.runner.cleanup()
            self.runner = None

    @web.middleware
    async def _guard(self, request: web.Request, handler) -> web.StreamResponse:
        config = await FrankySettings.aload()
        expected = config.shared_secret.strip().encode("utf-8", "replace")
        if not expected:
            return web.json_response({"error": "the bridge has no secret configured"}, status=503)
        scheme, _, given = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not secrets.compare_digest(given.strip().encode("utf-8", "replace"), expected):
            log.warning("franky bridge: a request arrived with a wrong or missing secret")
            return web.json_response({"error": "wrong or missing secret"}, status=401)
        if not config.enabled:
            return web.json_response({"error": "the bridge is switched off"}, status=503)
        request["config"] = config
        return await handler(request)

    def _animated(self, emoji_id: int) -> bool | None:
        emoji = self.bot.get_emoji(emoji_id)
        return emoji.animated if emoji is not None else None

    async def _know_emojis(self, config: FrankySettings) -> bool:
        """
        Read the bot's emojis again when one that is needed is not known, so it is not taken for missing.
        False when they could not be read: Franky would be told to make its emojis out of the spawn art.
        """
        needed = await feed.aemoji_ids(config)
        # one added since the bot started is not in its cache
        if all(self.bot.get_emoji(emoji_id) is not None for emoji_id in needed - self._missing):
            return True
        try:
            for emoji in await self.bot.fetch_application_emojis():
                self.bot.application_emojis[emoji.id] = emoji
        except discord.HTTPException:
            log.warning("franky bridge: the emojis of the bot could not be read again", exc_info=True)
            return False
        self._missing = {emoji_id for emoji_id in needed if self.bot.get_emoji(emoji_id) is None}
        return True

    async def read(self, request: web.Request) -> web.Response:
        config = request["config"]
        if not await self._know_emojis(config):
            return web.json_response({"error": "the emojis could not be read, ask again"}, status=503)
        body = json.dumps(await feed.apayload(config, self._animated), ensure_ascii=False).encode()
        tag = f'"{hashlib.sha256(body).hexdigest()[:32]}"'
        if request.headers.get("If-None-Match") == tag:
            return web.Response(status=304, headers={"ETag": tag})
        return web.Response(body=body, content_type="application/json", charset="utf-8", headers={"ETag": tag})

    async def picture(self, request: web.Request) -> web.Response:
        data = await feed.aart(int(request.match_info["ball_id"]))
        if data is None:
            return web.json_response({"error": "no such picture"}, status=404)
        return web.Response(body=data, content_type="image/png")

    async def take_lines(self, request: web.Request) -> web.Response:
        return await self._take(request, feed.aimport_lines, "lines", "triggers")

    async def take_quizzes(self, request: web.Request) -> web.Response:
        return await self._take(request, feed.aimport_quizzes, "quizzes", "questions")

    async def _take(self, request: web.Request, copy: Copy, first: str, second: str) -> web.Response:
        """What Franky had, copied once by `copy`, which counts the two things it is made of."""
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"error": "the body is not valid JSON"}, status=400)
        try:
            counts = await copy(body)
        except feed.ImportRefused as error:
            log.warning("franky bridge: %s refused, %s", first, error)
            return web.json_response({"error": str(error)}, status=409)
        log.info("franky bridge: %s %s and %s %s copied from Franky", counts[0], first, counts[1], second)
        return web.json_response({first: counts[0], second: counts[1]})
