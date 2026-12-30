"""
Crews: the side a player picks, and plays for.

A player belongs to one crew at a time, chosen from /player settings. Everything built on top
of crews — a hunt run as a race between them, a war scored over a season — reads membership
from here rather than keeping its own idea of who is on which side.
"""

from collections.abc import Callable
from typing import TYPE_CHECKING

from asgiref.sync import sync_to_async
from collector_app.models import Collector, CollectorTierLevel
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from bd_models.enums import AnnouncementScope
from bd_models.models import Ball, BallGroup, Player, Special, balls, groups, specials

from .deck_conditions import DeckConditions, deck_matches, describe

if TYPE_CHECKING:
    from eventpass_app.models import EventPass


class Crew(models.Model):
    name = models.CharField(max_length=48, unique=True, help_text="Shown to players, e.g. 'Straw Hat Pirates'.")
    description = models.TextField(blank=True, default="", help_text="A line or two about what this crew is.")
    emoji = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text="Shown next to the name. A unicode character, or a Discord emoji copied whole, "
        "as <:name:id> — right-click it and Copy, or type a backslash before it and send it. "
        "An emoji this bot cannot reach is left out rather than shown broken.",
    )
    image = models.ImageField(
        max_length=200, null=True, blank=True, help_text="The crew's flag or art. A GIF works here too."
    )
    victory_image = models.ImageField(
        max_length=200,
        null=True,
        blank=True,
        help_text="Posted in the spawn channels when this crew finishes a hunt. A GIF works, and this is "
        "where one earns its keep: it only ever plays on a win. Falls back to the hunt's own completion "
        "picture when left empty.",
    )
    enabled = models.BooleanField(
        default=True,
        help_text="Turn this off to stop players joining it. Members already in it stay, so a crew can be "
        "retired without losing its history.",
    )
    role_id = models.BigIntegerField(  # pyright: ignore[reportAssignmentType]
        null=True,
        blank=True,
        verbose_name="Discord role",
        help_text="Discord role given to this crew's members, on the main server only. Paste the role's ID. The bot "
        "needs Manage Roles, and its own highest role has to sit above this one or Discord refuses. "
        "Left empty, the crew carries no role.",
    )
    role_id: int | None
    ship = models.ForeignKey(
        Ball,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text="The treasure that is this crew's ship, e.g. the Thousand Sunny for the Straw Hats. Shown "
        "where the crew is pictured sailing, like a player's year in review. Left empty, the crew has no "
        "ship of its own and a default one is drawn.",
    )
    ship_id: int | None
    position = models.PositiveIntegerField(default=0, help_text="Crews are listed from lowest to highest.")
    created_at = models.DateTimeField(auto_now_add=True, editable=False)

    members: models.QuerySet["CrewMembership"]

    @property
    def label(self) -> str:
        return f"{self.emoji} {self.name}".strip()

    class Meta:
        managed = True
        db_table = "crew"
        ordering = ("position", "name")

    def __str__(self) -> str:
        return self.name


class CrewMembership(models.Model):
    """
    One row per player who has picked a crew. A player can only be in one, which is what the
    one-to-one gives: joining another replaces this row rather than adding a second.
    """

    player = models.OneToOneField(Player, on_delete=models.CASCADE, related_name="crew_membership")
    player_id: int
    crew = models.ForeignKey(Crew, on_delete=models.CASCADE, related_name="members")
    crew_id: int
    joined_at = models.DateTimeField(auto_now=True)

    class Meta:
        managed = True
        db_table = "crewmembership"
        ordering = ("-joined_at",)

    def __str__(self) -> str:
        return f"{self.player_id} in {self.crew_id}"


class CrewSettings(models.Model):
    """
    What holds for every crew at once. One row, read each time it is needed rather than kept in memory: the
    bot and the panel are two processes, and a figure changed in the panel has to count on the very next pick.
    """

    max_members = models.PositiveIntegerField(
        default=0,
        verbose_name="Most members in a crew",
        help_text="How many players one crew can hold, the same for every crew. 0 means no limit. A player "
        "picking a crew that already holds this many is told it is full. Lowering it under the size of a crew "
        "removes nobody: that crew simply takes no one until it is back under the figure. Raising it counts "
        "at once, with nothing to restart.",
    )

    @classmethod
    def load(cls) -> "CrewSettings":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @classmethod
    async def aload(cls) -> "CrewSettings":
        return await sync_to_async(cls.load)()

    class Meta:
        managed = True
        db_table = "crewsettings"
        verbose_name = "crew settings"
        verbose_name_plural = "crew settings"

    def __str__(self) -> str:
        return "Crew settings"


