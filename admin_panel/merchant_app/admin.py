from typing import TYPE_CHECKING

from currency_app import battle_coins
from django import forms
from django.contrib import admin
from django.db.models import Q
from django.http import HttpRequest
from django.utils import timezone
from django.utils.html import format_html_join
from django.utils.safestring import mark_safe

from bd_models import treasure_value

from .models import GlobalShop, MerchantItem, MerchantSettings

if TYPE_CHECKING:
    from django.db.models import QuerySet


class MerchantSettingsForm(forms.ModelForm):
    """The frame of an event token is picked among the frames of the token treasure rather than typed."""

    event_token_frame = forms.ChoiceField(required=False, label="Event tokens: frame")

    class Meta:
        model = MerchantSettings
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields["event_token_frame"]
        field.help_text = MerchantSettings._meta.get_field("event_token_frame").help_text
        choices = [("", "No frame asked for")]
        if self.instance.pk:
            choices += self.instance.token_frames()
        kept = self.instance.event_token_frame if self.instance.pk else ""
        if kept and kept not in dict(choices):
            # still stored, no longer on the treasure: shown so that saving the page does not silently drop it
            choices.append((kept, f"{kept} (this frame is no longer on the token treasure)"))
        field.choices = choices
        if len(choices) == 1:
            field.help_text += " The token treasure has no frame with an id yet."


@admin.register(MerchantSettings)
class MerchantSettingsAdmin(admin.ModelAdmin):
    form = MerchantSettingsForm

    def has_add_permission(self, request: HttpRequest) -> bool:
        return super().has_add_permission(request) and MerchantSettings.objects.first() is None

    def has_delete_permission(self, request: HttpRequest, obj: MerchantSettings | None = None) -> bool:
        return False


class MerchantItemForm(forms.ModelForm):
    """
    Tells the item how many treasures its bundle list is about to hold.

    The list is saved after the item, so `MerchantItem.clean()` cannot read it from the database while the page
    is being checked: it would count what was there before the edit.
    """

    class Meta:
        model = MerchantItem
        fields = "__all__"

    def clean(self):
        cleaned = super().clean()
        if "bundle_balls" in self.fields:
            picked = (cleaned or {}).get("bundle_balls")
            self.instance._pending_bundle_size = len(picked) if picked is not None else 0
        return cleaned


class SaleStateFilter(admin.SimpleListFilter):
    """Where an item stands today, to find the ones of past events and clear them out in one go."""

    title = "sale state"
    parameter_name = "sale"

    def lookups(self, request: HttpRequest, model_admin: admin.ModelAdmin):
        return [
            ("on", "On sale"),
            ("soon", "Not started yet"),
            ("ended", "Ended"),
            ("sold_out", "Sold out"),
            ("no_shop", "In no global shop"),
        ]

    def queryset(self, request: HttpRequest, queryset: "QuerySet[MerchantItem]"):
        now = timezone.now()
        match self.value():
            case "on":
                return queryset.filter(
                    Q(start_date=None) | Q(start_date__lte=now),
                    Q(end_date=None) | Q(end_date__gte=now),
                    Q(stock=None) | Q(stock__gt=0),
                )
            case "soon":
                return queryset.filter(start_date__gt=now)
            case "ended":
                return queryset.filter(end_date__lt=now)
            case "sold_out":
                return queryset.filter(stock=0)
            case "no_shop":
                return queryset.filter(globalshop=None)
        return queryset


