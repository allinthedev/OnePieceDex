from collections.abc import Callable

from asgiref.sync import sync_to_async
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower
from django.forms import ValidationError
from django.utils import timezone

from bd_models.models import Ball, BallGroup, BallInstance, Player, Special, balls, groups, specials

from . import abilities


class BattleCapacityEffect(models.TextChoices):
    """
    What a treasure's Capacity does when it is used in a battle.

    The values are the ones `battle_ext.engine` branches on, so they are not free text.
    """

    DEFAULT = "", "Plain special attack (uses the default multiplier in the settings)"
    HEAL_PERCENT = "heal_percent", "Heals the user by a % of its own max health"
    FLAT_DAMAGE = "flat_damage", "Deals a fixed amount of damage, whatever the attack stat"
    DAMAGE_MULTIPLIER = "damage_multiplier", "Attacks with its damage multiplied"


class Buff(models.Model):
    """
    What a treasure (or every treasure of a special) is worth in a battle beyond its own stats: flat
    bonuses, and what its Capacity actually does.

    The Capacity lives here rather than in `Ball.capacity_logic`, which reads like the obvious place and
    is not: that column belongs to the frames package, which stores each treasure's alternate artwork in
    it. The name of the capacity still comes from `Ball.capacity_name`, which nothing else claims, so a
    treasure keeps its own wording and only needs a row here to be given an effect.
    """

    ball = models.OneToOneField(
        Ball, on_delete=models.CASCADE, null=True, blank=True, help_text="Ball that will receive an increase"
    )
    ball_id: int | None
    special = models.OneToOneField(
        Special, on_delete=models.CASCADE, null=True, blank=True, help_text="Specials that will receive an increase"
    )
    special_id: int | None
    health = models.IntegerField(default=0, help_text="Amount of health to add")
    attack = models.IntegerField(default=0, help_text="Amount of attack to add")
    capacity_effect = models.CharField(
        max_length=24,
        choices=abilities.CHOICES,
        blank=True,
        default=BattleCapacityEffect.DEFAULT,
        verbose_name="ability",
        help_text="What the Capacity action does for this treasure, picked from the catalogue of abilities. "
        "Left on the plain special attack, it hits for the default multiplier set in the battle settings.",
    )
    capacity_value = models.FloatField(
        default=0,
        verbose_name="power",
        help_text="The power of the ability: a percentage, a multiplier or a count, depending on the ability "
        "(the list on this page says which). Ignored by the plain special attack. An amount of damage is "
        "dealt as written: size it against health as the health multiplier of the battle settings leaves it.",
    )
    capacity_turns = models.PositiveSmallIntegerField(
        default=0,
        verbose_name="turns",
        help_text="How long what the ability leaves behind lasts: a seal, a burn, a shield. 0 keeps the "
        "ability's own usual length. Ignored by the abilities that leave nothing behind.",
    )
    capacity_chance = models.FloatField(
        default=100,
        verbose_name="chance (%)",
        help_text="The chance that what the ability leaves on the opponent takes hold, once the hit has "
        "landed: 100 for always, 30 for three times in ten. Only read by the abilities that seal, suppress, "
        "stun, burn, weaken, break armour, block heals or drain.",
    )
    capacity_slots = models.CharField(
        max_length=8,
        choices=abilities.SLOT_CHOICES,
        default=abilities.SUPPRESS_BOTH,
        verbose_name="shuts off",
        help_text="What a Suppress shuts off on the opponent for its turns: the devil fruit, the weapon, or "
        "both. Read by that ability alone.",
    )
    capacity_message = models.CharField(
        max_length=200,
        blank=True,
        default="",
        verbose_name="message",
        help_text="Said in the battle when the Capacity is used, before what it did. {user} and {target} "
        "are replaced by the two fighters: '{user} used confusion!'. Left empty, nothing is added.",
    )

    @classmethod
    def get_buff(cls, instance: "BallInstance"):
        buff = cls.objects.filter(ball=instance.countryball).first()
        if not buff:
            special = instance.specialcard
            if special:
                buff = cls.objects.filter(special=special).first()
        return buff

    @classmethod
    async def aget_buff(cls, instance: "BallInstance"):
        return await sync_to_async(cls.get_buff)(instance)

    def clean(self):
        super().clean()
        has_ball = self.ball_id is not None
        has_special = self.special_id is not None
        if not has_ball and not has_special:
            raise ValidationError("You must provide either a ball or a special.")

        if has_ball and has_special:
            raise ValidationError("You cannot set both a ball and a special.")

        if self.capacity_effect and self.capacity_value <= 0:
            raise ValidationError("A capacity effect needs a value above zero to do anything.")
        if not 0 < self.capacity_chance <= 100:
            raise ValidationError({"capacity_chance": "A chance is a percentage, above 0 and up to 100."})

    def save(self, **kwargs) -> None:
        # The rules above live in clean() so the panel shows them next to the form instead of failing
        # the request; they are run again here for the rows that never go through a form.
        # Keywords only: Django stopped taking save()'s arguments by position, and passing them on that
        # way is what made every single save of a buff raise, so no buff could ever be created.
        self.clean()
        return super().save(**kwargs)

    @property
    def cached_ball(self):
        return balls.get(self.ball_id) or self.ball if self.ball_id else None

    @property
    def cached_special(self):
        return specials.get(self.special_id) or self.special if self.special_id else None

    class Meta:
        managed = True
        db_table = "buff"

    @property
    def capacity_summary(self) -> str:
        """What this row's Capacity does, in words, for the admin list."""
        if not self.capacity_effect:
            return "plain special attack"
        told = abilities.describe(
            self.capacity_effect,
            self.capacity_value,
            self.capacity_turns,
            self.capacity_chance,
            slots=self.capacity_slots,
        )
        return told.replace("**", "")

    def display(self):
        if self.cached_ball:
            text = f"{self.cached_ball.country} "
        elif self.cached_special:
            text = f"{self.cached_special.name} "
        else:
            text = ""
        return f"{text} buff"

    def __str__(self):
        return self.display()


# the shortest turn the panel accepts: time to read the board and press a button
MIN_TURN_SECONDS = 10
# the most presets a player can be allowed: Discord lists 25 choices under an argument and no more, and a
# preset that cannot be listed can hardly be picked
MAX_PRESETS = 25


def default_tier_bounds() -> list[int]:
    """Where one rarity tier ends and the next begins. A function, so each row gets a list of its own."""
    return [15, 35, 85, 140, 180]