class CrewRolePending(models.Model):
    """
    A player whose crew role on the main server has yet to be put right.

    Written in the same transaction that empties the crews when a war opens, because by the time the roles
    are taken off the memberships are gone and nothing else says who was wearing one. The bot works through
    these a few at a time and deletes each as it goes, so a restart in the middle picks up where it stopped.
    """

    discord_id = models.BigIntegerField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        managed = True
        db_table = "crewrolepending"
        ordering = ("pk",)

    def __str__(self) -> str:
        return str(self.discord_id)


class CrewWar(models.Model):
    """
    A season scored between crews.

    Points come in through the game event bus: the rules below say what each kind of deed is
    worth, and a deed by a player with no crew simply scores nothing. Only one war can be
    running at a time, which is what makes "the war" something players can talk about.
    """

    name = models.CharField(max_length=64, unique=True, help_text="e.g. 'The Great Crew War, season 1'.")
    description = models.TextField(blank=True, default="", help_text="What is at stake, shown above the table.")
    enabled = models.BooleanField(default=True, help_text="Turn this off to stop scoring without deleting it.")
    starts_at = models.DateTimeField(null=True, blank=True, help_text="Nothing scores before this.")
    ends_at = models.DateTimeField(null=True, blank=True, help_text="And nothing scores after it.")
    image = models.ImageField(max_length=200, null=True, blank=True, help_text="Banner for the standings. A GIF works.")
    announce_to = models.CharField(
        max_length=8,
        choices=AnnouncementScope.choices,
        default=AnnouncementScope.ALL,
        help_text="Where the result of this war is announced once you hand the rewards out: who won, the "
        "final table, and the winning crew's victory picture. Players are always told what they personally "
        "received by direct message, whatever this says.",
    )
    announced_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the bot announced this war's result. Written the first time you hand the rewards "
        "out; clear it to have the result announced again.",
    )
    auto_finish = models.BooleanField(
        default=False,
        help_text="Hand the rewards out and announce the winner on their own, within a couple of minutes "
        "of the end date passing. Off, both wait for someone to run 'Hand out the rewards' by hand. The "
        "war needs an end date: one with no end never finishes on its own. Turning Enabled off does not "
        "stop this, so a war can be closed to scoring and still pay itself out.",
    )
    finished_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When this war paid itself out at the end of its clock. Written by the bot, once. Clear "
        "it to have the ladder handed out again — which pays nobody twice, so it is only ever useful after "
        "a ladder was fixed.",
    )
    reset_crews = models.BooleanField(
        default=True,
        verbose_name="Empty the crews when this war starts",
        help_text="Everybody is taken out of their crew the moment this war opens, so that every player picks "
        "again, under the limit of the crew settings. It happens once, within a couple of minutes of the "
        "start, and nothing scores for this war before it has. A war saved with a start already behind it, "
        "or with none, opens at once. Points of earlier wars are kept. Hand the rewards of the previous war "
        "out first: its crew rungs go to the players flying the flag when they are paid, and after this "
        "nobody flies one.",
    )
    crews_reset_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Crews emptied at",
        help_text="When this war emptied the crews. Written by the bot, once, and never done again while a "
        "date stands here. Wars that had already started when this option arrived carry the date it arrived "
        "and emptied nothing.",
    )
    created_at = models.DateTimeField(auto_now_add=True, editable=False)

    rules: models.QuerySet["CrewWarRule"]
    rewards: models.QuerySet["CrewWarReward"]
    entries: models.QuerySet["CrewWarEntry"]

    def in_window(self, at=None) -> bool:
        """Whether this war is switched on and between its two dates, whatever else it is waiting for."""
        at = at or timezone.now()
        if not self.enabled:
            return False
        return (self.starts_at is None or self.starts_at <= at) and (self.ends_at is None or at <= self.ends_at)

    @property
    def awaits_reset(self) -> bool:
        """Whether this war still has the crews to empty before it can open."""
        return self.reset_crews and self.crews_reset_at is None

    def is_live(self, at=None) -> bool:
        # a war that empties the crews is not open until it has: a deed scored in the minute or two before
        # would be counted for a crew its player is about to be taken out of, and the war would not start
        # from nothing
        if self.awaits_reset:
            return False
        return self.in_window(at)

    class Meta:
        managed = True
        db_table = "crewwar"
        ordering = ("-starts_at", "name")

    def __str__(self) -> str:
        return self.name


