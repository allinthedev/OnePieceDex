"""
Cheating suspicions: the cases, the accounts the detection leaves alone, and when it last ran.

Three new tables and nothing else. No existing table is touched and no case is written here: the first scan
fills them, from the trades and the berry ledger already on record.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("bd_models", "0027_capacity_logic_help_text"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ScanState",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("started_at", models.DateTimeField(blank=True, null=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
                ("seconds", models.FloatField(default=0)),
                ("open_cases", models.PositiveIntegerField(default=0)),
                ("error", models.TextField(blank=True)),
            ],
            options={"db_table": "anticheat_scanstate", "verbose_name": "scan"},
        ),
        migrations.CreateModel(
            name="TrustedAccount",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "note",
                    models.CharField(
                        blank=True, help_text="Why it is trusted, for the next staff member.", max_length=200
                    ),
                ),
                ("added_at", models.DateTimeField(auto_now_add=True)),
                (
                    "player",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE, related_name="+", to="bd_models.player"
                    ),
                ),
            ],
            options={"db_table": "anticheat_trustedaccount"},
        ),
        migrations.CreateModel(
            name="Case",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("alt_farm", "Alt farming"),
                            ("created_together", "Accounts created together"),
                            ("instant_handover", "Instant hand-over"),
                        ],
                        max_length=32,
                    ),
                ),
                (
                    "severity",
                    models.CharField(
                        choices=[("high", "High"), ("medium", "Medium"), ("low", "Low")], default="medium", max_length=8
                    ),
                ),
                (
                    "score",
                    models.PositiveSmallIntegerField(
                        default=0, help_text="0 to 100, how much there is behind the case."
                    ),
                ),
                ("summary", models.TextField(help_text="Why this is suspect, in one sentence.")),
                (
                    "accounts",
                    models.JSONField(
                        blank=True,
                        default=list,
                        help_text="The accounts giving to this player: Discord ID, when Discord created the "
                        "account, how old it was at its first gift, berries and treasures given, first and last "
                        "gift.",
                    ),
                ),
                ("berries", models.BigIntegerField(default=0, help_text="Berries those accounts gave to this player.")),
                (
                    "cards",
                    models.PositiveIntegerField(default=0, help_text="Treasures those accounts gave to this player."),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("open", "To review"),
                            ("dismissed", "Dismissed (not cheating)"),
                            ("confirmed", "Confirmed"),
                        ],
                        db_index=True,
                        default="open",
                        max_length=12,
                    ),
                ),
                ("first_seen", models.DateTimeField(auto_now_add=True)),
                ("last_seen", models.DateTimeField(help_text="The last scan that still found it.")),
                (
                    "last_activity",
                    models.DateTimeField(blank=True, help_text="The most recent gift it rests on.", null=True),
                ),
                ("reviewed_at", models.DateTimeField(blank=True, null=True)),
                ("note", models.TextField(blank=True, help_text="Staff notes on the case.")),
                (
                    "player",
                    models.ForeignKey(
                        help_text="The player the other accounts give to.",
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="bd_models.player",
                    ),
                ),
                (
                    "reviewed_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "db_table": "anticheat_case",
                "ordering": ("status", "-score"),
                "constraints": [models.UniqueConstraint(fields=("player", "kind"), name="anticheat_one_case_per_kind")],
            },
        ),
    ]
