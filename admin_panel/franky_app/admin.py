from django.contrib import admin

from .models import CATEGORIES, FrankyLine, FrankyResponse, FrankySettings, FrankyTrigger


@admin.register(FrankySettings)
class FrankySettingsAdmin(admin.ModelAdmin):
    autocomplete_fields = ("fruit_group", "character_group", "ship_group", "weapon_group")
    readonly_fields = ("lines_imported",)
    fieldsets = (
        (
            None,
            {
                "fields": ("enabled", "shared_secret"),
                "description": "Franky reads the treasures, their rarities and emojis, and its lines from here "
                "every few minutes. Nothing is reachable from the internet: the port is only published on the "
                "host's own loopback.",
            },
        ),
        (
            "Its lists",
            {
                "fields": ("fruit_group", "character_group", "ship_group", "weapon_group"),
                "description": "Only <b>enabled</b> treasures are sent, so nothing leaks before it is out. Left "
                "empty, the groups are found by name: " + ", ".join(CATEGORIES.values()) + ".",
            },
        ),
        (
            "Its lines",
            {
                "fields": ("lines_imported",),
                "description": "The lines and triggers Franky already had are copied here by itself, once, the "
                "first time it connects. After that the pages <b>Lines</b> and <b>Triggers</b> are the only copy.",
            },
        ),
    )

    @admin.display(description="Copied from Franky")
    def lines_imported(self, obj: FrankySettings | None) -> str:
        if obj is None or obj.lines_imported_at is None:
            return "Not yet."
        return f"{obj.lines_imported_at:%Y-%m-%d %H:%M} UTC"

    def has_add_permission(self, request):
        # one row, like the other settings pages
        return super().has_add_permission(request) and not FrankySettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(FrankyLine)
class FrankyLineAdmin(admin.ModelAdmin):
    list_display = ("__str__", "enabled")
    list_editable = ("enabled",)
    list_filter = ("enabled",)
    search_fields = ("text",)


class FrankyResponseInline(admin.TabularInline):
    model = FrankyResponse
    extra = 0
    min_num = 1
    validate_min = True


@admin.register(FrankyTrigger)
class FrankyTriggerAdmin(admin.ModelAdmin):
    list_display = ("__str__", "enabled")
    list_editable = ("enabled",)
    list_filter = ("enabled",)
    search_fields = ("words", "responses__text")
    inlines = (FrankyResponseInline,)
