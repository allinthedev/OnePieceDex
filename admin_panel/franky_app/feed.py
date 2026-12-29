"""
What is sent to Franky, and the one thing it sends back: the lines it had before this panel held them.

No Discord and no HTTP here; `package.webhook` is the door.
"""

import hashlib
from io import BytesIO
from typing import Any, Callable

from asgiref.sync import sync_to_async
from django.db import transaction
from django.utils import timezone
from PIL import Image, ImageOps

from bd_models.models import Ball, BallGroup

from .models import CATEGORIES, MESSAGE_LIMIT, FrankyLine, FrankyResponse, FrankySettings, FrankyTrigger

VERSION = 1
EMOJI_SIZE = 128
# far more than Franky has, and few enough for one transaction
MAX_IMPORT = 5000


class ImportRefused(Exception):
    """The lines were not taken. The message goes back to Franky."""


# emoji id -> whether it is animated, or None when this bot cannot see that emoji
type EmojiLookup = Callable[[int], bool | None]


def _aliases(ball: Ball) -> list[str]:
    """The other names a treasure is known by, which are what Franky's own lists used to call it."""
    names = [ball.short_name or "", *(ball.catch_names or "").split(";")]
    seen = {ball.country.lower()}
    found = []
    for name in map(str.strip, names):
        if name and name.lower() not in seen:
            seen.add(name.lower())
            found.append(name)
    return found


def _emoji(ball: Ball, animated: EmojiLookup) -> dict[str, Any]:
    """
    Where the picture of a treasure's emoji is. An application's emojis can only be used by itself, so Franky
    makes a copy; `key` changes with the picture, and tells it when to make another.
    """
    moving = animated(ball.emoji_id)
    if moving is not None:
        ending = "gif" if moving else f"png?size={EMOJI_SIZE}"
        url = f"https://cdn.discordapp.com/emojis/{ball.emoji_id}.{ending}"
        return {"key": str(ball.emoji_id), "animated": moving, "url": url}
    # no emoji to copy: the spawn art, made small by this side
    digest = hashlib.sha256(ball.wild_card.name.encode()).hexdigest()[:12]
    return {"key": f"art{digest}", "animated": False, "url": f"/api/franky/art/{ball.pk}"}


def treasures(config: FrankySettings, animated: EmojiLookup) -> dict[str, list[dict[str, Any]]]:
    """The enabled treasures of each of Franky's lists, the rarest first."""
    result = {}
    for category, usual_name in CATEGORIES.items():
        group_id = getattr(config, f"{category}_group_id")
        group = BallGroup.objects.filter(**({"pk": group_id} if group_id else {"name": usual_name})).first()
        rows = group.countryballs.filter(enabled=True).order_by("rarity", "country") if group is not None else []
        result[category] = [
            {
                "id": ball.pk,
                "name": ball.country,
                "aliases": _aliases(ball),
                "rarity": int(ball.rarity) if ball.rarity == int(ball.rarity) else ball.rarity,
                "emoji": _emoji(ball, animated),
            }
            for ball in rows
        ]
    return result


def emoji_ids(config: FrankySettings) -> set[int]:
    """The emojis the feed is about to look up."""
    chosen = [getattr(config, f"{category}_group_id") for category in CATEGORIES]
    names = [name for name, pk in zip(CATEGORIES.values(), chosen) if not pk]
    groups = BallGroup.objects.filter(pk__in=[pk for pk in chosen if pk]) | BallGroup.objects.filter(name__in=names)
    return set(Ball.objects.filter(enabled=True, groups__in=groups).values_list("emoji_id", flat=True))


def payload(config: FrankySettings, animated: EmojiLookup) -> dict[str, Any]:
    """Everything Franky needs. `lines` and `triggers` are null until its own were copied here."""
    lines = triggers = None
    if config.lines_imported_at is not None:
        lines = list(FrankyLine.objects.filter(enabled=True).values_list("text", flat=True))
        triggers = [
            {"words": trigger.word_list, "responses": responses}
            for trigger in FrankyTrigger.objects.filter(enabled=True).prefetch_related("responses")
            # nothing to pick from is nothing to answer
            if (responses := [response.text for response in trigger.responses.all()])
        ]
    return {"version": VERSION, "treasures": treasures(config, animated), "lines": lines, "triggers": triggers}


def _texts(value: Any, what: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(text, str) for text in value):
        raise ImportRefused(f"{what} must be a list of texts")
    if any(len(text) > MESSAGE_LIMIT for text in value):
        raise ImportRefused(f"{what} holds a text of more than {MESSAGE_LIMIT} characters")
    return [text for text in value if text.strip()]


def import_lines(body: Any) -> tuple[int, int]:
    """
    Copy the lines and triggers Franky had. Once: from then on the panel is the only copy, and an old file
    found on Franky's side must not bring back what was deleted here.
    """
    if not isinstance(body, dict) or not isinstance(body.get("triggers"), list):
        raise ImportRefused("lines and triggers are expected")
    lines = _texts(body.get("lines"), "lines")
    triggers = []
    for trigger in body["triggers"]:
        if not isinstance(trigger, dict):
            raise ImportRefused("a trigger must be an object")
        words = [word.strip() for word in _texts(trigger.get("words"), "words")]
        responses = _texts(trigger.get("responses"), "responses")
        if words and responses:
            triggers.append((words, responses))
    if not lines and not triggers:
        raise ImportRefused("there is nothing to copy")
    if len(lines) + sum(len(responses) for _, responses in triggers) > MAX_IMPORT:
        raise ImportRefused(f"more than {MAX_IMPORT} texts")

    with transaction.atomic():
        config = FrankySettings.objects.select_for_update().get(pk=FrankySettings.load().pk)
        if config.lines_imported_at is not None:
            raise ImportRefused("the lines were already copied, the panel holds them now")
        FrankyLine.objects.bulk_create(FrankyLine(text=text) for text in lines)
        for words, responses in triggers:
            row = FrankyTrigger.objects.create(words="\n".join(words))
            FrankyResponse.objects.bulk_create(FrankyResponse(trigger=row, text=text) for text in responses)
        config.lines_imported_at = timezone.now()
        config.save(update_fields=("lines_imported_at",))
    return len(lines), len(triggers)


def art(ball_id: int) -> bytes | None:
    """The spawn art of an enabled treasure at the size of an emoji, or None."""
    ball = Ball.objects.filter(pk=ball_id, enabled=True).first()
    if ball is None:
        return None
    try:
        with Image.open(ball.wild_card.path) as image:
            image.draft("RGB", (EMOJI_SIZE * 2, EMOJI_SIZE * 2))
            small = ImageOps.pad(image.convert("RGBA"), (EMOJI_SIZE, EMOJI_SIZE), color=(0, 0, 0, 0))
    except (OSError, ValueError):
        return None
    output = BytesIO()
    small.save(output, "PNG")
    return output.getvalue()


apayload = sync_to_async(payload)
aemoji_ids = sync_to_async(emoji_ids)
aimport_lines = sync_to_async(import_lines)
aart = sync_to_async(art)
