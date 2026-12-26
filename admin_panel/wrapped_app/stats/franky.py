"""
Server life, from the files of the Franky bot. Optional.

Franky keeps its data in JSON files on its own host; nothing of it is in this database. To have the
`franky` block on the pages, copy these two files into one folder this process can read:

- `user_stats.json`: `{"<discord id>": {"correct": N}}`, the right answers to the quiz;
- `levels.json`: `{"guilds": {"<guild id>": {"config": {...}, "users": {"<discord id>": {"xp",
  "level", "messages"}}}}}`, the levels of each server.

and point at the folder with the Django setting `WRAPPED_FRANKY_DIR`, or the environment variable of
the same name (the setting wins). `WRAPPED_FRANKY_GUILD_ID`, read the same way, names the one server
whose levels are used; without it a player found on several servers gets the one where they have
the most XP. Either file may be missing: its fields are then None. With no folder, or no file in
it, there is no block at all.

The block is `{"level", "xp", "xpProgress", "messages", "quizCorrect"}`, joined on
`player.discord_id`. These are running totals as they stood when the files were copied, not figures
of the year: the XP and messages may come from an import of the server's whole history, and the quiz
count has no dates. Nothing here may be presented as "in 2026".
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from django.conf import settings

if TYPE_CHECKING:
    from .base import Context

log = logging.getLogger(__name__)

SETTING_DIR = "WRAPPED_FRANKY_DIR"
SETTING_GUILD = "WRAPPED_FRANKY_GUILD_ID"
QUIZ_FILE = "user_stats.json"
LEVELS_FILE = "levels.json"

# Franky's XP curves (`level_system.py`): going from level n to n + 1 costs
# quadratic * n^2 + linear * n + constant. A server names its curve in its config, or gives the three
# constants; a server that says nothing runs on "mee6".
CURVES = {"mee6": (5, 50, 100), "arcane": (0, 100, 70)}
DEFAULT_CURVE = "mee6"


def _setting(name: str) -> str | None:
    value = getattr(settings, name, None) or os.environ.get(name)
    return str(value).strip() or None if value else None


def _load(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        with path.open(encoding="utf-8") as file:
            return json.load(file)
    except (OSError, ValueError):
        log.warning("Could not read %s, its figures are left out of the wrapped", path)
        return None


def _discord_id(key: Any) -> int | None:
    try:
        return int(key)
    except (TypeError, ValueError):
        return None


def _whole(value: Any) -> int | None:
    """A count as Franky wrote it, or None for anything that is not one."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        return None
    return int(value)


def _curve(config: Any) -> tuple[int, int, int]:
    curve = config.get("curve") if isinstance(config, dict) else None
    if isinstance(curve, (list, tuple)) and len(curve) == 3:
        try:
            return int(curve[0]), int(curve[1]), int(curve[2])
        except (TypeError, ValueError):
            return CURVES[DEFAULT_CURVE]
    return CURVES.get(curve, CURVES[DEFAULT_CURVE]) if isinstance(curve, str) else CURVES[DEFAULT_CURVE]


def xp_progress(xp: int, level: int, curve: tuple[int, int, int]) -> float | None:
    """
    How far through their level a member is, from 0 to 1, with the curve of their server.

    None when the level and the XP do not agree under that curve, which an import from another bot can
    leave behind: the page then draws its bar without a figure.
    """
    quadratic, linear, constant = curve
    # total XP owned at `level`: the closed form of the costs of every level below it
    floor = (
        quadratic * ((level - 1) * level * (2 * level - 1) // 6)
        + linear * ((level - 1) * level // 2)
        + constant * level
    )
    cost = quadratic * level * level + linear * level + constant
    if cost <= 0 or not floor <= xp < floor + cost:
        return None
    return round((xp - floor) / cost, 4)


def read_quiz(folder: Path) -> dict[int, int]:
    """Right answers by Discord id."""
    data = _load(folder / QUIZ_FILE)
    found: dict[int, int] = {}
    if not isinstance(data, dict):
        return found
    for key, entry in data.items():
        discord_id = _discord_id(key)
        correct = _whole(entry.get("correct")) if isinstance(entry, dict) else None
        if discord_id is not None and correct is not None:
            found[discord_id] = correct
    return found


def read_levels(folder: Path, guild_id: str | None = None) -> dict[int, dict[str, Any]]:
    """`{"level", "xp", "xpProgress", "messages"}` by Discord id."""
    data = _load(folder / LEVELS_FILE)
    found: dict[int, dict[str, Any]] = {}
    if not isinstance(data, dict):
        return found
    # the oldest files have the servers at the top, without the "guilds" key
    guilds = data["guilds"] if isinstance(data.get("guilds"), dict) else data
    for guild, content in guilds.items():
        if guild_id and str(guild) != guild_id:
            continue
        users = content.get("users") if isinstance(content, dict) else None
        if not isinstance(users, dict):
            continue
        curve = _curve(content.get("config"))
        for key, entry in users.items():
            discord_id = _discord_id(key)
            if discord_id is None or not isinstance(entry, dict):
                continue
            xp, level, messages = _whole(entry.get("xp")), _whole(entry.get("level")), _whole(entry.get("messages"))
            if not (xp or level or messages):
                continue
            known = found.get(discord_id)
            if known is not None and (known["xp"] or 0) >= (xp or 0):
                continue
            found[discord_id] = {
                "level": level,
                "xp": xp,
                "xpProgress": xp_progress(xp, level, curve) if xp is not None and level is not None else None,
                "messages": messages,
            }
    return found


def read(folder: Path, guild_id: str | None = None) -> dict[int, dict[str, Any]]:
    """The `franky` block by Discord id, for everyone the files know."""
    quiz = read_quiz(folder)
    levels = read_levels(folder, guild_id)
    blocks = {}
    for discord_id in quiz.keys() | levels.keys():
        block = {"level": None, "xp": None, "xpProgress": None, "messages": None, "quizCorrect": None}
        block.update(levels.get(discord_id, {}))
        if quiz.get(discord_id):
            block["quizCorrect"] = quiz[discord_id]  # pyright: ignore[reportArgumentType]
        if any(value is not None for value in block.values()):
            blocks[discord_id] = block
    return blocks


def compute(ctx: "Context") -> dict[int, dict[str, Any]]:
    folder = _setting(SETTING_DIR)
    if not folder or not Path(folder).is_dir():
        return {}
    blocks = read(Path(folder), _setting(SETTING_GUILD))
    if not blocks:
        return {}
    players = ctx.rows("SELECT id, discord_id FROM player WHERE discord_id = ANY(%(ids)s)", {"ids": list(blocks)})
    return {player_id: {"franky": blocks[discord_id]} for player_id, discord_id in players}
