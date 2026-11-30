"""
Battle quests can ask how a battle was won, and two new quest types count opponents and Capacities.

Until now a battle quest could only ask for a number of battles and cap the treasures lost. The battle events
now say which deck the player fought with, who they faced, what was staked, what they used during the fight
and which season it was fought in, and a quest can ask about each of them:

- eight new columns on a quest: `min_deck_size` and `max_deck_size` (how many characters the deck held),
  `rarer_opponent` (the opponent's deck was rarer on average), `max_heals` and `max_items` (0 asks for a fight
  without healing, without an item of the battle shop), `in_season`, `season_id` and `season_boosted` (a battle
  season, one season in particular, a deck that season's modifiers touch). `season_id` is a plain number and
  not a foreign key: the battle package is optional, and a pass must load without it;
- four existing columns are read by the battle quests too, which changes their help text and nothing else:
  `ball` is a character that has to be in the deck, `group`, `min_rarity` and `max_rarity` hold for every
  character of it, and `min_currency` is the wager;
- two new choices of `type`: `battle_opponents` (different players beaten, each counted once) and
  `battle_capacity` (Capacities used, added up over the battles played).

On an existing database: only new columns, all of them empty or false, and new choices. No quest already
stored changes meaning: none of the battle quests written before could carry any of these settings, the
loader and the panel both refusing a setting a type does not use, so they keep counting every battle exactly
as they did. Going back drops the eight columns; quests of the two new types would then be of a type the
code no longer knows and simply stop progressing.
"""

import django.db.models.deletion
from django.db import migrations, models

# frozen: the quest types as they stand with this migration
TYPES = [
    ("catch", "Catch treasures"),
    ("obtain", "Obtain treasures (catch, trade, pack, craft...)"),
    ("command", "Use a command"),
    ("trade", "Complete trades"),
    ("trade_treasures", "Exchange treasures in trades"),
    ("give_treasures", "Give treasures to players"),
    ("friend", "Add friends"),
    ("battle_win", "Win battles"),
    ("give_currency", "Give berries to players"),
    ("receive_currency", "Receive berries from players"),
    ("catch_currency", "Earn berries by catching treasures"),
    ("spend_currency", "Spend berries"),
    ("craft", "Craft (claim a collector card)"),
    ("pack_buy", "Buy packs"),
    ("merchant_buy", "Buy from the merchant"),
    ("shop_buy", "Buy from Buggy's shop"),
    ("sell", "Sell treasures to Buggy"),
    ("auction_create", "List treasures on the auction house"),
    ("auction_bid", "Place bids on the auction house"),
    ("auction_won", "Win auctions"),
    ("currency_streak", "Reach a daily berry streak"),
    ("pack_streak", "Reach a daily pack streak"),
    ("own_treasures", "Own treasures (how many you have, not what you do)"),
    ("own_favorites", "Own favorite treasures"),
    ("own_currency", "Hold berries"),
    ("complete_group", "Complete a group"),
    ("completion", "Reach a completion percentage"),
    ("playtime", "Play for a length of time"),
    ("leaderboard_rank", "Reach a place on the berry leaderboard"),
    ("favorite", "Set favorite treasures"),
    ("activity", "Play at all (any command)"),
    ("pack_weekly", "Claim the weekly pack"),
    ("auction_sold", "Sell treasures on the auction house"),
    ("trade_partners", "Trade with different players"),
    ("give_partners", "Give to different players"),
    ("battle_played", "Take part in battles"),
    ("boss_played", "Fight a boss"),
    ("boss_win", "Win a boss fight"),
    ("royale_played", "Play Grand Line Royale matches"),
    ("royale_win", "Win Grand Line Royale matches"),
    ("royale_kill", "Kill in Grand Line Royale"),
    ("royale_chest", "Open chests in Grand Line Royale"),
    ("royale_bounty", "Claim bounties in Grand Line Royale"),
    ("advent_open", "Open advent calendar doors"),
    ("advent_complete", "Finish the advent calendar"),
    ("santa_join", "Join the Secret Santa"),
    ("santa_wish", "Write a Secret Santa wishlist"),
    ("santa_gift", "Wrap a Secret Santa parcel"),
    ("santa_open", "Open a Secret Santa parcel"),
    ("sleigh_give", "Put treasures in the sleigh"),
    ("sleigh_full", "Fill the sleigh (with everyone else)"),
    ("crew_join", "Join a crew"),
    ("in_crew", "Be in a crew"),
    ("crew_points", "Score war points for a crew"),
    ("crew_rank", "Reach a place in the war ranking"),
    ("crew_war_win", "Win a crew war"),
    ("hunt_stone", "Claim poneglyphs"),
    ("hunt_complete", "Finish a hunt"),
    ("bounty_claim", "Take a wanted poster"),
    ("achievement_unlock", "Unlock achievements"),
    ("event_shop_buy", "Buy from an event pass's shop"),
    ("augment", "Augment treasures"),
    ("collectible_buy", "Buy collectibles"),
    ("vote", "Vote for the bot"),
    ("battle_opponents", "Win battles against different players"),
    ("battle_capacity", "Use Capacities in battles"),
]


