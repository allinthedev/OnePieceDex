"""
A crew can name the treasure that is its ship.

`Crew.ship` points at a treasure, the Thousand Sunny for the Straw Hats. It is what a player's year in
review sails on, and nothing else reads it yet. The link is optional: a crew without one is drawn on a
default ship. Deleting the treasure empties the link rather than taking the crew with it.

On an existing database: the column is added empty, then filled for the crews listed below, each found by
its name and its ship found by its name too, never by id, since ids differ from one database to the next.
A crew or a treasure that is not found, or that was renamed, is skipped without a word: the ship can be
picked by hand on the crew's page. A crew that already has a ship is left alone, so running this again
changes nothing. Going back drops the column and the links with it.
"""

import django.db.models.deletion
from django.db import migrations, models

# crew name -> name of the treasure that is its ship. Crews with no ship of their own (Beast Pirates,
# World government, Giant Pirates) are left out.
SHIPS = {
    "Strawhats": "Thousand Sunny",
    "Heart Pirates": "Polar Tang",
    "Redhair Pirates": "Red Force",
    "Kidd's Pirates": "Victoria Punk",
    "Whitebeard's Pirates": "Moby Dick",
    "Rocks Pirates": "Rocks' Fury",
    "SWORD": "Garp's Battleship",
    "Big Mom's Pirates": "Queen Mama Chanter",
    "Blackbeard's Pirates": "Saber of Xebec",
    "Cross Guild": "Big Top Blaster",
    "Roger Pirates": "Oro Jackson",
}


def fill_ships(apps, schema_editor):
    Crew = apps.get_model("crew_app", "Crew")
    Ball = apps.get_model("bd_models", "Ball")
    for crew_name, ship_name in SHIPS.items():
        crew = Crew.objects.filter(name__iexact=crew_name, ship__isnull=True).first()
        ship = Ball.objects.filter(country__iexact=ship_name).order_by("pk").first()
        if crew is None or ship is None:
            continue
        crew.ship = ship
        crew.save(update_fields=["ship"])


class Migration(migrations.Migration):
    dependencies = [
        ("bd_models", "0027_capacity_logic_help_text"),
        ("crew_app", "0017_hungry_games_sources"),
    ]

    operations = [
        migrations.AddField(
            model_name="crew",
            name="ship",
            field=models.ForeignKey(
                blank=True,
                help_text=(
                    "The treasure that is this crew's ship, e.g. the Thousand Sunny for the Straw Hats. Shown "
                    "where the crew is pictured sailing, like a player's year in review. Left empty, the crew "
                    "has no ship of its own and a default one is drawn."
                ),
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to="bd_models.ball",
            ),
        ),
        migrations.RunPython(fill_ships, migrations.RunPython.noop),
    ]