class CrewWarRule(models.Model):
    """What one kind of deed is worth in this war."""

    class Source(models.TextChoices):
        """
        Every deed a war can be told to count.

        They are grouped by what they ask of a player, because a war reads better when the
        points are spread across the groups than when they all sit on one of them: fighting
        rewards the people who show up to events, the treasure and trading deeds reward the
        ones who play on their own in between, and the last group rewards simply turning up.
        """

        # -- fighting
        BATTLE_PLAYED = "battle_played", "Took part in a battle"
        BATTLE_WIN = "battle_win", "Won a battle"
        # a win with berries at stake is a win like any other and also this, the way a special catch is
        # also a catch: a war prices the stake on its own line, with its own cap and its own minimum
        BATTLE_WAGER_WIN = "battle_wager_win", "Won a battle with berries at stake"
        BOSS_PLAYED = "boss_played", "Took part in a boss fight"
        BOSS_WIN = "boss_win", "Won a boss fight"

        # -- Grand Line Royale, the other bot. It reports what a player did and nothing else:
        # who it counts for is read from the crew membership here, never from the report.
        ROYALE_PLAYED = "royale_played", "Played a Royale match"
        ROYALE_WIN = "royale_win", "Won a Royale match"
        ROYALE_KILL = "royale_kill", "Killed someone in a Royale match"
        ROYALE_CHEST = "royale_chest", "Opened a chest in a Royale match"
        ROYALE_BOUNTY = "royale_bounty", "Claimed a bounty in a Royale match"

        # -- the same five, done in a crew war raid. Separate rules so a war kill can be worth
        # more than an ordinary one without either bot being redeployed.
        ROYALE_WAR_PLAYED = "royale_war_played", "Played a crew war raid"
        ROYALE_WAR_WIN = "royale_war_win", "Won a crew war raid"
        ROYALE_WAR_KILL = "royale_war_kill", "Killed someone in a crew war raid"
        ROYALE_WAR_CHEST = "royale_war_chest", "Opened a chest in a crew war raid"
        ROYALE_WAR_BOUNTY = "royale_war_bounty", "Claimed a bounty in a crew war raid"

        # -- the Hungry Games of the same bot: a simulator, where a kill is a draw of the dice and not a
        # fight, which is why a war prices it on lines of its own
        HUNGRY_PLAYED = "hungry_played", "Played a Hungry Games"
        HUNGRY_WIN = "hungry_win", "Won a Hungry Games"
        HUNGRY_KILL = "hungry_kill", "Killed someone in a Hungry Games"

        # -- the events the staff run
        BOUNTY_CLAIMED = "bounty_claimed", "Caught a wanted treasure"
        PONEGLYPH_CLAIMED = "poneglyph_claimed", "Claimed a poneglyph"
        HUNT_COMPLETED = "hunt_completed", "Finished a poneglyph hunt"

        # -- treasures
        CATCH = "catch", "Caught a treasure"
        CATCH_SPECIAL = "catch_special", "Caught a special treasure"
        CRAFT = "craft", "Claimed a collector card"

        # -- between players
        TRADE = "trade", "Completed a trade"
        GIFT = "gift", "Gave a treasure away"
        FRIEND = "friend", "Made a friend"

        # -- the Hotel de Vente
        AUCTION_CREATE = "auction_create", "Listed a treasure at the Hotel"
        AUCTION_BID = "auction_bid", "Placed a bid"
        AUCTION_WON = "auction_won", "Won a listing"
        AUCTION_SOLD = "auction_sold", "Sold a listing"
        SELL = "sell", "Sold a treasure to Buggy"
        SHOP_BUY = "shop_buy", "Bought a treasure from Buggy's shop"

        # -- the shops
        PACK_BUY = "pack_buy", "Bought a pack"
        MERCHANT_BUY = "merchant_buy", "Bought from the merchant"
        # paid in an event pass's own currency. The same purchase is a merchant purchase too, so a war
        # holding both rules pays one purchase twice
        EVENT_SHOP_BUY = "event_shop_buy", "Bought from an event shop"
        AUGMENT = "augment", "Augmented a treasure"

        # -- the advent calendar and the Secret Santa
        ADVENT_OPEN = "advent_open", "Opened an advent door"
        ADVENT_COMPLETE = "advent_complete", "Finished the advent calendar"
        SANTA_JOIN = "santa_join", "Signed up for the Secret Santa"
        SANTA_GIFT = "santa_gift", "Wrapped a Secret Santa parcel"
        SANTA_OPEN = "santa_open", "Opened a Secret Santa parcel"

        # -- showing up
        DAILY_BERRIES = "daily_berries", "Claimed the daily berries"
        DAILY_PACK = "daily_pack", "Claimed the daily pack"
        WEEKLY_PACK = "weekly_pack", "Claimed the weekly pack"
        PLAYED = "played", "Played at all that day"
        VOTE = "vote", "Voted for the bot"
        ACHIEVEMENT_UNLOCK = "achievement_unlock", "Unlocked an achievement"

        # -- and the one nothing dispatches: what a line given by hand carries, so points an
        # admin awards for a tournament or a King of the Seas sit in the same ledger as the rest
        MANUAL = "manual", "Awarded by an admin"
        # -- and the sleigh, which works out its own points from how rare the gift was, so no rule can
        # price it: the entry is written straight into the ledger with the source below
        SLEIGH_GIFT = "sleigh_gift", "Put a treasure in the gift box"

    # the deeds a treasure passes through, where naming one is worth something: "caught Luffy"
    # reads as a deed, "bought Luffy from the merchant" does not
    BALL_SOURCES = (
        Source.CATCH,
        Source.CATCH_SPECIAL,
        Source.TRADE,
        Source.GIFT,
        Source.SELL,
        Source.SHOP_BUY,
        Source.AUCTION_CREATE,
        Source.AUCTION_WON,
        Source.AUCTION_SOLD,
        Source.AUGMENT,
    )
    # and the ones that go through a collector
    COLLECTOR_SOURCES = (Source.CRAFT,)
    # the deeds that carry the deck a player fought with. A treasure named on one of these is a character
    # that has to be in the deck, and they are the only ones the deck conditions below mean anything for
    BATTLE_SOURCES = (Source.BATTLE_PLAYED, Source.BATTLE_WIN, Source.BATTLE_WAGER_WIN)

    war = models.ForeignKey(CrewWar, on_delete=models.CASCADE, related_name="rules")
    war_id: int
    source = models.CharField(max_length=32, choices=Source.choices)
    points = models.IntegerField(default=1, help_text="Added to the crew's score. A negative number takes points off.")
    daily_cap = models.PositiveIntegerField(
        default=0,
        help_text="Most points one player can earn from this deed in a day. 0 means no limit — handy on the "
        "deeds a player could repeat all evening.",
    )
    minimum_value = models.PositiveIntegerField(
        default=0,
        help_text="Only count the deed when the berries it moves reach this. It is what stops a crew farming "
        "a sale or a listing worth one berry, over and over. 0 counts every one, and deeds that move no "
        "berries ignore it. On a battle the berries are the wager each player staked: 5000 on 'Won a battle "
        "with berries at stake' only pays for a win with at least 5,000 on the table.",
    )

    ball = models.ForeignKey(
        Ball,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="+",
        help_text="Only this treasure counts, so a war can pay 50 for catching Luffy and 1 for catching "
        "anything. Leave empty for any treasure. On a battle it is a character that has to be in the "
        "player's deck: 'Won a battle' with Nami here pays for a win with Nami in the team.",
    )
    ball_id: int | None
    special = models.ForeignKey(
        Special,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="+",
        help_text="Only copies carrying this special count. Can be combined with the treasure above, for "
        "one exact card.",
    )
    special_id: int | None
    collector = models.ForeignKey(
        Collector,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="+",
        help_text="Claims only: the one collector that counts. Leave empty for any of them.",
    )
    collector_id: int | None
    tier_level = models.ForeignKey(
        CollectorTierLevel,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="+",
        help_text="Claims only: the tier that counts, like Craft or Elemental. This is how an awakened fruit "
        "pays more than a Tier 1, since nothing else tells them apart.",
    )
    tier_level_id: int | None

    # -- battles only: what the deck the player fought with has to look like
    deck_group = models.ForeignKey(
        BallGroup,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="whole team from this group",
        help_text="Battles only: every character of the player's deck has to belong to this group. 'Won a "
        "battle' with Marines here pays for a win with a team of Marines and nothing else.",
    )
    deck_group_id: int | None
    get_source_display: Callable[[], str]
    deck_min_rarity = models.FloatField(
        null=True,
        blank=True,
        verbose_name="whole team at this rarity or above",
        help_text="Battles only: every character of the deck has to have a rarity value at or above this. A "
        "LOWER value is a RARER treasure, so this keeps the rare cards out: 20 pays for a team with nothing "
        "rarer than T20.",
    )
    deck_max_rarity = models.FloatField(
        null=True,
        blank=True,
        verbose_name="whole team at this rarity or below",
        help_text="Battles only: every character of the deck has to have a rarity value at or below this. A "
        "LOWER value is a RARER treasure, so this asks for rare cards only: 20 pays for a team of T20 or "
        "rarer.",
    )

    @property
    def deck_conditions(self) -> DeckConditions:
        """
        What this rule asks of the whole deck. The character it may name is not in here: `matches` already
        looks for it among the treasures of the deed, together with the special, as it does for a catch.
        """
        return DeckConditions(
            group_id=self.deck_group_id, min_rarity=self.deck_min_rarity, max_rarity=self.deck_max_rarity
        )

    @property
    def named(self) -> int:
        """
        How many things this rule names.

        It is the rule's specificity: of the rules a deed matches, the one naming the most wins,
        and only that one scores. A war can therefore say "a catch is worth 1" and "a catch of
        Luffy is worth 50" without a Luffy paying 51.
        """
        named = sum(bool(x) for x in (self.ball_id, self.special_id, self.collector_id, self.tier_level_id))
        return named + self.deck_conditions.named

    @property
    def is_targeted(self) -> bool:
        return bool(self.named)

    @property
    def target_label(self) -> str:
        """
        What this rule names, in words.

        Treasures and specials come from the caches first. Everything else is read out of the
        rows already loaded rather than through the foreign key, because this is called from the
        bot's async code and a lazy fetch there raises instead of querying: the rules are read
        with `select_related` on all four, and a name that is somehow missing is left out rather
        than taking the command down.
        """
        loaded = self._state.fields_cache
        parts = []
        if self.special_id and (special := specials.get(self.special_id) or loaded.get("special")):  # pyright: ignore[reportAttributeAccessIssue]
            parts.append(special.name)
        if self.ball_id and (ball := balls.get(self.ball_id) or loaded.get("ball")):  # pyright: ignore[reportAttributeAccessIssue]
            parts.append(ball.country)
        if self.collector_id and (collector := loaded.get("collector")):  # pyright: ignore[reportAttributeAccessIssue]
            parts.append(collector.name)
        if self.tier_level_id and (tier := loaded.get("tier_level")):  # pyright: ignore[reportAttributeAccessIssue]
            parts.append(tier.name)
        label = " ".join(parts)
        conditions = self.deck_conditions
        if not conditions:
            return label
        group = (groups.get(self.deck_group_id) or loaded.get("deck_group")) if self.deck_group_id else None  # pyright: ignore[reportAttributeAccessIssue]
        phrases = describe(conditions, group_name=group.name if group else "")
        return ", ".join(([label] if label else []) + phrases)

    @property
    def label(self) -> str:
        """The deed as a player reads it: "Caught a treasure", or "Caught a treasure — Luffy"."""
        target = self.target_label
        return f"{self.get_source_display()} — {target}" if target else self.get_source_display()

    def matches(self, context) -> bool:
        """
        Whether this deed is the one this rule is about.

        A rule naming nothing matches every deed of its source. A rule naming something matches
        only when the deed carries it, and a deed that carries nothing at all — an event
        dispatched without its details — never matches a rule that names one.
        """
        if not self.is_targeted:
            return True
        if context is None:
            return False
        if self.collector_id and context.collector_id != self.collector_id:
            return False
        if self.tier_level_id and context.tier_level_id != self.tier_level_id:
            return False
        if self.ball_id or self.special_id:
            # one copy has to carry both, otherwise a trade of a plain Luffy and a special Zoro
            # would match a rule asking for a special Luffy
            if not any(
                (not self.ball_id or instance.ball_id == self.ball_id)
                and (not self.special_id or instance.special_id == self.special_id)
                for instance in context.instances
            ):
                return False
        return deck_matches(self.deck_conditions, context.instances, context.deck_size)

    class Meta:
        managed = True
        db_table = "crewwarrule"
        ordering = ("source", "-id")
        constraints = (
            # a source can hold several rules now, one per thing named, but only one of each —
            # and NULLs count as equal here, or two rules naming nothing would both be allowed
            models.UniqueConstraint(
                fields=(
                    "war",
                    "source",
                    "ball",
                    "special",
                    "collector",
                    "tier_level",
                    "deck_group",
                    "deck_min_rarity",
                    "deck_max_rarity",
                ),
                name="crewwarrule_one_per_target",
                nulls_distinct=False,
            ),
        )

    def clean(self):
        # no event carries this one, so a rule for it would sit there scoring nothing at all
        if self.source == self.Source.MANUAL:
            raise ValidationError(
                {"source": "Nothing dispatches this. Points by hand are given with /crew admin points."}
            )
        # "played" is scored off every slash command, so without a cap it would pay a player
        # for scrolling through their inventory all evening. The cap is what turns it into
        # "turned up today", which is the only thing it is good for.
        if self.source == self.Source.PLAYED and not self.daily_cap:
            raise ValidationError(
                {
                    "daily_cap": "Playing is scored off every command, so this one needs a daily cap. "
                    "Set it to the same number as the points to make it 'turned up today'."
                }
            )
        # a rule naming something its deed never carries would simply never score, which is the
        # kind of silence that takes an evening to debug
        deed = self.get_source_display()
        errors = {}
        if self.source not in self.BALL_SOURCES + self.BATTLE_SOURCES:
            for field in ("ball", "special"):
                if getattr(self, f"{field}_id"):
                    errors[field] = f"{deed} carries no treasure, so naming one here would stop it scoring."
        if self.source not in self.COLLECTOR_SOURCES:
            for field in ("collector", "tier_level"):
                if getattr(self, f"{field}_id"):
                    errors[field] = f"{deed} goes through no collector, so naming one here would stop it scoring."
        if self.source not in self.BATTLE_SOURCES:
            for field, value in (
                ("deck_group", self.deck_group_id),
                ("deck_min_rarity", self.deck_min_rarity),
                ("deck_max_rarity", self.deck_max_rarity),
            ):
                if value is not None:
                    errors[field] = f"{deed} carries no deck, so asking something of one here would stop it scoring."
        elif (
            self.deck_min_rarity is not None
            and self.deck_max_rarity is not None
            and self.deck_min_rarity > self.deck_max_rarity
        ):
            errors["deck_max_rarity"] = (
                "No rarity is both at or above the first figure and at or below the second: the 'or below' "
                "figure has to be the larger of the two."
            )
        if errors:
            raise ValidationError(errors)

    def __str__(self) -> str:
        return f"{self.label}: {self.points}"


