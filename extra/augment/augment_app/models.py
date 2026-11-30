from asgiref.sync import sync_to_async
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from bd_models.models import BallInstance, Special

# Bounds of the figures a price is multiplied out of: with at most 100 augments, each at most 11 times the
# price of the one before, and a first price that stays a number somebody could mean, no price can leave
# what a float holds, whatever the panel is given.
MAX_AUGMENTS_LIMIT = 100
MAX_COST_GROWTH_PERCENT = 1000
MAX_COST_PER_STAT_POINT = 1_000_000


class AugmentSettings(models.Model):
    enabled = models.BooleanField(
        default=True,
        help_text="Untick to close /augment: the command answers that augments are closed and sells nothing. "
        "Augments already bought stay on their treasures.",
    )

    # What one augment does. An augment always works: there is no roll and no way to lose stats.
    attack_step = models.PositiveSmallIntegerField(
        default=1,
        help_text="Points one augment adds to a treasure's attack bonus: at 1, a treasure at ATK +3% goes to +4%.",
    )
    health_step = models.PositiveSmallIntegerField(
        default=1,
        help_text="Points one augment adds to a treasure's health bonus: at 1, a treasure at HP +3% goes to +4%.",
    )
    max_augments = models.PositiveSmallIntegerField(
        default=5,
        help_text="How many augments one treasure can take in its whole life. The count belongs to the "
        "treasure and follows it through trades, so a new owner cannot start again. With the steps at 1 "
        "this is the most augments can ever add to each stat. In a fight between two equal treasures "
        "every point on both stats is worth about 2 points of win rate in a duel and 4 over a deck of "
        "four: at 5, a fully augmented deck beats its plain twin about 7 times in 10, which is what the "
        f"widest gap in rarity is worth. Between 1 and {MAX_AUGMENTS_LIMIT}.",
    )
    attack_ceiling = models.IntegerField(
        default=20,
        help_text="An augment never takes an attack bonus above this, and a treasure already at or above it "
        "keeps its attack as it is. 20 is the best a caught treasure can roll (Settings, max attack bonus): "
        "leave it there and an augment never makes a treasure luck could not have made. Raising it lets "
        "berries buy stats that cannot be caught.",
    )
    health_ceiling = models.IntegerField(
        default=20,
        help_text="The same for the health bonus. A treasure with both stats at their ceiling cannot be augmented.",
    )

    # What it costs. The price follows the treasure's own attack and health, not its rarity: an augment
    # adds a percentage of those, so they are what it is worth in a fight, and pack-only treasures carry
    # a rarity that says nothing about how strong they are.
    cost_per_stat_point = models.FloatField(
        default=7.0,
        help_text="Price of a treasure's FIRST augment, in berries for each point of its own attack and health "
        "added together, as the dex lists them. At 7, a treasure with 330 attack and 390 health (720 points) "
        "pays 5,040 berries for its first augment, and one with 60 and 60 pays 840. Between 0 and "
        f"{MAX_COST_PER_STAT_POINT:,}.",
    )
    min_first_cost = models.PositiveIntegerField(
        default=500, help_text="The least a first augment costs, for treasures with next to no attack or health."
    )
    cost_growth_percent = models.PositiveIntegerField(
        default=150,
        help_text="How much more each augment of a treasure costs than the one before, in percent. 100 "
        "doubles the price every time; 150 multiplies it by 2.5, so five augments cost 1, 2.5, 6.25, 15.6 "
        "and 39 times the first one, 64.5 times in all. This is what keeps the first augments within "
        f"everybody's reach and the last ones a long-term goal. Between 0 and {MAX_COST_GROWTH_PERCENT}.",
    )

    def clean(self):
        # The same bounds as the constraints below, said in words next to the field instead of as a
        # database error. A field the form already refused is None here and has its own message.
        super().clean()
        errors = {}
        if self.attack_step == 0 and self.health_step == 0:
            errors["attack_step"] = "An augment has to add at least one point to attack or to health."
        if self.max_augments is not None and not 1 <= self.max_augments <= MAX_AUGMENTS_LIMIT:
            errors["max_augments"] = f"Between 1 and {MAX_AUGMENTS_LIMIT}."
        if self.cost_per_stat_point is not None and not 0 <= self.cost_per_stat_point <= MAX_COST_PER_STAT_POINT:
            errors["cost_per_stat_point"] = f"Between 0 and {MAX_COST_PER_STAT_POINT:,}."
        if self.min_first_cost is not None and self.min_first_cost < 1:
            errors["min_first_cost"] = "At least 1 berry: an augment is never free."
        if self.cost_growth_percent is not None and self.cost_growth_percent > MAX_COST_GROWTH_PERCENT:
            errors["cost_growth_percent"] = f"Between 0 and {MAX_COST_GROWTH_PERCENT}."
        if errors:
            raise ValidationError(errors)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @classmethod
    async def aload(cls):
        return await sync_to_async(cls.load)()

    class Meta:
        managed = True
        db_table = "augmentsettings"
        verbose_name = "augment settings"
        verbose_name_plural = "augment settings"
        constraints = [
            models.CheckConstraint(
                condition=Q(attack_step__gte=1) | Q(health_step__gte=1), name="augmentsettings_step_gte_1"
            ),
            models.CheckConstraint(
                condition=Q(max_augments__gte=1) & Q(max_augments__lte=MAX_AUGMENTS_LIMIT),
                name="augmentsettings_max_augments_bounds",
            ),
            models.CheckConstraint(
                condition=Q(cost_per_stat_point__gte=0) & Q(cost_per_stat_point__lte=MAX_COST_PER_STAT_POINT),
                name="augmentsettings_cost_per_stat_point_bounds",
            ),
            models.CheckConstraint(condition=Q(min_first_cost__gte=1), name="augmentsettings_min_first_cost_gte_1"),
            models.CheckConstraint(
                condition=Q(cost_growth_percent__lte=MAX_COST_GROWTH_PERCENT),
                name="augmentsettings_cost_growth_lte_max",
            ),
        ]

    def __str__(self) -> str:
        return "Augment Settings"


