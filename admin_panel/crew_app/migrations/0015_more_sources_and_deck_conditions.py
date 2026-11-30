"""
A war can count eleven more deeds, and a rule on a battle can ask something of the deck it was fought with.

The new deeds are events the bus already carried and no war could price: an advent door opened, the calendar
finished, the three steps of the Secret Santa (signing up, wrapping, opening), a listing sold at the Hotel, an
augment, a purchase in an event pass's own shop, a vote, an achievement unlocked, and a battle won with berries
at stake, which is scored on top of the win itself the way a special catch is scored on top of the catch. They
are only choices of the `source` column: nothing scores until a war is given a rule for one of them.

A rule gains three columns, read on the battle deeds only: `deck_group` (every character of the deck belongs
to this group), `deck_min_rarity` and `deck_max_rarity` (every character's rarity is at or above, at or below
the figure; a lower figure is a rarer treasure). Together with the treasure a rule could already name, which on
a battle is a character that has to be in the deck, they let a war pay "a win with Nami" or "a win with a team
of Marines" more than a plain win.

The constraint allowing one rule per thing named is rebuilt to take the three columns into account, or a war
could not hold "a win with Marines" next to "a win with Straw Hats". The new one is looser than the old one in
every case, so no row already in the table can fail it.

On an existing database: every rule keeps its meaning. The three columns are empty on all of them, and a rule
asking nothing of the deck matches exactly what it matched before. The help text of two columns changes, which
touches nothing stored. Going back drops the columns and restores the old constraint, which fails if two rules
that differ only by a deck condition were created in the meantime: delete those first.
"""

import django.db.models.deletion
from django.db import migrations, models

# frozen: the deeds a war could count when these were added
CHOICES = [
    ("battle_played", "Took part in a battle"),
    ("battle_win", "Won a battle"),
    ("battle_wager_win", "Won a battle with berries at stake"),
    ("boss_played", "Took part in a boss fight"),
    ("boss_win", "Won a boss fight"),
    ("royale_played", "Played a Royale match"),
    ("royale_win", "Won a Royale match"),
    ("royale_kill", "Killed someone in a Royale match"),
    ("royale_chest", "Opened a chest in a Royale match"),
    ("royale_bounty", "Claimed a bounty in a Royale match"),
    ("royale_war_played", "Played a crew war raid"),
    ("royale_war_win", "Won a crew war raid"),
    ("royale_war_kill", "Killed someone in a crew war raid"),
    ("royale_war_chest", "Opened a chest in a crew war raid"),
    ("royale_war_bounty", "Claimed a bounty in a crew war raid"),
    ("bounty_claimed", "Caught a wanted treasure"),
    ("poneglyph_claimed", "Claimed a poneglyph"),
    ("hunt_completed", "Finished a poneglyph hunt"),
    ("catch", "Caught a treasure"),
    ("catch_special", "Caught a special treasure"),
    ("craft", "Claimed a collector card"),
    ("trade", "Completed a trade"),
    ("gift", "Gave a treasure away"),
    ("friend", "Made a friend"),
    ("auction_create", "Listed a treasure at the Hotel"),
    ("auction_bid", "Placed a bid"),
    ("auction_won", "Won a listing"),
    ("auction_sold", "Sold a listing"),
    ("sell", "Sold a treasure to Buggy"),
    ("shop_buy", "Bought a treasure from Buggy's shop"),
    ("pack_buy", "Bought a pack"),
    ("merchant_buy", "Bought from the merchant"),
    ("event_shop_buy", "Bought from an event shop"),
    ("augment", "Augmented a treasure"),
    ("advent_open", "Opened an advent door"),
    ("advent_complete", "Finished the advent calendar"),
    ("santa_join", "Signed up for the Secret Santa"),
    ("santa_gift", "Wrapped a Secret Santa parcel"),
    ("santa_open", "Opened a Secret Santa parcel"),
    ("daily_berries", "Claimed the daily berries"),
    ("daily_pack", "Claimed the daily pack"),
    ("weekly_pack", "Claimed the weekly pack"),
    ("played", "Played at all that day"),
    ("vote", "Voted for the bot"),
    ("achievement_unlock", "Unlocked an achievement"),
    ("manual", "Awarded by an admin"),
    ("sleigh_gift", "Put a treasure in the sleigh"),
]

OLD_TARGET = ("war", "source", "ball", "special", "collector", "tier_level")
NEW_TARGET = OLD_TARGET + ("deck_group", "deck_min_rarity", "deck_max_rarity")


class Migration(migrations.Migration):
    dependencies = [("crew_app", "0014_crew_size_and_war_reset"), ("bd_models", "0026_credits_colour")]

    operations = [
        migrations.AlterField(
            model_name="crewwarrule", name="source", field=models.CharField(choices=CHOICES, max_length=32)
        ),
        migrations.AlterField(
            model_name="crewwarentry", name="source", field=models.CharField(choices=CHOICES, max_length=32)
        ),
        migrations.AlterField(
            model_name="crewwarrule",
            name="minimum_value",
            field=models.PositiveIntegerField(
                default=0,
                help_text=(
                    "Only count the deed when the berries it moves reach this. It is what stops a crew farming "
                    "a sale or a listing worth one berry, over and over. 0 counts every one, and deeds that "
                    "move no berries ignore it. On a battle the berries are the wager each player staked: 5000 "
                    "on 'Won a battle with berries at stake' only pays for a win with at least 5,000 on the "
                    "table."
                ),
            ),
        ),
        migrations.AlterField(
            model_name="crewwarrule",
            name="ball",
            field=models.ForeignKey(
                blank=True,
                help_text=(
                    "Only this treasure counts, so a war can pay 50 for catching Luffy and 1 for catching "
                    "anything. Leave empty for any treasure. On a battle it is a character that has to be in "
                    "the player's deck: 'Won a battle' with Nami here pays for a win with Nami in the team."
                ),
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="+",
                to="bd_models.ball",
            ),
        ),
        migrations.AddField(
            model_name="crewwarrule",
            name="deck_group",
            field=models.ForeignKey(
                blank=True,
                help_text=(
                    "Battles only: every character of the player's deck has to belong to this group. 'Won a "
                    "battle' with Marines here pays for a win with a team of Marines and nothing else."
                ),
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="+",
                to="bd_models.ballgroup",
                verbose_name="whole team from this group",
            ),
        ),
        migrations.AddField(
            model_name="crewwarrule",
            name="deck_min_rarity",
            field=models.FloatField(
                blank=True,
                help_text=(
                    "Battles only: every character of the deck has to have a rarity value at or above this. A "
                    "LOWER value is a RARER treasure, so this keeps the rare cards out: 20 pays for a team "
                    "with nothing rarer than T20."
                ),
                null=True,
                verbose_name="whole team at this rarity or above",
            ),
        ),
        migrations.AddField(
            model_name="crewwarrule",
            name="deck_max_rarity",
            field=models.FloatField(
                blank=True,
                help_text=(
                    "Battles only: every character of the deck has to have a rarity value at or below this. A "
                    "LOWER value is a RARER treasure, so this asks for rare cards only: 20 pays for a team of "
                    "T20 or rarer."
                ),
                null=True,
                verbose_name="whole team at this rarity or below",
            ),
        ),
        migrations.RemoveConstraint(model_name="crewwarrule", name="crewwarrule_one_per_target"),
        migrations.AddConstraint(
            model_name="crewwarrule",
            constraint=models.UniqueConstraint(
                fields=NEW_TARGET, name="crewwarrule_one_per_target", nulls_distinct=False
            ),
        ),
    ]