class BattleSettings(models.Model):
    # Combat
    character_group_id: int | None
    fruit_group_id: int | None
    weapon_group_id: int | None

    attack_variance_min = models.FloatField(default=0.6, help_text="Lowest multiplier applied to a hit's base damage.")
    attack_variance_max = models.FloatField(default=1.0, help_text="Highest multiplier applied to a hit's base damage.")
    crit_chance = models.FloatField(default=0.5, help_text="Chance (0-1) that a Crit Gamble action lands.")
    crit_multiplier = models.FloatField(default=2.0, help_text="Damage multiplier on a successful Crit Gamble.")
    crit_fail_multiplier = models.FloatField(default=0.5, help_text="Damage multiplier on a missed Crit Gamble.")
    dodge_chance = models.FloatField(default=0.15, help_text="Chance (0-1) that any damaging action is dodged.")
    heal_percent_min = models.FloatField(default=25.0, help_text="Minimum %% of max health restored by Heal.")
    heal_percent_max = models.FloatField(default=45.0, help_text="Maximum %% of max health restored by Heal.")
    heal_uses_per_battle = models.PositiveIntegerField(
        default=2, help_text="How many times a single card can use Heal in one battle."
    )
    capacity_uses_per_battle = models.PositiveIntegerField(
        default=1, help_text="How many times a single card can use its Capacity ability in one battle."
    )
    default_capacity_multiplier = models.FloatField(
        default=1.5,
        help_text=(
            "Damage multiplier used by the Capacity action when the treasure's Buff sets no capacity "
            "effect, which is the case for every treasure until one is given one."
        ),
    )
    health_multiplier = models.FloatField(
        default=3.0,
        help_text="What every fighter's health is multiplied by in a battle, what it holds included. Attack "
        "and health are about the same number on every treasure, so at 1 a hit takes most of an equal "
        "opponent's health and a character lasts one or two hits. At 2 it lasts two to four, at 3 three to "
        "five, and battles get longer by as much. Between 0.5 and 10. Only characters added to a deck after a "
        "change are affected.",
    )
    turn_timeout_seconds = models.PositiveIntegerField(
        default=60, help_text="If the active player doesn't act in time, the turn auto-resolves as an Attack."
    )
    max_deck_size = models.PositiveIntegerField(default=4, help_text="Default deck size for /battle start.")
    max_presets = models.PositiveIntegerField(
        default=10,
        help_text="How many presets (a character saved with a weapon and a devil fruit, for /battle add) one "
        "player can keep. Between 1 and 25, which is as many as Discord lists under an argument. Lowering it "
        "deletes nothing: a player over the new figure keeps their presets and cannot save a new one.",
    )

    # Tier-based damage scaling. A tier is a BAND of rarities, cut by `tier_bounds`; since a LOWER rarity
    # number means a RARER card in this game, "enemy is a tier higher" means the enemy is rarer (harder
    # matchup, less damage dealt) and "enemy is a tier lower" means the enemy is more common (easier
    # matchup, more damage dealt). Applies to every damaging action (Attack, Crit Gamble, Capacity),
    # stacking multiplicatively with the lore Matchup multiplier.
    #
    # The five multipliers run from 0.9 to 1.0 on purpose: whatever the gap in rarity, it never costs more
    # than 10% of the damage. A rare card already hits harder through its own stats, and by a wide margin;
    # this only adds a touch on top.
    tier_bounds = models.JSONField(
        default=default_tier_bounds,
        help_text="Where each rarity tier ends, rarest first, as a list of rarities: [15, 35, 85, 140, 180] "
        "makes six tiers, T1 to T15, T16 to T35, and so on, the last one holding everything past 180. Cards of "
        "the same tier fight as equals however their rarities differ inside it.",
    )
    tier_same_multiplier = models.FloatField(default=0.95, help_text="Damage multiplier vs. an equal-tier enemy.")
    tier_enemy_1_higher_multiplier = models.FloatField(
        default=0.925, help_text="Damage multiplier vs. an enemy 1 tier higher (rarer)."
    )
    tier_enemy_2plus_higher_multiplier = models.FloatField(
        default=0.9, help_text="Damage multiplier vs. an enemy 2+ tiers higher (rarer)."
    )
    tier_enemy_1_lower_multiplier = models.FloatField(
        default=0.975, help_text="Damage multiplier vs. an enemy 1 tier lower (more common)."
    )
    tier_enemy_2plus_lower_multiplier = models.FloatField(
        default=1.0, help_text="Damage multiplier vs. an enemy 2+ tiers lower (more common)."
    )
    tier_enemy_2plus_lower_bonus_crit_chance = models.FloatField(
        default=0.0,
        help_text="Extra critical-strike chance (0-1) added to ANY damaging action vs. an enemy 2+ tiers lower. "
        "Left at 0 so that a gap in rarity is worth exactly what the multipliers above say and nothing more.",
    )

    # Equipment. Only characters fight: a weapon and a devil fruit are attached to one, and add a share of
    # their own stats to it. Which treasure plays which part is read from the groups it belongs to.
    character_group = models.ForeignKey(
        BallGroup,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text='The group of the treasures allowed to fight. Left empty, the group named "Characters".',
    )
    weapon_group = models.ForeignKey(
        BallGroup,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text='The group of the treasures equipped as a weapon. Left empty, the group named "Weapons".',
    )
    fruit_group = models.ForeignKey(
        BallGroup,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text='The group of the treasures equipped as a devil fruit. Left empty, the group named "Devil fruits".',
    )
    default_equip_percent = models.PositiveIntegerField(
        default=50,
        help_text="Share of an item's stats, in percent, a character gets when no affinity rule says anything "
        "about the pair: neither for this character, nor for this item, nor for its kind.",
    )
    full_set_bonus_percent = models.PositiveIntegerField(
        default=10,
        help_text="Extra percent of attack and health for a character holding both a weapon and a devil fruit, "
        "applied on its total. 0 turns the bonus off.",
    )
    item_special_percent = models.PositiveIntegerField(
        default=25,
        verbose_name="special bonus on items (%)",
        help_text="How much of a special's bonus a weapon or a devil fruit wearing that special gets, in "
        "percent, for the year-round special bonuses and the ones of a season alike. It goes into the item's "
        "own stats, so whoever holds it receives it at the percent they hold the item at. Example: with a "
        "special worth 1000 and 25 here, the item counts 250 more, which is +500 for a character holding it "
        "at 200% and +125 at 50%. 0 turns it off: only the special of the character counts then.",
    )
    resistance_floor = models.FloatField(
        default=0.25,
        help_text="The least damage equipment can leave of one hit, as a multiplier. An attacker wears two items "
        "and the resistances to each multiply, so two reasonable rules could otherwise add up to an immunity.",
    )
    resistance_ceiling = models.FloatField(
        default=2.0,
        help_text="The most equipment can multiply one hit by, when weaknesses to the attacker's weapon and "
        "fruit line up.",
    )

    # Anti-abuse earnings
    guaranteed_daily_wins = models.PositiveIntegerField(
        default=3, help_text="How many wins per rolling 24h pay the flat guaranteed_win_reward."
    )
    guaranteed_win_reward = models.PositiveIntegerField(
        default=50, help_text="Flat berries paid for each of the first guaranteed_daily_wins wins per day."
    )
    performance_base_reward = models.PositiveIntegerField(
        default=30, help_text="Base berries for wins past the guaranteed daily count, before scaling."
    )
    performance_scale_min = models.FloatField(
        default=0.5, help_text="Minimum scale applied to performance_base_reward (beating a much weaker opponent)."
    )
    performance_scale_max = models.FloatField(
        default=2.0, help_text="Maximum scale applied to performance_base_reward (beating a much stronger opponent)."
    )
    max_rewarded_wins_per_opponent_per_day = models.PositiveIntegerField(
        default=1,
        help_text="Wins past this many against the SAME opponent in a day are still recorded but pay 0 berries "
        "(blunts the simplest two-account farming loop).",
    )

    def clean(self):
        super().clean()
        bounds = self.tier_bounds
        numbers = isinstance(bounds, list) and all(
            isinstance(bound, (int, float)) and not isinstance(bound, bool) for bound in bounds
        )
        if not numbers or not bounds:
            raise ValidationError({"tier_bounds": "A list of rarities is needed, such as [15, 35, 85, 140, 180]."})
        if bounds != sorted(set(bounds)):
            raise ValidationError({"tier_bounds": "The bounds go up, with no rarity twice: rarest tier first."})
        if not 0.5 <= self.health_multiplier <= 10:
            raise ValidationError({"health_multiplier": "Between 0.5 and 10."})
        if not 1 <= self.max_presets <= MAX_PRESETS:
            raise ValidationError({"max_presets": f"Between 1 and {MAX_PRESETS}."})
        if self.turn_timeout_seconds < MIN_TURN_SECONDS:
            # there is no battle without a clock: 0 does not switch it off, it plays every turn at once
            raise ValidationError({"turn_timeout_seconds": f"A turn lasts at least {MIN_TURN_SECONDS} seconds."})

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @classmethod
    async def aload(cls):
        return await sync_to_async(cls.load)()

    class Meta:
        managed = True
        db_table = "battlesettings"
        constraints = [
            models.CheckConstraint(
                condition=Q(attack_variance_min__lte=F("attack_variance_max")),
                name="battlesettings_variance_min_lte_max",
            ),
            models.CheckConstraint(
                condition=Q(heal_percent_min__lte=F("heal_percent_max")), name="battlesettings_heal_min_lte_max"
            ),
            models.CheckConstraint(
                condition=Q(performance_scale_min__lte=F("performance_scale_max")),
                name="battlesettings_perf_scale_min_lte_max",
            ),
            models.CheckConstraint(
                condition=Q(crit_chance__gte=0) & Q(crit_chance__lte=1), name="battlesettings_crit_chance_bounds"
            ),
            models.CheckConstraint(
                condition=Q(resistance_floor__gt=0) & Q(resistance_floor__lte=F("resistance_ceiling")),
                name="battlesettings_resistance_floor_lte_ceiling",
            ),
            models.CheckConstraint(
                condition=Q(dodge_chance__gte=0) & Q(dodge_chance__lte=1), name="battlesettings_dodge_chance_bounds"
            ),
            models.CheckConstraint(
                condition=Q(tier_enemy_2plus_lower_bonus_crit_chance__gte=0)
                & Q(tier_enemy_2plus_lower_bonus_crit_chance__lte=1),
                name="battlesettings_tier_bonus_crit_bounds",
            ),
            models.CheckConstraint(
                condition=Q(health_multiplier__gte=0.5) & Q(health_multiplier__lte=10),
                name="battlesettings_health_multiplier_bounds",
            ),
            models.CheckConstraint(
                condition=Q(max_presets__gte=1) & Q(max_presets__lte=MAX_PRESETS),
                name="battlesettings_max_presets_bounds",
            ),
        ]

    def __str__(self) -> str:
        return "Battle Settings"


