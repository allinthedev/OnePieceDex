"""
Crews get a size limit, and a war can empty them all when it opens.

`crewsettings` is one row holding what is true of every crew at once: for now, the most members a crew can
hold. 0, the default, means no limit, so nothing changes on the day this is deployed. The row is created here
so that the panel has something to open.

A war gains a tick, "empty the crews when this war starts", on by default, and the date at which it did so.
The bot empties the crews for every war that is inside its dates, has the tick and has no date yet, and it
does so once. Left at that, the wars already in the table would qualify the moment the new code starts: a war
that is running today would take everyone out of their crew in the middle of it, and a finished one would do
the same the day somebody extends it. So every war that has already started when this runs, which is any war
whose start is behind us or that has no start at all, switched on or not, gets the tick taken off and the date
set to now. Either of the two would be enough to keep it quiet; both are written so that ticking the box on
such a war later does nothing either, and so that the row does not claim a reset that never took place. A war
whose start is still ahead keeps the tick and will empty the crews when it opens.

`crewrolepending` is the list of players whose crew role on the main server has yet to be put right after a
reset. It is filled in the transaction that removes the memberships, since nothing else says afterwards who
was wearing a role, and it empties itself as the bot works through it.

Going back removes the columns and the tables; the wars marked here simply lose the mark with them.
"""

from django.db import migrations, models
from django.db.models import Q
from django.utils import timezone


def mark_started_wars(apps, schema_editor):
    CrewWar = apps.get_model("crew_app", "CrewWar")
    now = timezone.now()
    CrewWar.objects.filter(Q(starts_at__isnull=True) | Q(starts_at__lte=now)).update(
        reset_crews=False, crews_reset_at=now
    )


def create_settings(apps, schema_editor):
    apps.get_model("crew_app", "CrewSettings").objects.get_or_create(pk=1)


class Migration(migrations.Migration):
    dependencies = [("crew_app", "0013_crew_role")]

    operations = [
        migrations.CreateModel(
            name="CrewSettings",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "max_members",
                    models.PositiveIntegerField(
                        default=0,
                        help_text=(
                            "How many players one crew can hold, the same for every crew. 0 means no limit. A "
                            "player picking a crew that already holds this many is told it is full. Lowering it "
                            "under the size of a crew removes nobody: that crew simply takes no one until it is "
                            "back under the figure. Raising it counts at once, with nothing to restart."
                        ),
                        verbose_name="Most members in a crew",
                    ),
                ),
            ],
            options={
                "verbose_name": "crew settings",
                "verbose_name_plural": "crew settings",
                "db_table": "crewsettings",
                "managed": True,
            },
        ),
        migrations.CreateModel(
            name="CrewRolePending",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("discord_id", models.BigIntegerField(unique=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"db_table": "crewrolepending", "ordering": ("pk",), "managed": True},
        ),
        migrations.AddField(
            model_name="crewwar",
            name="reset_crews",
            field=models.BooleanField(
                default=True,
                help_text=(
                    "Everybody is taken out of their crew the moment this war opens, so that every player picks "
                    "again, under the limit of the crew settings. It happens once, within a couple of minutes of "
                    "the start, and nothing scores for this war before it has. A war saved with a start already "
                    "behind it, or with none, opens at once. Points of earlier wars are kept. Hand the rewards of "
                    "the previous war out first: its crew rungs go to the players flying the flag when they are "
                    "paid, and after this nobody flies one."
                ),
                verbose_name="Empty the crews when this war starts",
            ),
        ),
        migrations.AddField(
            model_name="crewwar",
            name="crews_reset_at",
            field=models.DateTimeField(
                blank=True,
                help_text=(
                    "When this war emptied the crews. Written by the bot, once, and never done again while a date "
                    "stands here. Wars that had already started when this option arrived carry the date it "
                    "arrived and emptied nothing."
                ),
                null=True,
                verbose_name="Crews emptied at",
            ),
        ),
        migrations.RunPython(mark_started_wars, migrations.RunPython.noop),
        migrations.RunPython(create_settings, migrations.RunPython.noop),
    ]
