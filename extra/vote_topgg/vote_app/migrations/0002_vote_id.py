"""
Keeps the id Top.gg gives each vote, unique, so a webhook sent twice for one vote is rewarded once.

The votes already recorded have none and stay as they are: several empty ids do not clash.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("vote_app", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="voterecord",
            name="vote_id",
            field=models.BigIntegerField(
                blank=True,
                editable=False,
                help_text="The id Top.gg gave the vote. Empty for the votes recorded before it was kept.",
                null=True,
                unique=True,
            ),
        )
    ]
