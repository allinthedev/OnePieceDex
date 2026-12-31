"""
Codes players type in /redeem.

There are two sorts, and they share everything but where they come from. Staff write one in the panel
("happynewyear") and post it themselves: each player can use it once. The bot makes the other sort ("Luffy23") and
hides it, rarely, in a spawn or a catch message: the first player to type it gets it, unless its prize says more.

What a code gives is a `Prize`: berries, a reward bundle (treasures, with any special or frame), a discount in the
merchant's global shops, or several of them at once.
"""

from __future__ import annotations

from datetime import timedelta

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone
from eventpass_app.models import EventPass, Reward, RewardKind
from merchant_app.models import GlobalShop

from bd_models.models import Ball, BallGroup, Player, Special

DEFAULT_WORDS = "Luffy Zoro Nami Usopp Sanji Chopper Robin Franky Brook Jinbe Ace Sabo Shanks Law Yamato Buggy"
DEFAULT_TEXT = "🎁 Use code `{code}` on </redeem> for {prize}!"

plain_word = RegexValidator(r"^[A-Za-z0-9_-]+$", "Letters, digits, - and _ only, with no space.")


def percent_field(help_text: str, default: float = 1) -> models.FloatField:
    return models.FloatField(
        default=default, validators=(MinValueValidator(0), MaxValueValidator(100)), help_text=help_text
    )


class RedeemSettings(models.Model):
    """One row: how the hidden codes behave, and how many wrong codes a player may type."""

    hidden_enabled = models.BooleanField(
        default=True,
        verbose_name="hide codes",
        help_text="Turn this off and no new code is hidden. The codes already out keep working.",
    )
    spawn_chance = percent_field("Chance, in percent, that a natural spawn carries a code. 1 is one spawn in 100.")
    catch_chance = percent_field("Chance, in percent, that a catch message carries a code. 0 for never.")
    max_per_day = models.PositiveIntegerField(
        default=5, help_text="Most codes hidden in any 24 hours, over all servers. 0 hides none."
    )
    valid_minutes = models.PositiveIntegerField(
        default=60, validators=(MinValueValidator(1),), help_text="How long a hidden code works, in minutes."
    )
    main_server_only = models.BooleanField(
        default=True,
        help_text="Only hide codes in the main server, the one set in the bot's settings. Unticked, somebody could "
        "farm codes alone in a server of their own.",
    )
    words = models.TextField(
        default=DEFAULT_WORDS,
        help_text="The words hidden codes are made of, separated by spaces or lines. One is picked and digits are "
        "added: Luffy becomes Luffy23.",
    )
    digits = models.PositiveSmallIntegerField(
        default=2,
        validators=(MinValueValidator(1), MaxValueValidator(8)),
        help_text="How many digits follow the word. More digits are harder to guess.",
    )
    text = models.CharField(
        max_length=300,
        default=DEFAULT_TEXT,
        help_text="The line added to the message. {code} is the code, and {prize} how the prize is announced. "
        "</redeem> is a link to the command.",
    )
    announce_finds = models.BooleanField(
        default=True, help_text="Say in the channel who got a hidden code, so the others stop trying it."
    )
    wrong_tries = models.PositiveSmallIntegerField(
        default=5, help_text="Wrong codes a player may type before having to wait. 0 for no limit."
    )
    wrong_minutes = models.PositiveSmallIntegerField(
        default=10, validators=(MinValueValidator(1),), help_text="How long wrong codes are counted for, in minutes."
    )

    class Meta:
        managed = True
        db_table = "redeemsettings"
        verbose_name = verbose_name_plural = "redeem settings"

    @classmethod
    def load(cls) -> "RedeemSettings":
        return cls.objects.order_by("pk").first() or cls()

    def word_list(self) -> list[str]:
        return self.words.split()

    def clean(self):
        words = self.word_list()
        if not words:
            raise ValidationError({"words": "Write at least one word."})
        for word in words:
            plain_word(word)
            if len(word) > 20:
                raise ValidationError({"words": f"{word} is too long: 20 characters at most."})
        if "{code}" not in self.text:
            raise ValidationError({"text": "Without {code} in it, nobody could read the code."})

    def __str__(self) -> str:
        return "Redeem settings"


