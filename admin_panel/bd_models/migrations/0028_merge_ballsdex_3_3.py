from django.db import migrations


class Migration(migrations.Migration):
    """
    Joins the migrations of BallsDex 3.3 (variants, renderers and group icons) with the ones of this dex, which
    both start from 0019.
    """

    dependencies = [
        ("bd_models", "0021_ballgroup_icon_ballgroup_priority"),
        ("bd_models", "0027_capacity_logic_help_text"),
    ]

    operations = []
