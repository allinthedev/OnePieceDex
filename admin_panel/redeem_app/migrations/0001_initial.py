# ruff: noqa: E501

import django.core.validators
import django.db.models.deletion
import django.db.models.functions.text
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("bd_models", "0029_special_animation"),
        ("eventpass_app", "0022_gift_box"),
        ("merchant_app", "0013_battle_coins"),
    ]

    operations = [
        migrations.CreateModel(
            name="RedeemSettings",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "hidden_enabled",
                    models.BooleanField(
                        default=True,
                        help_text="Turn this off and no new code is hidden. The codes already out keep working.",
                        verbose_name="hide codes",
                    ),
                ),
                (
                    "spawn_chance",
                    models.FloatField(
                        default=1,
                        help_text="Chance, in percent, that a natural spawn carries a code. 1 is one spawn in 100.",
                        validators=[
                            django.core.validators.MinValueValidator(0),
                            django.core.validators.MaxValueValidator(100),
                        ],
                    ),
                ),
                (
                    "catch_chance",
                    models.FloatField(
                        default=1,
                        help_text="Chance, in percent, that a catch message carries a code. 0 for never.",
                        validators=[
                            django.core.validators.MinValueValidator(0),
                            django.core.validators.MaxValueValidator(100),
                        ],
                    ),
                ),
                (
                    "max_per_day",
                    models.PositiveIntegerField(
                        default=5, help_text="Most codes hidden in any 24 hours, over all servers. 0 hides none."
                    ),
                ),
                (
                    "valid_minutes",
                    models.PositiveIntegerField(
                        default=60,
                        help_text="How long a hidden code works, in minutes.",
                        validators=[django.core.validators.MinValueValidator(1)],
                    ),
                ),
                (
                    "main_server_only",
                    models.BooleanField(
                        default=True,
                        help_text="Only hide codes in the main server, the one set in the bot's settings. Unticked, somebody could farm codes alone in a server of their own.",
                    ),
                ),
                (
                    "words",
                    models.TextField(
                        default="Luffy Zoro Nami Usopp Sanji Chopper Robin Franky Brook Jinbe Ace Sabo Shanks Law Yamato Buggy",
                        help_text="The words hidden codes are made of, separated by spaces or lines. One is picked and digits are added: Luffy becomes Luffy23.",
                    ),
                ),
                (
                    "digits",
                    models.PositiveSmallIntegerField(
                        default=2,
                        help_text="How many digits follow the word. More digits are harder to guess.",
                        validators=[
                            django.core.validators.MinValueValidator(1),
                            django.core.validators.MaxValueValidator(8),
                        ],
                    ),
                ),
                (
                    "text",
                    models.CharField(
                        default="🎁 Use code `{code}` on </redeem> for {prize}!",
                        help_text="The line added to the message. {code} is the code, and {prize} how the prize is announced. </redeem> is a link to the command.",
                        max_length=300,
                    ),
                ),
                (
                    "announce_finds",
                    models.BooleanField(
                        default=True,
                        help_text="Say in the channel who got a hidden code, so the others stop trying it.",
                    ),
                ),
                (
                    "wrong_tries",
                    models.PositiveSmallIntegerField(
                        default=5, help_text="Wrong codes a player may type before having to wait. 0 for no limit."
                    ),
                ),
                (
                    "wrong_minutes",
                    models.PositiveSmallIntegerField(
                        default=10,
                        help_text="How long wrong codes are counted for, in minutes.",
                        validators=[django.core.validators.MinValueValidator(1)],
                    ),
                ),
            ],
            options={
                "verbose_name": "redeem settings",
                "verbose_name_plural": "redeem settings",
                "db_table": "redeemsettings",
                "managed": True,
            },
        ),
        migrations.CreateModel(
            name="Prize",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(help_text="Only shown in the panel.", max_length=64, unique=True)),
                (
                    "announced_as",
                    models.CharField(
                        default="a surprise",
                        help_text='What follows "for" in the hidden message: "berries", "a treasure", "20% off the shop"...',
                        max_length=100,
                    ),
                ),
                (
                    "hidden_weight",
                    models.PositiveIntegerField(
                        default=0,
                        help_text="How often hidden codes give this prize, against the others: 10 comes up ten times more than 1. 0 never hides it, which is what a prize made for a staff code wants.",
                    ),
                ),
                (
                    "hidden_chance",
                    models.FloatField(
                        blank=True,
                        help_text="In percent, rolled on every spawn and catch this prize can appear on, in place of the chances of the settings and of the weight above. Useful with the choices below: 1% of the spawns of one rare treasure is nearly never. Left empty, the settings and the weight decide.",
                        null=True,
                        validators=[
                            django.core.validators.MinValueValidator(0),
                            django.core.validators.MaxValueValidator(100),
                        ],
                        verbose_name="chance of its own",
                    ),
                ),
                (
                    "hidden_uses",
                    models.PositiveIntegerField(
                        default=1,
                        help_text="How many times one hidden code of this prize works, all players together. 1: only the first.",
                        validators=[django.core.validators.MinValueValidator(1)],
                        verbose_name="uses in all",
                    ),
                ),
                (
                    "hidden_uses_per_player",
                    models.PositiveIntegerField(
                        default=1,
                        help_text="How many of those uses one player can take.",
                        validators=[django.core.validators.MinValueValidator(1)],
                        verbose_name="uses per player",
                    ),
                ),
                ("berries_min", models.PositiveIntegerField(default=0, verbose_name="berries, at least")),
                (
                    "berries_max",
                    models.PositiveIntegerField(
                        default=0,
                        help_text="An amount is drawn between the two for each player. Write the same number twice for a fixed one.",
                        verbose_name="berries, at most",
                    ),
                ),
                (
                    "discount_percent",
                    models.PositiveSmallIntegerField(
                        default=0,
                        help_text="Percent off in the merchant's global shops. 0 for no discount.",
                        validators=[django.core.validators.MaxValueValidator(100)],
                    ),
                ),
                (
                    "discount_items",
                    models.PositiveSmallIntegerField(
                        default=1,
                        help_text="How many items the discount covers.",
                        validators=[django.core.validators.MinValueValidator(1)],
                    ),
                ),
                (
                    "discount_days",
                    models.PositiveSmallIntegerField(
                        default=7,
                        help_text="Days the player has to use the discount, once the code is redeemed.",
                        validators=[django.core.validators.MinValueValidator(1)],
                    ),
                ),
                (
                    "discount_shop",
                    models.ForeignKey(
                        blank=True,
                        help_text="The only shop the discount works in. Left empty, it works in every global shop.",
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="merchant_app.globalshop",
                    ),
                ),
                (
                    "event_pass",
                    models.ForeignKey(
                        blank=True,
                        help_text="Only for a bundle that holds pass currency: the pass whose currency it is.",
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="eventpass_app.eventpass",
                    ),
                ),
                (
                    "only_balls",
                    models.ManyToManyField(
                        blank=True,
                        help_text="Its codes only appear on these treasures, or on those of the groups below. Both empty: on any.",
                        related_name="+",
                        to="bd_models.ball",
                        verbose_name="only these treasures",
                    ),
                ),
                (
                    "only_groups",
                    models.ManyToManyField(
                        blank=True,
                        help_text="See above.",
                        related_name="+",
                        to="bd_models.ballgroup",
                        verbose_name="only these groups",
                    ),
                ),
                (
                    "only_specials",
                    models.ManyToManyField(
                        blank=True,
                        help_text="Its codes only appear when a treasure is caught with one of these. A special is only drawn at the catch, so such a prize is never in a spawn message.",
                        related_name="+",
                        to="bd_models.special",
                        verbose_name="only these specials",
                    ),
                ),
                (
                    "reward",
                    models.ForeignKey(
                        blank=True,
                        help_text="A reward bundle: named or random treasures, with a special, a frame, or a frame of a special. A bundle that lets the player pick is drawn at random here.",
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="eventpass_app.reward",
                        verbose_name="treasures",
                    ),
                ),
            ],
            options={"db_table": "redeemprize", "ordering": ("name",), "managed": True},
        ),
        migrations.CreateModel(
            name="RedeemCode",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "code",
                    models.CharField(
                        help_text="What players type. Capitals make no difference: HappyNewYear and happynewyear are the same code.",
                        max_length=32,
                        validators=[
                            django.core.validators.RegexValidator(
                                "^[A-Za-z0-9_-]+$", "Letters, digits, - and _ only, with no space."
                            )
                        ],
                    ),
                ),
                (
                    "enabled",
                    models.BooleanField(default=True, help_text="Turn this off and nobody can use it any more."),
                ),
                (
                    "max_uses",
                    models.PositiveIntegerField(
                        blank=True,
                        help_text="How many times it works, all players together, the first ones to come. Left empty, no limit.",
                        null=True,
                        validators=[django.core.validators.MinValueValidator(1)],
                        verbose_name="uses in all",
                    ),
                ),
                (
                    "uses_per_player",
                    models.PositiveIntegerField(
                        default=1,
                        help_text="How many times one player can use it.",
                        validators=[django.core.validators.MinValueValidator(1)],
                    ),
                ),
                (
                    "starts_at",
                    models.DateTimeField(
                        blank=True, help_text="It does not exist for players before this. Times are UTC.", null=True
                    ),
                ),
                (
                    "expires_at",
                    models.DateTimeField(
                        blank=True,
                        help_text="It stops working then. Left empty, it never does. Times are UTC.",
                        null=True,
                    ),
                ),
                (
                    "origin",
                    models.CharField(
                        choices=[
                            ("staff", "Written by staff"),
                            ("spawn", "Hidden in a spawn"),
                            ("catch", "Hidden in a catch"),
                        ],
                        default="staff",
                        editable=False,
                        max_length=8,
                    ),
                ),
                ("guild_id", models.BigIntegerField(blank=True, editable=False, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "prize",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, related_name="codes", to="redeem_app.prize"
                    ),
                ),
            ],
            options={"db_table": "redeemcode", "ordering": ("-created_at", "-pk"), "managed": True},
        ),
        migrations.CreateModel(
            name="Redemption",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("summary", models.TextField(blank=True, default="", help_text="What the player got.")),
                ("redeemed_at", models.DateTimeField(auto_now_add=True)),
                (
                    "code",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="redemptions",
                        to="redeem_app.redeemcode",
                    ),
                ),
                (
                    "player",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE, related_name="redemptions", to="bd_models.player"
                    ),
                ),
            ],
            options={"db_table": "redemption", "ordering": ("-redeemed_at", "-pk"), "managed": True},
        ),
        migrations.CreateModel(
            name="ShopDiscount",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "percent",
                    models.PositiveSmallIntegerField(
                        validators=[
                            django.core.validators.MinValueValidator(1),
                            django.core.validators.MaxValueValidator(100),
                        ]
                    ),
                ),
                ("items_left", models.PositiveSmallIntegerField(default=1, help_text="How many more items it covers.")),
                ("expires_at", models.DateTimeField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "player",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="shop_discounts",
                        to="bd_models.player",
                    ),
                ),
                (
                    "shop",
                    models.ForeignKey(
                        blank=True,
                        help_text="The only shop it works in. Empty for every global shop.",
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="merchant_app.globalshop",
                    ),
                ),
            ],
            options={"db_table": "redeemshopdiscount", "ordering": ("-created_at", "-pk"), "managed": True},
        ),
        migrations.AddIndex(
            model_name="redeemcode", index=models.Index(fields=["origin", "created_at"], name="redeemcode_origin_idx")
        ),
        migrations.AddConstraint(
            model_name="redeemcode",
            constraint=models.UniqueConstraint(
                django.db.models.functions.text.Lower("code"),
                name="redeemcode_code_unique",
                violation_error_message="This code already exists.",
            ),
        ),
        migrations.AddIndex(
            model_name="redemption", index=models.Index(fields=["code", "player"], name="redemption_code_player_idx")
        ),
        migrations.AddIndex(
            model_name="shopdiscount",
            index=models.Index(fields=["player", "expires_at"], name="redeemdiscount_player_idx"),
        ),
    ]