class Prize(models.Model):
    """What a code gives. The same prize can be behind any number of codes."""

    name = models.CharField(max_length=64, unique=True, help_text="Only shown in the panel.")
    announced_as = models.CharField(
        max_length=100,
        default="a surprise",
        help_text='What follows "for" in the hidden message: "berries", "a treasure", "20% off the shop"...',
    )
    hidden_weight = models.PositiveIntegerField(
        default=0,
        help_text="How often hidden codes give this prize, against the others: 10 comes up ten times more than 1. "
        "0 never hides it, which is what a prize made for a staff code wants.",
    )
    hidden_chance = models.FloatField(
        null=True,
        blank=True,
        validators=(MinValueValidator(0), MaxValueValidator(100)),
        verbose_name="chance of its own",
        help_text="In percent, rolled on every spawn and catch this prize can appear on, in place of the chances of "
        "the settings and of the weight above. Useful with the choices below: 1% of the spawns of one rare treasure "
        "is nearly never. Left empty, the settings and the weight decide.",
    )
    only_balls = models.ManyToManyField(
        Ball,
        blank=True,
        related_name="+",
        verbose_name="only these treasures",
        help_text="Its codes only appear on these treasures, or on those of the groups below. Both empty: on any.",
    )
    only_groups = models.ManyToManyField(
        BallGroup, blank=True, related_name="+", verbose_name="only these groups", help_text="See above."
    )
    only_specials = models.ManyToManyField(
        Special,
        blank=True,
        related_name="+",
        verbose_name="only these specials",
        help_text="Its codes only appear when a treasure is caught with one of these. A special is only drawn at the "
        "catch, so such a prize is never in a spawn message.",
    )
    hidden_uses = models.PositiveIntegerField(
        default=1,
        validators=(MinValueValidator(1),),
        verbose_name="uses in all",
        help_text="How many times one hidden code of this prize works, all players together. 1: only the first.",
    )
    hidden_uses_per_player = models.PositiveIntegerField(
        default=1,
        validators=(MinValueValidator(1),),
        verbose_name="uses per player",
        help_text="How many of those uses one player can take.",
    )

    berries_min = models.PositiveIntegerField(default=0, verbose_name="berries, at least")
    berries_max = models.PositiveIntegerField(
        default=0,
        verbose_name="berries, at most",
        help_text="An amount is drawn between the two for each player. Write the same number twice for a fixed one.",
    )
    reward = models.ForeignKey(
        Reward,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name="treasures",
        help_text="A reward bundle: named or random treasures, with a special, a frame, or a frame of a special. A "
        "bundle that lets the player pick is drawn at random here.",
    )
    reward_id: int | None
    event_pass = models.ForeignKey(
        EventPass,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="Only for a bundle that holds pass currency: the pass whose currency it is.",
    )
    event_pass_id: int | None

    discount_percent = models.PositiveSmallIntegerField(
        default=0,
        validators=(MaxValueValidator(100),),
        help_text="Percent off in the merchant's global shops. 0 for no discount.",
    )
    discount_shop = models.ForeignKey(
        GlobalShop,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        help_text="The only shop the discount works in. Left empty, it works in every global shop.",
    )
    discount_shop_id: int | None
    discount_items = models.PositiveSmallIntegerField(
        default=1, validators=(MinValueValidator(1),), help_text="How many items the discount covers."
    )
    discount_days = models.PositiveSmallIntegerField(
        default=7,
        validators=(MinValueValidator(1),),
        help_text="Days the player has to use the discount, once the code is redeemed.",
    )

    class Meta:
        managed = True
        db_table = "redeemprize"
        ordering = ("name",)

    def clean(self):
        if not (self.berries_max or self.reward_id or self.discount_percent):
            raise ValidationError("This prize gives nothing: set berries, treasures or a discount.")
        if self.berries_min > self.berries_max:
            raise ValidationError({"berries_max": "The most must not be under the least."})
        if self.reward is not None and self.reward.lines.filter(kind=RewardKind.TOKENS).exists():
            if self.event_pass is None or not self.event_pass.currency_name:
                raise ValidationError({"event_pass": "This bundle holds pass currency: name a pass that has one."})

    def __str__(self) -> str:
        return self.name