@admin.register(MerchantItem)
class MerchantItemAdmin(admin.ModelAdmin):
    form = MerchantItemForm
    autocomplete_fields = ("ball", "special", "boost", "event_pass", "bundle_balls")
    save_on_top = True
    readonly_fields = ("hotel_value", "pack_contents")
    fieldsets = [
        (None, {"fields": ["name", "kind", "rarity", "stock", "per_player_limit"]}),
        (
            "What it costs",
            {
                "description": "Fill ONE price: berries, the currency of a pass, or battle coins. To sell the "
                "same thing two ways, make the item a second time: each copy then has its own stock and its own "
                "limit per player. An item in battle coins shows up in the global shop it is put in, and never "
                "in the rotation.",
                "fields": ["prize", "event_pass", "price_currency", "price_battle_coins"],
            },
        ),
        (
            "Time range",
            {
                "fields": ["start_date", "end_date"],
                "description": "An optional time range to make the item limited in time. As soon "
                "as the item is loaded in the bot's cache, it will automatically load and unload "
                "at the specified time.",
            },
        ),
        (
            "Rewards",
            {
                "description": "A treasure item needs a treasure, a boost item needs a boost. The other one "
                "stays empty. A random pack needs neither: it needs the special, and its range below. A bundle "
                "needs neither: it needs its list of treasures below, and the special is optional.",
                "fields": ["ball", "special", "hotel_value", "boost"],
            },
        ),
        (
            "Bundle",
            {
                "description": "Read only by an item of kind <em>Several treasures sold together</em>: one "
                "purchase hands over EVERY treasure of this list, one card each, for the single price above. "
                "At least two treasures. With a special picked above, every card of the bundle wears it. The "
                "stock and the limit per player count bundles, not cards. Nothing works a discount out for "
                "you: type the price you want the bundle to cost.",
                "fields": ["bundle_balls"],
            },
        ),
        (
            "Random pack",
            {
                "description": "Read only by an item of kind <em>A random treasure wearing a special</em>: buying "
                "it gives ONE treasure drawn in this rarity range, guaranteed to wear the special picked above. "
                "<strong>A lower rarity number is a rarer treasure</strong>, and both bounds are included. An "
                "empty bound leaves that side open. Example, four packs from the commonest to the rarest: "
                "minimum 200 and no maximum; 75 to 199; 35 to 74; 2 to 34, which keeps the treasures at 1 out. "
                "The commoner treasures of a range come out more often, as they do when they spawn.",
                "fields": ["pack_min_rarity", "pack_max_rarity", "pack_contents"],
            },
        ),
    ]

    list_display = (
        "name",
        "kind",
        "prize",
        "currency_price",
        "rarity",
        "stock",
        "per_player_limit",
        "ball_name",
        "sale_value",
        "special_name",
    )
    list_editable = ("rarity", "prize", "stock")
    list_filter = (SaleStateFilter, "globalshop", "kind", "event_pass", "created_at", "start_date", "end_date")
    list_select_related = ("ball", "special", "boost", "event_pass")

    search_fields = ["name", "pk"]

    @admin.display(description="Hotel value")
    def sale_value(self, obj: MerchantItem):
        """What the Hotel pays for the treasure behind this item, to price it against."""
        if obj.ball_id is None:
            return "-"
        return treasure_value.short_label(obj.ball.rarity)  # pyright: ignore[reportOptionalMemberAccess]

    @admin.display(description="In currency")
    def currency_price(self, obj: MerchantItem):
        if obj.price_battle_coins:
            return battle_coins.format_coins(obj.price_battle_coins)
        if not obj.price_currency:
            return "-"
        event_pass = obj.event_pass
        label = f"{event_pass.currency_emoji} {event_pass.currency_name}".strip() if event_pass else "?"
        return f"{obj.price_currency:,} {label}".strip()

    @admin.display(description="Hotel de Vente")
    def hotel_value(self, obj: MerchantItem | None):
        if obj is None or obj.ball_id is None:
            return "Pick the treasure below and save, and what the Hotel pays for it shows up here."
        lines = treasure_value.detail_lines(obj.ball.rarity)  # pyright: ignore[reportOptionalMemberAccess]
        return format_html_join(mark_safe("<br>"), "{}", ((line,) for line in lines))

    @admin.display(description="In the range right now")
    def pack_contents(self, obj: MerchantItem | None):
        """How many treasures a random pack can hand out today, so an empty range is seen here first."""
        if obj is None or not obj.is_pack:
            return (
                "Only a random pack draws in a range. Pick that kind, the special and the range, save, and how "
                "many treasures the range holds shows up here."
            )
        pool = obj.pack_pool().order_by("rarity", "country")
        count = pool.count()
        if not count:
            return (
                f"NO treasure at {obj.pack_range_text} right now: this pack cannot be bought, the bot refuses "
                "it and charges nothing. Widen the range, or enable a treasure that sits in it."
            )
        rarest, commonest = pool.first(), pool.last()
        lines = [
            f"{count} treasure{'s' if count > 1 else ''} at {obj.pack_range_text} right now, from "
            f"{rarest.country} ({rarest.rarity:g}, the rarest) to {commonest.country} ({commonest.rarity:g}, the "  # pyright: ignore[reportOptionalMemberAccess]
            "commonest).",
            "Counted: enabled, tradeable, rarity above 0. Anything else never comes out of a pack.",
        ]
        if obj.special_id is None:
            lines.append("No special is picked: the bot refuses to sell this pack until one is.")
        return format_html_join(mark_safe("<br>"), "{}", ((line,) for line in lines))

    def get_queryset(self, request: HttpRequest) -> "QuerySet[MerchantItem]":
        return super().get_queryset(request).prefetch_related("bundle_balls")

    @admin.display(description="Name of the ball")
    def ball_name(self, obj: MerchantItem):
        if obj.is_pack:
            return f"Random, {obj.pack_range_text}"
        if obj.is_bundle:
            # sorted here: ordering the relation would throw the prefetch away and query once per row
            return "Bundle: " + ", ".join(sorted(ball.country for ball in obj.bundle_balls.all()))
        if obj.ball_id is None:
            return obj.boost.name if obj.boost_id else "-"  # pyright: ignore[reportAttributeAccessIssue]
        return obj.ball.country  # pyright: ignore[reportOptionalMemberAccess]

    @admin.display(description="Name of the special")
    def special_name(self, obj: MerchantItem):
        return obj.special.name if obj.special else "-"


@admin.register(GlobalShop)
class GlobalShopAdmin(admin.ModelAdmin):
    list_display = ("pk", "name", "item_count", "happy_hour_discount_percent", "auto_announce_weekday", "announced_at")
    search_fields = ("name",)
    filter_horizontal = ("items",)
    save_on_top = True
    fieldsets = [
        (None, {"fields": ["name", "banner", "items"]}),
        (
            "Announcement",
            {
                "description": "The bot posts this in every spawn channel when an admin runs "
                "<code>merchant announce &lt;shop name&gt;</code>, or on the weekly slot below. Saving the shop "
                "here does not announce it: the command or the schedule is what sends the message and starts "
                "the happy hour.",
                "fields": ["announcement_text", "happy_hour_minutes", "happy_hour_discount_percent", "announced_at"],
            },
        ),
        (
            "Weekly schedule",
            {
                "description": "Leave the day empty and the shop is only ever announced by hand. The hour is "
                "UTC, and a shop announced within the last twelve hours is skipped, so the slot cannot fire twice.",
                "fields": ["auto_announce_weekday", "auto_announce_hour"],
            },
        ),
    ]

    @admin.display(description="Number of items")
    def item_count(self, obj: GlobalShop) -> int:
        return obj.items.count()

    def get_queryset(self, request: "HttpRequest") -> "QuerySet[GlobalShop]":
        return super().get_queryset(request).prefetch_related("items")