class CrewWarEntry(models.Model):
    """
    One deed scored, kept as a line rather than a running total.

    A ledger costs a little more to read than a counter, but it is the only way to answer "why
    does this crew have that many points" afterwards, and it makes the daily caps above a simple
    count over a window.
    """

    war = models.ForeignKey(CrewWar, on_delete=models.CASCADE, related_name="entries")
    war_id: int
    crew = models.ForeignKey(Crew, on_delete=models.CASCADE, related_name="war_entries")
    crew_id: int
    player = models.ForeignKey(Player, on_delete=models.CASCADE, related_name="war_entries")
    player_id: int
    source = models.CharField(max_length=32, choices=CrewWarRule.Source.choices)
    rule = models.ForeignKey(
        CrewWarRule,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="entries",
        help_text="The rule that paid for this deed. Kept so a daily cap counts that rule rather than the "
        "whole source: a rule naming one treasure deserves its own cap, not the generic one's.",
    )
    rule_id: int | None
    get_source_display: Callable[[], str]
    points = models.IntegerField()
    note = models.CharField(
        max_length=128,
        blank=True,
        default="",
        help_text="Why these points were given, for the lines written by hand. Shown to the player as what "
        "they last earned, in place of the deed a rule would have named.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        managed = True
        db_table = "crewwarentry"
        ordering = ("-created_at",)
        indexes = (
            models.Index(fields=("war", "crew"), name="crewwar_war_crew_idx"),
            models.Index(fields=("war", "player"), name="crewwar_war_player_idx"),
            models.Index(fields=("war", "player", "source", "created_at"), name="crewwar_cap_idx"),
            models.Index(fields=("war", "player", "rule", "created_at"), name="crewwar_rule_cap_idx"),
        )

    def __str__(self) -> str:
        return f"{self.crew_id} +{self.points} ({self.source})"


class CrewWarReward(models.Model):
    """
    One rung of the reward ladder of a war, handed over when the war is done.

    A ladder is read from the top down. A player gets the highest rung they reached, and the
    rungs under it only while each one it passes through says it stacks — so a ladder of
    stacking rungs pays everything the player walked past, and one rung set not to stack is
    where the ladder stops and becomes "this instead of that".

    A crew rung works on the finishing place instead of the points, and goes to every member of
    that crew. That is the reward for winning the war rather than for playing it.

    Next to its berries and its cards, a rung can pay the currency of an event pass — the snowflakes
    of a Christmas pass. The pass is named on the rung itself rather than once on the war: a war and
    a pass are two things with their own dates, nothing else ties one to the other, and it is how a
    shop item already says which wallet its price comes out of.
    """

    class Scope(models.TextChoices):
        PLAYER = "player", "Every player who brought this many points"
        CREW = "crew", "Every member of the crew finishing in this place"

    war = models.ForeignKey(CrewWar, on_delete=models.CASCADE, related_name="rewards")
    war_id: int
    scope = models.CharField(
        max_length=8,
        choices=Scope.choices,
        default=Scope.PLAYER,
        help_text="Whether this rung is earned by a player's own points or by their crew's place.",
    )
    threshold = models.PositiveIntegerField(
        default=1,
        help_text="On a player rung, the points needed — 1 is the rung for everyone who scored at all. On a "
        "crew rung, the finishing place: 1 is the winning crew, 2 the runner-up. 0 on a crew rung means every "
        "crew that scored.",
    )
    name = models.CharField(max_length=64, help_text="Shown to players, e.g. 'Rookie' or 'Yonko'.")
    money = models.PositiveBigIntegerField(default=0, help_text="Berries paid by this rung. 0 for none.")
    tokens = models.PositiveBigIntegerField(
        default=0,
        verbose_name="pass currency",
        help_text="How much of an event pass's own currency this rung pays, like Snowflakes. 0 for none. It "
        "lands in each player's wallet for the pass named next to it, the same way the berries land on each "
        "player.",
    )
    event_pass = models.ForeignKey(
        "eventpass_app.EventPass",
        # a pass a rung still pays in cannot be deleted from under it: the rung would be left promising
        # a currency nobody can name any more
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="pass of that currency",
        help_text="The pass whose currency is paid. Needed as soon as there is an amount, and it has to be a "
        "pass that named a currency. The amount is credited when the war is paid out, even if the pass is "
        "over or archived by then — but its shop closes when its claims do, so end the war and pay it out "
        "before that date or the players are handed something they can no longer spend.",
    )
    event_pass_id: int | None
    cumulative = models.BooleanField(
        default=True,
        help_text="Also hand out the rung below this one. Leave it on for a ladder that piles up, turn it off "
        "on the rung where the ladder should stop — the player then gets this rung and nothing under it. "
        "Ignored on crew rungs, which are earned on their own.",
    )
    message = models.CharField(
        max_length=256, blank=True, default="", help_text="A line said to the player when this rung is paid."
    )

    cards: models.QuerySet["CrewWarRewardCard"]
    payouts: models.QuerySet["CrewWarPayout"]

    @property
    def is_crew_reward(self) -> bool:
        return self.scope == self.Scope.CREW

    @property
    def label(self) -> str:
        if self.is_crew_reward:
            place = "every crew that scored" if not self.threshold else f"place {self.threshold}"
            return f"{self.name} ({place})"
        return f"{self.name} ({self.threshold:,} point{'' if self.threshold == 1 else 's'})"

    @property
    def cached_event_pass(self) -> "EventPass | None":
        """
        The pass of the currency, from the row already loaded — never a fresh query.

        Like the cards below, this is read from the bot's async code, where a lazy foreign key raises
        rather than querying: whoever wants the name of the currency reads the rungs with
        `select_related("event_pass")`.
        """
        return self._state.fields_cache.get("event_pass") if self.event_pass_id else None  # pyright: ignore[reportAttributeAccessIssue]

    @property
    def tokens_label(self) -> str:
        """
        The pass currency this rung pays, as a player reads it: "250 ❄️ Snowflakes". Empty for none.

        Without the pass in hand it still says something true, the way a reward line of a pass does.
        """
        if not self.tokens:
            return ""
        event_pass = self.cached_event_pass
        if event_pass is None:
            return f"{self.tokens:,} pass currency"
        # imported here: the wallet belongs to the pass app, which itself points at the crews
        from eventpass_app.wallet import format_tokens

        return format_tokens(event_pass, self.tokens)

    def clean(self):
        # all of this would otherwise be found out the day the war is paid, with the players watching.
        # A pass picked next to an amount of 0 is left alone: it pays nothing, like a shop item naming a
        # pass without a price in its currency
        super().clean()
        if not self.tokens:
            return
        if self.event_pass_id is None:
            raise ValidationError(
                {
                    "event_pass": "This rung pays a pass currency, so it has to say which pass: pick the pass "
                    "whose wallet the amount goes into, or set the amount back to 0."
                }
            )
        event_pass = self.event_pass
        if not (event_pass.currency_name or "").strip():  # pyright: ignore[reportAttributeAccessIssue]
            raise ValidationError(
                {
                    "event_pass": f"{event_pass.name} has no currency of its own, so there is nothing to pay "  # pyright: ignore[reportAttributeAccessIssue]
                    "in. Name its currency on the pass first, or pick another pass."
                }
            )

    class Meta:
        managed = True
        db_table = "crewwarreward"
        ordering = ("scope", "threshold")
        unique_together = (("war", "scope", "threshold"),)
        constraints = (
            # the panel refuses this with a sentence; the table refuses it for the scripts that write
            # rungs without going through the panel, so no payout ever meets an amount with no wallet
            models.CheckConstraint(
                condition=models.Q(tokens=0) | models.Q(event_pass__isnull=False),
                name="crewwarreward_tokens_need_a_pass",
            ),
        )

    def __str__(self) -> str:
        return self.label


class CrewWarRewardCard(models.Model):
    """One card of a rung. A rung can hand over as many as it likes, with or without a special."""

    reward = models.ForeignKey(CrewWarReward, on_delete=models.CASCADE, related_name="cards")
    reward_id: int
    ball = models.ForeignKey(Ball, on_delete=models.CASCADE, related_name="+")
    ball_id: int
    special = models.ForeignKey(
        Special,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text="The special put on the card. Leave empty for a plain one.",
    )
    special_id: int | None
    frame_key = models.CharField(
        max_length=32,
        blank=True,
        default="",
        help_text="Frame given to the card, as its name or its key in the Frames section. Leave empty to give "
        'whatever frame runs on the day it is handed over, like a catch, and write "none" for a card that '
        "always stays plain.",
    )
    amount = models.PositiveIntegerField(default=1, help_text="How many copies of it.")
    tradeable = models.BooleanField(default=True, help_text="Whether the cards handed over can be traded.")

    @property
    def cached_ball(self) -> Ball | None:
        """
        The treasure, from the cache or from the row already loaded — never a fresh query.

        `label` is read from the bot's async code, where a lazy foreign key raises rather than
        querying, so this looks in the cache first and at the loaded row second.
        """
        return balls.get(self.ball_id) or self._state.fields_cache.get("ball")  # pyright: ignore[reportAttributeAccessIssue]

    @property
    def cached_special(self) -> Special | None:
        if not self.special_id:
            return None
        return specials.get(self.special_id) or self._state.fields_cache.get("special")  # pyright: ignore[reportAttributeAccessIssue]

    @property
    def label(self) -> str:
        special = self.cached_special
        ball = self.cached_ball
        name = ball.country if ball is not None else f"treasure {self.ball_id}"
        return f"{self.amount}x {special.name + ' ' if special else ''}{name}"

    class Meta:
        managed = True
        db_table = "crewwarrewardcard"
        ordering = ("pk",)

    def __str__(self) -> str:
        return self.label


class CrewWarPayout(models.Model):
    """
    One rung handed to one player, written before anything is given.

    The unique constraint is what makes running the payout twice harmless: the second run finds
    the row already there and hands nothing over, so a war can be paid out in pieces as the
    standings settle.
    """

    reward = models.ForeignKey(CrewWarReward, on_delete=models.CASCADE, related_name="payouts")
    reward_id: int
    player = models.ForeignKey(Player, on_delete=models.CASCADE, related_name="crew_war_payouts")
    player_id: int
    crew = models.ForeignKey(Crew, on_delete=models.SET_NULL, null=True, blank=True, related_name="war_payouts")
    crew_id: int | None
    points = models.IntegerField(default=0, help_text="What the player had brought when this was paid.")
    summary = models.CharField(max_length=256, blank=True, default="", help_text="What was actually handed over.")
    paid_at = models.DateTimeField(auto_now_add=True)
    announced_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the player was told by direct message. Empty means the bot has not got to it yet, "
        "or could not reach them — the reward itself was handed over either way. Clear it to tell them again.",
    )

    class Meta:
        managed = True
        db_table = "crewwarpayout"
        ordering = ("-paid_at",)
        unique_together = (("reward", "player"),)
        indexes = (models.Index(fields=("announced_at",), name="crewwar_payout_told_idx"),)

    def __str__(self) -> str:
        return f"{self.reward_id} to {self.player_id}"