class Matchup(models.Model):
    """
    A lore-based rivalry: when `attacker` fights `defender`, damage dealt is scaled by
    `damage_multiplier` (e.g. Akainu vs Ace = 1.3 for a 30%% edge). Neutral (no row) means ×1.0.
    Not symmetric — add the reverse row too if the rivalry should cut both ways.
    """

    attacker = models.ForeignKey(Ball, on_delete=models.CASCADE, related_name="matchups_as_attacker")
    attacker_id: int
    defender = models.ForeignKey(Ball, on_delete=models.CASCADE, related_name="matchups_as_defender")
    defender_id: int
    damage_multiplier = models.FloatField(
        default=1.25,
        help_text="Damage multiplier applied when attacker hits defender. 1.0 = no effect, above 1 hits harder, "
        "below 1 holds back. Between 0.1 and 5.",
    )
    note = models.CharField(max_length=200, blank=True, default="", help_text="Why, for whoever reads this next.")

    class Meta:
        managed = True
        db_table = "battlematchup"
        unique_together = (("attacker", "defender"),)
        constraints = [
            models.CheckConstraint(condition=~Q(attacker=F("defender")), name="battlematchup_attacker_neq_defender"),
            models.CheckConstraint(
                condition=Q(damage_multiplier__gte=0.1) & Q(damage_multiplier__lte=5),
                name="battlematchup_multiplier_bounds",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.attacker.country} > {self.defender.country} (x{self.damage_multiplier})"


class GroupMatchup(models.Model):
    """
    A bond between the members of a group: when BOTH fighters belong to it, damage between them is scaled.
    "The Whitebeard Pirates are brothers: they hold back against each other", at 0.5.

    A `Matchup` naming the exact pair always wins over this; between two groups both fighters share, the
    narrower one does.
    """

    group = models.OneToOneField(
        BallGroup,
        on_delete=models.CASCADE,
        related_name="battle_bond",
        help_text="The group both fighters have to belong to.",
    )
    group_id: int
    damage_multiplier = models.FloatField(
        default=0.75,
        help_text="Applied to the damage between two members of the group. Below 1 they hold back, above 1 "
        "they go at each other harder. Between 0.1 and 5.",
    )
    note = models.CharField(max_length=200, blank=True, default="", help_text="Why, for whoever reads this next.")

    class Meta:
        managed = True
        db_table = "battlegroupmatchup"
        verbose_name = "group bond"
        constraints = [
            models.CheckConstraint(
                condition=Q(damage_multiplier__gte=0.1) & Q(damage_multiplier__lte=5),
                name="battlegroupmatchup_multiplier_bounds",
            )
        ]

    def __str__(self) -> str:
        return f"{self.group} among themselves (x{self.damage_multiplier:g})"


class BattleSpecialBonus(models.Model):
    """
    What the cards of one special are worth in a battle on top of their own stats: a flat bonus to attack
    and to health. Characters get all of it, weapons and devil fruits the share set by
    `BattleSettings.item_special_percent`.

    One row per special, entered in the panel. These used to be three columns of the settings, one per
    emoji (Haki Infused, Shiny, Mythical), which meant a new special could only be given a bonus by
    changing the code. A special with no row here gives nothing.
    """

    special = models.OneToOneField(
        Special,
        on_delete=models.CASCADE,
        related_name="battle_bonus",
        help_text="The special whose cards get the bonus. One line per special.",
    )
    special_id: int
    bonus = models.PositiveIntegerField(
        default=500,
        help_text="Added to the attack AND to the health of every character card of this special, before the "
        "health multiplier of the battle settings. Example: 1000 on Shiny turns a 300 ATK / 300 HP character "
        "into 1300 ATK / 1300 HP, and with a health multiplier of 3 it enters a battle with 3900 HP. A "
        "weapon or a devil fruit of this special gets a share of it, set in the battle settings (special "
        "bonus on items).",
    )
    note = models.CharField(max_length=200, blank=True, default="", help_text="Why, for whoever reads this next.")

    class Meta:
        managed = True
        db_table = "battlespecialbonus"
        verbose_name = "special bonus"
        verbose_name_plural = "special bonuses"

    def __str__(self) -> str:
        return f"{self.special}: +{self.bonus}"


class BattleSeason(models.Model):
    """
    A stretch of time with rules of its own: extra bonuses for a special or a group, and matchups that
    only hold while it lasts. Everything a season changes comes on top of the permanent rules.

    At most one season is running at a time: switched on, and now between its two dates. When two overlap,
    the one that started last is the one running. A battle takes the season running when its fight begins
    and keeps it to its end (see `battle_ext.seasons`), so a season that closes mid-fight changes nothing
    for that fight.
    """

    name = models.CharField(max_length=64, unique=True, help_text="Shown to players, e.g. 'Season 1: Marineford'.")
    description = models.TextField(
        blank=True,
        default="",
        max_length=1000,
        help_text="A few lines about the season, shown under its name by /battle info. 1000 characters at most.",
    )
    image = models.ImageField(
        max_length=200,
        null=True,
        blank=True,
        help_text="Banner shown by /battle info. An animated GIF works here and plays in Discord.",
    )
    starts_at = models.DateTimeField(
        help_text="The season runs from this moment. A battle whose fight begins before it is not part of it."
    )
    ends_at = models.DateTimeField(
        help_text="And stops at this one. A battle that began before the end keeps the season's rules until "
        "it is over. The season leaderboard counts the battles FINISHED between the two dates."
    )
    enabled = models.BooleanField(
        default=True,
        help_text="Turn this off to keep a season from running without deleting it. While two enabled "
        "seasons overlap, only the one that started last runs.",
    )
    allowed_group = models.ForeignKey(
        BallGroup,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="only characters of",
        help_text="Leave empty and every character can fight, as always. With a group, only its characters "
        "can be put in a deck while the season runs: 'East Blue' for a season played with the East Blue "
        "cast alone. Weapons and devil fruits are not concerned.",
    )
    allowed_group_id: int | None
    event_pass = models.ForeignKey(
        "eventpass_app.EventPass",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text="Only needed when a reward pays pass currency: the pass whose currency it is.",
    )
    event_pass_id: int | None
    rewards_channel_id = models.BigIntegerField(
        null=True,
        blank=True,
        verbose_name="results channel id",
        help_text="The channel the final ranking and its rewards are posted in. Empty: they are given without a word.",
    )
    rewards_given_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True, editable=False)

    rewards: "models.QuerySet[BattleSeasonReward]"
    pages: "models.QuerySet[BattleSeasonPage]"
    special_bonuses: "models.QuerySet[BattleSeasonSpecialBonus]"
    group_bonuses: "models.QuerySet[BattleSeasonGroupBonus]"
    matchups: "models.QuerySet[BattleSeasonMatchup]"
    ball_bonuses: "models.QuerySet[BattleSeasonBallBonus]"
    dodges: "models.QuerySet[BattleSeasonDodge]"
    synergies: "models.QuerySet[BattleSeasonSynergy]"
    abilities: "models.QuerySet[BattleSeasonAbility]"

    def clean(self):
        super().clean()
        if self.starts_at and self.ends_at and self.starts_at >= self.ends_at:
            raise ValidationError({"ends_at": "A season ends after it starts."})

    def in_window(self, at=None) -> bool:
        """Whether this season is switched on and between its two dates. Another one may still outrank it."""
        at = at or timezone.now()
        return self.enabled and self.starts_at <= at < self.ends_at

    @classmethod
    def candidates(cls, at=None) -> "models.QuerySet[BattleSeason]":
        """The seasons that could be running at that moment, the one that actually is coming first."""
        at = at or timezone.now()
        return cls.objects.filter(enabled=True, starts_at__lte=at, ends_at__gt=at).order_by("-starts_at", "-pk")  # pyright: ignore[reportReturnType]

    @classmethod
    def upcoming(cls, at=None) -> "models.QuerySet[BattleSeason]":
        """The seasons switched on that have not started yet, the next one first."""
        at = at or timezone.now()
        return cls.objects.filter(enabled=True, starts_at__gt=at).order_by("starts_at", "pk")  # pyright: ignore[reportReturnType]

    @classmethod
    def running(cls, at=None) -> "BattleSeason | None":
        return cls.candidates(at).first()

    @classmethod
    async def arunning(cls, at=None) -> "BattleSeason | None":
        return await cls.candidates(at).afirst()

    class Meta:
        managed = True
        db_table = "battleseason"
        verbose_name = "season"
        constraints = [
            models.CheckConstraint(condition=Q(starts_at__lt=F("ends_at")), name="battleseason_starts_before_end")
        ]

    def __str__(self) -> str:
        return self.name


class BattleSeasonPage(models.Model):
    """One page of text of a season, read by players in `/battle info`, in the order of `position`."""

    season = models.ForeignKey(BattleSeason, on_delete=models.CASCADE, related_name="pages")
    season_id: int
    position = models.PositiveIntegerField(
        default=0,
        help_text="Pages are shown lowest first: 0, then 1, then 2. Two pages on the same number keep the "
        "order they were added in.",
    )
    title = models.CharField(max_length=100, help_text="The heading of the page, e.g. 'The story so far'.")
    text = models.TextField(
        max_length=2500,
        help_text="What the page says. Discord formatting works (**bold**, lists, links). 2500 characters at "
        "most: a longer text is better cut into two pages.",
    )
    image = models.ImageField(
        max_length=200, null=True, blank=True, help_text="Optional picture shown under the text. A GIF works."
    )

    class Meta:
        managed = True
        db_table = "battleseasonpage"
        verbose_name = "season page"
        ordering = ("position", "pk")

    def __str__(self) -> str:
        return self.title


class BattleSeasonSpecialBonus(models.Model):
    """A bonus the cards of one special get while the season runs, on top of their permanent one."""

    season = models.ForeignKey(BattleSeason, on_delete=models.CASCADE, related_name="special_bonuses")
    season_id: int
    special = models.ForeignKey(Special, on_delete=models.CASCADE, related_name="+")
    special_id: int
    bonus = models.PositiveIntegerField(
        default=250,
        help_text="Added to the attack AND to the health of every character card of this special, on top of "
        "its permanent special bonus. Example: Shiny is worth 1000 all year; 500 here makes a Shiny worth "
        "1500 ATK and 1500 HP (before the health multiplier) while the season runs. A weapon or a devil "
        "fruit of this special gets a share of it, set in the battle settings (special bonus on items).",
    )

    class Meta:
        managed = True
        db_table = "battleseasonspecialbonus"
        verbose_name = "season bonus for a special"
        verbose_name_plural = "season bonuses for specials"
        constraints = [
            models.UniqueConstraint(fields=["season", "special"], name="battleseasonspecialbonus_season_special")
        ]

    def __str__(self) -> str:
        return f"{self.special}: +{self.bonus}"


