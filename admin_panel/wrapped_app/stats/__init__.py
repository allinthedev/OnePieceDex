"""
How a wrapped is worked out.

Each module of this package owns a few blocks of a player's page and exposes:

    def compute(ctx: Context) -> dict[int, dict[str, Any]]

It returns `{player.id: {block name: block}}`, where block names and shapes are the ones the page
reads (the `WRAPPED` object of the page). A player with nothing to say for a block is left out or
given `None`: the page skips that screen. A module may also expose:

    def community(ctx: Context) -> dict[str, Any]

for the blocks about the whole bot. Modules never write to the database and never read each other:
the command in `management/commands/wrapped_compute.py` calls them, merges what they return, hands
the result to `titles.assign`, and writes it down.

Rules every module follows:
- the period is `ctx.start <= t < ctx.freeze`, in UTC;
- "caught" means caught on a spawn (`spawned_time IS NOT NULL`), credited to who caught it first;
- `ctx.excluded` (the house account, blacklisted accounts, confirmed cheating) are left out of ranks
  and records but still get their own page;
- aggregate in SQL, through `ctx.rows`; no Python loop over players on the big tables;
- a treasure is always `{"name", "type", "rarity", "image", "ball_id"}`, built with `treasure()`.
"""

from .base import Context, treasure

__all__ = ("Context", "treasure")
