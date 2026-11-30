"""
A merchant item can be a random pack: one treasure drawn in a rarity range, guaranteed to wear a special.

What changes: `merchantitem` gains two nullable columns, `pack_min_rarity` and `pack_max_rarity`, the two
inclusive ends of the range a pack draws in. The kind of an item gains a third choice, "pack", and the help
texts of the kind and of the special say what a pack does with them.

What happens to an existing database: two columns are added, empty on every row, and nothing else is written.
Every item already there keeps its kind ("treasure" or "boost"), its prices, its stock and its limits, and is
sold exactly as before, since only an item of kind "pack" reads the new columns. The choices and help texts
live in Django alone, so those three alterations touch no data. Going back drops the two columns; an item of
kind "pack" made in between would keep that kind in the database and would have to be deleted or given a
treasure by hand.
"""

import django.db.models.deletion
from django.db import migrations, models

KINDS = [
    ("treasure", "A treasure"),
    ("boost", "A boost for the whole server"),
    ("pack", "A random treasure wearing a special"),
]
KIND_HELP = (
    "What the player walks away with. A boost needs no treasure and makes no card. A random pack names no "
    "treasure either: it draws one in the rarity range below and hands it over wearing the special."
)
SPECIAL_HELP = (
    "The special the card is sold with. Optional for a treasure, required for a random pack: every treasure "
    "that comes out of the pack is guaranteed to wear it."
)
MIN_HELP = (
    "Random pack only. The lowest rarity number that can come out, itself included. In this dex a LOWER number "
    "is a RARER treasure, so this bound is the rare end of the pack. Leave empty for no bound on that side. "
    "Example, four packs: 200 here and nothing below for the commonest treasures, then 75 and 199, then 35 and "
    "74, then 2 and 34 for the rarest, which leaves the treasures at 1 out on purpose."
)
MAX_HELP = (
    "Random pack only. The highest rarity number that can come out, itself included: the common end of the "
    "pack. Leave empty for no bound on that side, which reaches up to the commonest treasure of the dex. "
    "Whatever the range, a treasure that is disabled, not tradeable or at rarity 0 never comes out, and the "
    "commoner treasures of the range come out more often, as they do when they spawn."
)


class Migration(migrations.Migration):
    dependencies = [
        ("bd_models", "0026_credits_colour"),
        ("merchant_app", "0009_merchantitem_boost_merchantitem_event_pass_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="merchantitem",
            name="pack_min_rarity",
            field=models.FloatField(blank=True, help_text=MIN_HELP, null=True, verbose_name="pack: minimum rarity"),
        ),
        migrations.AddField(
            model_name="merchantitem",
            name="pack_max_rarity",
            field=models.FloatField(blank=True, help_text=MAX_HELP, null=True, verbose_name="pack: maximum rarity"),
        ),
        migrations.AlterField(
            model_name="merchantitem",
            name="kind",
            field=models.CharField(choices=KINDS, default="treasure", help_text=KIND_HELP, max_length=8),
        ),
        migrations.AlterField(
            model_name="merchantitem",
            name="special",
            field=models.ForeignKey(
                blank=True,
                help_text=SPECIAL_HELP,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                to="bd_models.special",
            ),
        ),
    ]
