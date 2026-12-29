from django.contrib import admin
from django.db.models import Count

from .models import CATEGORIES, FrankyLine, FrankyQuestion, FrankyQuiz, FrankyResponse, FrankySettings, FrankyTrigger


@admin.register(FrankySettings)
class FrankySettingsAdmin(admin.ModelAdmin):
    autocomplete_fields = ("fruit_group", "character_group", "ship_group", "weapon_group")
    readonly_fields = ("lines_imported", "quizzes_imported")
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
            "Its lines and quizzes",
            {
                "fields": ("lines_imported", "quizzes_imported"),
                "description": "The lines, triggers and quizzes Franky already had are copied here by itself, "
                "once, the first time it connects. After that the pages <b>Lines</b>, <b>Triggers</b>, "
                "<b>Quizzes</b> and <b>Quiz questions</b> are the only copy.",
            },
        ),
    )

    @admin.display(description="Lines copied from Franky")
    def lines_imported(self, obj: FrankySettings | None) -> str:
        at = obj.lines_imported_at if obj is not None else None
        return f"{at:%Y-%m-%d %H:%M} UTC" if at is not None else "Not yet."

    @admin.display(description="Quizzes copied from Franky")
    def quizzes_imported(self, obj: FrankySettings | None) -> str:
        at = obj.quizzes_imported_at if obj is not None else None
        return f"{at:%Y-%m-%d %H:%M} UTC" if at is not None else "Not yet."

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


@admin.register(FrankyQuiz)
class FrankyQuizAdmin(admin.ModelAdmin):
    list_display = ("name", "question_count", "enabled")
    list_editable = ("enabled",)
    search_fields = ("name",)

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(asked=Count("questions"))

    @admin.display(description="Questions", ordering="asked")
    def question_count(self, obj) -> int:
        return obj.asked


@admin.register(FrankyQuestion)
class FrankyQuestionAdmin(admin.ModelAdmin):
    # a page of their own rather than rows of the quiz: a quiz holds hundreds of them
    list_display = ("__str__", "shown_answers", "quiz", "enabled")
    list_editable = ("enabled",)
    list_filter = ("quiz", "enabled")
    list_select_related = ("quiz",)
    search_fields = ("question", "answers")
    autocomplete_fields = ("quiz",)

    @admin.display(description="Answers")
    def shown_answers(self, obj: FrankyQuestion) -> str:
        return " | ".join(obj.answer_list)
