from typing import TYPE_CHECKING

from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html, format_html_join

from bd_models.models import Ball

from . import formulas
from .models import AugmentedCard, AugmentSettings, AugmentSpecialSurcharge

if TYPE_CHECKING:
    from django.http import HttpRequest
    from django.utils.safestring import SafeString


@admin.register(AugmentSettings)
class AugmentSettingsAdmin(admin.ModelAdmin):
    fieldsets = [
        (None, {"fields": ["enabled"]}),
        (
            "What an augment does",
            {
                "description": (
                    "An augment always works: it adds the steps below to a treasure's attack and health "
                    "bonuses, for good. What bounds it is the number of augments one treasure can take and "
                    "the two ceilings. A treasure's attack is its dex attack plus that bonus in percent, so "
                    "these few points are a real edge in battles and boss fights: keep them few."
                ),
                "fields": ["attack_step", "health_step", "max_augments", "attack_ceiling", "health_ceiling"],
            },
        ),
        (
            "What it costs",
            {
                "description": (
                    "The price follows the treasure's own attack and health, and climbs with every augment "
                    "it has already taken. The table shows what the saved figures come to: save to refresh it. "
                    "A special can add a flat number of berries to every augment of the treasures that wear "
                    "it: those surcharges are listed under the table and are not counted in it."
                ),
                "fields": [
                    "cost_per_stat_point",
                    "min_first_cost",
                    "cost_growth_percent",
                    "price_examples",
                    "special_surcharges",
                ],
            },
        ),
    ]
    readonly_fields = ("price_examples", "special_surcharges")

    def has_add_permission(self, request: "HttpRequest") -> bool:
        return super().has_add_permission(request) and AugmentSettings.objects.first() is None

    def has_delete_permission(self, request: "HttpRequest", obj: AugmentSettings | None = None) -> bool:
        return False

    @admin.display(description="What that comes to")
    def price_examples(self, obj: AugmentSettings) -> "SafeString | str":
        """The price of each augment and of all of them, from the strongest treasure of the dex to the weakest."""
        if obj.pk is None:
            return "Save the settings once to see the prices they give."
        balls = sorted(Ball.objects.only("country", "attack", "health"), key=formulas.stat_points, reverse=True)
        if not balls:
            return "There is no treasure in the dex yet."
        # the strongest, one in the top tenth, the middle one and the weakest; a dict so that a dex of
        # three treasures does not list the same one twice
        examples = {ball.pk: ball for ball in (balls[0], balls[len(balls) // 10], balls[len(balls) // 2], balls[-1])}
        rows = format_html_join(
            "",
            "<tr><td>{}</td><td>{}</td><td>{}</td><td><b>{}</b></td></tr>",
            (
                (
                    ball.country,
                    f"{ball.attack} / {ball.health}",
                    " · ".join(f"{formulas.cost(obj, ball, level):,}" for level in range(obj.max_augments)),
                    f"{formulas.total_cost(obj, ball):,}",
                )
                for ball in examples.values()
            ),
        )
        return format_html(
            "<table><thead><tr><th>Treasure</th><th>Attack / health</th><th>Each augment, in berries</th>"
            "<th>All {} of them</th></tr></thead><tbody>{}</tbody></table>",
            obj.max_augments,
            rows,
        )

    @admin.display(description="Surcharges per special")
    def special_surcharges(self, obj: AugmentSettings) -> "SafeString":
        """What each listed special adds to an augment, and the way to the page where that is edited."""
        rows = AugmentSpecialSurcharge.objects.select_related("special").order_by("extra_berries", "special__name")
        listed = format_html_join(", ", "{} +{}", ((row.special.name, f"{row.extra_berries:,}") for row in rows))
        return format_html(
            '{} <a href="{}">Edit the surcharges</a>',
            format_html("{}.", listed) if listed else "No special adds anything to the price of an augment yet.",
            reverse("admin:augment_app_augmentspecialsurcharge_changelist"),
        )


@admin.register(AugmentSpecialSurcharge)
class AugmentSpecialSurchargeAdmin(admin.ModelAdmin):
    """
    The specials that make an augment dearer, and by how much. One line per special, added and removed
    freely: /augment reads the table at every prompt and again at every confirmation, so a change is
    live at once and a prompt left open across it is refused instead of charged.
    """

    autocomplete_fields = ("special",)
    list_display = ("special", "extra_berries")
    list_editable = ("extra_berries",)
    list_select_related = ("special",)
    ordering = ("extra_berries", "special__name")
    search_fields = ("special__name",)


@admin.register(AugmentedCard)
class AugmentedCardAdmin(admin.ModelAdmin):
    """
    The augments each treasure has taken. Written by /augment; here to look things up and to put right
    what went wrong, since changing a row moves neither the treasure's stats nor anybody's berries.
    """

    autocomplete_fields = ("instance",)
    list_display = ("instance", "owner", "level", "attack_added", "health_added", "berries_spent", "updated_at")
    list_select_related = ("instance__ball", "instance__player")
    readonly_fields = ("updated_at",)
    ordering = ("-updated_at",)
    search_fields = ("instance__ball__country", "instance__player__discord_id")
    search_help_text = "Search by treasure name or by the owner's Discord ID"

    @admin.display(description="Owner", ordering="instance__player__discord_id")
    def owner(self, obj: AugmentedCard) -> str:
        return str(obj.instance.player)
