"""
An augment stops being a paid roll and becomes a ladder: a few sure steps per treasure, each dearer.

Until now /augment sold an attempt: for a price read off the treasure's rarity, both stats moved by 1 to 5
points, up on a success and down on a failure, with a chance of success that fell as the stats rose. The
only bound was the +20% a caught treasure can roll, and nothing was kept about the treasure, so it could
be rolled for ever. In battles a point of bonus on both stats is worth about two points of win rate in a
duel between equals and four over a deck of four: stats bought that way decide fights. And the price
followed rarity, which says nothing of the pack-only treasures: a fighter with 300 attack listed at
rarity 320 paid the price of the weakest card of the dex.

The new rule, every figure of which is a column of `AugmentSettings`:

- an augment always works and adds `attack_step` / `health_step` points (1 and 1) to the two bonuses;
- a treasure takes `max_augments` of them in its whole life (5), counted in the new `AugmentedCard`
  table, and never goes past `attack_ceiling` / `health_ceiling` (20, the best natural roll);
- the first one costs `cost_per_stat_point` berries (7) for each point of the treasure's own attack and
  health, at least `min_first_cost` (500), and each one after costs `cost_growth_percent` more (150%).

What this does to a database where the package has already run:

- The settings row is kept. Its old columns are dropped with what they held (the rarity prices, the
  roll, the success rates, the cost multipliers, the "maxed out" threshold): none of those figures means
  anything under the new rule, so there is nothing to carry over, and the new columns start at the
  defaults above. A panel that had tuned the old figures has to look at the new ones once.
- No treasure is touched. The old command kept no trace of the treasures it rolled, so nothing tells
  them apart from the others: every treasure keeps the stats it has and starts with no augment counted.
- Reversing this migration puts the old columns back at their old defaults and drops the counts; the
  stats the augments added stay on the treasures.

The foreign key from `AugmentedCard` to the treasure is written here by hand, with ON DELETE CASCADE.
Django cascades by itself, but only for the packages that are installed: with this one switched off
again and its rows still in the table, deleting a player's data or a treasure failed on the plain
foreign key Django would have made. The database-side cascade works in both cases.
"""

import django.db.models.deletion
from django.db import migrations, models
from django.db.models import Q

OLD_CONSTRAINTS = (
    "augmentsettings_roll_min_lte_max",
    "augmentsettings_success_rate_bounds",
    "augmentsettings_success_rate_min_lte_max",
    "augmentsettings_rarity_cost_floor_gt_1",
    "augmentsettings_high_stat_threshold_gt_0",
)
OLD_FIELDS = (
    "rarity_cost_min",
    "rarity_cost_max",
    "rarity_cost_floor_at",
    "min_roll",
    "max_roll",
    "high_stat_threshold",
    "min_success_rate",
    "max_success_rate",
    "min_cost_multiplier",
    "max_cost_multiplier",
)


