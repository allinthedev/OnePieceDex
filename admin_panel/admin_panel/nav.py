"""
The panel's navigation, grouped by what staff come to do rather than by Django app.

Django lists one block per installed app, in alphabetical order, which leaves about a hundred
models spread over thirty headings named after Python packages. This regroups the same list
(already filtered by the user's permissions) on three levels: a few parts that never fold, the
sections inside them, and inside a busy section one submenu per feature. Nothing is hidden: an
app or model this file has never heard of lands in "Other".
"""

from __future__ import annotations

from typing import Any

from django.urls import NoReverseMatch, reverse
from django.utils.text import slugify

# (key, title), in display order
SECTIONS: list[tuple[str, str]] = [
    ("catalogue", "Catalogue"),
    ("players", "Players"),
    ("economy", "Economy"),
    ("events", "Events"),
    ("battle", "Battle"),
    ("moderation", "Moderation"),
    ("settings", "Settings"),
    ("other", "Other"),
]

# The parts the rail is cut into, each holding sections by key. A section missing from here
# still shows, under the last part.
PARTS: list[tuple[str, tuple[str, ...]]] = [
    ("The game", ("catalogue", "events", "battle")),
    ("Players", ("players", "economy", "moderation")),
    ("Panel", ("settings", "other")),
]

# A section with this many links or fewer lists them directly; above it, each heading that
# holds several links folds into its own submenu.
FLAT_LIMIT = 6

# app label -> (section, heading its models are filed under)
APPS: dict[str, tuple[str, str]] = {
    "bd_models": ("catalogue", "Treasures"),
    "frames": ("catalogue", "Frames"),
    "collectible_app": ("catalogue", "Collectibles"),
    "collector_app": ("catalogue", "Collector cards"),
    "labelmaker_app": ("catalogue", "Labels"),
    "currency_app": ("economy", "Berries and items"),
    "pack_models": ("economy", "Packs"),
    "merchant_app": ("economy", "Merchant"),
    "auction_house_app": ("economy", "Auction house"),
    "augment_app": ("economy", "Augments"),
    "eventpass_app": ("events", "Event passes"),
    "eventshop_app": ("events", "Event shop"),
    "crew_app": ("events", "Crews and crew wars"),
    "hunt_app": ("events", "Treasure hunts"),
    "boss": ("events", "Bosses"),
    "achievement_app": ("events", "Achievements"),
    "advent_app": ("events", "Advent calendar"),
    "sleigh_app": ("events", "Gift box"),
    "redeem_app": ("events", "Redeem codes"),
    "santa_app": ("events", "Secret Santa"),
    "royale_app": ("events", "Grand Line Royale"),
    "franky_app": ("settings", "Franky"),
    "wrapped_app": ("events", "Wrapped"),
    "battle_app": ("battle", "Battle"),
    "vote_app": ("players", "Votes"),
    "anticheat_app": ("moderation", "Cheating"),
    "settings": ("settings", "Bot"),
    "users": ("settings", "Staff accounts"),
    "auth": ("settings", "Staff accounts"),
    "social_django": ("settings", "Discord login"),
    "bd_fontchanger": ("settings", "Card fonts"),
    "media_management": ("settings", "Media"),
}

# (app label, model class name) -> (section, heading), for models that do not belong with their app
MODELS: dict[tuple[str, str], tuple[str, str]] = {
    ("bd_models", "Player"): ("players", "Players"),
    ("bd_models", "BallInstance"): ("players", "Players"),
    ("bd_models", "Trade"): ("players", "Players"),
    ("bd_models", "GuildConfig"): ("players", "Servers"),
    ("bd_models", "Bounty"): ("events", "Bounties"),
    ("auction_house_app", "AuctionBidBlacklist"): ("moderation", "Auction house"),
    ("auction_house_app", "AuctionBidBlacklistRole"): ("moderation", "Auction house"),
    ("vote_app", "VoteSettings"): ("settings", "Votes"),
    ("battle_app", "BattleTournament"): ("battle", "Tournaments"),
    ("currency_app", "BattleWallet"): ("battle", "Battle coins"),
    ("currency_app", "BattleWalletEntry"): ("battle", "Battle coins"),
}


def _link(name: str, url: str, path: str, *, add_url: str | None = None, badge: int = 0) -> dict[str, Any]:
    return {
        "name": name,
        "url": url,
        "add_url": add_url,
        "badge": badge,
        "current": bool(url) and path.startswith(url) and url != "/",
    }


def build_nav(available_apps: list[dict[str, Any]], path: str, *, suspicion_count: int = 0) -> list[dict[str, Any]]:
    """
    Turn Django's per-app list into parts, each holding sections, each holding headed runs of links.

    `available_apps` is what `AdminSite.each_context` already computed, so this costs no query.
    """
    # section -> heading -> links, both in first-seen order
    tree: dict[str, dict[str, list[dict[str, Any]]]] = {key: {} for key, _ in SECTIONS}

    for app in available_apps:
        label = app["app_label"]
        for model in app["models"]:
            section, heading = MODELS.get((label, model["object_name"])) or APPS.get(label) or ("other", app["name"])
            url = model.get("admin_url") or ""
            if not url:
                continue
            tree[section].setdefault(heading, []).append(
                _link(str(model["name"]), url, path, add_url=model.get("add_url"))
            )

    try:
        suspicions_url = reverse("admin:suspicions")
    except NoReverseMatch:
        suspicions_url = ""
    if suspicions_url:
        suspicions = _link("Suspicions", suspicions_url, path, badge=suspicion_count)
        cheating = {"Cheating": [suspicions, *tree["moderation"].pop("Cheating", [])]}
        tree["moderation"] = cheating | tree["moderation"]

    sections: dict[str, dict[str, Any]] = {}
    for key, title in SECTIONS:
        if not tree[key]:
            continue
        total = sum(len(links) for links in tree[key].values())
        folds = len(tree[key]) > 1 and total > FLAT_LIMIT
        headings = [
            {
                "key": slugify(heading),
                "title": heading,
                "links": links,
                # a submenu over a single link would only say the link's name twice
                "submenu": folds and len(links) > 1,
                "count": len(links),
                "badge": sum(link["badge"] for link in links),
                "current": any(link["current"] for link in links),
            }
            for heading, links in tree[key].items()
        ]
        sections[key] = {
            "key": key,
            "title": title,
            "headings": headings,
            "count": total,
            "badge": sum(heading["badge"] for heading in headings),
            "current": any(heading["current"] for heading in headings),
        }

    parts = []
    placed: set[str] = set()
    for title, keys in PARTS:
        parts.append({"title": title, "sections": [sections[key] for key in keys if key in sections]})
        placed.update(keys)
    parts[-1]["sections"] += [section for key, section in sections.items() if key not in placed]
    return [part for part in parts if part["sections"]]