class BattleSeasonGroupBonus(models.Model):
    """
    A bonus everything in one group gets while the season runs: its characters, and its weapons and devil
    fruits, whose bonus goes to whoever holds them.
    """

    season = models.ForeignKey(BattleSeason, on_delete=models.CASCADE, related_name="group_bonuses")
    season_id: int
    group = models.ForeignKey(BallGroup, on_delete=models.CASCADE, related_name="+")
    group_id: int
    bonus = models.PositiveIntegerField(
        default=100,
        help_text="Added to the attack AND to the health of everything in this group, before the health "
        "multiplier. Example: 200 on 'Marines' turns a 150 ATK / 150 HP marine into 350 / 350. A character "
        "in two boosted groups gets both. A weapon or a devil fruit of the group gets it too, on its own "
        "stats, so whoever holds it receives it at the percent they hold it at: 100 on 'Katanas' gives "
        "+200 to a character holding their own katana at 200%, and +50 to one holding it at 50%.",
    )

    class Meta:
        managed = True
        db_table = "battleseasongroupbonus"
        verbose_name = "season bonus for a group"
        verbose_name_plural = "season bonuses for groups"
        constraints = [models.UniqueConstraint(fields=["season", "group"], name="battleseasongroupbonus_season_group")]

    def __str__(self) -> str:
        return f"{self.group}: +{self.bonus}"


class BattleSeasonBallBonus(models.Model):
    """
    A bonus one treasure gets while the season runs, without a group having to be made for it: Buggy alone,
    or one sword, whose bonus goes to whoever holds it.
    """

    season = models.ForeignKey(BattleSeason, on_delete=models.CASCADE, related_name="ball_bonuses")
    season_id: int
    ball = models.ForeignKey(Ball, on_delete=models.CASCADE, related_name="+", verbose_name="treasure")
    ball_id: int
    bonus = models.PositiveIntegerField(
        default=500,
        help_text="Added to the attack AND to the health of this treasure, before the health multiplier, on "
        "top of what its groups and its special get this season. 2000 on Buggy gives him 2000 ATK and, with "
        "a health multiplier of 3, 6000 HP more.",
    )

    class Meta:
        managed = True
        db_table = "battleseasonballbonus"
        verbose_name = "season bonus for a treasure"
        verbose_name_plural = "season bonuses for treasures"
        constraints = [models.UniqueConstraint(fields=["season", "ball"], name="battleseasonballbonus_season_ball")]

    def __str__(self) -> str:
        return f"{self.ball}: +{self.bonus}"


class BattleSeasonDodge(models.Model):
    """
    Extra dodge for one character or every character of a group while the season runs: the Logias nobody
    could touch before haki. Added to the dodge chance of the battle settings.
    """

    season = models.ForeignKey(BattleSeason, on_delete=models.CASCADE, related_name="dodges")
    season_id: int
    ball = models.ForeignKey(
        Ball, null=True, blank=True, on_delete=models.CASCADE, related_name="+", verbose_name="character"
    )
    ball_id: int | None
    group = models.ForeignKey(BallGroup, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    group_id: int | None
    equipped_item = models.ForeignKey(
        Ball,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        help_text="Leave empty for a line that holds whatever they wear. With an item, the dodge only counts "
        "while the character wears it: Smoker dodges more with the Moku Moku, and nobody else does by "
        "borrowing it.",
    )
    equipped_item_id: int | None
    chance = models.PositiveSmallIntegerField(
        default=15,
        validators=(MinValueValidator(1), MaxValueValidator(90)),
        verbose_name="extra dodge (%)",
        help_text="Added to the dodge chance of the settings, in points: with 15% in the settings, 20 here "
        "makes 35%. A character touched by several lines adds them up, and never dodges more than 90% of "
        "the time this way.",
    )

    def clean(self):
        super().clean()
        if bool(self.ball_id) == bool(self.group_id):
            raise ValidationError("Set either one character or a group, and only one of the two.")

    class Meta:
        managed = True
        db_table = "battleseasondodge"
        verbose_name = "season dodge"
        constraints = [
            models.CheckConstraint(
                condition=Q(ball__isnull=False, group__isnull=True) | Q(ball__isnull=True, group__isnull=False),
                name="battleseasondodge_ball_xor_group",
            )
        ]

    def __str__(self) -> str:
        who = self.ball.country if self.ball_id and self.ball else f"any of {self.group}"
        worn = f" wearing {self.equipped_item.country}" if self.equipped_item_id and self.equipped_item else ""
        return f"{who}{worn}: +{self.chance}% dodge"


class BattleSeasonSynergy(models.Model):
    """
    Characters who are stronger together while the season runs. Each side is one character or one group.

    With two sides, the synergy holds when the deck has somebody of the first side and somebody else of the
    second: Jango and Kuro, Luffy with the Whitebeard Pirates, the Marines with the Warlords. With one group
    and nothing on the other side, it holds between the members of that group: two Straw Hats or more.
    Everybody of the deck who is on a side gets the bonus.
    """

    season = models.ForeignKey(BattleSeason, on_delete=models.CASCADE, related_name="synergies")
    season_id: int
    first = models.ForeignKey(
        Ball, on_delete=models.CASCADE, null=True, blank=True, related_name="+", verbose_name="character"
    )
    first_id: int | None
    first_group = models.ForeignKey(
        BallGroup, on_delete=models.CASCADE, null=True, blank=True, related_name="+", verbose_name="or group"
    )
    first_group_id: int | None
    second = models.ForeignKey(
        Ball, on_delete=models.CASCADE, null=True, blank=True, related_name="+", verbose_name="with character"
    )
    second_id: int | None
    second_group = models.ForeignKey(
        BallGroup,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="or with group",
        help_text="Leave both empty for a group on its own: its members together.",
    )
    second_group_id: int | None
    percent = models.PositiveSmallIntegerField(
        default=50,
        validators=(MinValueValidator(1), MaxValueValidator(500)),
        verbose_name="bonus (%)",
        help_text="What each of them gets on their own attack and health, before what they hold, when the "
        "synergy holds as the fight begins: 50 turns 1000 ATK into 1500. A character in several synergies "
        "that hold adds their percentages up.",
    )

    def clean(self):
        super().clean()
        if bool(self.first_id) == bool(self.first_group_id):
            raise ValidationError("The first side is one character or one group, not both and not neither.")
        if self.second_id and self.second_group_id:
            raise ValidationError("The second side is one character or one group, not both.")
        if self.first_id and not self.second_id and not self.second_group_id:
            raise ValidationError("A character needs somebody to be in synergy with: fill the second side.")
        if self.first_id and self.first_id == self.second_id:
            raise ValidationError("A synergy takes two different characters.")

    class Meta:
        managed = True
        db_table = "battleseasonsynergy"
        verbose_name = "season synergy"
        verbose_name_plural = "season synergies"
        constraints = [
            models.CheckConstraint(
                condition=Q(first__isnull=False, first_group__isnull=True)
                | Q(first__isnull=True, first_group__isnull=False),
                name="battleseasonsynergy_first_side",
            )
        ]

    def __str__(self) -> str:
        first = self.first or f"the {self.first_group} group"
        second = self.second or (f"the {self.second_group} group" if self.second_group_id else "together")
        return f"{first} + {second}: +{self.percent}%"


class BattleSeasonAbility(models.Model):
    """
    The ability a character has while the season runs, in place of the one of its Buff. When the season is
    over the character has its own back, with nothing to delete.
    """

    season = models.ForeignKey(BattleSeason, on_delete=models.CASCADE, related_name="abilities")
    season_id: int
    ball = models.ForeignKey(Ball, on_delete=models.CASCADE, related_name="+", verbose_name="character")
    ball_id: int
    name = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text="What the Capacity is called this season, on its button and in the fight. Left empty, the "
        "character keeps the name of its own Capacity.",
    )
    effect = models.CharField(max_length=24, choices=abilities.CHOICES, blank=True, default="", verbose_name="ability")
    value = models.FloatField(
        default=0, verbose_name="power", help_text="The power of the ability, as on a Buff. See the list of abilities."
    )
    turns = models.PositiveSmallIntegerField(
        default=0, help_text="How long what it leaves behind lasts. 0 keeps the ability's own usual length."
    )
    chance = models.FloatField(
        default=100, verbose_name="chance (%)", help_text="The chance that what it leaves on the opponent takes hold."
    )
    slots = models.CharField(
        max_length=8,
        choices=abilities.SLOT_CHOICES,
        default=abilities.SUPPRESS_BOTH,
        verbose_name="shuts off",
        help_text="What a Suppress shuts off on the opponent: the devil fruit, the weapon, or both. Read by "
        "that ability alone.",
    )
    message = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text="Said when the Capacity is used. {user} and {target} are the two fighters.",
    )

    def clean(self):
        super().clean()
        if self.effect and self.value <= 0:
            raise ValidationError({"value": "An ability needs a power above zero to do anything."})
        if not 0 < self.chance <= 100:
            raise ValidationError({"chance": "A chance is a percentage, above 0 and up to 100."})

    class Meta:
        managed = True
        db_table = "battleseasonability"
        verbose_name = "season ability"
        verbose_name_plural = "season abilities"
        constraints = [models.UniqueConstraint(fields=["season", "ball"], name="battleseasonability_season_ball")]

    def __str__(self) -> str:
        return f"{self.ball}: {abilities.get(self.effect).label}"


