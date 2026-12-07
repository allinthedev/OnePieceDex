"""
Cheating suspicions: the contract between whatever detects them and the page that lists them.

The panel does not decide what cheating looks like. A detector — living in any app — registers
a function here that returns the cases it currently believes in, and the Suspicions page, the
navigation badge and the dashboard pick them up. With nothing registered the page says so.

    from admin_panel.suspicions import Evidence, Suspicion, register_source

    def alt_farming() -> list[Suspicion]:
        return [
            Suspicion(
                discord_id=123456789012345678,
                kind="Alt farming",
                severity="high",
                score=92,
                summary="Received 41 one-way gifts from 6 accounts created the same week.",
                detected_at=timezone.now(),
                evidence=(Evidence("Trades between them", "/bd_models/trade/?q=..."),),
            )
        ]

    register_source("alt_farming", alt_farming)   # typically from an AppConfig.ready()

A source is called on every page that shows suspicions, so it should read from a table the
detector fills in the background, not run the detection itself.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from django.urls import NoReverseMatch, reverse
from django.utils import timezone

log = logging.getLogger(__name__)

SEVERITIES = ("high", "medium", "low")
SEVERITY_LABELS = {"high": "High", "medium": "Medium", "low": "Low"}


@dataclass(frozen=True, slots=True)
class Evidence:
    """One thing staff can open to check the case: a filtered list, a trade, a ledger view."""

    label: str
    url: str = ""


@dataclass(frozen=True, slots=True)
class Suspicion:
    discord_id: int
    kind: str  # the pattern, in a couple of words: "Alt farming", "Cooldown reset"
    summary: str  # one sentence a moderator can act on
    severity: str = "medium"  # one of SEVERITIES
    score: float | None = None  # 0-100, how sure the detector is; None when it has no such notion
    detected_at: datetime | None = None
    player_pk: int | None = None  # links the case to the player's page when known
    related_discord_ids: tuple[int, ...] = ()  # the other accounts involved
    evidence: tuple[Evidence, ...] = field(default_factory=tuple)


Source = Callable[[], Iterable[Suspicion]]
_sources: dict[str, Source] = {}


def register_source(name: str, source: Source) -> None:
    """Add a detector. Registering the same name again replaces the earlier one."""
    _sources[name] = source


def has_sources() -> bool:
    return bool(_sources)


def collect() -> tuple[list[Suspicion], list[str]]:
    """
    Every case from every source, most severe first, and the names of sources that failed.

    A detector that raises must not take the dashboard down with it, so its error is logged
    and reported by name instead.
    """
    cases: list[Suspicion] = []
    failed: list[str] = []
    for name, source in _sources.items():
        try:
            cases.extend(source())
        except Exception:
            log.exception("Suspicion source %r failed", name)
            failed.append(name)
    cases.sort(
        key=lambda c: (
            SEVERITIES.index(c.severity) if c.severity in SEVERITIES else len(SEVERITIES),
            -(c.score or 0),
            -(c.detected_at.timestamp() if c.detected_at else 0),
        )
    )
    return cases, failed


def count() -> int:
    return len(collect()[0]) if _sources else 0


def player_url(case: Suspicion) -> str:
    if case.player_pk is None:
        return ""
    try:
        return reverse("admin:bd_models_player_change", args=[case.player_pk])
    except NoReverseMatch:
        return ""


def sample_cases() -> list[Suspicion]:
    """Made-up cases, only ever shown behind the page's "sample" switch to preview the layout."""
    now = timezone.now()
    return [
        Suspicion(
            discord_id=318204759163428865,
            kind="Alt farming",
            severity="high",
            score=94,
            summary="Received 41 one-way gifts in 3 days from 6 accounts that never caught anything else.",
            detected_at=now - timedelta(minutes=38),
            related_discord_ids=(902114563377281024, 902114871205566464, 902115220098723840),
            evidence=(Evidence("Gifts received"), Evidence("The 6 giving accounts"), Evidence("Berry ledger")),
        ),
        Suspicion(
            discord_id=771530288419266580,
            kind="Catch bot",
            severity="high",
            score=88,
            summary="212 catches in 24 h with a median reaction of 0.6 s, across 14 servers, with no break over 40 min",
            detected_at=now - timedelta(hours=3),
            evidence=(Evidence("Catches, last 24 h"), Evidence("Reaction times")),
        ),
        Suspicion(
            discord_id=455019873221148702,
            kind="Cooldown reset",
            severity="medium",
            score=71,
            summary="Deleted their data 3 times in 30 days, each within an hour of claiming the daily.",
            detected_at=now - timedelta(hours=9),
            evidence=(Evidence("Data deletions"),),
        ),
        Suspicion(
            discord_id=260718834402607104,
            kind="Uneven trades",
            severity="medium",
            score=64,
            summary="Gave 9 special treasures for nothing to the same player, who listed 7 at auction the same day.",
            detected_at=now - timedelta(days=1, hours=2),
            related_discord_ids=(611874220931358720,),
            evidence=(Evidence("Trades between them"), Evidence("Auction listings")),
        ),
        Suspicion(
            discord_id=689341207756439552,
            kind="Vote farming",
            severity="low",
            score=42,
            summary="Vote rewards claimed 5 times in a week from accounts sharing one vote history.",
            detected_at=now - timedelta(days=2, hours=5),
            evidence=(Evidence("Vote records"),),
        ),
    ]