class Migration(migrations.Migration):
    dependencies = [
        ("augment_app", "0002_high_stat_threshold_and_recalibrated_cost"),
        ("bd_models", "0019_guildconfig_tips_enabled"),
    ]

    operations = [
        # the old constraints name the old columns: they go first
        *(migrations.RemoveConstraint(model_name="augmentsettings", name=name) for name in OLD_CONSTRAINTS),
        *(migrations.RemoveField(model_name="augmentsettings", name=name) for name in OLD_FIELDS),
        migrations.AddField(
            model_name="augmentsettings",
            name="enabled",
            field=models.BooleanField(
                default=True,
                help_text=(
                    "Untick to close /augment: the command answers that augments are closed and sells "
                    "nothing. Augments already bought stay on their treasures."
                ),
            ),
        ),
        migrations.AddField(
            model_name="augmentsettings",
            name="attack_step",
            field=models.PositiveSmallIntegerField(
                default=1,
                help_text=(
                    "Points one augment adds to a treasure's attack bonus: at 1, a treasure at ATK +3% goes to +4%."
                ),
            ),
        ),
        migrations.AddField(
            model_name="augmentsettings",
            name="health_step",
            field=models.PositiveSmallIntegerField(
                default=1,
                help_text=(
                    "Points one augment adds to a treasure's health bonus: at 1, a treasure at HP +3% goes to +4%."
                ),
            ),
        ),
        migrations.AddField(
            model_name="augmentsettings",
            name="max_augments",
            field=models.PositiveSmallIntegerField(
                default=5,
                help_text=(
                    "How many augments one treasure can take in its whole life. The count belongs to the "
                    "treasure and follows it through trades, so a new owner cannot start again. With the "
                    "steps at 1 this is the most augments can ever add to each stat. In a fight between two "
                    "equal treasures every point on both stats is worth about 2 points of win rate in a "
                    "duel and 4 over a deck of four: at 5, a fully augmented deck beats its plain twin "
                    "about 7 times in 10, which is what the widest gap in rarity is worth. Between 1 and 100."
                ),
            ),
        ),
        migrations.AddField(
            model_name="augmentsettings",
            name="attack_ceiling",
            field=models.IntegerField(
                default=20,
                help_text=(
                    "An augment never takes an attack bonus above this, and a treasure already at or above "
                    "it keeps its attack as it is. 20 is the best a caught treasure can roll (Settings, max "
                    "attack bonus): leave it there and an augment never makes a treasure luck could not "
                    "have made. Raising it lets berries buy stats that cannot be caught."
                ),
            ),
        ),
        migrations.AddField(
            model_name="augmentsettings",
            name="health_ceiling",
            field=models.IntegerField(
                default=20,
                help_text=(
                    "The same for the health bonus. A treasure with both stats at their ceiling cannot be augmented."
                ),
            ),
        ),
        migrations.AddField(
            model_name="augmentsettings",
            name="cost_per_stat_point",
            field=models.FloatField(
                default=7.0,
                help_text=(
                    "Price of a treasure's FIRST augment, in berries for each point of its own attack and "
                    "health added together, as the dex lists them. At 7, a treasure with 330 attack and 390 "
                    "health (720 points) pays 5,040 berries for its first augment, and one with 60 and 60 "
                    "pays 840. Between 0 and 1,000,000."
                ),
            ),
        ),
        migrations.AddField(
            model_name="augmentsettings",
            name="min_first_cost",
            field=models.PositiveIntegerField(
                default=500,
                help_text="The least a first augment costs, for treasures with next to no attack or health.",
            ),
        ),
        migrations.AddField(
            model_name="augmentsettings",
            name="cost_growth_percent",
            field=models.PositiveIntegerField(
                default=150,
                help_text=(
                    "How much more each augment of a treasure costs than the one before, in percent. 100 "
                    "doubles the price every time; 150 multiplies it by 2.5, so five augments cost 1, 2.5, "
                    "6.25, 15.6 and 39 times the first one, 64.5 times in all. This is what keeps the first "
                    "augments within everybody's reach and the last ones a long-term goal. Between 0 and 1000."
                ),
            ),
        ),
        migrations.AddConstraint(
            model_name="augmentsettings",
            constraint=models.CheckConstraint(
                condition=Q(attack_step__gte=1) | Q(health_step__gte=1), name="augmentsettings_step_gte_1"
            ),
        ),
        migrations.AddConstraint(
            model_name="augmentsettings",
            constraint=models.CheckConstraint(
                condition=Q(max_augments__gte=1) & Q(max_augments__lte=100), name="augmentsettings_max_augments_bounds"
            ),
        ),
        migrations.AddConstraint(
            model_name="augmentsettings",
            constraint=models.CheckConstraint(
                condition=Q(cost_per_stat_point__gte=0) & Q(cost_per_stat_point__lte=1_000_000),
                name="augmentsettings_cost_per_stat_point_bounds",
            ),
        ),
        migrations.AddConstraint(
            model_name="augmentsettings",
            constraint=models.CheckConstraint(
                condition=Q(min_first_cost__gte=1), name="augmentsettings_min_first_cost_gte_1"
            ),
        ),
        migrations.AddConstraint(
            model_name="augmentsettings",
            constraint=models.CheckConstraint(
                condition=Q(cost_growth_percent__lte=1000), name="augmentsettings_cost_growth_lte_max"
            ),
        ),
        migrations.AlterModelOptions(
            name="augmentsettings",
            options={"managed": True, "verbose_name": "augment settings", "verbose_name_plural": "augment settings"},
        ),
        migrations.CreateModel(
            name="AugmentedCard",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "instance",
                    models.OneToOneField(
                        # no foreign key from Django: the one below replaces it
                        db_constraint=False,
                        help_text="The treasure these augments are on. They follow it when it changes hands.",
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="bd_models.ballinstance",
                    ),
                ),
                (
                    "level",
                    models.PositiveIntegerField(
                        default=0,
                        help_text=(
                            "How many augments this treasure has taken. The next one is priced from this "
                            "number, and none is sold once it reaches the maximum in the augment settings. "
                            "Changing it here moves neither the treasure's stats nor anybody's berries."
                        ),
                    ),
                ),
                (
                    "attack_added",
                    models.IntegerField(
                        default=0,
                        help_text=(
                            "Points the augments added to the attack bonus: the treasure was caught this much lower."
                        ),
                    ),
                ),
                (
                    "health_added",
                    models.IntegerField(
                        default=0,
                        help_text=(
                            "Points the augments added to the health bonus: the treasure was caught this much lower."
                        ),
                    ),
                ),
                (
                    "berries_spent",
                    models.PositiveBigIntegerField(
                        default=0,
                        help_text="Everything paid to augment this treasure, by whoever owned it at the time.",
                    ),
                ),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "verbose_name": "augmented treasure",
                "verbose_name_plural": "augmented treasures",
                "db_table": "augmentedcard",
                "managed": True,
            },
        ),
        migrations.RunSQL(
            sql=(
                'ALTER TABLE "augmentedcard" ADD CONSTRAINT "augmentedcard_instance_fk" FOREIGN KEY ("instance_id") '
                'REFERENCES "ballinstance" ("id") ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED'
            ),
            reverse_sql='ALTER TABLE "augmentedcard" DROP CONSTRAINT "augmentedcard_instance_fk"',
        ),
    ]
