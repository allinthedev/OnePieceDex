from typing import TYPE_CHECKING, Any

from django.contrib import admin
from django.forms import Textarea
from django.utils.safestring import mark_safe

from ..models import Special
from .mixins import RendererDropdownAdminMixin

if TYPE_CHECKING:
    from django.db.models import Field
    from django.http import HttpRequest


@admin.register(Special)
class SpecialAdmin(RendererDropdownAdminMixin):
    save_on_top = True
    fieldsets = [
        (
            None,
            {
                "fields": [
                    "name",
                    "catch_phrase",
                    "rarity",
                    "emoji",
                    "background",
                    "layer",
                    "animation",
                    "credits",
                    "credits_colour",
                ]
            },
        ),
        (
            "Time range",
            {
                "fields": ["start_date", "end_date"],
                "description": "An optional time range to make the event limited in time. As soon "
                "as the event is loaded in the bot's cache, it will automatically load and unload "
                "at the specified time.",
            },
        ),
        (
            "Advanced",
            {
                "fields": ["tradeable", "hidden", "counts_toward_collectors", "renderer"],
                "classes": ["collapse"],
                "description": "A special given to collector cards is normally left out of every collector "
                "requirement that does not name it, so a card cannot be the treasure it asks for. "
                '"Counts for collectors" hands that back.',
            },
        ),
    ]

    list_display = [
        "name",
        "pk",
        "emoji_display",
        "layer",
        "start_date",
        "end_date",
        "rarity",
        "hidden",
        "counts_toward_collectors",
    ]
    list_editable = ["hidden", "rarity", "counts_toward_collectors"]
    list_filter = ["hidden", "tradeable", "counts_toward_collectors"]

    search_fields = ["name", "catch_phrase", "pk"]

    @admin.display(description="Emoji")
    def emoji_display(self, obj: Special):
        return (
            mark_safe(
                f'<img src="https://cdn.discordapp.com/emojis/{obj.emoji}.png?size=40" title="ID: {obj.emoji}" />'
            )
            if obj.emoji and obj.emoji.isdigit()
            else obj.emoji
        )

    def formfield_for_dbfield(
        self, db_field: "Field[Any, Any]", request: "HttpRequest | None", **kwargs: Any
    ) -> "Field[Any, Any] | None":
        if db_field.name == "catch_phrase":
            kwargs["widget"] = Textarea()
        return super().formfield_for_dbfield(db_field, request, **kwargs)  # type: ignore
