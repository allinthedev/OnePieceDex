"""
Tokens wearing an event's special can be converted into the currency of its pass.

`/merchant convert_token` only ever took plain tokens and paid berries. A token caught wearing a special, the
Christmas ones for instance, could not be converted at all. The merchant settings gain four columns saying
what marks an event token (a special, a frame of the token treasure, or both), which pass pays for it, and how
much of that pass's currency one token is worth: the Christmas frame, the Christmas 2026 pass and 150 make one
token wearing that frame worth 150 snowflakes.

The frame is kept as its id, the one a card carries in `extra_data` since frames have ids.

On an existing database: the four columns are added empty (no special, no frame, no pass, a rate of 0), which
is "off". Nothing changes for anybody until an admin fills them, and plain tokens convert into berries exactly
as before whatever they hold. Going back drops the four columns.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("merchant_app", "0010_random_pack"),
        ("eventpass_app", "0021_wallet_reason_token"),
    ]

    operations = [
        migrations.AddField(
            model_name="merchantsettings",
            name="event_token_special",
            field=models.ForeignKey(
                blank=True,
                help_text=(
                    "Tokens wearing this special are not worth berries: /merchant convert_token turns them into "
                    "the currency of the event pass below. Leave empty to ask for no special; plain tokens are "
                    "not affected."
                ),
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to="bd_models.special",
                verbose_name="Event tokens: special",
            ),
        ),
        migrations.AddField(
            model_name="merchantsettings",
            name="event_token_frame",
            field=models.CharField(
                blank=True,
                default="",
                help_text=(
                    "Only the tokens wearing this frame of the token treasure. Leave empty to ask for no frame. "
                    "With a special and a frame both set, a token has to wear both. The cards that got a frame "
                    "before frames had an id are only found once `merge_frames --apply` has linked them."
                ),
                max_length=32,
                verbose_name="Event tokens: frame",
            ),
        ),
        migrations.AddField(
            model_name="merchantsettings",
            name="event_token_pass",
            field=models.ForeignKey(
                blank=True,
                help_text="The pass whose currency a token wearing the special above is turned into.",
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to="eventpass_app.eventpass",
                verbose_name="Event tokens: pass",
            ),
        ),
        migrations.AddField(
            model_name="merchantsettings",
            name="event_token_rate",
            field=models.PositiveIntegerField(
                default=0,
                help_text=(
                    "How much of that currency one such token gives. Example: 150 gives 150 snowflakes a token. "
                    "0 switches this off."
                ),
                verbose_name="Event tokens: rate",
            ),
        ),
    ]
