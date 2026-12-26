"""
The year in review: one frozen page per player, and the year of the whole bot.

Nothing here is read live. A management command works every figure out once, at the freeze, and
writes it down; the page a player opens only reads what was written. So a wrapped never moves
after it is handed out, and opening it costs one row.
"""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING

from django.db import models

from bd_models.models import Player

if TYPE_CHECKING:
    from datetime import datetime


def new_token() -> str:
    return secrets.token_urlsafe(24)


class WrappedEdition(models.Model):
    """
    One year in review. `community` is worked out by the command, `manual` is typed in the panel:
    what was counted by hand on Discord and no table holds (messages sent, pings, bosses).
    """

    year = models.PositiveSmallIntegerField(unique=True)  # pyright: ignore[reportAssignmentType]
    starts_at = models.DateTimeField(help_text="Start of the period, inclusive.")  # pyright: ignore[reportAssignmentType]
    frozen_at = models.DateTimeField(  # pyright: ignore[reportAssignmentType]
        null=True, blank=True, help_text="End of the period, exclusive. Set by the command that works it out."
    )
    published = models.BooleanField(
        default=False, help_text="Players can only open their wrapped, and /wrapped only answers, once this is on."
    )
    community = models.JSONField(blank=True, default=dict, help_text="The year of the bot, worked out at the freeze.")
    manual = models.JSONField(
        blank=True,
        default=dict,
        help_text="Figures counted by hand: botMessages, bosses, pings (a list of {label, count}).",
    )
    computed_at = models.DateTimeField(null=True, blank=True, editable=False)

    year: int
    starts_at: "datetime"
    frozen_at: "datetime | None"
    wrappeds: models.QuerySet["PlayerWrapped"]

    class Meta:
        managed = True
        db_table = "wrappededition"
        ordering = ("-year",)

    def __str__(self) -> str:
        return f"Wrapped {self.year}"


class PlayerWrapped(models.Model):
    """
    A player's year, frozen. `data` holds the blocks the page reads, one key per screen; a block that
    is missing or null is a screen the page skips.
    """

    edition = models.ForeignKey(WrappedEdition, on_delete=models.CASCADE, related_name="wrappeds")
    edition_id: int
    player = models.ForeignKey(Player, on_delete=models.CASCADE, related_name="wrappeds")
    player_id: int
    token = models.CharField(
        max_length=64, unique=True, default=new_token, editable=False, help_text="What the personal link carries."
    )
    data = models.JSONField(blank=True, default=dict)
    title_name = models.CharField(max_length=64, blank=True, default="")
    title_rarity = models.CharField(max_length=16, blank=True, default="")
    display_name = models.CharField(max_length=64, blank=True, default="", help_text="Discord name at the freeze.")
    avatar_url = models.CharField(max_length=300, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, editable=False)
    updated_at = models.DateTimeField(auto_now=True, editable=False)

    class Meta:
        managed = True
        db_table = "playerwrapped"
        unique_together = (("edition", "player"),)
        indexes = (models.Index(fields=("title_rarity",)),)

    def __str__(self) -> str:
        return f"{self.edition} of player {self.player_id}"