class BattleSeasonMatchup(models.Model):
    """
    A matchup that only holds while the season runs: one side against another, each side being either a
    single character or every character of a group.

    Read like `Matchup`: it scales the damage the attacking side deals to the defending side, and it is not
    symmetric, so the reverse line has to be added for a rivalry that cuts both ways. It multiplies with
    whatever the permanent tables (`Matchup`, `GroupMatchup`) already say about the pair. When several lines
    of a season fit the same two fighters, the most precise one applies alone: a named character beats a
    group, then the smaller group beats the larger.
    """

    season = models.ForeignKey(BattleSeason, on_delete=models.CASCADE, related_name="matchups")
    season_id: int
    attacker = models.ForeignKey(
        Ball,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        help_text="The character dealing the damage. Set this or the attacking group, never both.",
    )
    attacker_id: int | None
    attacker_group = models.ForeignKey(
        BallGroup,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        help_text="Every character of this group, when dealing the damage. Set this or one attacker.",
    )
    attacker_group_id: int | None
    defender = models.ForeignKey(
        Ball,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        help_text="The character taking the damage. Set this or the defending group, never both.",
    )
    defender_id: int | None
    defender_group = models.ForeignKey(
        BallGroup,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        help_text="Every character of this group, when taking the damage. Set this or one defender.",
    )
    defender_group_id: int | None
    damage_multiplier = models.FloatField(
        default=1.25,
        help_text="Applied to the damage the attacking side deals to the defending side. Above 1 it hits "
        "harder, below 1 it holds back. Example: 'Marines' against 'Straw Hats' at 1.5 makes every marine "
        "deal 50% more damage to a Straw Hat; it says nothing of a Straw Hat hitting a marine, add that "
        "line too if you want it. It multiplies with the permanent matchups: 1.5 here on a pair already at "
        "1.2 gives 1.8. Between 0.1 and 5.",
    )
    note = models.CharField(max_length=200, blank=True, default="", help_text="Why, for whoever reads this next.")

    def clean(self):
        super().clean()
        if bool(self.attacker_id) == bool(self.attacker_group_id):
            raise ValidationError("Set either one attacker or an attacking group, and only one of the two.")
        if bool(self.defender_id) == bool(self.defender_group_id):
            raise ValidationError("Set either one defender or a defending group, and only one of the two.")
        if self.attacker_id and self.attacker_id == self.defender_id:
            raise ValidationError("A character has no matchup against itself.")

    def __str__(self) -> str:
        attacker = self.attacker.country if self.attacker_id and self.attacker else f"any of {self.attacker_group}"
        defender = self.defender.country if self.defender_id and self.defender else f"any of {self.defender_group}"
        return f"{attacker} > {defender} (x{self.damage_multiplier:g})"

    class Meta:
        managed = True
        db_table = "battleseasonmatchup"
        verbose_name = "season matchup"
        constraints = [
            models.CheckConstraint(
                condition=Q(attacker__isnull=False, attacker_group__isnull=True)
                | Q(attacker__isnull=True, attacker_group__isnull=False),
                name="battleseasonmatchup_attacker_xor_group",
            ),
            models.CheckConstraint(
                condition=Q(defender__isnull=False, defender_group__isnull=True)
                | Q(defender__isnull=True, defender_group__isnull=False),
                name="battleseasonmatchup_defender_xor_group",
            ),
            models.CheckConstraint(
                condition=Q(damage_multiplier__gte=0.1) & Q(damage_multiplier__lte=5),
                name="battleseasonmatchup_multiplier_bounds",
            ),
        ]


class BattleSeasonReward(models.Model):
    """
    What some places of a season's final ranking are given when it ends. Everything filled on a line is
    given, to each player of its places. A season with no line gives nothing.
    """

    season = models.ForeignKey(BattleSeason, on_delete=models.CASCADE, related_name="rewards")
    season_id: int
    first_place = models.PositiveIntegerField(
        default=1, validators=[MinValueValidator(1)], verbose_name="from place", help_text="1 is the top player."
    )
    last_place = models.PositiveIntegerField(
        default=1,
        validators=[MinValueValidator(1)],
        verbose_name="to place",
        help_text="The same number for one place alone. 4 to 10 pays seven players.",
    )
    berries = models.PositiveBigIntegerField(default=0)
    battle_coins = models.PositiveIntegerField(
        default=0, help_text="The currency of the battle shop. Nothing but a season gives any."
    )
    pass_currency = models.PositiveIntegerField(default=0, help_text="Of the pass named on the season.")
    war_points = models.PositiveIntegerField(
        default=0,
        verbose_name="crew war points",
        help_text="Given if a crew war is running and the player is in a crew when the season ends.",
    )
    ball = models.ForeignKey(
        Ball,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="card",
        help_text="A card of this treasure, created for the player.",
    )
    ball_id: int | None
    special = models.ForeignKey(
        Special,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text="The special that card wears. Empty for a plain one.",
    )
    special_id: int | None
    amount = models.PositiveSmallIntegerField(
        default=1, validators=[MinValueValidator(1)], verbose_name="copies", help_text="How many of that card."
    )

    class Meta:
        managed = True
        db_table = "battleseasonreward"
        verbose_name = "season reward"
        ordering = ["first_place", "last_place", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(first_place__gte=1) & Q(first_place__lte=F("last_place")), name="battleseasonreward_places"
            )
        ]

    def clean(self):
        super().clean()
        if self.first_place and self.last_place and self.first_place > self.last_place:
            raise ValidationError({"last_place": "The last place comes after the first one: 4 to 10, not 10 to 4."})
        if self.special_id and not self.ball_id:
            raise ValidationError({"special": "A special needs the card that wears it."})

    @property
    def places(self) -> str:
        if self.first_place == self.last_place:
            return f"Place {self.first_place}"
        return f"Places {self.first_place} to {self.last_place}"

    def __str__(self) -> str:
        return f"{self.places} of {self.season}"


class BattleSeasonPayout(models.Model):
    """
    A reward line handed to a player at the end of a season. It exists so that nothing is ever given twice:
    neither a line twice to a player, nor a place of a line to two players.
    """

    reward = models.ForeignKey(BattleSeasonReward, on_delete=models.CASCADE, related_name="payouts")
    player = models.ForeignKey(Player, on_delete=models.CASCADE, related_name="+")
    place = models.PositiveIntegerField()
    summary = models.CharField(max_length=256, blank=True)
    paid_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        managed = True
        db_table = "battleseasonpayout"
        constraints = [
            models.UniqueConstraint(fields=("reward", "player"), name="battleseasonpayout_player_once"),
            models.UniqueConstraint(fields=("reward", "place"), name="battleseasonpayout_place_once"),
        ]

    def __str__(self) -> str:
        return f"{self.reward} to {self.player}"


class BattleSeasonCountdown(models.Model):
    """
    A countdown to a season posted in a channel. Kept here so that the bot goes on moving it after a
    restart. One per channel: a new one takes the place of the old.
    """

    season = models.ForeignKey(BattleSeason, on_delete=models.CASCADE, related_name="+")
    season_id: int
    channel_id = models.BigIntegerField(unique=True)
    message_id = models.BigIntegerField()
    posted_at = models.DateTimeField()

    class Meta:
        managed = True
        db_table = "battleseasoncountdown"

    def __str__(self) -> str:
        return f"Countdown to {self.season} in {self.channel_id}"


# the groups a treasure's part in a battle is read from when the settings name none
ROLE_GROUP_NAMES = {"character": "Characters", "weapon": "Weapons", "fruit": "Devil fruits"}


def role_group_ids(battle_settings: BattleSettings) -> dict[str, int | None]:
    """
    The group standing for each part a treasure can play, by id, from the settings or from the usual names.

    Read from the group cache, so it costs no query; a part whose group cannot be found maps to None, and no
    treasure can then play it.
    """
    chosen = {
        "character": battle_settings.character_group_id,
        "weapon": battle_settings.weapon_group_id,
        "fruit": battle_settings.fruit_group_id,
    }
    by_name = {group.name: pk for pk, group in groups.items()}
    return {role: pk or by_name.get(ROLE_GROUP_NAMES[role]) for role, pk in chosen.items()}


def role_of(ball_id: int, battle_settings: BattleSettings) -> str | None:
    """
    The part a treasure plays in a battle: "character", "weapon", "fruit", or None for the ones that sit
    battles out (ships, crew cards, anything in no role group).

    Belonging to the group is all it takes. A treasure that never spawns (pack-only, crafted, retired from
    the dex) plays its part like any other: the staff decides who fights by filling the three groups, and
    takes a treasure out of battles by taking it out of its group.
    """
    for role, group_id in role_group_ids(battle_settings).items():
        group = groups.get(group_id) if group_id else None
        if group is not None and ball_id in group._ball_ids:
            return role
    return None


