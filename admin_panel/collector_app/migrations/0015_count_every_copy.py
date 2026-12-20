"""
Adds "count every copy" to the tier levels, off everywhere.

Tier 1 and Tier 2 only look at how many copies of a treasure a player owns, they use none up. Yet a copy wearing
the special of another collector card never counted toward them, so a player holding 14 Luffy of which one was
their Tier 2 card was told they had 13. A tier ticked "count every copy" counts them all, whatever they wear,
less the card its own recipe gives, and can never use a treasure up.

Nothing is ticked here: which tiers count this way is the owner's call, made in the admin panel on the tier
itself. Until then every recipe counts exactly as it did.
"""

from django.db import migrations, models

COUNT_EVERY_COPY_HELP = (
    "Count every copy the player owns of a required treasure, whatever it wears: any special, any frame, and the "
    "collector cards of other recipes. Only the card this very recipe gives is left out, so that it cannot be "
    "what keeps itself. A requirement that names a special or a frame still counts only that. Nothing can be "
    "used up by a tier counted this way: untick 'delete balls' on its requirements first."
)


class Migration(migrations.Migration):
    dependencies = [("collector_app", "0014_repeatable_tiers")]

    operations = [
        migrations.AddField(
            model_name="collectortierlevel",
            name="count_every_copy",
            field=models.BooleanField(default=False, help_text=COUNT_EVERY_COPY_HELP),
        )
    ]