class AugmentSpecialSurcharge(models.Model):
    """
    Berries a special adds to the price of every augment of the treasures that wear it.

    A special has no row until the panel gives it one, and a special with no row adds nothing. The amount
    is flat: it is added to each augment's price once that price has been worked out, growth included, so
    it weighs a lot on the first augments of a treasure and little on the last ones.
    """

    # No foreign key from Django, for the reason given on `AugmentedCard.instance`: with the package
    # switched off, a row left here would stop its special from being deleted. The migration writes it.
    special = models.OneToOneField(
        Special,
        on_delete=models.CASCADE,
        related_name="+",
        db_constraint=False,
        help_text="The special that makes an augment dearer. One line per special; a special that is not "
        "listed adds nothing.",
    )
    special_id: int
    extra_berries = models.PositiveIntegerField(
        help_text="Berries added to the price of EVERY augment of a treasure that wears this special. It is a "
        "flat amount, added after the price has grown and never multiplied by the growth. For example 2,000 "
        "for Haki, 4,000 for Shiny and 8,000 for Mythical: a treasure whose first two augments cost 5,040 "
        "then 12,600 pays 7,040 then 14,600 as a Haki, 9,040 then 16,600 as a Shiny, and 13,040 then 20,600 "
        "as a Mythical. The player is shown the price of the augment and this surcharge on two lines before "
        "confirming. 0 is the same as not listing the special."
    )

    class Meta:
        managed = True
        db_table = "augmentspecialsurcharge"
        verbose_name = "special surcharge"
        verbose_name_plural = "special surcharges"

    def __str__(self) -> str:
        return f"{self.special}: +{self.extra_berries:,}"


class AugmentedCard(models.Model):
    """
    How many augments a treasure has taken, and what they added to it.

    The stats themselves are written on the treasure (`attack_bonus`, `health_bonus`), where battles, boss
    fights and the card image already read them. This row is the count that bounds them: without it
    nothing would tell a treasure caught at +10% from one augmented up to it, and a treasure could be
    augmented for ever.
    """

    # Django deletes the rows pointing at a treasure only for the packages that are installed, and this
    # one gets switched off: its rows would then stop a player's data, or a treasure, from being deleted
    # at all. So Django declares no foreign key here; the migration writes it, with ON DELETE CASCADE,
    # and the database does the cleaning whether the package is on or off.
    instance = models.OneToOneField(
        BallInstance,
        on_delete=models.CASCADE,
        related_name="+",
        db_constraint=False,
        help_text="The treasure these augments are on. They follow it when it changes hands.",
    )
    instance_id: int
    level = models.PositiveIntegerField(
        default=0,
        help_text="How many augments this treasure has taken. The next one is priced from this number, and "
        "none is sold once it reaches the maximum in the augment settings. Changing it here moves neither "
        "the treasure's stats nor anybody's berries.",
    )
    attack_added = models.IntegerField(
        default=0, help_text="Points the augments added to the attack bonus: the treasure was caught this much lower."
    )
    health_added = models.IntegerField(
        default=0, help_text="Points the augments added to the health bonus: the treasure was caught this much lower."
    )
    berries_spent = models.PositiveBigIntegerField(
        default=0, help_text="Everything paid to augment this treasure, by whoever owned it at the time."
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        managed = True
        db_table = "augmentedcard"
        verbose_name = "augmented treasure"
        verbose_name_plural = "augmented treasures"

    def __str__(self) -> str:
        return f"#{self.instance_id:0X}, {self.level} augment{'s' if self.level != 1 else ''}"
