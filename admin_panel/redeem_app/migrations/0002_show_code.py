import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("redeem_app", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="redeemcode",
            name="show_catch_chance",
            field=models.FloatField(
                default=0,
                help_text="Chance, in percent, that a catch message shows this very code. 0 for never.",
                validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)],
            ),
        ),
        migrations.AddField(
            model_name="redeemcode",
            name="show_spawn_chance",
            field=models.FloatField(
                default=0,
                help_text="Chance, in percent, that a natural spawn shows this very code. 0 for never.",
                validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)],
            ),
        ),
    ]
