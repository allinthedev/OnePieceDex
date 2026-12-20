"""
What the panel's Suspicions page reads: the open cases, already worked out.

The page asks on every load, so this only reads the table. When the last scan is older than `SCAN_EVERY`, a
scan is started on the side, in a thread of the panel, and the page shows the cases as they were until it is
done. Nothing else has to be scheduled anywhere.
"""

from __future__ import annotations

import logging
import threading
from datetime import timedelta
from urllib.parse import urlencode

from django.db import connection
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from .models import Case, ScanState

log = logging.getLogger(__name__)

SCAN_EVERY = timedelta(minutes=30)
GIVE_UP_AFTER = timedelta(minutes=10)  # a scan started longer ago than this is taken for dead
RELATED_SHOWN = 6

_starting = threading.Lock()


def _scan_in_thread() -> None:
    from .detection import scan

    try:
        scan()
    except Exception as error:
        log.exception("The cheating scan failed")
        try:
            ScanState.objects.filter(pk=1).update(error=f"{type(error).__name__}: {error}"[:2000])
        except Exception:
            log.exception("Could not record the failure of the cheating scan")
    finally:
        connection.close()


def refresh_if_stale() -> bool:
    """Start a scan on the side when the last one is old. True when one was started."""
    if not _starting.acquire(blocking=False):
        return False
    try:
        now = timezone.now()
        state = ScanState.load()
        running = (
            state.started_at is not None
            and (state.finished_at is None or state.finished_at < state.started_at)
            and now - state.started_at < GIVE_UP_AFTER
        )
        fresh = state.finished_at is not None and now - state.finished_at < SCAN_EVERY
        if running or (fresh and not state.error):
            return False
        # written here, not only by the scan, so that the next page load does not start a second one
        ScanState.objects.filter(pk=1).update(started_at=now)
        threading.Thread(target=_scan_in_thread, name="anticheat-scan", daemon=True).start()
        return True
    finally:
        _starting.release()


def _url(name: str, *args: object, **query: object) -> str:
    try:
        url = reverse(name, args=args)
    except NoReverseMatch:
        return ""
    return f"{url}?{urlencode(query)}" if query else url


def open_cases() -> list:
    from admin_panel.suspicions import Evidence, Suspicion

    refresh_if_stale()
    cases = []
    for case in Case.objects.filter(status=Case.Status.OPEN).select_related("player"):
        accounts = case.accounts or []
        evidence = [
            Evidence(
                f"The case and its {len(accounts)} account{'' if len(accounts) == 1 else 's'}",
                _url("admin:anticheat_app_case_change", case.pk),
            )
        ]
        if accounts:
            evidence.append(
                Evidence(
                    "Trades with the biggest giver",
                    _url("admin:bd_models_trade_changelist", q=f"{case.player.discord_id} {accounts[0]['discord_id']}"),
                )
            )
        evidence.append(
            Evidence(
                "Berries received",
                _url(
                    "admin:currency_app_berrytransaction_changelist",
                    q=case.player.discord_id,
                    reason__exact="give_received",
                ),
            )
        )
        cases.append(
            Suspicion(
                discord_id=case.player.discord_id,
                kind=case.get_kind_display(),
                summary=case.summary,
                severity=case.severity,
                score=case.score,
                detected_at=case.first_seen,
                player_pk=case.player_id,
                related_discord_ids=tuple(int(account["discord_id"]) for account in accounts[:RELATED_SHOWN]),
                evidence=tuple(evidence),
            )
        )
    return cases


def stats() -> dict:
    """Figures for the dashboard, from the table alone: open cases by severity, the new ones, what they rest on."""
    from django.db.models import Count, Sum

    opened = Case.objects.filter(status=Case.Status.OPEN)
    by_severity = dict(opened.values_list("severity").annotate(count=Count("pk")))
    state = ScanState.load()
    return {
        "open": sum(by_severity.values()),
        "by_severity": {key: by_severity.get(key, 0) for key in Case.Severity.values},
        "players": opened.values("player_id").distinct().count(),
        "new_since_yesterday": opened.filter(first_seen__gte=timezone.now() - timedelta(days=1)).count(),
        "berries": opened.filter(kind=Case.Kind.ALT_FARM).aggregate(total=Sum("berries"))["total"] or 0,
        "last_scan": state.finished_at,
        "scan_error": state.error,
    }
