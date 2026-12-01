"""
A war can count the Hungry Games: having played one, having won one, and each kill in one.

The Hungry Games are the tribute simulator run by the bot of Grand Line Royale. They report the end of a game
through the door the Royale matches already use, under a mode of their own, and that mode raises three deeds a
war had no name for. A simulator and not a fight, so they are priced apart from a Royale match: a war that pays
ten points for a Royale kill does not have to pay ten for a kill the dice gave.

They are only choices of the `source` column: nothing scores until a war is given a rule for one of them.

On an existing database: nothing stored changes. Going back restores the shorter list, which touches no row
either; lines already scored under the three deeds keep their source and read as its raw value in the panel.
"""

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
    ("hungry_played", "Played a Hungry Games"),
    ("hungry_win", "Won a Hungry Games"),
    ("hungry_kill", "Killed someone in a Hungry Games"),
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


class Migration(migrations.Migration):
    dependencies = [("crew_app", "0016_crew_war_reward_pass_currency")]

    operations = [
        migrations.AlterField(
            model_name="crewwarrule", name="source", field=models.CharField(choices=CHOICES, max_length=32)
        ),
        migrations.AlterField(
            model_name="crewwarentry", name="source", field=models.CharField(choices=CHOICES, max_length=32)
        ),
    ]