class Migration(migrations.Migration):
    dependencies = [
        ("eventpass_app", "0018_quest_chains_crew_quests_drawn_targets"),
        ("bd_models", "0026_credits_colour"),
    ]

    operations = [
        migrations.AlterField(
            model_name="quest",
            name="type",
            field=models.CharField(
                choices=TYPES,
                help_text="What the player has to do. It decides which of the filters below are used.",
                max_length=24,
            ),
        ),
        migrations.AlterField(
            model_name="quest",
            name="ball",
            field=models.ForeignKey(
                blank=True,
                help_text=(
                    "Only count this treasure. Leave empty for any. On a battle quest it is a character that "
                    "has to be in the player's deck: Nami here asks for a battle fought with Nami in the team."
                ),
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to="bd_models.ball",
            ),
        ),
        migrations.AlterField(
            model_name="quest",
            name="group",
            field=models.ForeignKey(
                blank=True,
                help_text=(
                    "Only count treasures of this group. Leave empty for any. On a battle quest EVERY "
                    "character of the player's deck has to belong to it: Marines here asks for a team of "
                    "Marines and nothing else."
                ),
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to="bd_models.ballgroup",
            ),
        ),
        migrations.AlterField(
            model_name="quest",
            name="min_rarity",
            field=models.FloatField(
                blank=True,
                help_text=(
                    "Lowest rarity value counted. A lower value is rarer: 50 leaves out everything rarer than "
                    "T50. On a battle quest every character of the deck has to be at or above it: 20 asks for "
                    "a team with nothing rarer than T20."
                ),
                null=True,
            ),
        ),
        migrations.AlterField(
            model_name="quest",
            name="max_rarity",
            field=models.FloatField(
                blank=True,
                help_text=(
                    "Highest rarity value counted: 60 keeps T60 and everything rarer. On a battle quest every "
                    "character of the deck has to be at or below it: 20 asks for a team of T20 or rarer only."
                ),
                null=True,
            ),
        ),
        migrations.AlterField(
            model_name="quest",
            name="min_currency",
            field=models.PositiveBigIntegerField(
                blank=True,
                help_text=(
                    "Each action must move at least this many berries to count. On a battle quest the berries "
                    "are the wager each player staked: 5000 asks for a battle with at least 5,000 on the table."
                ),
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="quest",
            name="min_deck_size",
            field=models.PositiveSmallIntegerField(
                blank=True,
                help_text=(
                    "Only count a battle the player fought with at least this many characters. Example: 5 "
                    "asks for a team of five or more."
                ),
                null=True,
                verbose_name="characters in the deck, at least",
            ),
        ),
        migrations.AddField(
            model_name="quest",
            name="max_deck_size",
            field=models.PositiveSmallIntegerField(
                blank=True,
                help_text=(
                    "Only count a battle the player fought with at most this many characters. Example: 3 asks "
                    "for a win with three characters or fewer, 1 for a win with a single one."
                ),
                null=True,
                verbose_name="characters in the deck, at most",
            ),
        ),
        migrations.AddField(
            model_name="quest",
            name="rarer_opponent",
            field=models.BooleanField(
                default=False,
                help_text=(
                    "Only count a battle against a deck rarer than the player's own. The two decks are "
                    "compared on the AVERAGE rarity value of their characters, and the opponent's has to be "
                    "strictly lower, a lower value being rarer. Example: a team averaging 60 that beats a team "
                    "averaging 25 counts; the other way round, or two teams of the same average, does not."
                ),
                verbose_name="only against a rarer deck",
            ),
        ),
        migrations.AddField(
            model_name="quest",
            name="max_heals",
            field=models.PositiveSmallIntegerField(
                blank=True,
                help_text=(
                    "Only count a battle where the player healed at most this many times. Example: 0 asks for "
                    "a fight without a single heal."
                ),
                null=True,
                verbose_name="heals at most",
            ),
        ),
        migrations.AddField(
            model_name="quest",
            name="max_items",
            field=models.PositiveSmallIntegerField(
                blank=True,
                help_text=(
                    "Only count a battle where the player used at most this many items of the battle shop. "
                    "Example: 0 asks for a fight with no item at all."
                ),
                null=True,
                verbose_name="battle shop items at most",
            ),
        ),
        migrations.AddField(
            model_name="quest",
            name="in_season",
            field=models.BooleanField(
                default=False,
                help_text=(
                    "Only count a battle fought while a battle season was running, whichever it was. Example: "
                    "tick it on a quest that should only move while the staff run a season."
                ),
                verbose_name="only during a battle season",
            ),
        ),
        migrations.AddField(
            model_name="quest",
            name="season_id",
            field=models.PositiveIntegerField(
                blank=True,
                help_text=(
                    "Only count a battle fought in this one battle season, named by the ID shown in the list "
                    "of seasons of the panel. Example: 3. Leave empty for any season, or for no season at all."
                ),
                null=True,
                verbose_name="battle season (id)",
            ),
        ),
        migrations.AddField(
            model_name="quest",
            name="season_boosted",
            field=models.BooleanField(
                default=False,
                help_text=(
                    "Only count a battle where at least one of the player's characters was touched by a "
                    "modifier of the running season. Example: during a season boosting the Marines, it asks "
                    "players to field a Marine."
                ),
                verbose_name="only with a deck the season touches",
            ),
        ),
    ]
