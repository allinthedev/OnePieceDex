from __future__ import annotations

from collections.abc import Callable

from django.conf import settings
from django.db import models

from bd_models.models import Player


class Case(models.Model):
    """
    One reason to believe a player is fed by accounts they own.

    Written by `anticheat_app.detection.scan`, read by the Suspicions page. A player has at most one case per
    kind: a new scan rewrites its figures and its list of accounts, and leaves the decision staff took alone.
    """

    get_kind_display: Callable[[], str]
    player_id: int

    class Kind(models.TextChoices):
        ALT_FARM = "alt_farm", "Alt farming"
        CREATED_TOGETHER = "created_together", "Accounts created together"
        INSTANT_HANDOVER = "instant_handover", "Instant hand-over"

    class Severity(models.TextChoices):
        HIGH = "high", "High"
        MEDIUM = "medium", "Medium"
        LOW = "low", "Low"

    class Status(models.TextChoices):
        OPEN = "open", "To review"
        DISMISSED = "dismissed", "Dismissed (not cheating)"
        CONFIRMED = "confirmed", "Confirmed"

    player = models.ForeignKey(
        Player, on_delete=models.CASCADE, related_name="+", help_text="The player the other accounts give to."
    )
    kind = models.CharField(max_length=32, choices=Kind.choices)
    severity = models.CharField(max_length=8, choices=Severity.choices, default=Severity.MEDIUM)
    score = models.PositiveSmallIntegerField(default=0, help_text="0 to 100, how much there is behind the case.")
    summary = models.TextField(help_text="Why this is suspect, in one sentence.")
    accounts = models.JSONField(
        default=list,
        blank=True,
        help_text="The accounts giving to this player: Discord ID, when Discord created the account, how old it "
        "was at its first gift, berries and treasures given, first and last gift.",
    )
    berries = models.BigIntegerField(default=0, help_text="Berries those accounts gave to this player.")
    cards = models.PositiveIntegerField(default=0, help_text="Treasures those accounts gave to this player.")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.OPEN, db_index=True)
    first_seen = models.DateTimeField(auto_now_add=True)
    last_seen = models.DateTimeField(help_text="The last scan that still found it.")
    last_activity = models.DateTimeField(null=True, blank=True, help_text="The most recent gift it rests on.")
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    note = models.TextField(blank=True, help_text="Staff notes on the case.")

    class Meta:
        db_table = "anticheat_case"
        ordering = ("status", "-score")
        constraints = [models.UniqueConstraint(fields=("player", "kind"), name="anticheat_one_case_per_kind")]

    def __str__(self) -> str:
        return f"{self.get_kind_display()}: {self.player.discord_id}"


class TrustedAccount(models.Model):
    """
    An account the detection leaves alone: a staff member's test account, a bank account of the server.

    A trusted player is never suspected, whoever gives to them, and what a trusted account gives away never
    counts against the player who receives it.
    """

    player = models.OneToOneField(Player, on_delete=models.CASCADE, related_name="+")
    note = models.CharField(max_length=200, blank=True, help_text="Why it is trusted, for the next staff member.")
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "anticheat_trustedaccount"

    def __str__(self) -> str:
        return str(self.player.discord_id)


class ScanState(models.Model):
    """The single row saying when the detection last ran. Select it and use "Scan now" to run it on the spot."""

    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    seconds = models.FloatField(default=0)
    open_cases = models.PositiveIntegerField(default=0)
    error = models.TextField(blank=True)

    class Meta:
        db_table = "anticheat_scanstate"
        verbose_name = "scan"

    def __str__(self) -> str:
        return "Detection scan"

    @classmethod
    def load(cls) -> "ScanState":
        return cls.objects.get_or_create(pk=1)[0]
