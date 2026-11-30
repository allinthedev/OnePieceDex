"""
The pass wallet's ledger can say that currency came from a crew war.

A rung of a crew war can pay a pass's currency (crew_app 0016), and writes its ledger line under the reason
`crew_war`. This names that reason, so the panel shows "Crew war reward" and can filter on it. Only the list
of choices changes: no column is altered and no row is touched.
"""

from django.db import migrations, models

REASONS = [
    ("pass", "Pass reward"),
    ("daily", "Daily claim"),
    ("shop", "Spent in the shop"),
    ("crew_gift", "Given to a crew"),
    ("crew_spend", "Spent out of the crew pot"),
    ("gift_sent", "Given to a player"),
    ("gift_received", "Received from a player"),
    ("admin", "Set by an admin"),
    ("refund", "Refunded"),
    ("crew_war", "Crew war reward"),
]


class Migration(migrations.Migration):
    dependencies = [("eventpass_app", "0019_battle_quest_conditions")]

    operations = [
        migrations.AlterField(
            model_name="passwalletentry",
            name="reason",
            field=models.CharField(choices=REASONS, default="admin", max_length=16),
        )
    ]
