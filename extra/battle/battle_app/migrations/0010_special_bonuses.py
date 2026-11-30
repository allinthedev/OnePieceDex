"""
The battle bonus of a special moves out of the settings and into a table of its own, one row per special.

Until now three columns of `battlesettings` held a flat bonus each (`haki_special_bonus`,
`shiny_special_bonus`, `mythical_special_bonus`), and the bot matched them to a special by its emoji (⚡, ✨,
🔮). Giving a bonus to any other special meant changing the code. The new `battlespecialbonus` table holds
one row per special with the bonus its cards get, and is edited in the panel.

What happens to an existing database:

- every special whose emoji is exactly one of the three gets a row carrying the figure its column held, so
  a battle is worth what it was worth the minute before. When the settings row was never created the
  figures are the defaults the bot would have created it with (500, 1000, 1500). A column left at 0 makes
  no row, a special without a row being worth nothing anyway;
- a special that had no bonus gets no row, and so still has none;
- the three columns are then dropped.

Reversing puts the three columns back and fills them from the rows (0 when the special of an emoji has no
row any more, which is what no row means). Rows entered since for other specials are lost with the table.
"""

import django.db.models.deletion
from django.db import migrations, models

# the emoji the bot matched each column by, exactly as `battle_ext.cog.SPECIAL_BONUS_SETTING` had them
COLUMNS = {
    "⚡": ("haki_special_bonus", 500),
    "✨": ("shiny_special_bonus", 1000),
    "🔮": ("mythical_special_bonus", 1500),
}


def carry_over(apps, schema_editor):
    BattleSettings = apps.get_model("battle_app", "BattleSettings")
    BattleSpecialBonus = apps.get_model("battle_app", "BattleSpecialBonus")
    Special = apps.get_model("bd_models", "Special")
    battle_settings = BattleSettings.objects.filter(pk=1).first()
    for emoji, (column, default) in COLUMNS.items():
        bonus = getattr(battle_settings, column) if battle_settings is not None else default
        if not bonus:
            continue
        for special in Special.objects.filter(emoji=emoji):
            BattleSpecialBonus.objects.create(
                special=special, bonus=bonus, note=f"Carried over from the battle settings ({column})."
            )


def put_back(apps, schema_editor):
    BattleSettings = apps.get_model("battle_app", "BattleSettings")
    BattleSpecialBonus = apps.get_model("battle_app", "BattleSpecialBonus")
    battle_settings = BattleSettings.objects.filter(pk=1).first()
    if battle_settings is None:
        return
    for emoji, (column, _) in COLUMNS.items():
        bonuses = BattleSpecialBonus.objects.filter(special__emoji=emoji).values_list("bonus", flat=True)
        setattr(battle_settings, column, max(bonuses, default=0))
    battle_settings.save(update_fields=[column for column, _ in COLUMNS.values()])


class Migration(migrations.Migration):
    dependencies = [("battle_app", "0009_presets"), ("bd_models", "0019_guildconfig_tips_enabled")]

    operations = [
        migrations.CreateModel(
            name="BattleSpecialBonus",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "bonus",
                    models.PositiveIntegerField(
                        default=500,
                        help_text=(
                            "Added to the attack AND to the health of every character card of this special, "
                            "before the health multiplier of the battle settings. Example: 1000 on Shiny turns "
                            "a 300 ATK / 300 HP character into 1300 ATK / 1300 HP, and with a health "
                            "multiplier of 3 it enters a battle with 3900 HP. A weapon or a devil fruit gets "
                            "nothing for its own special."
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
                    "special",
                    models.OneToOneField(
                        help_text="The special whose cards get the bonus. One line per special.",
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="battle_bonus",
                        to="bd_models.special",
                    ),
                ),
            ],
            options={
                "verbose_name": "special bonus",
                "verbose_name_plural": "special bonuses",
                "db_table": "battlespecialbonus",
                "managed": True,
            },
        ),
        # the rows are written before the columns go, and nothing below touches the new table again: its
        # foreign key is checked at the end of the transaction, and PostgreSQL refuses to alter a table that
        # still has such a check waiting
        migrations.RunPython(carry_over, put_back),
        migrations.RemoveField(model_name="battlesettings", name="haki_special_bonus"),
        migrations.RemoveField(model_name="battlesettings", name="shiny_special_bonus"),
        migrations.RemoveField(model_name="battlesettings", name="mythical_special_bonus"),
    ]
