from typing import TYPE_CHECKING

from django.contrib import admin, messages
from django.utils import timezone
from django.utils.html import format_html, format_html_join

from .detection import scan
from .models import Case, ScanState, TrustedAccount

if TYPE_CHECKING:
    from django.db.models import QuerySet
    from django.http import HttpRequest


@admin.register(Case)
class CaseAdmin(admin.ModelAdmin):
    list_display = (
        "player",
        "kind",
        "severity",
        "score",
        "status",
        "account_count",
        "berries",
        "cards",
        "last_activity",
    )
    list_filter = ("status", "severity", "kind")
    list_select_related = ("player",)
    search_fields = ("player__discord_id", "summary")
    search_help_text = "Search by the Discord ID of the suspected player"
    actions = ("dismiss", "confirm", "reopen", "trust_player")
    show_full_result_count = False

    fields = (
        "player",
        "kind",
        "severity",
        "score",
        "summary",
        "account_table",
        "berries",
        "cards",
        "status",
        "note",
        "first_seen",
        "last_seen",
        "last_activity",
        "reviewed_by",
        "reviewed_at",
    )
    readonly_fields = (
        "player",
        "kind",
        "severity",
        "score",
        "summary",
        "account_table",
        "berries",
        "cards",
        "first_seen",
        "last_seen",
        "last_activity",
        "reviewed_by",
        "reviewed_at",
    )

    def has_add_permission(self, request: "HttpRequest") -> bool:
        return False  # cases come from the scan

    @admin.display(description="Accounts")
    def account_count(self, obj: Case) -> int:
        return len(obj.accounts or [])

    @admin.display(description="Accounts giving to this player")
    def account_table(self, obj: Case):
        rows = format_html_join(
            "",
            "<tr><td>{}{}</td><td>{}</td><td>{} day(s)</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td>"
            "<td>{}</td></tr>",
            (
                (
                    account["discord_id"],
                    " (blacklisted)" if account.get("blacklisted") else "",
                    account["created"][:16].replace("T", " "),
                    account["age_days"],
                    f"{account['berries']:,}",
                    account["cards"],
                    account.get("times") or "",
                    account["first"][:10],
                    account["last"][:10],
                )
                for account in obj.accounts or []
            ),
        )
        return format_html(
            "<table><thead><tr><th>Discord ID</th><th>Account created (UTC)</th><th>Age at first gift</th>"
            "<th>Berries given</th><th>Treasures given</th><th>Hand-overs</th><th>First gift</th>"
            "<th>Last gift</th></tr></thead><tbody>{}</tbody></table>",
            rows,
        )

    def _review(self, request: "HttpRequest", queryset: "QuerySet[Case]", status: str) -> int:
        return queryset.update(status=status, reviewed_by=request.user, reviewed_at=timezone.now())

    @admin.action(description="Dismiss: not cheating (comes back only if more accounts give)")
    def dismiss(self, request: "HttpRequest", queryset: "QuerySet[Case]"):
        count = self._review(request, queryset, Case.Status.DISMISSED)
        self.message_user(request, f"{count} case(s) dismissed.", messages.SUCCESS)

    @admin.action(description="Confirm: cheating (nobody is blacklisted by this)")
    def confirm(self, request: "HttpRequest", queryset: "QuerySet[Case]"):
        count = self._review(request, queryset, Case.Status.CONFIRMED)
        self.message_user(
            request, f"{count} case(s) confirmed. Blacklisting the players is still up to you.", messages.SUCCESS
        )

    @admin.action(description="Put back to review")
    def reopen(self, request: "HttpRequest", queryset: "QuerySet[Case]"):
        count = self._review(request, queryset, Case.Status.OPEN)
        self.message_user(request, f"{count} case(s) back to review.", messages.SUCCESS)

    @admin.action(description="Trust these players: never suspect them again, and remove their cases")
    def trust_player(self, request: "HttpRequest", queryset: "QuerySet[Case]"):
        player_ids = set(queryset.values_list("player_id", flat=True))
        for player_id in player_ids:
            TrustedAccount.objects.get_or_create(
                player_id=player_id, defaults={"note": f"Trusted from a case by {request.user}"}
            )
        Case.objects.filter(player_id__in=player_ids).delete()
        self.message_user(request, f"{len(player_ids)} player(s) trusted, their cases removed.", messages.SUCCESS)

    def save_model(self, request: "HttpRequest", obj: Case, form, change: bool) -> None:
        if "status" in form.changed_data:
            obj.reviewed_by = request.user
            obj.reviewed_at = timezone.now()
        super().save_model(request, obj, form, change)


@admin.register(TrustedAccount)
class TrustedAccountAdmin(admin.ModelAdmin):
    list_display = ("player", "note", "added_at")
    autocomplete_fields = ("player",)
    search_fields = ("player__discord_id", "note")

    def save_model(self, request: "HttpRequest", obj: TrustedAccount, form, change: bool) -> None:
        super().save_model(request, obj, form, change)
        Case.objects.filter(player=obj.player).delete()


@admin.register(ScanState)
class ScanStateAdmin(admin.ModelAdmin):
    list_display = ("__str__", "started_at", "finished_at", "seconds", "open_cases", "error")
    readonly_fields = ("started_at", "finished_at", "seconds", "open_cases", "error")
    actions = ("scan_now",)

    def has_add_permission(self, request: "HttpRequest") -> bool:
        return False

    def has_delete_permission(self, request: "HttpRequest", obj: ScanState | None = None) -> bool:
        return False

    def get_queryset(self, request: "HttpRequest") -> "QuerySet[ScanState]":
        ScanState.load()  # the row exists from the first visit, so that the action has something to tick
        return super().get_queryset(request)

    @admin.action(description="Scan now")
    def scan_now(self, request: "HttpRequest", queryset: "QuerySet[ScanState]"):
        result = scan()
        if result.skipped:
            self.message_user(request, "A scan is already running, try again in a minute.", messages.WARNING)
            return
        self.message_user(
            request,
            f"{result.open_cases} case(s) to review: {result.created} new, {result.reopened} reopened, "
            f"{result.removed} no longer found, {result.closed} closed because the player is blacklisted "
            f"({result.seconds:.1f} s).",
            messages.SUCCESS,
        )
