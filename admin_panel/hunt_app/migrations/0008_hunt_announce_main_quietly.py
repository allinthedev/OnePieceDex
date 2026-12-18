"""
A new hunt announces itself on the main server only, and keeps quiet when someone finishes it.

Every spawn channel meant one notification per server a player is in, and a crew hunt announced each crew that
finished. Only the defaults change: the hunts already made keep what they were set to.
"""

from django.db import migrations, models

SCOPES = [("all", "Every spawn channel"), ("main", "The main server only"), ("none", "Nowhere, announce nothing")]


class Migration(migrations.Migration):
    dependencies = [("hunt_app", "0007_hunt_crew_share")]

    operations = [
        migrations.AlterField(
            model_name="hunt",
            name="announce_to",
            field=models.CharField(
                max_length=8,
                choices=SCOPES,
                default="main",
                help_text="Where this hunt announces itself: a poneglyph surfacing, and a crew finishing the hunt. "
                "The main server by default: every spawn channel means one notification per server a player is "
                "in. Set it to nowhere and the poneglyphs appear with no warning at all.",
            ),
        ),
        migrations.AlterField(
            model_name="hunt",
            name="announce_completion",
            field=models.BooleanField(
                default=False,
                help_text="Announce it when someone finishes this hunt, wherever the setting above sends it. On a "
                "crew hunt that is one announcement per crew; on an individual one it is one per player, so turn "
                "it off if that would be too much noise.",
            ),
        ),
    ]
