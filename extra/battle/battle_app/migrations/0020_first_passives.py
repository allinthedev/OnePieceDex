"""
The first two passives, as lines of the new table: the Phoenix gives back 10% of the damage its holder takes,
20% to Marco, and the Yami Yami has one chance in four, with each hit that lands, to shut off the opponent's
devil fruit for 2 of its turns.

Treasures are found by their name in the dex; a line whose treasure does not exist is not written. From there
on the figures belong to the panel (Equip passives).

What the two fruits do to the damage taken is left as it is: the lines of `battleequipresistance` that halve
the damage of weapons for the Phoenix, and raise the damage of everything for the Yami Yami, are not touched.
"""

from django.db import migrations

PHOENIX = "Tori Tori:Phoenix"
YAMI = "Yami Yami no Mi (Dark Dark)"
LINES = (
    (PHOENIX, None, "recover", 10, "Phoenix flames close a part of every wound"),
    (PHOENIX, "Marco", "recover", 20, "His own fruit: twice what anybody else gets out of it"),
    (YAMI, None, "suppress", 25, "Darkness cancels the power of whoever it touches; its price is to feel more pain"),
)


def write(apps, schema_editor):
    Ball = apps.get_model("bd_models", "Ball")
    EquipPassive = apps.get_model("battle_app", "EquipPassive")
    names = {name for line in LINES for name in line[:2] if name}
    balls = {ball.country: ball for ball in Ball.objects.filter(country__in=names).only("pk", "country")}
    for item, character, effect, percent, note in LINES:
        if item not in balls or (character and character not in balls):
            continue
        EquipPassive.objects.get_or_create(
            item=balls[item],
            character=balls[character] if character else None,
            effect=effect,
            defaults={"percent": percent, "turns": 2, "slots": "fruit", "note": note},
        )


class Migration(migrations.Migration):
    dependencies = [("battle_app", "0019_season_rewards_and_passives")]

    operations = [migrations.RunPython(write, migrations.RunPython.noop)]
