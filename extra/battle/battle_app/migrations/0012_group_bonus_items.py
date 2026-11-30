"""
A season's bonus for a group now reaches the weapons and the devil fruits of that group, not only its
characters: the help text of `battleseasongroupbonus.bonus` says so.

Only the description of the column changes, which the database does not store: no table is touched and no
row is rewritten. What does change on an existing database is what the rows already there mean, and that is
the code's doing, not this migration's: a bonus entered for a group that holds items used to give those
items nothing, and from the next battle on it is added to their own stats, their bearer getting it at the
percent the item is held at. A season running at the moment of the deploy is concerned like any other; a
battle already being played keeps the figures it started with. Reversing puts the old text back.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("battle_app", "0011_seasons")]

    operations = [
        migrations.AlterField(
            model_name="battleseasongroupbonus",
            name="bonus",
            field=models.PositiveIntegerField(
                default=100,
                help_text=(
                    "Added to the attack AND to the health of everything in this group, before the health "
                    "multiplier. Example: 200 on 'Marines' turns a 150 ATK / 150 HP marine into 350 / 350. A "
                    "character in two boosted groups gets both. A weapon or a devil fruit of the group gets it "
                    "too, on its own stats, so whoever holds it receives it at the percent they hold it at: 100 "
                    "on 'Katanas' gives +200 to a character holding their own katana at 200%, and +50 to one "
                    "holding it at 50%."
                ),
            ),
        )
    ]
