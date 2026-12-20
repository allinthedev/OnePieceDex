"""
A special can make an augment dearer: a flat number of berries per special, chosen in the panel.

Until now the price of an augment came from the treasure alone: its own attack and health, and how many
augments it had already taken. A Haki, a Shiny or a Mythical paid what the plain treasure paid. The new
`AugmentSpecialSurcharge` table holds one row per special the panel picks, with the berries that special
adds to EVERY augment of the treasures that wear it. The amount is flat: it is added once the price has
grown, never multiplied by the growth. With a first augment at 5,040 and a growth of 150%, a special at
2,000 pays 7,040, then 14,600 (12,600 + 2,000), and so on.

What this does to a database where the package has already run: nothing. It creates one empty table and
touches no other. No row is seeded, so until somebody adds one in the panel every augment costs exactly
what it cost before; no setting, no treasure, no count of augments and no berry is changed. Reversing the
migration drops the table and the surcharges entered in it; augments already bought keep their stats and
what was paid for them stays paid.

The foreign key to the special is written here by hand, with ON DELETE CASCADE, as the one of
`AugmentedCard` is in 0003 and for the same reason: Django cascades only for the packages that are
installed, so with this one switched off a row left in the table would stop its special from being
deleted. The database-side cascade works in both cases.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("augment_app", "0003_bounded_augments"), ("bd_models", "0019_guildconfig_tips_enabled")]

    operations = [
        migrations.CreateModel(
            name="AugmentSpecialSurcharge",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "special",
                    models.OneToOneField(
                        # no foreign key from Django: the one below replaces it
                        db_constraint=False,
                        help_text=(
                            "The special that makes an augment dearer. One line per special; a special that "
                            "is not listed adds nothing."
                        ),
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="bd_models.special",
                    ),
                ),
                (
                    "extra_berries",
                    models.PositiveIntegerField(
                        help_text=(
                            "Berries added to the price of EVERY augment of a treasure that wears this "
                            "special. It is a flat amount, added after the price has grown and never "
                            "multiplied by the growth. For example 2,000 for Haki, 4,000 for Shiny and 8,000 "
                            "for Mythical: a treasure whose first two augments cost 5,040 then 12,600 pays "
                            "7,040 then 14,600 as a Haki, 9,040 then 16,600 as a Shiny, and 13,040 then "
                            "20,600 as a Mythical. The player is shown the price of the augment and this "
                            "surcharge on two lines before confirming. 0 is the same as not listing the special."
                        )
                    ),
                ),
            ],
            options={
                "verbose_name": "special surcharge",
                "verbose_name_plural": "special surcharges",
                "db_table": "augmentspecialsurcharge",
                "managed": True,
            },
        ),
        migrations.RunSQL(
            sql=(
                'ALTER TABLE "augmentspecialsurcharge" ADD CONSTRAINT "augmentspecialsurcharge_special_fk" '
                'FOREIGN KEY ("special_id") REFERENCES "special" ("id") ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED'
            ),
            reverse_sql='ALTER TABLE "augmentspecialsurcharge" DROP CONSTRAINT "augmentspecialsurcharge_special_fk"',
        ),
    ]
