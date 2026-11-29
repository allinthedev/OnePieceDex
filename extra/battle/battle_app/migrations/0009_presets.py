"""
Presets: a character saved with a weapon and a devil fruit, dropped into a deck by one `/battle add`.

Building a deck took one `/battle add` per character and one `/battle equip` per item, typed again at every
battle for what is mostly the same handful of characters holding the same things. A player now saves that
once, under a name, in the new `battlepreset` table, and `/battle add preset:<name>` does the rest.

What a row holds, and what it does not:

- the player, a name (one name once per player, whatever the capitals), and the ids of one character card
  and, optionally, one weapon card and one devil fruit card;
- no stats. Attack, health, affinities and the health multiplier are read when the preset is added, as for
  any card, so nothing saved here can go stale against the settings.

`BattleSettings.max_presets` (10) is how many of them one player can keep. It is bounded to 25, which is
as many choices as Discord lists under an argument.

The foreign keys are not the ones Django would have written:

- The three cards have none in the database. A card can be traded away, deleted or retired after it was
  saved; none of that may fail because a preset names the card, and none of it should quietly delete the
  preset either. The id stays in the row, and the bot shows the preset as broken, with the reason, until
  its player saves it again or deletes it.
- The player has one, written here by hand with ON DELETE CASCADE. Django cascades by itself, but only for
  the packages that are installed: with this package switched off and its rows still in the table,
  deleting a player's data would fail on the plain foreign key Django makes. The database-side cascade
  works in both cases (same reasoning as `augment_app` 0003).

Nothing existing is changed: the settings row gets the new column at its default, and no deck, battle or
card is touched. Reversing drops the table and the column, and the presets saved with them.
"""

import django.db.models.deletion
import django.db.models.functions.text
from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):
    dependencies = [("battle_app", "0008_health_multiplier"), ("bd_models", "0019_guildconfig_tips_enabled")]

    operations = [
        migrations.AddField(
            model_name="battlesettings",
            name="max_presets",
            field=models.PositiveIntegerField(
                default=10,
                help_text=(
                    "How many presets (a character saved with a weapon and a devil fruit, for /battle add) one "
                    "player can keep. Between 1 and 25, which is as many as Discord lists under an argument. "
                    "Lowering it deletes nothing: a player over the new figure keeps their presets and cannot "
                    "save a new one."
                ),
            ),
        ),
        migrations.AddConstraint(
            model_name="battlesettings",
            constraint=models.CheckConstraint(
                condition=Q(max_presets__gte=1) & Q(max_presets__lte=25), name="battlesettings_max_presets_bounds"
            ),
        ),
        migrations.CreateModel(
            name="BattlePreset",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "name",
                    models.CharField(
                        help_text="What its player calls it. One name once per player, whatever the capitals.",
                        max_length=32,
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "character",
                    models.ForeignKey(
                        # no foreign key in the database for the cards: see the docstring
                        db_constraint=False,
                        help_text="The character card that goes into the deck.",
                        on_delete=django.db.models.deletion.DO_NOTHING,
                        related_name="+",
                        to="bd_models.ballinstance",
                    ),
                ),
                (
                    "fruit",
                    models.ForeignKey(
                        blank=True,
                        db_constraint=False,
                        help_text="The devil fruit card handed to the character, if any.",
                        null=True,
                        on_delete=django.db.models.deletion.DO_NOTHING,
                        related_name="+",
                        to="bd_models.ballinstance",
                    ),
                ),
                (
                    "player",
                    models.ForeignKey(
                        # no foreign key from Django: the one below replaces it
                        db_constraint=False,
                        help_text="Whose preset this is. Nobody else can list it or use it.",
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="bd_models.player",
                    ),
                ),
                (
                    "weapon",
                    models.ForeignKey(
                        blank=True,
                        db_constraint=False,
                        help_text="The weapon card handed to the character, if any.",
                        null=True,
                        on_delete=django.db.models.deletion.DO_NOTHING,
                        related_name="+",
                        to="bd_models.ballinstance",
                    ),
                ),
            ],
            options={
                "verbose_name": "preset",
                "db_table": "battlepreset",
                "managed": True,
                "constraints": [
                    models.UniqueConstraint(
                        django.db.models.functions.text.Lower("name"),
                        models.F("player"),
                        name="battlepreset_player_name",
                    )
                ],
            },
        ),
        migrations.RunSQL(
            sql=(
                'ALTER TABLE "battlepreset" ADD CONSTRAINT "battlepreset_player_fk" FOREIGN KEY ("player_id") '
                'REFERENCES "player" ("id") ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED'
            ),
            reverse_sql='ALTER TABLE "battlepreset" DROP CONSTRAINT "battlepreset_player_fk"',
        ),
    ]
