"""
Battle seasons: a stretch of time with a name, a banner, pages of text, and modifiers of its own.

Five new tables, and nothing existing is changed:

- `battleseason`: the season itself (name, description, banner, the two dates, whether it is switched on).
  The database refuses a season that ends before it starts;
- `battleseasonpage`: its pages of text, shown in order by `/battle info`;
- `battleseasonspecialbonus`: a flat bonus for the cards of a special while the season runs, one line per
  special and per season, on top of the permanent bonus of `battlespecialbonus`;
- `battleseasongroupbonus`: a flat bonus for the characters of a group, one line per group and per season;
- `battleseasonmatchup`: a damage multiplier between two sides, each of them a single character or a
  group. The database holds each side to exactly one of the two, and the multiplier between 0.1 and 5, the
  bounds of the permanent matchups.

On an existing database the tables are created empty: no season exists, none is running, and every battle
is played by the permanent rules exactly as before. A battle already being played when this is deployed
has no season in its state and keeps none. Reversing drops the five tables and the seasons with them;
battle records are not tied to a season (the season leaderboard reads them by date), so none is lost.
"""

import django.db.models.deletion
from django.db import migrations, models
from django.db.models import F, Q


class Migration(migrations.Migration):
    dependencies = [("battle_app", "0010_special_bonuses"), ("bd_models", "0019_guildconfig_tips_enabled")]

    operations = [
        migrations.CreateModel(
            name="BattleSeason",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "name",
                    models.CharField(
                        help_text="Shown to players, e.g. 'Season 1: Marineford'.", max_length=64, unique=True
                    ),
                ),
                (
                    "description",
                    models.TextField(
                        blank=True,
                        default="",
                        help_text=(
                            "A few lines about the season, shown under its name by /battle info. 1000 "
                            "characters at most."
                        ),
                        max_length=1000,
                    ),
                ),
                (
                    "image",
                    models.ImageField(
                        blank=True,
                        help_text="Banner shown by /battle info. An animated GIF works here and plays in Discord.",
                        max_length=200,
                        null=True,
                        upload_to="",
                    ),
                ),
                (
                    "starts_at",
                    models.DateTimeField(
                        help_text=(
                            "The season runs from this moment. A battle whose fight begins before it is not part of it."
                        )
                    ),
                ),
                (
                    "ends_at",
                    models.DateTimeField(
                        help_text=(
                            "And stops at this one. A battle that began before the end keeps the season's "
                            "rules until it is over. The season leaderboard counts the battles FINISHED "
                            "between the two dates."
                        )
                    ),
                ),
                (
                    "enabled",
                    models.BooleanField(
                        default=True,
                        help_text=(
                            "Turn this off to keep a season from running without deleting it. While two "
                            "enabled seasons overlap, only the one that started last runs."
                        ),
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "verbose_name": "season",
                "db_table": "battleseason",
                "managed": True,
                "constraints": [
                    models.CheckConstraint(
                        condition=Q(starts_at__lt=F("ends_at")), name="battleseason_starts_before_end"
                    )
                ],
            },
        ),
        migrations.CreateModel(
            name="BattleSeasonPage",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "position",
                    models.PositiveIntegerField(
                        default=0,
                        help_text=(
                            "Pages are shown lowest first: 0, then 1, then 2. Two pages on the same number "
                            "keep the order they were added in."
                        ),
                    ),
                ),
                (
                    "title",
                    models.CharField(help_text="The heading of the page, e.g. 'The story so far'.", max_length=100),
                ),
                (
                    "text",
                    models.TextField(
                        help_text=(
                            "What the page says. Discord formatting works (**bold**, lists, links). 2500 "
                            "characters at most: a longer text is better cut into two pages."
                        ),
                        max_length=2500,
                    ),
                ),
                (
                    "image",
                    models.ImageField(
                        blank=True,
                        help_text="Optional picture shown under the text. A GIF works.",
                        max_length=200,
                        null=True,
                        upload_to="",
                    ),
                ),
                (
                    "season",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, related_name="pages", to="battle_app.battleseason"
                    ),
                ),
            ],
            options={
                "verbose_name": "season page",
                "db_table": "battleseasonpage",
                "ordering": ("position", "pk"),
                "managed": True,
            },
        ),
        migrations.CreateModel(
            name="BattleSeasonGroupBonus",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "bonus",
                    models.PositiveIntegerField(
                        default=100,
                        help_text=(
                            "Added to the attack AND to the health of every character of this group, before "
                            "the health multiplier. Example: 200 on 'Marines' turns a 150 ATK / 150 HP marine "
                            "into 350 / 350. A character in two boosted groups gets both. Only characters "
                            "fight: a group of weapons or of devil fruits gives nothing here."
                        ),
                    ),
                ),
                (
                    "group",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, related_name="+", to="bd_models.ballgroup"
                    ),
                ),
                (
                    "season",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="group_bonuses",
                        to="battle_app.battleseason",
                    ),
                ),
            ],
            options={
                "verbose_name": "season bonus for a group",
                "verbose_name_plural": "season bonuses for groups",
                "db_table": "battleseasongroupbonus",
                "managed": True,
                "constraints": [
                    models.UniqueConstraint(fields=("season", "group"), name="battleseasongroupbonus_season_group")
                ],
            },
        ),
        migrations.CreateModel(
            name="BattleSeasonMatchup",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "damage_multiplier",
                    models.FloatField(
                        default=1.25,
                        help_text=(
                            "Applied to the damage the attacking side deals to the defending side. Above 1 it "
                            "hits harder, below 1 it holds back. Example: 'Marines' against 'Straw Hats' at "
                            "1.5 makes every marine deal 50% more damage to a Straw Hat; it says nothing of a "
                            "Straw Hat hitting a marine, add that line too if you want it. It multiplies with "
                            "the permanent matchups: 1.5 here on a pair already at 1.2 gives 1.8. Between 0.1 "
                            "and 5."
                        ),
                    ),
                ),
                (
                    "note",
                    models.CharField(
                        blank=True, default="", help_text="Why, for whoever reads this next.", max_length=200
                    ),
                ),
                (
                    "attacker",
                    models.ForeignKey(
                        blank=True,
                        help_text="The character dealing the damage. Set this or the attacking group, never both.",
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="bd_models.ball",
                    ),
                ),
                (
                    "attacker_group",
                    models.ForeignKey(
                        blank=True,
                        help_text=("Every character of this group, when dealing the damage. Set this or one attacker."),
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="bd_models.ballgroup",
                    ),
                ),
                (
                    "defender",
                    models.ForeignKey(
                        blank=True,
                        help_text="The character taking the damage. Set this or the defending group, never both.",
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="bd_models.ball",
                    ),
                ),
                (
                    "defender_group",
                    models.ForeignKey(
                        blank=True,
                        help_text=("Every character of this group, when taking the damage. Set this or one defender."),
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="bd_models.ballgroup",
                    ),
                ),
                (
                    "season",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="matchups",
                        to="battle_app.battleseason",
                    ),
                ),
            ],
            options={
                "verbose_name": "season matchup",
                "db_table": "battleseasonmatchup",
                "managed": True,
                "constraints": [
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
                ],
            },
        ),
        migrations.CreateModel(
            name="BattleSeasonSpecialBonus",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "bonus",
                    models.PositiveIntegerField(
                        default=250,
                        help_text=(
                            "Added to the attack AND to the health of every character card of this special, "
                            "on top of its permanent special bonus. Example: Shiny is worth 1000 all year; 500 "
                            "here makes a Shiny worth 1500 ATK and 1500 HP (before the health multiplier) "
                            "while the season runs."
                        ),
                    ),
                ),
                (
                    "season",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="special_bonuses",
                        to="battle_app.battleseason",
                    ),
                ),
                (
                    "special",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, related_name="+", to="bd_models.special"
                    ),
                ),
            ],
            options={
                "verbose_name": "season bonus for a special",
                "verbose_name_plural": "season bonuses for specials",
                "db_table": "battleseasonspecialbonus",
                "managed": True,
                "constraints": [
                    models.UniqueConstraint(
                        fields=("season", "special"), name="battleseasonspecialbonus_season_special"
                    )
                ],
            },
        ),
    ]
