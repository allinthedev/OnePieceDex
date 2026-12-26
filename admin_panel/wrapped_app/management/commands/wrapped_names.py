"""
Freeze the Discord name and avatar of every player who has a page, and the name of the servers their
page mentions.

    python manage.py wrapped_compute --year 2026 --freeze 2026-12-26      # writes the pages
    python manage.py wrapped_names --year 2026                            # names them
    python manage.py wrapped_compute --year 2026 --freeze 2026-12-26      # puts the names in the blocks

Names are asked from Discord's REST API with the bot's own token, the way the panel already checks who
owns the application when someone logs in: the panel and the bot are two processes, and the bot's cache
only holds the users it happens to have seen. Users are asked one at a time, since Discord has no route
for several, and the pace is the one Discord dictates in the headers of each answer.

Servers come after the players. The blocks of the hunt carry a `server_id` next to a name left empty,
since no table holds the name of a server; each one is asked once and its name written into the blocks
that point at it. Discord only names a server the bot is still on: one it has left, or that is gone,
stays without a name and the page says "a single server" instead. `wrapped_compute` keeps the names
already found when it writes the pages again.

It can be stopped and run again: a page that already has a name is skipped unless `--refresh` is given.
Every page gets its player's name; whether that name may appear on someone else's page is decided by
`wrapped_compute`, which only hands the names of public profiles to the modules.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any

import aiohttp
from django.core.management.base import BaseCommand, CommandError

from settings.models import Settings
from wrapped_app.models import PlayerWrapped, WrappedEdition

DISCORD_API = "https://discord.com/api/v10/"
CDN = "https://cdn.discordapp.com"
AVATAR_SIZE = 256

# pages saved together: what an interruption can lose at most
BATCH = 50
# how many times one user is asked again after a 429 or a server error before being left for the next run
ATTEMPTS = 5
# users in a row that could not be asked before the rest of the batch is left for the next run
GIVE_UP_AFTER = 5
# Discord answers 401 or 403 over and over to a bad token, and bans the address of a client that insists
MAX_REFUSALS = 3


# where a page names a server: (block, key of the name); the ID is always `server_id` in the same block
SERVER_NAMES = (("firstCatch", "server"), ("server", "name"))


def known_servers(pages: Any) -> dict[str, str]:
    """`server_id` to name, for every server the given pages already name."""
    known: dict[str, str] = {}
    for data in pages:
        for block_name, key in SERVER_NAMES:
            block = data.get(block_name) if isinstance(data, dict) else None
            if isinstance(block, dict) and block.get("server_id") and block.get(key):
                known[str(block["server_id"])] = block[key]
    return known


def name_servers(data: dict[str, Any], names: dict[str, str]) -> bool:
    """Write the names of `names` into the blocks of one page that lack one. True when the page changed."""
    changed = False
    for block_name, key in SERVER_NAMES:
        block = data.get(block_name)
        if isinstance(block, dict) and not block.get(key) and str(block.get("server_id")) in names:
            block[key] = names[str(block["server_id"])]
            changed = True
    return changed


class Refused(Exception):
    """Discord does not accept the token: nothing more will work."""


@dataclass
class Tally:
    named: int = 0
    unknown: int = 0
    deleted: int = 0
    failed: int = 0
    waited: float = 0.0


def avatar_url(user: dict[str, Any]) -> str:
    """
    The still picture of a user. An animated avatar is asked as a PNG: the page shows one frame.
    A user with no avatar gets the default one Discord draws for them.
    """
    user_id = int(user["id"])
    if user.get("avatar"):
        return f"{CDN}/avatars/{user_id}/{user['avatar']}.png?size={AVATAR_SIZE}"
    return f"{CDN}/embed/avatars/{(user_id >> 22) % 6}.png"


def display_name(user: dict[str, Any]) -> str:
    """The name Discord shows: the display name when the user set one, their username otherwise."""
    username = user.get("username") or ""
    if username.startswith("deleted_user_"):
        return ""
    return (user.get("global_name") or username)[:64]


class Pace:
    """
    The pace Discord dictates. Each answer says how many requests are left in the window and when it
    reopens; once none is left, the next request waits for it rather than earning a 429.
    """

    def __init__(self) -> None:
        self.resume_at = 0.0
        self.waited = 0.0

    async def wait(self) -> None:
        delay = self.resume_at - time.monotonic()
        if delay > 0:
            self.waited += delay
            await asyncio.sleep(delay)

    def hold(self, seconds: float) -> None:
        self.resume_at = max(self.resume_at, time.monotonic() + seconds)

    def read(self, headers: Any) -> None:
        try:
            if int(headers.get("X-RateLimit-Remaining", "1")) <= 0:
                self.hold(float(headers.get("X-RateLimit-Reset-After", "1")))
        except ValueError:
            pass


async def fetch(
    session: aiohttp.ClientSession, pace: Pace, route: str, discord_id: int
) -> dict[str, Any] | None | bool:
    """
    One user (`users`) or server (`guilds`) from Discord. Returns it, None when Discord does not know
    the ID or, for a server, when the bot is not on it, False when it could not be asked this time.
    """
    for attempt in range(ATTEMPTS):
        await pace.wait()
        try:
            async with session.get(f"{route}/{discord_id}") as response:
                pace.read(response.headers)
                if response.status == 200:
                    return await response.json()
                if response.status == 404 or (response.status == 403 and route == "guilds"):
                    # 403 on a server is "Missing Access": the bot has left it, which is no fault of the token
                    return None
                if response.status in (401, 403):
                    raise Refused(f"Discord answered {response.status}: the bot token is refused.")
                if response.status == 429:
                    body = await response.json(content_type=None)
                    retry_after = float((body or {}).get("retry_after") or response.headers.get("Retry-After") or 1)
                    # a small margin: asking a hair too early is one more 429 on the count Discord keeps
                    pace.hold(retry_after + 0.25)
                    continue
                # 5xx: Discord's trouble, worth another try a little later
                pace.hold(2.0 * (attempt + 1))
        except (aiohttp.ClientConnectionError, asyncio.TimeoutError):
            if attempt >= 1:
                return False
            pace.hold(2.0)
    return False


async def fetch_batch(
    token: str, api: str, pace: Pace, route: str, discord_ids: list[int]
) -> dict[int, dict[str, Any] | None | bool]:
    headers = {"Authorization": f"Bot {token}", "User-Agent": "DiscordBot (wrapped_names, 1.0)"}
    timeout = aiohttp.ClientTimeout(total=30)
    async with aiohttp.ClientSession(base_url=api, headers=headers, timeout=timeout) as session:
        # one after the other: every user shares one rate limit, so asking several at once gains nothing
        users: dict[int, dict[str, Any] | None | bool] = {}
        failures = 0
        for discord_id in discord_ids:
            if failures >= GIVE_UP_AFTER:
                users[discord_id] = False
                continue
            users[discord_id] = await fetch(session, pace, route, discord_id)
            failures = failures + 1 if users[discord_id] is False else 0
        return users


class Command(BaseCommand):
    help = "Freeze the Discord name and avatar of the players who have a wrapped, and the names of their servers."

    def add_arguments(self, parser) -> None:
        parser.add_argument("--year", type=int, default=None, help="The edition. Defaults to the latest one.")
        parser.add_argument("--refresh", action="store_true", help="Ask again for the pages that already have a name.")
        parser.add_argument("--only", type=int, default=None, metavar="DISCORD_ID", help="Name this player only.")
        parser.add_argument("--limit", type=int, default=None, help="Stop after this many players.")
        parser.add_argument(
            "--dry-run", action="store_true", help="Ask Discord, print what would change, save nothing."
        )
        parser.add_argument("--no-servers", action="store_true", help="Leave the names of the servers alone.")
        parser.add_argument("--no-players", action="store_true", help="Leave the names of the players alone.")
        parser.add_argument(
            "--api", default=DISCORD_API, help="Base URL of the Discord API. Only changed to test against a stand-in."
        )

    def handle(self, *args, **options) -> None:
        editions = WrappedEdition.objects.all()
        if options["year"] is not None:
            editions = editions.filter(year=options["year"])
        edition = editions.first()
        if edition is None:
            raise CommandError("No such edition: run wrapped_compute first, names are frozen on the pages it writes.")

        instance = Settings.objects.first()
        token = instance.bot_token if instance else ""
        if not token:
            raise CommandError("The bot token is empty in the settings: there is nothing to ask Discord with.")

        api = options["api"] if options["api"].endswith("/") else options["api"] + "/"
        pace = Pace()
        named = 0
        if not options["no_players"]:
            named += self.players(edition, token, api, pace, options)
        if not options["no_servers"]:
            named += self.servers(edition, token, api, pace, options)
        if options["dry_run"]:
            self.stdout.write(self.style.WARNING("Dry run: nothing was saved."))
        elif named:
            self.stdout.write("Run wrapped_compute again so that public names reach the blocks that quote them.")

    def players(self, edition: WrappedEdition, token: str, api: str, pace: Pace, options: dict[str, Any]) -> int:
        pages = PlayerWrapped.objects.filter(edition=edition).select_related("player").order_by("pk")
        if not options["refresh"]:
            pages = pages.filter(display_name="")
        if options["only"] is not None:
            pages = pages.filter(player__discord_id=options["only"])
        # the house account is not a Discord user
        pages = pages.exclude(player__discord_id=0)
        rows = list(pages[: options["limit"]] if options["limit"] else pages)
        if not rows:
            self.stdout.write("Every page already has a name. Use --refresh to ask again.")
            return 0
        self.stdout.write(f"{edition}: {len(rows)} player(s) to name.")

        tally = Tally()
        refusals = 0
        started = time.monotonic()
        for index in range(0, len(rows), BATCH):
            batch = rows[index : index + BATCH]
            try:
                users = asyncio.run(fetch_batch(token, api, pace, "users", [row.player.discord_id for row in batch]))
            except Refused as exc:
                refusals += 1
                if refusals >= MAX_REFUSALS or tally.named == 0:
                    raise CommandError(f"{exc} Stopped after {tally.named} name(s).") from exc
                continue
            if all(user is False for user in users.values()) and len(batch) > 1:
                # not one answer in a whole batch: Discord is down or cannot be reached, insisting helps nobody
                raise CommandError(
                    f"Discord cannot be reached at {api}. Stopped after {tally.named} name(s); run it again later, "
                    "the pages already named are skipped."
                )
            changed: list[PlayerWrapped] = []
            for row in batch:
                user = users[row.player.discord_id]
                if user is False:
                    tally.failed += 1
                    continue
                if user is None:
                    tally.unknown += 1
                    continue
                name = display_name(user)  # pyright: ignore[reportArgumentType]
                if not name:
                    tally.deleted += 1
                    continue
                row.display_name = name
                row.avatar_url = avatar_url(user)[:300]  # pyright: ignore[reportArgumentType]
                changed.append(row)
                tally.named += 1
                if options["dry_run"] or options["only"] is not None:
                    self.stdout.write(f"  {row.player.discord_id}: {row.display_name}  {row.avatar_url}")
            if changed and not options["dry_run"]:
                PlayerWrapped.objects.bulk_update(changed, ["display_name", "avatar_url"])
            done = min(index + BATCH, len(rows))
            self.stdout.write(f"  {done} / {len(rows)}  ({time.monotonic() - started:.0f} s)")

        tally.waited = pace.waited
        waited = tally.waited
        self.stdout.write(
            self.style.SUCCESS(
                f"{tally.named} named, {tally.unknown} unknown to Discord, {tally.deleted} deleted account(s), "
                f"{tally.failed} to ask again. {time.monotonic() - started:.0f} s, of which {waited:.0f} s "
                "waiting for Discord's rate limit."
            )
        )
        return tally.named

    def servers(self, edition: WrappedEdition, token: str, api: str, pace: Pace, options: dict[str, Any]) -> int:
        """
        Name the servers the pages point at. One request per server, whatever the number of pages
        that mention it; a page is only saved when one of its blocks gained a name.
        """
        rows = list(PlayerWrapped.objects.filter(edition=edition).select_related("player").order_by("pk"))
        if options["only"] is not None:
            rows = [row for row in rows if row.player.discord_id == options["only"]]
        wanted: set[int] = set()
        for row in rows:
            for block_name, key in SERVER_NAMES:
                block = row.data.get(block_name) if isinstance(row.data, dict) else None
                if not isinstance(block, dict) or not str(block.get("server_id") or "").isdigit():
                    continue
                if options["refresh"]:
                    block[key] = None
                if not block.get(key):
                    wanted.add(int(block["server_id"]))
        # a server another page already names needs no request
        names = {} if options["refresh"] else known_servers(row.data for row in rows)
        todo = sorted(wanted - {int(server_id) for server_id in names})
        if options["limit"]:
            todo = todo[: options["limit"]]
        if not todo and not names:
            self.stdout.write("No server is left to name.")
            return 0
        self.stdout.write(f"{edition}: {len(todo)} server(s) to name.")

        started = time.monotonic()
        waited_before = pace.waited
        unknown = failed = 0
        for index in range(0, len(todo), BATCH):
            batch = todo[index : index + BATCH]
            try:
                guilds = asyncio.run(fetch_batch(token, api, pace, "guilds", batch))
            except Refused as exc:
                raise CommandError(f"{exc} Stopped after {len(names)} server(s).") from exc
            if all(guild is False for guild in guilds.values()) and len(batch) > 1:
                raise CommandError(f"Discord cannot be reached at {api}. Run it again later.")
            for server_id, guild in guilds.items():
                if guild is False:
                    failed += 1
                elif guild is None or not guild.get("name"):  # pyright: ignore[reportAttributeAccessIssue]
                    unknown += 1
                else:
                    names[str(server_id)] = str(guild["name"])[:100]  # pyright: ignore[reportIndexIssue]
            self.stdout.write(f"  {min(index + BATCH, len(todo))} / {len(todo)}  ({time.monotonic() - started:.0f} s)")

        changed = [row for row in rows if isinstance(row.data, dict) and name_servers(row.data, names)]
        if changed and not options["dry_run"]:
            PlayerWrapped.objects.bulk_update(changed, ["data"], batch_size=BATCH)
        self.stdout.write(
            self.style.SUCCESS(
                f"{len(todo) - unknown - failed} server(s) named, {unknown} the bot is no longer on (left "
                f"without a name), {failed} to ask again; {len(changed)} page(s) updated. "
                f"{time.monotonic() - started:.0f} s, of which {pace.waited - waited_before:.0f} s waiting for "
                "Discord's rate limit."
            )
        )
        return 0
