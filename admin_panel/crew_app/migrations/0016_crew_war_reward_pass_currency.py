"""
A rung of a crew war can pay the currency of an event pass, next to its berries and its cards.

A rung gains two columns: `tokens`, how much of the currency it pays, and `event_pass`, the pass whose wallet
the amount goes into. The pass is named on the rung rather than on the war, the way a shop item names the pass
its price comes out of: nothing else ties a war to a pass. The foreign key protects the pass, so a pass a rung
still pays in cannot be deleted from under it; clear the rung first.

A check constraint refuses an amount with no pass. The panel says so with a sentence before it gets that far;
the constraint is there for the scripts that write a ladder without going through the panel, so that the
payout never meets an amount it has no wallet for.

On an existing database: nothing changes. Every rung already there gets 0 and no pass, which is a rung that
pays no currency and behaves exactly as before, and which satisfies the constraint. Nothing is paid, moved or
recomputed, and the rungs already handed out stay handed out. Going back drops the constraint and the two
columns: the amounts written on the rungs are lost, the currency already credited to the wallets is not,
since it lives in the tables of the pass.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("crew_app", "0015_more_sources_and_deck_conditions"),
        ("eventpass_app", "0019_battle_quest_conditions"),
    ]

    operations = [
        migrations.AddField(
            model_name="crewwarreward",
            name="tokens",
            field=models.PositiveBigIntegerField(
                default=0,
                help_text=(
                    "How much of an event pass's own currency this rung pays, like Snowflakes. 0 for none. It "
                    "lands in each player's wallet for the pass named next to it, the same way the berries "
                    "land on each player."
                ),
                verbose_name="pass currency",
            ),
        ),
        migrations.AddField(
            model_name="crewwarreward",
            name="event_pass",
            field=models.ForeignKey(
                blank=True,
                help_text=(
                    "The pass whose currency is paid. Needed as soon as there is an amount, and it has to be a "
                    "pass that named a currency. The amount is credited when the war is paid out, even if the "
                    "pass is over or archived by then — but its shop closes when its claims do, so end the war "
                    "and pay it out before that date or the players are handed something they can no longer "
                    "spend."
                ),
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="eventpass_app.eventpass",
                verbose_name="pass of that currency",
            ),
        ),
        migrations.AddConstraint(
            model_name="crewwarreward",
            constraint=models.CheckConstraint(
                condition=models.Q(("tokens", 0), ("event_pass__isnull", False), _connector="OR"),
                name="crewwarreward_tokens_need_a_pass",
            ),
        ),
    ]
