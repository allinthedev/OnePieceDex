from typing import TYPE_CHECKING

import yaml
from django import forms
from django.contrib import admin, messages
from django.db import models
from django.forms import widgets
from django.utils.html import format_html
from django_admin_action_forms import AdminActionForm, action_with_form

from .models import CommandSwitch, PromptMessage, Settings, Tip
from .services.yml_import import import_settings_from_yaml

if TYPE_CHECKING:
    from django.core.files.uploadedfile import UploadedFile
    from django.db.models import QuerySet
    from django.http import HttpRequest


class YAMLImportForm(AdminActionForm):
    file = forms.FileField(widget=forms.ClearableFileInput(attrs={"accept": ".yml,.yaml"}), allow_empty_file=False)


class PromptInline(admin.TabularInline):
    model = PromptMessage
    formfield_overrides = {models.TextField: {"widget": widgets.Textarea({"rows": 2, "cols": 60})}}
    extra = 0
    classes = ("collapse",)
    ordering = ("category",)


@admin.register(Tip)
class TipAdmin(admin.ModelAdmin):
    search_help_text = """Tips are displayed in a box below spawn messages, one picked at random.
{collectible} is the collectible name.
{collectibles} is the plural collectible name.
{bot} is the bot's name.
</command name> mentions a slash command, e.g. </balls list> or </about>"""

    formfield_overrides = {models.TextField: {"widget": widgets.Textarea({"rows": 2, "cols": 60})}}

    list_display = ("message", "enabled", "rarity")
    list_editable = ("message", "enabled", "rarity")

    list_filter = ("enabled",)
    exclude = ("settings", "id")

    # otherwise, message is link
    list_display_links = None

    search_fields = ("message",)

    list_per_page = 100

    def save_model(self, request, obj, form, change):
        if obj.settings_id is None:
            obj.settings = Settings.objects.first()
        super().save_model(request, obj, form, change)


class CommandSwitchForm(forms.ModelForm):
    class Meta:
        model = CommandSwitch
        fields = ("enabled", "hidden")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if " " in self.instance.name and "hidden" in self.fields:
            # Discord takes a command whole: one of its subcommands can only be turned off
            self.fields["hidden"].disabled = True
            self.fields["hidden"].widget = forms.HiddenInput()


@admin.register(CommandSwitch)
class CommandSwitchAdmin(admin.ModelAdmin):
    """
    Which commands players can use. The bot fills the list when it starts and reads the boxes every half minute.
    """

    search_help_text = """Untick "enabled" and the command answers that it is disabled, its subcommands included.
Tick "hidden" and it also leaves the list Discord shows, which can take a few minutes.
The bot follows within half a minute, no restart needed. Buttons on messages already sent keep working."""

    list_display = ("command", "description", "enabled", "hidden")
    list_editable = ("enabled", "hidden")
    list_display_links = None
    list_filter = ("enabled", "hidden")
    search_fields = ("name", "description")
    list_per_page = 300
    actions = ("turn_on", "turn_off")

    @admin.display(description="Command", ordering="name")
    def command(self, obj: CommandSwitch):
        depth = obj.name.count(" ")
        if not depth:
            return format_html("<b>/{}</b>", obj.name)
        return format_html('<span style="padding-left: {}em">/{}</span>', depth * 2, obj.name)

    def get_queryset(self, request):
        return super().get_queryset(request).filter(present=True)

    def get_changelist_form(self, request, **kwargs):
        return CommandSwitchForm

    def has_add_permission(self, request) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False

    @admin.action(description="Turn the selected commands on", permissions=("change",))
    def turn_on(self, request, queryset):
        count = queryset.update(enabled=True, hidden=False)
        self.message_user(request, f"{count} turned on. The bot follows within half a minute.")

    @admin.action(description="Turn the selected commands off", permissions=("change",))
    def turn_off(self, request, queryset):
        count = queryset.update(enabled=False)
        self.message_user(request, f"{count} turned off. The bot follows within half a minute.")


