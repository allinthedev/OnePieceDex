"""
A role of the /daily bonus can pay in the currency of the running event pass too.

One column on `dailybonusrole`, 0 on every existing row: nothing changes for the roles already set up until
a figure is typed in the panel. The berry amount only gets a new help text, since it may now be 0.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("currency_app", "0020_berrytransaction_event_shop")]

    operations = [
        migrations.AddField(
            model_name="dailybonusrole",
            name="pass_currency_amount",
            field=models.PositiveIntegerField(
                default=0,
                verbose_name="Pass currency bonus",
                help_text="Added to every /daily claim in the currency of each event pass running at that moment "
                "(Snowflakes during Christmas), on top of what the pass itself pays daily. Nothing is paid while no "
                "pass is running. 0 for none.",
            ),
        ),
        migrations.AlterField(
            model_name="dailybonusrole",
            name="bonus_amount",
            field=models.PositiveIntegerField(
                default=500, help_text="Berries added to every /daily claim. 0 for a role that only pays pass currency."
            ),
        ),
    ]
