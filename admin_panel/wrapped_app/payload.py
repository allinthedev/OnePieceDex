"""
What the page of a wrapped is given: the frozen blocks of the player, and around them what is the same
for everyone (the year of the bot, the ship on the sea, the music, the two arts that cross swords).

Nothing is worked out here and nothing more is read: the row and its edition are all the page costs.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.templatetags.static import static

if TYPE_CHECKING:
    from .models import PlayerWrapped

# The blocks the page knows how to show. Anything else `data` may hold stays on the server.
BLOCKS = (
    "firstCatch",
    "catches",
    "rank",
    "rarest",
    "worldFirst",
    "mostCaught",
    "fastest",
    "slowest",
    "rhythm",
    "months",
    "specials",
    "crafts",
    "dex",
    "twin",
    "trades",
    "berries",
    "peakBerries",
    "auctions",
    "battles",
    "royale",
    "crew",
    "passes",
    "daily",
    "server",
    "achievements",
    "franky",
)

RARITIES = ("common", "rare", "epic", "legendary", "mythic")

# Which way the spawn art of a ship points. The page mirrors the ones pointing left so that every ship
# sails left to right; a ship missing from here is taken to point left, as most of them do.
SHIP_FACING = {"Polar Tang": "right", "Rocks' Fury": "front", "Saber of Xebec": "front", "Big Top Blaster": "front"}

MUSIC_VOLUME = 0.35


def _default_ship() -> dict[str, Any]:
    return {"name": "Thousand Sunny", "image": static("wrapped_app/img/thousand-sunny.png"), "facing": "left"}


def _ship(data: dict[str, Any]) -> dict[str, Any]:
    """
    The ship that sails along the bottom of every screen: the one of the player's crew when the crew
    has one with an art, the Thousand Sunny for everybody else.
    """
    crew = data.get("crew")
    ship = data.get("ship") or (crew.get("ship") if isinstance(crew, dict) else None)
    if not isinstance(ship, dict) or not ship.get("image"):
        return _default_ship()
    name = str(ship.get("name") or "")
    return {"name": name, "image": ship["image"], "facing": ship.get("facing") or SHIP_FACING.get(name, "left")}


def _title(wrapped: "PlayerWrapped") -> dict[str, Any] | None:
    block = wrapped.data.get("title")
    title: dict[str, Any] = dict(block) if isinstance(block, dict) else {}
    name = wrapped.title_name or title.get("name")
    if not name:
        return None
    rarity = str(wrapped.title_rarity or title.get("rarity") or "").lower()
    title["name"] = name
    title["rarity"] = rarity if rarity in RARITIES else "common"
    return title


def build(wrapped: "PlayerWrapped") -> dict[str, Any]:
    """
    The object the page reads. `image` paths are left as the blocks carry them, relative to the media:
    the page puts `mediaUrl` in front. What comes from the static files is given whole.
    """
    edition = wrapped.edition
    data = wrapped.data if isinstance(wrapped.data, dict) else {}
    player = data.get("player")
    page: dict[str, Any] = {
        "year": edition.year,
        "mediaUrl": settings.MEDIA_URL,
        "player": {**(player if isinstance(player, dict) else {}), "name": wrapped.display_name or None},
        "ship": _ship(data),
        "music": {"src": static("wrapped_app/audio/theme.mp3"), "volume": MUSIC_VOLUME},
        "clash": [
            {"name": "Gol D. Roger", "image": static("wrapped_app/img/roger.png")},
            {"name": "Murakumogiri", "image": static("wrapped_app/img/murakumogiri.png")},
        ],
        "community": {**(edition.community or {}), **(edition.manual or {})} or None,
        "title": _title(wrapped),
    }
    for name in BLOCKS:
        block = data.get(name)
        if block:
            page[name] = block
    return page