class RedeemCode(models.Model):
    class Origin(models.TextChoices):
        STAFF = "staff", "Written by staff"
        SPAWN = "spawn", "Hidden in a spawn"
        CATCH = "catch", "Hidden in a catch"

    code = models.CharField(
        max_length=32,
        validators=(plain_word,),
        help_text="What players type. Capitals make no difference: HappyNewYear and happynewyear are the same code.",
    )
    prize = models.ForeignKey(Prize, on_delete=models.PROTECT, related_name="codes")
    prize_id: int
    enabled = models.BooleanField(default=True, help_text="Turn this off and nobody can use it any more.")
    max_uses = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=(MinValueValidator(1),),
        verbose_name="uses in all",
        help_text="How many times it works, all players together, the first ones to come. Left empty, no limit.",
    )
    uses_per_player = models.PositiveIntegerField(
        default=1, validators=(MinValueValidator(1),), help_text="How many times one player can use it."
    )
    starts_at = models.DateTimeField(
        null=True, blank=True, help_text="It does not exist for players before this. Times are UTC."
    )
    expires_at = models.DateTimeField(
        null=True, blank=True, help_text="It stops working then. Left empty, it never does. Times are UTC."
    )
    show_spawn_chance = percent_field(
        "Chance, in percent, that a natural spawn shows this very code. 0 for never.", default=0
    )
    show_catch_chance = percent_field(
        "Chance, in percent, that a catch message shows this very code. 0 for never.", default=0
    )
    origin = models.CharField(max_length=8, choices=Origin.choices, default=Origin.STAFF, editable=False)
    guild_id = models.BigIntegerField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True, editable=False)
    redemptions: models.QuerySet["Redemption"]

    class Meta:
        managed = True
        db_table = "redeemcode"
        ordering = ("-created_at", "-pk")
        constraints = [
            models.UniqueConstraint(
                Lower("code"), name="redeemcode_code_unique", violation_error_message="This code already exists."
            )
        ]
        indexes = [models.Index(fields=("origin", "created_at"), name="redeemcode_origin_idx")]

    @property
    def hidden(self) -> bool:
        return self.origin != self.Origin.STAFF

    def clean(self):
        if self.starts_at and self.expires_at and self.expires_at <= self.starts_at:
            raise ValidationError({"expires_at": "It has to stop after it starts."})

    def __str__(self) -> str:
        return self.code


class Redemption(models.Model):
    """One use of a code by a player. Written with the code's row locked, which is what makes the counts exact."""

    code = models.ForeignKey(RedeemCode, on_delete=models.CASCADE, related_name="redemptions")
    code_id: int
    player = models.ForeignKey(Player, on_delete=models.CASCADE, related_name="redemptions")
    player_id: int
    summary = models.TextField(blank=True, default="", help_text="What the player got.")
    redeemed_at = models.DateTimeField(auto_now_add=True, editable=False)

    class Meta:
        managed = True
        db_table = "redemption"
        ordering = ("-redeemed_at", "-pk")
        indexes = [models.Index(fields=("code", "player"), name="redemption_code_player_idx")]

    def __str__(self) -> str:
        return f"{self.code} by {self.player}"


class ShopDiscount(models.Model):
    """
    A discount a player holds, to spend in the merchant's global shops.

    The figures are copied from the prize, so changing the prize never changes what somebody already won.
    """

    player = models.ForeignKey(Player, on_delete=models.CASCADE, related_name="shop_discounts")
    player_id: int
    percent = models.PositiveSmallIntegerField(validators=(MinValueValidator(1), MaxValueValidator(100)))
    shop = models.ForeignKey(
        GlobalShop,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        help_text="The only shop it works in. Empty for every global shop.",
    )
    shop_id: int | None
    items_left = models.PositiveSmallIntegerField(default=1, help_text="How many more items it covers.")
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True, editable=False)

    class Meta:
        managed = True
        db_table = "redeemshopdiscount"
        ordering = ("-created_at", "-pk")
        indexes = [models.Index(fields=("player", "expires_at"), name="redeemdiscount_player_idx")]

    @classmethod
    def from_prize(cls, prize: Prize, player_id: int) -> "ShopDiscount":
        return cls.objects.create(
            player_id=player_id,
            percent=prize.discount_percent,
            shop_id=prize.discount_shop_id,
            items_left=prize.discount_items,
            expires_at=timezone.now() + timedelta(days=prize.discount_days),
        )

    def __str__(self) -> str:
        return f"{self.percent}% off"
