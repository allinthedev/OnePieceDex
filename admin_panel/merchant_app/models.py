from datetime import datetime, timedelta

from asgiref.sync import sync_to_async
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator
from django.db import models
from django.utils import timezone

from bd_models.models import Ball, Player, Special, balls, specials

merchant_items: dict[int, "MerchantItem"] = {}
global_shops: dict[int, "GlobalShop"] = {}


class MerchantSettings(models.Model):
    rotation = models.PositiveIntegerField(
        help_text="Duration of the items in minutes. Default to 24 hours.", default=1440
    )
    items = models.PositiveBigIntegerField(
        help_text="How many items will be in the store. Default to 3 items.", default=3
    )
    token_ball = models.OneToOneField(
        Ball,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        help_text="for /merchant convert_token, set the ball to use as a token",
    )
    token_ball_id: int | None
    token_conversion_rate = models.PositiveIntegerField(
        help_text=(
            "Coins received for each token converted when using /merchant convert_token\nExample: 1 token = 100 coins"
        ),
        default=1500,
    )
    event_token_special = models.ForeignKey(
        Special,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Event tokens: special",
        help_text="Tokens wearing this special are not worth berries: /merchant convert_token turns them into the "
        "currency of the event pass below. Leave empty to ask for no special; plain tokens are not affected.",
    )
    event_token_special_id: int | None
    event_token_frame = models.CharField(
        max_length=32,
        blank=True,
        default="",
        verbose_name="Event tokens: frame",
        help_text="Only the tokens wearing this frame of the token treasure. Leave empty to ask for no frame. With "
        "a special and a frame both set, a token has to wear both. The cards that got a frame before frames had "
        "an id are only found once `merge_frames --apply` has linked them.",
    )
    event_token_pass = models.ForeignKey(
        "eventpass_app.EventPass",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name="Event tokens: pass",
        help_text="The pass whose currency a token wearing the special above is turned into.",
    )
    event_token_pass_id: int | None
    event_token_rate = models.PositiveIntegerField(
        default=0,
        verbose_name="Event tokens: rate",
        help_text="How much of that currency one such token gives. Example: 150 gives 150 snowflakes a token. "
        "0 switches this off.",
    )

    @property
    def event_tokens_on(self) -> bool:
        """A pass, a rate, and something that tells an event token from a plain one: a special, a frame or both."""
        marked = self.event_token_special_id or self.event_token_frame
        return bool(marked and self.event_token_pass_id and self.event_token_rate)

    def event_token_filter(self) -> dict:
        """What an instance of the token treasure has to match to be an event token."""
        wanted: dict = {"ball_id": self.token_ball_id}
        if self.event_token_special_id:
            wanted["special_id"] = self.event_token_special_id
        if self.event_token_frame:
            # the frame a card wears is copied into its extra_data, id included
            wanted["extra_data__id"] = self.event_token_frame
        return wanted

    def token_frames(self) -> list[tuple[str, str]]:
        """The frames of the token treasure that cards can be found by, as (id, what an admin reads)."""
        ball = self.token_ball
        capacity = ball.capacity_logic if ball is not None else None
        if not isinstance(capacity, dict):
            return []
        found = []
        for key, entry in capacity.items():
            if not isinstance(entry, dict) or not entry.get("id") or not ("card" in entry or "spawn" in entry):
                continue
            label = str(entry.get("name") or key)
            first = key.split(":")[0].split("#")[0]
            if first != label:
                label += f" ({first}" + (f" to {entry['until']}" if entry.get("until") else "") + ")"
            found.append((str(entry["id"]), label))
        # the keys of a JSON column come back in no order worth showing
        return sorted(found, key=lambda frame: frame[1].lower())

    def event_token_frame_name(self) -> str:
        """The name of the frame an event token wears, as a player knows it. Empty when it has none."""
        ball = self.token_ball
        capacity = ball.capacity_logic if ball is not None else None
        if not self.event_token_frame or not isinstance(capacity, dict):
            return ""
        for entry in capacity.values():
            if isinstance(entry, dict) and str(entry.get("id")) == self.event_token_frame:
                return str(entry.get("name") or "")
        return ""

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @classmethod
    async def aload(cls):
        return await sync_to_async(cls.load)()

    @property
    def cached_token_ball(self) -> "Ball | None":
        return balls.get(self.token_ball_id) or self.token_ball if self.token_ball_id else None

    @property
    def rotation_delta(self) -> timedelta:
        return timedelta(minutes=self.rotation)

    class Meta:
        managed = True
        db_table = "merchantsettings"

    def __str__(self) -> str:
        return "Merchant Settings"


