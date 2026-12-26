from django.db import migrations


class Migration(migrations.Migration):
    """
    Joins the slash command name checks of BallsDex 3.3 with the migrations of this dex, which both start from 0008.
    """

    dependencies = [
        ("settings", "0009_alter_settings_balls_slash_name_and_more"),
        ("settings", "0014_contributor_community"),
    ]

    operations = []
