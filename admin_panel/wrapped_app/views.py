"""
The page of a wrapped. Whoever holds the link reads it: there is no account behind it, the token is
the key. So the page is kept out of search engines and shared caches, and sends no referrer along.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.http import Http404
from django.shortcuts import render
from django.views.decorators.http import require_safe

from .models import PlayerWrapped
from .payload import build

if TYPE_CHECKING:
    from django.http import HttpRequest, HttpResponse

PRIVATE_HEADERS = {
    "Cache-Control": "private, no-store",
    "X-Robots-Tag": "noindex, nofollow, noarchive",
    "Referrer-Policy": "no-referrer",
}


def load(token: str) -> PlayerWrapped | None:
    """The wrapped this token opens, once its edition is published."""
    return PlayerWrapped.objects.select_related("edition").filter(token=token, edition__published=True).first()


@require_safe
def page(request: "HttpRequest", token: str) -> "HttpResponse":
    wrapped = load(token)
    if wrapped is None:
        # an unknown token and an edition still under wraps answer alike
        raise Http404
    response = render(request, "wrapped_app/page.html", {"year": wrapped.edition.year, "page": build(wrapped)})
    for header, value in PRIVATE_HEADERS.items():
        response[header] = value
    return response