class MerchantItem(models.Model):
    class Kind(models.TextChoices):
        TREASURE = "treasure", "A treasure"
        BOOST = "boost", "A boost for the whole server"
        PACK = "pack", "A random treasure wearing a special"
        BUNDLE = "bundle", "Several treasures sold together"

    name = models.CharField(unique=True, max_length=64)
    kind = models.CharField(
        max_length=8,
        choices=Kind.choices,
        default=Kind.TREASURE,
        help_text="What the player walks away with. A boost needs no treasure and makes no card. A random "
        "pack names no treasure either: it draws one in the rarity range below and hands it over wearing the "
        "special. A bundle hands over every treasure of its list in one purchase, at the one price below.",
    )
    prize = models.PositiveIntegerField(null=True, blank=True)
    start_date = models.DateTimeField(
        help_text="Start time of the item. If blank, starts immediately", null=True, blank=True
    )
    end_date = models.DateTimeField(
        help_text="End time of the item. If blank, the item is permanent", null=True, blank=True
    )
    rarity = models.FloatField(help_text="Value between 0 and 1, determine if a item is rarest than other")
    ball = models.ForeignKey(Ball, null=True, blank=True, on_delete=models.CASCADE)
    ball_id: int | None
    special = models.ForeignKey(
        Special,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        help_text="The special the card is sold with. Optional for a treasure, required for a random pack: "
        "every treasure that comes out of the pack is guaranteed to wear it. Optional for a bundle: when set, "
        "every treasure of the bundle wears it.",
    )
    special_id: int | None
    bundle_balls = models.ManyToManyField(
        Ball,
        blank=True,
        related_name="merchant_bundles",
        verbose_name="bundle: treasures",
        help_text="Bundle only. The treasures one purchase hands over, all of them, one card each. At least two. "
        "The price, the stock and the limit per player above count bundles, not cards.",
    )
    pack_min_rarity = models.FloatField(
        null=True,
        blank=True,
        verbose_name="pack: minimum rarity",
        help_text="Random pack only. The lowest rarity number that can come out, itself included. In this dex "
        "a LOWER number is a RARER treasure, so this bound is the rare end of the pack. Leave empty for no "
        "bound on that side. Example, four packs: 200 here and nothing below for the commonest treasures, then "
        "75 and 199, then 35 and 74, then 2 and 34 for the rarest, which leaves the treasures at 1 out on "
        "purpose.",
    )
    pack_max_rarity = models.FloatField(
        null=True,
        blank=True,
        verbose_name="pack: maximum rarity",
        help_text="Random pack only. The highest rarity number that can come out, itself included: the common "
        "end of the pack. Leave empty for no bound on that side, which reaches up to the commonest treasure "
        "of the dex. Whatever the range, a treasure that is disabled, not tradeable or at rarity 0 never comes "
        "out, and the commoner treasures of the range come out more often, as they do when they spawn.",
    )
    boost = models.ForeignKey(
        "eventshop_app.Boost",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="merchant_items",
        help_text="The boost this item starts, for an item that sells one. Boosts run on the main server "
        "and never need an event to be running.",
    )
    boost_id: int | None
    event_pass = models.ForeignKey(
        "eventpass_app.EventPass",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="merchant_items",
        help_text="Which wallet the price below is taken from. Only read when there is a price in a currency.",
    )
    event_pass_id: int | None
    price_currency = models.PositiveBigIntegerField(
        null=True,
        blank=True,
        verbose_name="price in the pass currency",
        help_text="What it costs in the event pass's own currency, like Snowflakes. Fill this one OR the "
        "berry price, never both: to sell the same thing both ways, make the item twice.",
    )
    price_battle_coins = models.PositiveBigIntegerField(
        null=True,
        blank=True,
        verbose_name="price in battle coins",
        help_text="What it costs in the coins won in the battle seasons. Fill one price only, of the three. Sold "
        "in global shops only: the rotation leaves it out.",
    )
    stock = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="How many of this item can still be bought, all players combined. It goes down with every "
        "purchase and the item can't be bought anymore once it reaches 0. Leave empty for an unlimited stock. "
        "A bundle counts as one, however many treasures it holds.",
    )
    per_player_limit = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="limit per player",
        help_text="How many of this item one player may ever buy. Counted per player and kept for good, so a "
        "limit of 1 makes the item a one-off. It works on its own or alongside the shop stock above: with "
        "both, the item runs out when either is reached. Leave empty for no limit.",
    )
    created_at = models.DateTimeField(editable=False, auto_now_add=True)

    @property
    def cached_ball(self) -> "Ball | None":
        if self.ball_id is None:
            return None
        return balls.get(self.ball_id) or self.ball

    @property
    def is_boost(self) -> bool:
        return self.kind == self.Kind.BOOST

    @property
    def is_pack(self) -> bool:
        return self.kind == self.Kind.PACK

    @property
    def is_bundle(self) -> bool:
        return self.kind == self.Kind.BUNDLE

    @property
    def sold_in_bulk(self) -> bool:
        """Whether a player may buy several at once: packs and boosts. A treasure or a bundle goes one at a time."""
        return self.kind in (self.Kind.PACK, self.Kind.BOOST)

    def bundle_ball_ids(self) -> list[int]:
        """The treasures a bundle hands over, in the order the shop names them. One query."""
        return list(self.bundle_balls.order_by("country", "pk").values_list("pk", flat=True))

    def _bundle_size(self) -> int | None:
        """
        How many treasures the bundle list holds, or None when nothing can tell yet.

        The list is a table of its own, written after the item: a form that is being validated says what it is
        about to save through `_pending_bundle_size`, a saved item is counted, and an item that has never been
        saved has no list to count.
        """
        pending = getattr(self, "_pending_bundle_size", None)
        if pending is not None:
            return pending
        if self.pk is None:
            return None
        return self.bundle_balls.count()

    def pack_pool(self) -> "models.QuerySet[Ball]":
        """
        The treasures a random pack can hand out right now.

        The same rule as the packs of the pack shop and the vote reward: enabled, tradeable and with a rarity
        above 0, so nothing retired, pack-only or unobtainable slips out of a range that happens to cover it.
        Both bounds are inclusive and an empty one leaves that side open.
        """
        pool = Ball.objects.filter(enabled=True, tradeable=True, rarity__gt=0)
        if self.pack_min_rarity is not None:
            pool = pool.filter(rarity__gte=self.pack_min_rarity)
        if self.pack_max_rarity is not None:
            pool = pool.filter(rarity__lte=self.pack_max_rarity)
        return pool

    @property
    def pack_range_text(self) -> str:
        """The range of a random pack in words, for the shop and the panel: "rarity 75 to 199"."""
        low, high = self.pack_min_rarity, self.pack_max_rarity
        if low is not None and high is not None:
            return f"rarity {low:g} to {high:g}"
        if low is not None:
            return f"rarity {low:g} and above"
        if high is not None:
            return f"rarity {high:g} and below"
        return "any rarity"

    @property
    def paid_in_currency(self) -> bool:
        """Whether this item is paid out of an event pass's wallet rather than in berries."""
        return bool(self.price_currency and self.event_pass_id)

    @property
    def paid_in_battle_coins(self) -> bool:
        """Whether this item is paid with the coins of the battle seasons."""
        return bool(self.price_battle_coins)

    @property
    def asked_price(self) -> int | None:
        """Its price before any discount, in whichever currency it is paid in."""
        if self.paid_in_battle_coins:
            return self.price_battle_coins
        return self.price_currency if self.paid_in_currency else self.prize

    @property
    def cached_special(self) -> "Special | None":
        return specials.get(self.special_id) or self.special if self.special_id else None

    @property
    def sold_out(self) -> bool:
        return self.stock is not None and self.stock <= 0

    @property
    def ended(self) -> bool:
        """
        Whether its end date is behind: it will not be sold again unless that date is changed.
        """
        return self.end_date is not None and self.end_date < timezone.now()

    @property
    def enabled(self) -> bool:
        """
        Checks if this item is active and still in stock.
        """
        if self.sold_out:
            return False
        return (
            (self.start_date or datetime.min.replace(tzinfo=timezone.get_default_timezone()))
            <= timezone.now()
            <= (self.end_date or datetime.max.replace(tzinfo=timezone.get_default_timezone()))
        )

    @property
    def stock_text(self) -> str:
        """
        A short text describing the remaining stock, empty for unlimited items.
        """
        if self.stock is None:
            return ""
        if self.stock <= 0:
            return "Sold out"
        return f"{self.stock} left"

    def clean(self):
        """
        Keep an item coherent: what it sells matches its kind, and it has exactly one price.

        Several prices would mean asking the player which to pay with, which is a menu nobody asked for. Selling
        the same boost both ways is done by making the item twice, which also lets the two have their own
        stock and their own limits.
        """
        errors: dict[str, str] = {}
        if self.kind == self.Kind.BOOST:
            if self.boost_id is None:
                errors["boost"] = "An item that sells a boost has to name one."
            if self.ball_id is not None:
                errors["ball"] = "A boost gives no treasure. Leave this empty."
        elif self.kind == self.Kind.PACK:
            if self.special_id is None:
                errors["special"] = "A random pack has to name the special its treasure is guaranteed to wear."
            if self.ball_id is not None:
                errors["ball"] = "A random pack draws its treasure in the rarity range. Leave this empty."
            if self.boost_id is not None:
                errors["boost"] = "Only an item of kind boost sells a boost. Leave this empty."
            if (
                self.pack_min_rarity is not None
                and self.pack_max_rarity is not None
                and self.pack_min_rarity > self.pack_max_rarity
            ):
                errors["pack_max_rarity"] = (
                    "The maximum is below the minimum, so no treasure can ever come out. The minimum is the "
                    "smaller number: the rare end of the range."
                )
        elif self.kind == self.Kind.BUNDLE:
            if self.ball_id is not None:
                errors["ball"] = "A bundle names its treasures in the bundle list. Leave this empty."
            if self.boost_id is not None:
                errors["boost"] = "Only an item of kind boost sells a boost. Leave this empty."
            size = self._bundle_size()
            if size is not None and size < 2:
                errors["bundle_balls"] = (
                    "A bundle has to hold at least two treasures. To sell a single one, make the item a treasure."
                )
        else:
            if self.ball_id is None:
                errors["ball"] = "An item that sells a treasure has to name one."
            if self.boost_id is not None:
                errors["boost"] = "Only an item of kind boost sells a boost. Leave this empty."
        if self.kind != self.Kind.BUNDLE and self._bundle_size():
            # a list left on another kind would be silently ignored, and read as if it did something
            errors["bundle_balls"] = "Only a bundle reads this list of treasures. Leave it empty."
        if self.kind != self.Kind.PACK:
            # a range left on any other kind would be silently ignored, and read as if it did something
            for bound in ("pack_min_rarity", "pack_max_rarity"):
                if getattr(self, bound) is not None:
                    errors[bound] = "Only a random pack reads a rarity range. Leave this empty."
        if self.prize and self.price_currency:
            errors["price_currency"] = (
                "Give it a price in berries or in a pass's currency, not both. To sell it both ways, make "
                "the item a second time."
            )
        if self.price_battle_coins and (self.prize or self.price_currency):
            errors["price_battle_coins"] = (
                "Give it one price: battle coins, berries or a pass's currency. To sell it both ways, make the "
                "item a second time."
            )
        if self.price_currency and self.event_pass_id is None:
            errors["event_pass"] = "A price in a currency needs the pass whose wallet it comes out of."
        if errors:
            raise ValidationError(errors)  # pyright: ignore[reportArgumentType]

    def __str__(self) -> str:
        return self.name

    class Meta:
        managed = True
        db_table = "merchantitem"