def group_ids_of(ball_id: int) -> list[int]:
    """Every group a treasure belongs to, from the cache."""
    return [pk for pk, group in groups.items() if ball_id in group._ball_ids]


def group_sizes() -> dict[int, int]:
    """How many treasures each group holds, which is how the narrower of two matching groups is told."""
    return {pk: len(group._ball_ids) for pk, group in groups.items()}


class EquipAffinity(models.Model):
    """
    What share of an item's stats a character gets when it is equipped on them.

    Four kinds of lines live here, and the most precise one wins outright (see `battle_ext.loadout`):
    a character with an exact item (Zoro with Wado Ichimonji, 200), a character with a kind of item (Zoro
    with any katana, 150), a group of characters with an item or a kind of item (the fishmen with any devil
    fruit, -50), and a kind of item for anybody (any katana, 50), which is the default of a category. A kind
    of item is a group, the same groups the rest of the dex uses.

    A percent below zero takes that share of the item's stats away from whoever holds it.
    """

    character = models.ForeignKey(
        Ball,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="equip_affinities",
        help_text="The character holding the item. Leave empty for a rule about a group of characters, or "
        "about everybody.",
    )
    character_id: int | None
    character_group = models.ForeignKey(
        BallGroup,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        verbose_name="or group of characters",
        help_text="Every character of this group, in place of a single one: the fishmen. A line naming the "
        "character itself wins over the one of its group. Leave both empty for a rule about everybody.",
    )
    character_group_id: int | None
    item = models.ForeignKey(
        Ball,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        help_text="One exact weapon or devil fruit. Set this or a group, never both.",
    )
    item_id: int | None
    item_group = models.ForeignKey(
        BallGroup,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        help_text="A kind of item: every weapon or fruit of this group. Set this or an exact item, never both.",
    )
    item_group_id: int | None
    season = models.ForeignKey(
        "BattleSeason",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        help_text="Leave empty for a rule that holds all year. With a season, the rule only holds for the "
        "battles of that season, and wins over a year-round rule about the same thing; it stops by itself "
        "when the season ends, with nothing to delete.",
    )
    season_id: int | None
    percent = models.IntegerField(
        default=100,
        validators=(MinValueValidator(-200),),
        help_text="Share of the item's own attack and health added to the character, in percent. 200 for an "
        "item that is canonically theirs, 110 to 150 for a kind they master, 50 for one they have no business "
        "holding, less for one they cannot use at all. Below zero the item weakens them: at -50, one worth "
        "400 ATK takes 200 ATK away. Down to -200.",
    )
    note = models.CharField(max_length=200, blank=True, default="", help_text="Why, for whoever reads this next.")

    def clean(self):
        super().clean()
        if bool(self.item_id) == bool(self.item_group_id):
            raise ValidationError("Set either an exact item or a group of items, and only one of the two.")
        if self.character_id and self.character_group_id:
            raise ValidationError("Set either a character or a group of characters, not both.")

    def __str__(self) -> str:
        who = self.character.country if self.character_id and self.character else "Anybody"
        if self.character_group_id:
            who = f"The characters of {self.character_group}"
        what = self.item.country if self.item_id and self.item else f"any {self.item_group}"
        return f"{who} + {what}: {self.percent}%"

    class Meta:
        managed = True
        db_table = "battleequipaffinity"
        verbose_name = "equip affinity"
        verbose_name_plural = "equip affinities"
        constraints = [
            models.CheckConstraint(
                condition=Q(item__isnull=False, item_group__isnull=True)
                | Q(item__isnull=True, item_group__isnull=False),
                name="battleequipaffinity_item_xor_group",
            ),
            models.CheckConstraint(
                condition=Q(character__isnull=True) | Q(character_group__isnull=True),
                name="battleequipaffinity_one_holder",
            ),
            # one line per pair among the year-round rules; a season may say something else about a pair that
            # already has its line. Written as six partial indexes because a plain unique constraint lets any
            # number of rows through as soon as one of its columns is empty
            models.UniqueConstraint(
                fields=["character", "item"],
                condition=Q(character__isnull=False, item__isnull=False, season__isnull=True),
                name="battleequipaffinity_character_item",
            ),
            models.UniqueConstraint(
                fields=["character", "item_group"],
                condition=Q(character__isnull=False, item_group__isnull=False, season__isnull=True),
                name="battleequipaffinity_character_group",
            ),
            models.UniqueConstraint(
                fields=["item"],
                condition=Q(
                    character__isnull=True, character_group__isnull=True, item__isnull=False, season__isnull=True
                ),
                name="battleequipaffinity_anybody_item",
            ),
            models.UniqueConstraint(
                fields=["item_group"],
                condition=Q(
                    character__isnull=True, character_group__isnull=True, item_group__isnull=False, season__isnull=True
                ),
                name="battleequipaffinity_anybody_group",
            ),
            models.UniqueConstraint(
                fields=["character_group", "item"],
                condition=Q(character_group__isnull=False, item__isnull=False, season__isnull=True),
                name="battleequipaffinity_holders_item",
            ),
            models.UniqueConstraint(
                fields=["character_group", "item_group"],
                condition=Q(character_group__isnull=False, item_group__isnull=False, season__isnull=True),
                name="battleequipaffinity_holders_group",
            ),
        ]


class EquipResistance(models.Model):
    """
    What a defender's equipment does to the damage coming in: a multiplier, tied to what the defender wears
    and to what the attacker wears, or to who the attacker is.

    "Luffy, wearing the Gomu Gomu, takes half damage from blunt weapons." "Anybody wearing the Mera Mera
    takes half as much again from the Magu Magu." "Buggy, wearing the Bara Bara, takes next to nothing from
    the swordsmen." "Anybody wearing a devil fruit takes more from the fishmen." "Zoro takes four times as
    much from Kuina wielding the Wado Ichimonji." Who beats whom whatever they wear stays in `Matchup`.

    The attacker's side has two halves, and a rule fills one or both: what they wear (an exact item or a
    kind of item) and who they are (one character or a group of characters). With both, both have to hold.
    """

    character = models.ForeignKey(
        Ball,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="equip_resistances",
        help_text="The defender. Leave empty for a rule about anybody wearing the item below.",
    )
    character_id: int | None
    equipped_item = models.ForeignKey(
        Ball,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        help_text="What the defender has to be wearing for the rule to apply. Leave empty for a rule that "
        "holds whatever they wear.",
    )
    equipped_item_id: int | None
    equipped_group = models.ForeignKey(
        BallGroup,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        help_text="A kind of item the defender has to be wearing: any devil fruit, any katana. Set this or the "
        "exact item above, never both.",
    )
    equipped_group_id: int | None
    against_item = models.ForeignKey(
        Ball,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        help_text="What the attacker wears: this exact item. Set this or the kind of item below, never both; "
        "leave both empty for a rule about who the attacker is, whatever they wear.",
    )
    against_item_id: int | None
    against_group = models.ForeignKey(
        BallGroup,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        help_text="What the attacker wears: any item of this kind.",
    )
    against_group_id: int | None
    against_character_group = models.ForeignKey(
        BallGroup,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        verbose_name="against characters of",
        help_text="Who the attacker is: every character of this group. Set this or the character below, never "
        "both; leave both empty for a rule about what the attacker wears, whoever they are.",
    )
    against_character_group_id: int | None
    against_character = models.ForeignKey(
        Ball,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        help_text="Who the attacker is: this one character. With an item above, the rule only holds while "
        'they wear it: "Kuina wielding the Wado Ichimonji".',
    )
    against_character_id: int | None
    season = models.ForeignKey(
        "BattleSeason",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        help_text="Leave empty for a rule that holds all year. With a season, the rule only holds for the "
        "battles of that season, and wins over a year-round rule about the same thing; it stops by itself "
        "when the season ends, with nothing to delete.",
    )
    season_id: int | None
    multiplier = models.FloatField(
        default=1.0,
        help_text="Applied to the damage the defender takes. 0.5 halves it (a resistance), 1.5 adds half again "
        "(a weakness). Between 0.05 and 5.",
    )
    note = models.CharField(max_length=200, blank=True, default="", help_text="Why, for whoever reads this next.")

    def clean(self):
        super().clean()
        what = (self.against_item_id, self.against_group_id)
        who = (self.against_character_id, self.against_character_group_id)
        if not any(what) and not any(who):
            raise ValidationError(
                "Say what the rule is against: what the attacker wears, who the attacker is, or both."
            )
        if all(what):
            raise ValidationError("Set either the exact item the attacker wears or a kind of item, not both.")
        if all(who):
            raise ValidationError("Set either the attacking character or a group of characters, not both.")
        if self.equipped_item_id and self.equipped_group_id:
            raise ValidationError("Set either the exact item the defender wears or a kind of item, not both.")

    def __str__(self) -> str:
        who = self.character.country if self.character_id and self.character else "Anybody"
        worn = ""
        if self.equipped_item_id and self.equipped_item:
            worn = f" wearing {self.equipped_item.country}"
        elif self.equipped_group_id:
            worn = f" wearing any {self.equipped_group}"
        if self.against_item_id and self.against_item:
            what = self.against_item.country
        else:
            what = f"any {self.against_group}" if self.against_group_id else ""
        if self.against_character_id and self.against_character:
            attacker = self.against_character.country
        elif self.against_character_group_id:
            attacker = f"the characters of {self.against_character_group}"
        else:
            attacker = ""
        against = f"{attacker} with {what}" if attacker and what else attacker or what
        return f"{who}{worn} vs {against}: x{self.multiplier:g}"

    class Meta:
        managed = True
        db_table = "battleequipresistance"
        verbose_name = "equip resistance"
        verbose_name_plural = "equip resistances"
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(against_item__isnull=False)
                    | Q(against_group__isnull=False)
                    | Q(against_character_group__isnull=False)
                    | Q(against_character__isnull=False)
                ),
                name="battleequipresistance_some_against",
            ),
            models.CheckConstraint(
                condition=Q(against_item__isnull=True) | Q(against_group__isnull=True),
                name="battleequipresistance_one_against_what",
            ),
            models.CheckConstraint(
                condition=Q(against_character__isnull=True) | Q(against_character_group__isnull=True),
                name="battleequipresistance_one_against_who",
            ),
            models.CheckConstraint(
                condition=Q(equipped_item__isnull=True) | Q(equipped_group__isnull=True),
                name="battleequipresistance_one_equipped",
            ),
            models.CheckConstraint(
                condition=Q(multiplier__gte=0.05) & Q(multiplier__lte=5), name="battleequipresistance_multiplier_bounds"
            ),
        ]


