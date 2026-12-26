"""
The staff pages of the shop: the boosts that exist, what is on sale, what is running and what has been sold.
"""

from typing import TYPE_CHECKING

from django import forms
from django.contrib import admin, messages
from django.utils import timezone
from django.utils.safestring import mark_safe

from settings.models import settings

from .boosts import describe, new_run
from .models import ActiveBoost, Boost

if TYPE_CHECKING:
    from django.db.models import QuerySet
    from django.http import HttpRequest


@admin.register(Boost)
class BoostAdmin(admin.ModelAdmin):
    """
    The boosts staff have set up. One of these is not on sale by itself: an offer in a shop points at it.
    """

    save_on_top = True
    list_display = ("name", "kind", "magnitude", "duration_minutes", "special", "enabled")
    list_filter = ("kind", "enabled")
    search_fields = ("name", "description")
    autocomplete_fields = ("special",)
    fieldsets = [
        (None, {"fields": ["name", "emoji", "kind", "description", "enabled"]}),
        (
            "How strong, how long",
            {
                "fields": ["magnitude", "duration_minutes"],
                "description": "Buying a boost whose kind is already running adds its minutes to what is left "
                "rather than starting a second one. Boosts of different kinds all run at once.",
            },
        ),
        (
            "Chance of a special",
            {
                "fields": ["special"],
                "description": "Only read by a boost of that kind. Name the special whose chance goes up — the "
                "Christmas one — so the hour raises that and nothing else.",
            },
        ),
        (
            "A burst of spawns",
            {
                "fields": ["spawns", "channel_id"],
                "description": "Only read by a boost of that kind. The burst goes out on the main server, in "
                "the channel named here or in its spawn channel.",
            },
        ),
        ("Announcement", {"fields": ["announce"]}),
    ]

    @admin.display(description="What it does")
    def effect(self, obj: Boost) -> str:
        return describe(obj.kind, obj.magnitude, obj.spawns)


class ScheduleBoostForm(forms.ModelForm):
    """Picking a boost and the moment it starts. Everything else is copied from the boost."""

    class Meta:
        model = ActiveBoost
        fields = ("boost", "started_at")
        labels = {"started_at": "Starts at"}
        help_texts = {
            "boost": "How strong it is, how long it runs and where it spawns are read from it now: changing the "
            "boost afterwards does not change what is scheduled.",
            "started_at": "UTC. Midnight in Paris is 23:00 the day before in winter. A time already gone by starts "
            "the boost right away.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["boost"].required = True
        self.fields["boost"].queryset = Boost.objects.filter(enabled=True)  # type: ignore[attr-defined]


@admin.register(ActiveBoost)
class ActiveBoostAdmin(admin.ModelAdmin):
    """
    The boosts running right now, and the ones scheduled for later: adding one here is how staff schedule it.

    The bot rebuilds its own picture of these every half minute, so starting or stopping one takes up to that
    long to be felt.
    """

    list_display = ("label", "kind", "magnitude", "started_at", "ends_at", "state", "bought_by")
    list_filter = ("kind", "started_at")
    readonly_fields = ("boost", "kind", "magnitude", "special", "bought_by")
    actions = ("stop_now", "announce_again")
    date_hierarchy = "started_at"

    def get_form(self, request: "HttpRequest", obj: ActiveBoost | None = None, change: bool = False, **kwargs):
        if obj is None:
            kwargs["form"] = ScheduleBoostForm
        return super().get_form(request, obj, change=change, **kwargs)

    def get_fields(self, request: "HttpRequest", obj: ActiveBoost | None = None):
        if obj is None:
            return ("boost", "started_at")
        return super().get_fields(request, obj)

    def get_readonly_fields(self, request: "HttpRequest", obj: ActiveBoost | None = None):
        if obj is None:
            return ()
        # the start can still be moved while the boost is waiting for it
        if obj.started_at > timezone.now():
            return self.readonly_fields
        return (*self.readonly_fields, "started_at")

    def save_model(self, request: "HttpRequest", obj: ActiveBoost, form: forms.ModelForm, change: bool):
        now = timezone.now()
        if not change:
            assert obj.boost
            run = new_run(obj.boost, max(obj.started_at, now))
            for field in ActiveBoost._meta.concrete_fields:
                if not field.primary_key:
                    setattr(obj, field.attname, getattr(run, field.attname))
            if not settings.main_server_id:
                self.message_user(
                    request, "No main server is set in the settings: this boost will do nothing.", messages.WARNING
                )
        elif "started_at" in form.changed_data and "ends_at" not in form.changed_data:
            # moving the start moves the whole boost, rather than making it longer or shorter
            obj.ends_at += obj.started_at - form.initial["started_at"]
        super().save_model(request, obj, form, change)

    @admin.display(description="State")
    def state(self, obj: ActiveBoost):
        if obj.is_live():
            return mark_safe("<span style='color: green'><b>Running</b></span>")
        return "Over" if obj.ends_at <= timezone.now() else "Scheduled"

    @admin.action(description="Stop the selected boosts now")
    def stop_now(self, request: "HttpRequest", queryset: "QuerySet[ActiveBoost]"):
        count = queryset.filter(ends_at__gt=timezone.now()).update(ends_at=timezone.now())
        self.message_user(
            request,
            f"{count} stopped. The bot picks it up within half a minute.",
            messages.SUCCESS if count else messages.WARNING,
        )

    @admin.action(description="Announce the selected boosts again")
    def announce_again(self, request: "HttpRequest", queryset: "QuerySet[ActiveBoost]"):
        count = queryset.update(announced_at=None)
        self.message_user(request, f"{count} will be announced again.", messages.SUCCESS)