class MerchantInstance(models.Model):
    player = models.OneToOneField(Player, on_delete=models.CASCADE, related_name="merchant")
    items = models.ManyToManyField(MerchantItem, blank=True)
    rotation_ends_at = models.DateTimeField()

    @property
    def rotation_expired(self) -> bool:
        """
        Check if the rotation has ended.
        """
        return self.rotation_ends_at <= timezone.now()

    class Meta:
        managed = True
        db_table = "merchantinstance"


class GlobalShop(models.Model):
    name = models.CharField(max_length=64, unique=True)
    banner = models.ImageField(null=True, blank=True, help_text="An optional promotional banner for this shop.")
    items = models.ManyToManyField(MerchantItem, blank=True)

    announcement_text = models.CharField(
        max_length=256,
        blank=True,
        default="",
        help_text="What the announcement says when this shop is announced in the spawn channels. Left empty, "
        "the shop simply says it has new stock.",
    )
    happy_hour_minutes = models.PositiveIntegerField(
        default=0,
        help_text="How long the discount below runs after the shop is announced, in minutes. 0 turns the happy "
        "hour off.",
    )
    happy_hour_discount_percent = models.PositiveIntegerField(
        default=0,
        validators=(MaxValueValidator(100),),
        help_text="Taken off every price in this shop during the happy hour, in percent.",
    )
    announced_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When this shop was last announced. The happy hour is counted from here, so clearing this "
        "ends it early.",
    )

    class Weekday(models.IntegerChoices):
        MONDAY = 0, "Monday"
        TUESDAY = 1, "Tuesday"
        WEDNESDAY = 2, "Wednesday"
        THURSDAY = 3, "Thursday"
        FRIDAY = 4, "Friday"
        SATURDAY = 5, "Saturday"
        SUNDAY = 6, "Sunday"

    auto_announce_weekday = models.SmallIntegerField(
        choices=Weekday.choices,
        null=True,
        blank=True,
        help_text="Announce this shop by itself every week on this day. Leave empty to only ever announce it by hand.",
    )
    auto_announce_hour = models.PositiveSmallIntegerField(
        default=20,
        validators=(MaxValueValidator(23),),
        help_text="The hour, UTC, of the weekly announcement above. 20 is 8pm UTC, so 9pm in Paris in winter.",
    )

    def due_for_announcement(self, now: datetime) -> bool:
        """
        Whether the weekly announcement should go out right now.

        The check is loose on the minute and strict on the day: the loop runs every few minutes,
        and the last announcement is what stops it from firing again within the same hour.
        """
        if self.auto_announce_weekday is None:
            return False
        if now.weekday() != self.auto_announce_weekday or now.hour != self.auto_announce_hour:
            return False
        return self.announced_at is None or now - self.announced_at >= timedelta(hours=12)

    @property
    def happy_hour_ends_at(self) -> datetime | None:
        """When the discount stops, or None when this shop has no happy hour running."""
        if not (self.announced_at and self.happy_hour_minutes and self.happy_hour_discount_percent):
            return None
        return self.announced_at + timedelta(minutes=self.happy_hour_minutes)

    def discount_now(self) -> int:
        """The discount running in this shop right now, in percent. 0 outside the happy hour."""
        ends_at = self.happy_hour_ends_at
        if ends_at is None or timezone.now() >= ends_at:
            return 0
        return min(self.happy_hour_discount_percent, 100)

    @staticmethod
    def discounted(price: int | None, percent: int) -> int:
        """What `price` costs once `percent` is taken off it."""
        if not price or not percent:
            return price or 0
        return max(0, round(price * (1 - min(percent, 100) / 100)))

    class Meta:
        managed = True
        db_table = "globalshop"


class MerchantPurchase(models.Model):
    """
    How many times one player has bought one merchant item.

    A running count rather than one row per sale: the limit only ever needs the total, and a counter can be
    raised and checked in a single statement, which is what stops two clicks from both slipping through.
    """

    player = models.ForeignKey(Player, on_delete=models.CASCADE, related_name="merchant_purchases")
    player_id: int
    item = models.ForeignKey(MerchantItem, on_delete=models.CASCADE, related_name="purchases")
    item_id: int
    count = models.PositiveIntegerField(default=0, help_text="How many the player has bought so far.")
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"{self.count}x {self.item_id} by {self.player_id}"

    class Meta:
        managed = True
        db_table = "merchantpurchase"
        unique_together = (("player", "item"),)