class EquipPassiveEffect(models.TextChoices):
    RECOVER = "recover", "Recovers a % of the damage each hit deals to whoever holds it"
    SUPPRESS = "suppress", "Has a % chance to suppress the opponent with each hit that lands"


class EquipPassive(models.Model):
    """
    What an item does by itself in a fight, on top of its stats, for as long as its holder has the use of it:
    the Phoenix closes a part of every wound, the Yami Yami may shut off the fruit of whoever it strikes.

    A line naming a character wins over the line about anybody, for that character alone. Deleting the line
    of an item takes the passive away.
    """

    item = models.ForeignKey(
        Ball, on_delete=models.CASCADE, related_name="+", help_text="The weapon or devil fruit that has the passive."
    )
    item_id: int
    character = models.ForeignKey(
        Ball,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        help_text="Leave empty for whoever holds the item. With a character, this line is used for them "
        "in place of that one: Marco recovers twice what anybody else does.",
    )
    character_id: int | None
    effect = models.CharField(max_length=16, choices=EquipPassiveEffect.choices)
    get_effect_display: Callable[[], str]
    percent = models.FloatField(
        default=10,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name="percent",
        help_text="Recover: the share of the damage taken that is given back, 10 gives 240 back out of 2400. "
        "Suppress: the chance of each hit that lands, 25 for one in four. 0 does nothing.",
    )
    turns = models.PositiveSmallIntegerField(
        default=2, validators=[MinValueValidator(1)], help_text="Suppress only: for how many of the opponent's turns."
    )
    slots = models.CharField(
        max_length=8,
        choices=abilities.SLOT_CHOICES,
        default="fruit",
        verbose_name="shuts off",
        help_text="Suppress only: what the opponent loses the use of.",
    )
    note = models.CharField(max_length=200, blank=True, default="", help_text="Why, for whoever reads this next.")

    class Meta:
        managed = True
        db_table = "battleequippassive"
        verbose_name = "equip passive"
        constraints = [
            models.UniqueConstraint(
                fields=["item", "effect", "character"], name="battleequippassive_once", nulls_distinct=False
            ),
            models.CheckConstraint(
                condition=Q(percent__gte=0) & Q(percent__lte=100), name="battleequippassive_percent_bounds"
            ),
        ]

    def __str__(self) -> str:
        who = self.character.country if self.character_id and self.character else "Anybody"
        return f"{who} holding {self.item.country}: {self.effect} {self.percent:g}%"


class BattleRecord(models.Model):
    """
    One row per finished battle. Used as the source of truth for the 1v1 leaderboard and for the
    anti-abuse earnings cap (queried by rolling 24h window) instead of a resettable aggregate
    counter, so admins can see exactly who fought who, for how much, and why a payout was capped.
    """

    player1_id: int
    player2_id: int
    winner_id: int | None

    player1 = models.ForeignKey(Player, on_delete=models.CASCADE, related_name="battles_as_player1")
    player2 = models.ForeignKey(Player, on_delete=models.CASCADE, related_name="battles_as_player2")
    winner = models.ForeignKey(Player, on_delete=models.SET_NULL, null=True, blank=True, related_name="battles_won")
    wager_amount = models.PositiveBigIntegerField(default=0, help_text="Berries each side staked, if any.")
    winner_earnings = models.PositiveBigIntegerField(
        default=0, help_text="Anti-abuse win reward actually paid out (0 if capped that day)."
    )
    turns = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True, editable=False)

    class Meta:
        managed = True
        db_table = "battlerecord"
        indexes = [
            models.Index(fields=["player1"]),
            models.Index(fields=["player2"]),
            models.Index(fields=["winner"]),
            models.Index(fields=["created_at"]),
        ]

    def __str__(self) -> str:
        return f"Battle #{self.pk}: {self.player1_id} vs {self.player2_id}"


class BattleItemEffect(models.TextChoices):
    EXTRA_HEAL = "extra_heal", "Bonus %% healed on this turn's Heal action"
    ATTACK_BOOST = "attack_boost", "Damage multiplier on this turn's Attack/Crit Gamble"
    GUARANTEED_CRIT = "guaranteed_crit", "This turn's Crit Gamble always lands"
    ATTACK_UP = "attack_up", "Raises the user's attack by a %% for some turns, then attacks"
    GUARD = "guard", "The user takes a %% less damage for some turns, then attacks"
    EVADE = "evade", "The user dodges a %% of what comes for some turns, then attacks"
    REGEN = "regen", "The user heals a %% of max health each turn for some turns, then attacks"
    SEAL = "seal", "Seals the opponent's Capacity for some turns, then attacks"
    CLEANSE = "cleanse", "Lifts every seal, burn and weakness on the user, then attacks"


class BattleItem(models.Model):
    name = models.CharField(max_length=64, unique=True)
    description = models.CharField(max_length=256, blank=True, null=True)
    price = models.PositiveIntegerField(help_text="Cost in berries.")
    effect_type = models.CharField(max_length=32, choices=BattleItemEffect.choices)
    effect_value = models.FloatField(help_text="Meaning depends on effect_type (a multiplier, a %%, ...).")
    turns = models.PositiveSmallIntegerField(
        default=0,
        help_text="How long the effect lasts, for the ones that last: 3 for pills that raise the attack over "
        "three turns, the turn they are taken in included. 0 keeps the effect's own usual length.",
    )
    season = models.ForeignKey(
        "BattleSeason",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="Leave empty for an item sold all year. With a season, the shop only sells it while that "
        "season runs. What a player already bought stays theirs, and usable, afterwards.",
    )
    season_id: int | None
    emoji_id = models.BigIntegerField(null=True, blank=True, help_text="Optional custom emoji ID for this item.")
    enabled = models.BooleanField(default=True)

    class Meta:
        managed = True
        db_table = "battleitem"

    def __str__(self) -> str:
        return self.name


class PlayerBattleItem(models.Model):
    item_id: int
    player_id: int

    player = models.ForeignKey(Player, on_delete=models.CASCADE, related_name="battle_items")
    item = models.ForeignKey(BattleItem, on_delete=models.CASCADE)
    quantity = models.PositiveIntegerField(default=0)

    class Meta:
        managed = True
        db_table = "playerbattleitem"
        unique_together = (("player", "item"),)

    def __str__(self) -> str:
        return f"{self.player_id} x{self.quantity} {self.item_id}"


class BattleSessionStatus(models.TextChoices):
    PROPOSED = "proposed", "Proposed"
    ACTIVE = "active", "Active"
    FINISHED = "finished", "Finished"
    CANCELLED = "cancelled", "Cancelled"


class BattleSession(models.Model):
    """
    Persisted battle state. Battles used to live purely in-memory, which was fine when nothing
    was at stake — now that a battle can escrow a berry wager, a bot restart mid-battle must be
    able to find and refund it instead of silently losing track of the money.
    """

    player1_id: int
    player2_id: int

    channel_id = models.BigIntegerField()
    player1 = models.ForeignKey(Player, on_delete=models.CASCADE, related_name="battle_sessions_as_player1")
    player2 = models.ForeignKey(Player, on_delete=models.CASCADE, related_name="battle_sessions_as_player2")
    wager_amount = models.PositiveBigIntegerField(default=0)
    status = models.CharField(max_length=16, choices=BattleSessionStatus.choices, default=BattleSessionStatus.PROPOSED)
    state = models.JSONField(default=dict, blank=True, help_text="Decks, HP, whose turn, use counters.")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        managed = True
        db_table = "battlesession"
        indexes = [models.Index(fields=["channel_id"]), models.Index(fields=["status"])]

    def __str__(self) -> str:
        return f"BattleSession #{self.pk} ({self.status})"


