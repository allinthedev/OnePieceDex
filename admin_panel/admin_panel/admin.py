from __future__ import annotations

from collections import Counter
from datetime import datetime, time
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from django.contrib import admin
from django.core.cache import cache
from django.template.response import TemplateResponse
from django.urls import path
from django.utils import timezone
from django.utils.dateparse import parse_date

from settings.models import settings

from . import dashboard, suspicions
from .nav import build_nav

if TYPE_CHECKING:
    from django.http import HttpRequest, HttpResponse
    from django.urls import URLPattern, URLResolver

SUSPICION_SUMMARY_KEY = "opdex:suspicions:summary"


def suspicion_summary() -> dict[str, int]:
    """
    How many suspicions are open, in all and per severity, for the menu badge and the overview.

    Asked on every page, so the answer is kept for a minute.
    """
    if not suspicions.has_sources():
        return {"total": 0}
    summary = cache.get(SUSPICION_SUMMARY_KEY)
    if summary is None:
        cases = suspicions.collect()[0]
        summary = {"total": len(cases)} | Counter(case.severity for case in cases)
        cache.set(SUSPICION_SUMMARY_KEY, summary, 60)
    return summary


def detector_stats() -> dict[str, Any] | None:
    """
    What the cheat detector says about itself, when it is installed: new cases, players involved, last scan.

    The detector is its own app and the panel must work without it, so a missing app or a table
    that is not migrated yet simply means there is nothing to show.
    """
    key = "opdex:suspicions:detector"
    stats = cache.get(key)
    if stats is None:
        try:
            from anticheat_app.source import stats as read_stats  # type: ignore[import-not-found]

            raw = read_stats()
        except Exception:
            return None
        now = timezone.now()
        last_scan = raw.get("last_scan")
        stats = {
            "new": int(raw.get("new_since_yesterday") or 0),
            "players": int(raw.get("players") or 0),
            "berries": dashboard.compact(raw.get("berries")),
            "berries_exact": dashboard.exact(raw.get("berries")),
            "has_berries": bool(raw.get("berries")),
            "last_scan": last_scan,
            "last_scan_ago": dashboard.duration(now - last_scan) if last_scan else "",
            "scan_failed": bool(raw.get("scan_error")),
        }
        cache.set(key, stats, 60)
    return stats


def suspicion_count() -> int:
    return suspicion_summary()["total"]


class BallsdexAdminSite(admin.AdminSite):
    site_url = None  # type: ignore
    final_catch_all_view = False
    index_template = "admin/index.html"

    # using properties allows reading settings after startup
    @property
    def site_header(self):
        return f"{settings.bot_name} administration"

    @property
    def site_title(self):
        return f"{settings.bot_name} admin panel"

    def each_context(self, request: "HttpRequest") -> dict[str, Any]:
        context = super().each_context(request)
        context["bot_name"] = settings.bot_name
        if context.get("has_permission"):
            context["nav_parts"] = build_nav(context["available_apps"], request.path, suspicion_count=suspicion_count())
        return context

    def get_urls(self) -> list["URLResolver | URLPattern"]:
        # appended, never prepended: admin_panel/urls.py reaches the login view by its position
        return super().get_urls() + [path("suspicions/", self.admin_view(self.suspicions_view), name="suspicions")]

    def index(self, request: "HttpRequest", extra_context: dict[str, Any] | None = None) -> "HttpResponse":
        now = None
        # ?asof=2026-11-25 shows the page as of the end of that day, to read a restored dump
        if request.user.is_superuser and (day := parse_date(request.GET.get("asof", "") or "")):
            now = datetime.combine(day, time.max, tzinfo=timezone.get_current_timezone())
        data = dashboard.build(now, refresh="refresh" in request.GET)
        count = suspicion_count()
        context = {
            "dash": data,
            "attention": dashboard.attention(data, count),
            "suspicion_count": count,
            "suspicion_severities": [
                {"key": key, "label": suspicions.SEVERITY_LABELS[key], "count": suspicion_summary().get(key, 0)}
                for key in suspicions.SEVERITIES
            ],
            "has_suspicion_sources": suspicions.has_sources(),
            "detector": detector_stats() if suspicions.has_sources() else None,
            "title": "Overview",
        }
        return super().index(request, context | (extra_context or {}))

    def suspicions_view(self, request: "HttpRequest") -> "HttpResponse":
        sample = "sample" in request.GET and request.user.is_superuser
        cases, failed = (suspicions.sample_cases(), []) if sample else suspicions.collect()

        kinds = Counter(case.kind for case in cases)
        by_severity = Counter(case.severity for case in cases)
        severity = request.GET.get("severity", "")
        kind = request.GET.get("kind", "")
        shown = [c for c in cases if (not severity or c.severity == severity) and (not kind or c.kind == kind)]
        now = timezone.now()

        def link(**params: str) -> str:
            query = {"severity": severity, "kind": kind} | params
            if sample:
                query["sample"] = "1"
            pairs = urlencode({k: v for k, v in query.items() if v})
            return f"?{pairs}" if pairs else request.path

        context = self.each_context(request) | {
            "title": "Suspicions",
            "sample": sample,
            "connected": suspicions.has_sources() or sample,
            "failed": failed,
            "total": len(cases),
            "cases": [
                {
                    "case": case,
                    "severity_label": suspicions.SEVERITY_LABELS.get(case.severity, case.severity.title()),
                    "player_url": suspicions.player_url(case),
                    "ago": dashboard.duration(now - case.detected_at) if case.detected_at else "",
                    "score": round(case.score) if case.score is not None else None,
                }
                for case in shown
            ],
            "severities": [
                {
                    "key": key,
                    "label": suspicions.SEVERITY_LABELS[key],
                    "count": by_severity.get(key, 0),
                    "active": severity == key,
                    "url": link(severity="" if severity == key else key),
                }
                for key in suspicions.SEVERITIES
            ],
            "kinds": [
                {"label": name, "count": n, "active": kind == name, "url": link(kind="" if kind == name else name)}
                for name, n in kinds.most_common()
            ],
            "filtered": bool(severity or kind),
            "clear_url": "?sample=1" if sample else request.path,
        }
        return TemplateResponse(request, "admin/suspicions.html", context)
