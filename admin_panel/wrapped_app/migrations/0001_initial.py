"""
The year in review: one edition per year, and one frozen page per player.

Two new tables, `wrappededition` and `playerwrapped`. Nothing existing is touched and nothing is filled:
the rows are written by the `wrapped_compute` command, and a player has no page until it has run.
Going back drops both tables, and the links already handed out stop working.
"""

import django.db.models.deletion
from django.db import migrations, models

import wrapped_app.models


class Migration(migrations.Migration):
    initial = True

    dependencies = [("bd_models", "0027_capacity_logic_help_text")]

    operations = [
        migrations.CreateModel(
            name="WrappedEdition",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("year", models.PositiveSmallIntegerField(unique=True)),
                ("starts_at", models.DateTimeField(help_text="Start of the period, inclusive.")),
                (
                    "frozen_at",
                    models.DateTimeField(
                        blank=True,
                        help_text="End of the period, exclusive. Set by the command that works it out.",
                        null=True,
                    ),
                ),
                (
                    "published",
                    models.BooleanField(
                        default=False,
                        help_text=("Players can only open their wrapped, and /wrapped only answers, once this is on."),
                    ),
                ),
                (
                    "community",
                    models.JSONField(
                        blank=True, default=dict, help_text="The year of the bot, worked out at the freeze."
                    ),
                ),
                (
                    "manual",
                    models.JSONField(
                        blank=True,
                        default=dict,
                        help_text="Figures counted by hand: botMessages, bosses, pings (a list of {label, count}).",
                    ),
                ),
                ("computed_at", models.DateTimeField(blank=True, editable=False, null=True)),
            ],
            options={"db_table": "wrappededition", "ordering": ("-year",), "managed": True},
        ),
        migrations.CreateModel(
            name="PlayerWrapped",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "token",
                    models.CharField(
                        default=wrapped_app.models.new_token,
                        editable=False,
                        help_text="What the personal link carries.",
                        max_length=64,
                        unique=True,
                    ),
                ),
                ("data", models.JSONField(blank=True, default=dict)),
                ("title_name", models.CharField(blank=True, default="", max_length=64)),
                ("title_rarity", models.CharField(blank=True, default="", max_length=16)),
                (
                    "display_name",
                    models.CharField(blank=True, default="", help_text="Discord name at the freeze.", max_length=64),
                ),
                ("avatar_url", models.CharField(blank=True, default="", max_length=300)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "player",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, related_name="wrappeds", to="bd_models.player"
                    ),
                ),
                (
                    "edition",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="wrappeds",
                        to="wrapped_app.wrappededition",
                    ),
                ),
            ],
            options={
                "db_table": "playerwrapped",
                "managed": True,
                "indexes": [models.Index(fields=["title_rarity"], name="playerwrapp_title_r_d43360_idx")],
                "unique_together": {("edition", "player")},
            },
        ),
    ]