class BattlePreset(models.Model):
    """
    A character a player has saved with what it holds, to be dropped into a deck in one `/battle add`.

    Only the ids of the cards are kept. Stats, affinities and the health multiplier are read when the preset
    is added, as for any card, so a preset never fights with figures from the day it was saved.

    The three cards carry no foreign key in the database, on purpose. A card can be traded away, deleted
    or retired after it was saved, and none of that may fail because of a preset, nor quietly take the
    preset with it: the id stays, and the preset is shown as broken, with the reason, until its player
    saves it again or deletes it. The player is a real foreign key, written by hand in the migration with
    a cascade on the database side, so that a player's data can be deleted with this package switched off.
    """

    player = models.ForeignKey(
        Player,
        on_delete=models.CASCADE,
        # no foreign key from Django: the migration writes one that cascades in the database itself
        db_constraint=False,
        related_name="+",
        help_text="Whose preset this is. Nobody else can list it or use it.",
    )
    player_id: int
    name = models.CharField(
        max_length=32, help_text="What its player calls it. One name once per player, whatever the capitals."
    )
    character = models.ForeignKey(
        BallInstance,
        on_delete=models.DO_NOTHING,
        db_constraint=False,
        related_name="+",
        help_text="The character card that goes into the deck.",
    )
    character_id: int
    weapon = models.ForeignKey(
        BallInstance,
        null=True,
        blank=True,
        on_delete=models.DO_NOTHING,
        db_constraint=False,
        related_name="+",
        help_text="The weapon card handed to the character, if any.",
    )
    weapon_id: int | None
    fruit = models.ForeignKey(
        BallInstance,
        null=True,
        blank=True,
        on_delete=models.DO_NOTHING,
        db_constraint=False,
        related_name="+",
        help_text="The devil fruit card handed to the character, if any.",
    )
    fruit_id: int | None
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        managed = True
        db_table = "battlepreset"
        verbose_name = "preset"
        constraints = [models.UniqueConstraint(Lower("name"), "player", name="battlepreset_player_name")]

    def __str__(self) -> str:
        return f"{self.name} (player {self.player_id})"


# -- tournaments --------------------------------------------------------------------------------------------


class TournamentStatus(models.TextChoices):
    DRAFT = "draft", "Not announced yet"
    ANNOUNCED = "announced", "Open for registration"
    RUNNING = "running", "Being played"
    FINISHED = "finished", "Over"
    CANCELLED = "cancelled", "Called off"


class TournamentPlace(models.IntegerChoices):
    WINNER = 1, "The winner"
    FINALIST = 2, "The finalist (lost the final)"
    SEMI_FINALISTS = 4, "The semi-finalists (lost a semi-final)"
    EVERYONE = 0, "Everyone who was in the bracket"


class TournamentMatchStatus(models.TextChoices):
    PENDING = "pending", "Waiting for its battle to open"
    OPEN = "open", "Being played"
    DONE = "done", "Over"


class BattleTournament(models.Model):
    """
    A knockout tournament the bot runs by itself: announced at one date with a Join button, drawn and
    played at another, one thread per match, and paid when the last match is over.
    """

    entries: models.QuerySet["BattleTournamentEntry"]
    event_pass_id: int | None
    rewards: models.QuerySet["BattleTournamentReward"]

    name = models.CharField(max_length=64)
    description = models.TextField(blank=True, help_text="Shown in the announcement, under the name.")
    enabled = models.BooleanField(
        default=False, help_text="Nothing is announced or started while this is off. Tick it once all is set."
    )
    channel_id = models.BigIntegerField(
        verbose_name="channel id",
        help_text="The text channel the announcement goes in. The threads of the matches are opened in it.",
    )
    announce_at = models.DateTimeField(
        verbose_name="announced at", help_text="When the announcement is posted, with its Join and Leave buttons."
    )
    starts_at = models.DateTimeField(
        help_text="When registration closes, the bracket is drawn and the first matches open."
    )
    deck_size = models.PositiveSmallIntegerField(
        default=3, validators=[MinValueValidator(1)], help_text="Characters per deck in every match."
    )
    max_players = models.PositiveIntegerField(default=0, help_text="0 for no limit.")
    pick_minutes = models.PositiveSmallIntegerField(
        default=10,
        validators=[MinValueValidator(1)],
        verbose_name="minutes to get ready",
        help_text="From the opening of a match: a player who has not pressed Ready by then forfeits.",
    )
    event_pass = models.ForeignKey(
        "eventpass_app.EventPass",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text="Only needed when a reward pays pass currency: the pass whose currency it is.",
    )
    status = models.CharField(max_length=16, choices=TournamentStatus.choices, default=TournamentStatus.DRAFT)
    message_id = models.BigIntegerField(null=True, blank=True, editable=False)
    round = models.PositiveSmallIntegerField(default=0, editable=False)
    winner = models.ForeignKey(Player, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    finished_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        managed = True
        db_table = "battletournament"
        ordering = ["-starts_at"]
        verbose_name = "tournament"

    def __str__(self) -> str:
        return self.name

    def clean(self):
        if self.announce_at and self.starts_at and self.announce_at > self.starts_at:
            raise ValidationError({"starts_at": "A tournament starts after it has been announced."})


class BattleTournamentReward(models.Model):
    """What one place of a tournament pays. Every kind of prize on a line is given, all at once."""

    ball_id: int | None
    get_place_display: Callable[[], str]
    special_id: int | None

    tournament = models.ForeignKey(BattleTournament, on_delete=models.CASCADE, related_name="rewards")
    place = models.PositiveSmallIntegerField(choices=TournamentPlace.choices, default=TournamentPlace.WINNER)
    berries = models.PositiveBigIntegerField(default=0)
    pass_currency = models.PositiveIntegerField(default=0, help_text="Of the pass named on the tournament.")
    war_points = models.PositiveIntegerField(
        default=0,
        verbose_name="crew war points",
        help_text="Given if a crew war is running and the player is in a crew when the tournament ends.",
    )
    ball = models.ForeignKey(
        Ball,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="card",
        help_text="A card of this treasure, created for the player.",
    )
    special = models.ForeignKey(
        Special,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text="The special that card wears. Empty for a plain one.",
    )
    amount = models.PositiveSmallIntegerField(
        default=1, validators=[MinValueValidator(1)], verbose_name="copies", help_text="How many of that card."
    )

    class Meta:
        managed = True
        db_table = "battletournamentreward"
        ordering = ["place", "pk"]

    def __str__(self) -> str:
        return f"{self.get_place_display()} of {self.tournament}"

    def clean(self):
        if self.special_id and not self.ball_id:
            raise ValidationError({"special": "A special needs the card that wears it."})


class BattleTournamentEntry(models.Model):
    """A player who pressed Join. `place` is written when the tournament ends."""

    player_id: int

    tournament = models.ForeignKey(BattleTournament, on_delete=models.CASCADE, related_name="entries")
    player = models.ForeignKey(Player, on_delete=models.CASCADE, related_name="+")
    joined_at = models.DateTimeField(auto_now_add=True)
    place = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        managed = True
        db_table = "battletournamententry"
        ordering = ["joined_at", "pk"]
        verbose_name_plural = "entries"
        constraints = [models.UniqueConstraint(fields=("tournament", "player"), name="battletournamententry_once")]

    def __str__(self) -> str:
        return f"{self.player} in {self.tournament}"


class BattleTournamentMatch(models.Model):
    """One match of a bracket. No second player is a bye: its only player goes through."""

    player1_id: int
    player2_id: int | None
    winner_id: int | None

    tournament = models.ForeignKey(BattleTournament, on_delete=models.CASCADE, related_name="matches")
    round = models.PositiveSmallIntegerField()
    position = models.PositiveSmallIntegerField()
    player1 = models.ForeignKey(Player, on_delete=models.CASCADE, related_name="+")
    player2 = models.ForeignKey(Player, on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    winner = models.ForeignKey(Player, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    status = models.CharField(
        max_length=16, choices=TournamentMatchStatus.choices, default=TournamentMatchStatus.PENDING
    )
    thread_id = models.BigIntegerField(null=True, blank=True)
    # a plain id: battles are swept away with their players, and a match must outlive its battle
    session_id = models.BigIntegerField(null=True, blank=True)
    deadline = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=128, blank=True)

    class Meta:
        managed = True
        db_table = "battletournamentmatch"
        ordering = ["round", "position"]
        verbose_name_plural = "matches"
        constraints = [
            models.UniqueConstraint(fields=("tournament", "round", "position"), name="battletournamentmatch_slot")
        ]

    def __str__(self) -> str:
        return f"{self.tournament} · round {self.round} · match {self.position + 1}"


class BattleTournamentPayout(models.Model):
    """A reward line handed to a player. It exists so that nothing is ever paid twice."""

    reward = models.ForeignKey(BattleTournamentReward, on_delete=models.CASCADE, related_name="payouts")
    player = models.ForeignKey(Player, on_delete=models.CASCADE, related_name="+")
    summary = models.CharField(max_length=256, blank=True)
    paid_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        managed = True
        db_table = "battletournamentpayout"
        constraints = [models.UniqueConstraint(fields=("reward", "player"), name="battletournamentpayout_once")]

    def __str__(self) -> str:
        return f"{self.reward} to {self.player}"
