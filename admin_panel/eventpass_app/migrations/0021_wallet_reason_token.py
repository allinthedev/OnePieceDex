"""
The pass wallet's ledger can say that currency came from converting tokens.

`/merchant convert_token` can turn the tokens wearing an event's special into the currency of its pass
(merchant_app 0011), and writes its ledger line under the reason `token`. This names that reason, so the panel
shows "Converted tokens" and can filter on it. Only the list of choices changes: no column is altered and no
row is touched.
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
    ("token", "Converted tokens"),
]


class Migration(migrations.Migration):
    dependencies = [("eventpass_app", "0020_wallet_reason_crew_war")]

    operations = [
        migrations.AlterField(
            model_name="passwalletentry",
            name="reason",
            field=models.CharField(choices=REASONS, default="admin", max_length=16),
        )
    ]