@admin.register(Settings)
class SettingsAdmin(admin.ModelAdmin):
    save_on_top = True
    formfield_overrides = {models.TextField: {"widget": widgets.TextInput}}
    inlines = (PromptInline,)
    fieldsets = [
        (None, {"fields": ("bot_token", "prefix")}),
        (
            "Bot personalization",
            {
                "description": "Important fields you should customize to make this bot your own",
                "fields": (
                    "collectible_name",
                    "plural_collectible_name",
                    "bot_name",
                    "balls_slash_name",
                    "site_base_url",
                    "embed_color",
                ),
            },
        ),
        (
            "Currency support",
            {
                "description": "The bot provides a basic currency feature but is disabled by default, "
                "unless you configure the values below. It is recommended that you keep it disabled unless you have "
                "3rd-party integrations that will make use of the currency.\n"
                "Only admin commands and trade support are included in the core bot for now.",
                "fields": (
                    "currency_name",
                    "currency_plural_name",
                    "currency_symbol",
                    "currency_symbol_before",
                    "currency_emoji_id",
                    "battle_coin_name",
                    "battle_coin_plural_name",
                    "battle_coin_emoji",
                ),
                "classes": ("collapse",),
            },
        ),
        (
            "Advanced personalization",
            {
                "description": "Advanced options to further personalize your bot",
                "fields": (
                    "favorited_collectible_emoji",
                    "max_favorites",
                    "max_attack_bonus",
                    "max_health_bonus",
                    "spawn_chance_min",
                    "spawn_chance_max",
                    "show_rarity",
                    "tip_chance",
                    "tip_position",
                    "tip_container",
                    "pass_auto_claim",
                    "spawn_manager",
                ),
                "classes": ("collapse",),
            },
        ),
        (
            "Catch button",
            {
                "description": "The button of the spawn messages: while it can be caught, once caught, and once it "
                "left without being caught. Discord only allows these 4 colors for buttons. Use the reloadconf "
                "command of the bot to apply the changes to the next spawns.",
                "fields": (
                    ("catch_button_label", "catch_button_color", "catch_button_emoji"),
                    ("caught_button_label", "caught_button_color", "caught_button_emoji"),
                    ("despawned_button_label", "despawned_button_color", "despawned_button_emoji"),
                ),
                "classes": ("collapse",),
            },
        ),
        (
            "/about",
            {
                "description": "These fields will personalize the /about command",
                "fields": (
                    "about_description",
                    "discord_invite",
                    "terms_of_service",
                    "privacy_policy",
                    "repository",
                    "artist_credits_url",
                ),
            },
        ),
        (
            "Ownership and administration",
            {
                "description": "Configure how administrative actions must be handled.",
                "fields": ("main_server_id", "admin_channel_ids", "webhook_logging", "team_owners", "coowners"),
            },
        ),
        (
            "Login with Discord",
            {
                "description": "Configure this to login to this panel using Discord OAuth2",
                "fields": ("client_id", "client_secret"),
            },
        ),
        (
            "Advanced",
            {
                "description": "Advanced settings, only use if you know what those settings mean",
                "classes": ("collapse",),
                "fields": ("sentry_dsn", "sentry_env"),
            },
        ),
    ]
    actions = ("import_yaml",)

    # disallow creating more than one instance
    def has_add_permission(self, request: "HttpRequest") -> bool:
        return super().has_add_permission(request) and Settings.objects.first() is None

    # and disallow deleting the singleton
    def has_delete_permission(self, request: "HttpRequest", obj: Settings | None = None) -> bool:
        return False

    @action_with_form(YAMLImportForm, description="Import YAML settings")
    def import_yaml(self, request: "HttpRequest", queryset: "QuerySet[Settings]", data: dict):
        if queryset.count() != 1:
            self.message_user(request, "You cannot select multiple entries", messages.ERROR)
            return
        s = queryset.get()

        file: "UploadedFile" = data["file"]
        content: dict = yaml.load(file, yaml.Loader)
        import_settings_from_yaml(content, s)

        self.message_user(request, "Settings imported!", messages.SUCCESS)
