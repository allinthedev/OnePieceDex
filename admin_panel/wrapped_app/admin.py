import json

from django.contrib import admin
from django.http import HttpRequest
from django.urls import NoReverseMatch, reverse
from django.utils.html import format_html

from .models import PlayerWrapped, WrappedEdition


def pretty(value) -> str:
    return format_html(
        '<pre style="white-space: pre-wrap; max-width: 960px">{}</pre>',
        json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True),
    )


def page_url(wrapped: PlayerWrapped) -> str:
    """Where a player's page lives. The plain path is the fallback that keeps the panel standing."""
    try:
        return reverse("wrapped_app:page", args=[wrapped.token])
    except NoReverseMatch:
        return f"/wrapped/{wrapped.token}/"


@admin.register(WrappedEdition)
class WrappedEditionAdmin(admin.ModelAdmin):
    """
    One year in review. The figures are written by `python manage.py wrapped_compute`; what is typed here
    is what no table holds (`manual`) and the switch that lets players in (`published`).
    """

    save_on_top = True
    list_display = ("year", "published", "starts_at", "frozen_at", "computed_at", "pages")
    list_editable = ("published",)
    readonly_fields = ("computed_at", "pages", "community_preview")
    fieldsets = [
        (None, {"fields": ["year", "published"]}),
        (
            "Period",
            {
                "description": "From the start, included, to the freeze, excluded, both in UTC. The freeze "
                "is written by <code>wrapped_compute --freeze</code>; changing it here changes nothing "
                "until the command is run again.",
                "fields": ["starts_at", "frozen_at", "computed_at", "pages"],
            },
        ),
        (
            "Counted by hand",
            {
                "description": "What was counted on Discord and no table holds, as JSON: "
                '<code>{"botMessages": 418486, "bosses": 126, "pings": [{"label": "Spawn Party", '
                '"count": 559}]}</code>. These are laid over the figures worked out below, so a key '
                "typed here wins. Running the command again never touches this field.",
                "fields": ["manual"],
            },
        ),
        (
            "Worked out at the freeze",
            {
                "description": "The year of the whole bot. Read only: run the command again to change it.",
                "fields": ["community_preview"],
            },
        ),
    ]

    @admin.display(description="Pages")
    def pages(self, obj: WrappedEdition | None) -> str:
        if obj is None or obj.pk is None:
            return "None yet."
        return str(obj.wrappeds.count())

    @admin.display(description="Community")
    def community_preview(self, obj: WrappedEdition | None) -> str:
        if obj is None or not obj.community:
            return "Nothing yet: run wrapped_compute."
        return pretty(obj.community)


@admin.register(PlayerWrapped)
class PlayerWrappedAdmin(admin.ModelAdmin):
    """
    The page of one player, as it was frozen. Nothing is edited here: a page is rewritten by running
    `wrapped_compute` again, which keeps its link.
    """

    list_display = ("discord_id", "display_name", "edition", "title_name", "title_rarity", "open_page", "updated_at")
    list_filter = ("edition", "title_rarity")
    list_select_related = ("player", "edition")
    search_fields = ("player__discord_id", "display_name", "title_name")
    search_help_text = "Discord ID of the player, their name at the freeze, or a title."
    fields = (
        "edition",
        "player",
        "discord_id",
        "display_name",
        "avatar_url",
        "title_name",
        "title_rarity",
        "open_page",
        "created_at",
        "updated_at",
        "data_preview",
    )
    readonly_fields = fields

    @admin.display(description="Discord ID", ordering="player__discord_id")
    def discord_id(self, obj: PlayerWrapped) -> str:
        return str(obj.player.discord_id)

    @admin.display(description="Page")
    def open_page(self, obj: PlayerWrapped) -> str:
        link = format_html('<a href="{}" target="_blank" rel="noopener">Open the page</a>', page_url(obj))
        if not obj.edition.published:
            # the page answers "not found" until then, to staff as to anyone
            return format_html("{} (answers once the edition is published)", link)
        return link

    @admin.display(description="Data")
    def data_preview(self, obj: PlayerWrapped) -> str:
        return pretty(obj.data)

    def has_add_permission(self, request: HttpRequest) -> bool:
        # a page only ever comes from the command: one added by hand would be empty
        return False

    def has_change_permission(self, request: HttpRequest, obj: PlayerWrapped | None = None) -> bool:
        return False
