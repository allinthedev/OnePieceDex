from typing import TYPE_CHECKING

from django.contrib import admin
from django.db.models import Count
from django.utils import timezone

from .models import Prize, RedeemCode, RedeemSettings, Redemption, ShopDiscount

if TYPE_CHECKING:
    from django.http import HttpRequest


@admin.register(RedeemSettings)
class RedeemSettingsAdmin(admin.ModelAdmin):
    fieldsets = [
        (
            "Hidden codes",
            {
                "fields": [
                    "hidden_enabled",
                    "spawn_chance",
                    "catch_chance",
                    "max_per_day",
                    "valid_minutes",
                    "main_server_only",
                ],
                "description": "Now and then the bot adds a code to a spawn or catch message, and the first player "
                "to type it in /redeem gets it. It gives one of the <b>Prizes</b> with a hidden weight above 0 or a "
                "chance of its own: with none, nothing is hidden. A prize can also be kept for some treasures, "
                "groups or specials.",
            },
        ),
        ("What players read", {"fields": ["words", "digits", "text", "announce_finds"]}),
        ("Against guessing", {"fields": ["wrong_tries", "wrong_minutes"]}),
    ]

    def has_add_permission(self, request: "HttpRequest") -> bool:
        return super().has_add_permission(request) and not RedeemSettings.objects.exists()

    def has_delete_permission(self, request: "HttpRequest", obj: RedeemSettings | None = None) -> bool:
        return False


@admin.register(Prize)
class PrizeAdmin(admin.ModelAdmin):
    save_as = True
    list_display = (
        "name",
        "announced_as",
        "hidden_weight",
        "hidden_chance",
        "berries_max",
        "reward",
        "discount_percent",
    )
    list_editable = ("hidden_weight", "hidden_chance")
    list_select_related = ("reward",)
    search_fields = ("name", "announced_as")
    autocomplete_fields = ("reward", "only_balls", "only_groups", "only_specials")
    fieldsets = [
        (None, {"fields": ["name", "announced_as"]}),
        (
            "Hidden codes",
            {
                "fields": [
                    "hidden_weight",
                    "hidden_chance",
                    "only_balls",
                    "only_groups",
                    "only_specials",
                    "hidden_uses",
                    "hidden_uses_per_player",
                ],
                "description": "Only for the codes the bot hides by itself. A code you write has its own limits.",
            },
        ),
        ("Berries", {"fields": ["berries_min", "berries_max"]}),
        (
            "Treasures",
            {
                "fields": ["reward", "event_pass"],
                "description": "The + next to the list makes a new bundle. Each of its lines is a treasure of your "
                "choice or one drawn from a group or a rarity range, and carries the special and the frame you want.",
            },
        ),
        (
            "Shop discount",
            {
                "fields": ["discount_percent", "discount_shop", "discount_items", "discount_days"],
                "description": "It does not add up with a happy hour: the bigger of the two is used.",
            },
        ),
    ]


@admin.register(RedeemCode)
class RedeemCodeAdmin(admin.ModelAdmin):
    save_on_top = True
    list_display = (
        "code",
        "prize",
        "origin",
        "used",
        "state",
        "show_spawn_chance",
        "show_catch_chance",
        "expires_at",
        "created_at",
    )
    list_filter = ("origin", "enabled", "prize")
    list_select_related = ("prize",)
    search_fields = ("code", "prize__name")
    autocomplete_fields = ("prize",)
    readonly_fields = ("origin", "guild_id", "created_at")
    fieldsets = [
        (None, {"fields": ["code", "prize", "enabled"]}),
        ("Limits", {"fields": ["uses_per_player", "max_uses", "starts_at", "expires_at"]}),
        (
            "Show it in the messages",
            {
                "fields": ["show_spawn_chance", "show_catch_chance"],
                "description": "The bot adds this code, as you wrote it, to some spawn or catch messages while it "
                "works, with the text of the <b>Redeem settings</b>. Everybody sees the same code, so its uses per "
                "player hold. Two settings still apply: main server only, and the treasures, groups or specials its "
                "prize is kept for. Give its prize a hidden weight of 0, or the bot also makes its own codes for it.",
            },
        ),
        ("Where it comes from", {"fields": ["origin", "guild_id", "created_at"]}),
    ]

    def get_queryset(self, request: "HttpRequest"):
        return super().get_queryset(request).annotate(_used=Count("redemptions"))

    @admin.display(description="Used", ordering="_used")
    def used(self, obj: RedeemCode) -> str:
        used = obj._used  # pyright: ignore[reportAttributeAccessIssue]
        return f"{used} / {obj.max_uses}" if obj.max_uses is not None else str(used)

    @admin.display(description="State")
    def state(self, obj: RedeemCode) -> str:
        now = timezone.now()
        if not obj.enabled:
            return "Off"
        if obj.expires_at and now >= obj.expires_at:
            return "Expired"
        if obj.max_uses is not None and obj._used >= obj.max_uses:  # pyright: ignore[reportAttributeAccessIssue]
            return "Used up"
        if obj.starts_at and now < obj.starts_at:
            return "Not started"
        return "Working"


@admin.register(Redemption)
class RedemptionAdmin(admin.ModelAdmin):
    """Who used what, and what came out. A record: nothing here is edited."""

    list_display = ("redeemed_at", "code", "player", "summary")
    list_select_related = ("code", "player")
    search_fields = ("code__code", "player__discord_id")
    date_hierarchy = "redeemed_at"

    def has_add_permission(self, request: "HttpRequest") -> bool:
        return False

    def has_change_permission(self, request: "HttpRequest", obj: Redemption | None = None) -> bool:
        return False


@admin.register(ShopDiscount)
class ShopDiscountAdmin(admin.ModelAdmin):
    list_display = ("player", "percent", "shop", "items_left", "expires_at", "created_at")
    list_select_related = ("player", "shop")
    search_fields = ("player__discord_id",)
    autocomplete_fields = ("player",)
