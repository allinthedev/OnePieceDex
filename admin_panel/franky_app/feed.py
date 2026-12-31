"""
What is sent to Franky, and what it sends back once: the lines and quizzes it had before this panel held them.

No Discord and no HTTP here; `package.webhook` is the door.
"""

import hashlib
from io import BytesIO
from typing import Any, Callable

from asgiref.sync import sync_to_async
from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone
from PIL import Image, ImageOps

from bd_models.models import Ball, BallGroup
from bd_models.treasure_value import value_of

from .models import (
    CATEGORIES,
    MESSAGE_LIMIT,
    QUIZ_NAME_LIMIT,
    FrankyLine,
    FrankyQuestion,
    FrankyQuiz,
    FrankyResponse,
    FrankySettings,
    FrankyTrigger,
)

VERSION = 1
EMOJI_SIZE = 128
# far more than Franky has, and few enough for one transaction
MAX_IMPORT = 5000


class ImportRefused(Exception):
    """What Franky sent was not taken. The message goes back to Franky."""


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


def _refused_by_buggy() -> set[int]:
    """The treasures staff told the Hotel never to buy."""
    try:
        from auction_house_app.models import AuctionSettings
    except ImportError:
        return set()
    return set(AuctionSettings.load().excluded_balls.values_list("pk", flat=True))


def _price(ball: Ball, refused: set[int]) -> dict[str, int | None]:
    """
    What Buggy pays for a treasure at 0/0 stats, as the panel shows it: null when he does not buy it, and no
    price at all without the Hotel.
    """
    value = value_of(ball.rarity)
    if value is None:
        return {}
    return {"price": value.flat if value.sellable and ball.pk not in refused else None}


def treasures(config: FrankySettings, animated: EmojiLookup) -> dict[str, list[dict[str, Any]]]:
    """The enabled treasures of each of Franky's lists, the rarest first."""
    result = {}
    refused = _refused_by_buggy()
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
            | _price(ball, refused)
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
    """Everything Franky needs. `lines`, `triggers` and `quizzes` are null until its own were copied here."""
    lines = triggers = None
    if config.lines_imported_at is not None:
        lines = list(FrankyLine.objects.filter(enabled=True).values_list("text", flat=True))
        triggers = [
            {"words": trigger.word_list, "responses": responses}
            for trigger in FrankyTrigger.objects.filter(enabled=True).prefetch_related("responses")
            # nothing to pick from is nothing to answer
            if (responses := [response.text for response in trigger.responses.all()])
        ]
    quizzes = None
    if config.quizzes_imported_at is not None:
        asked = Prefetch("questions", FrankyQuestion.objects.filter(enabled=True))
        quizzes = [
            {
                "name": quiz.name,
                "questions": [
                    {"question": row.question, "answers": answers}
                    for row in quiz.questions.all()
                    if (answers := row.answer_list)
                ],
            }
            for quiz in FrankyQuiz.objects.filter(enabled=True).prefetch_related(asked)
        ]
    return {
        "version": VERSION,
        "treasures": treasures(config, animated),
        "lines": lines,
        "triggers": triggers,
        "quizzes": quizzes,
    }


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


def import_quizzes(body: Any) -> tuple[int, int]:
    """Copy the quizzes Franky had. Once, for the same reason as the lines."""
    if not isinstance(body, dict) or not isinstance(body.get("quizzes"), list):
        raise ImportRefused("quizzes are expected")
    quizzes: dict[str, list[tuple[str, str]]] = {}
    for quiz in body["quizzes"]:
        if not isinstance(quiz, dict) or not isinstance(quiz.get("questions"), list):
            raise ImportRefused("a quiz must have a name and questions")
        name = quiz["name"].strip() if isinstance(quiz.get("name"), str) else ""
        if not name or len(name) > QUIZ_NAME_LIMIT or name in quizzes:
            raise ImportRefused(f"a quiz needs a name of its own, of {QUIZ_NAME_LIMIT} characters at most")
        quizzes[name] = []
        for row in quiz["questions"]:
            if not isinstance(row, dict):
                raise ImportRefused("a question must be an object")
            question = _texts([row.get("question")], "question")
            # one per line in the panel, so an answer cannot hold a line break
            answers = "\n".join(" ".join(answer.split()) for answer in _texts(row.get("answers"), "answers"))
            _texts([answers], "answers")
            if question and answers:
                quizzes[name].append((question[0].strip(), answers))
    if not quizzes:
        raise ImportRefused("there is nothing to copy")
    total = sum(map(len, quizzes.values()))
    if total > MAX_IMPORT:
        raise ImportRefused(f"more than {MAX_IMPORT} questions")

    with transaction.atomic():
        config = FrankySettings.objects.select_for_update().get(pk=FrankySettings.load().pk)
        if config.quizzes_imported_at is not None:
            raise ImportRefused("the quizzes were already copied, the panel holds them now")
        for name, rows in quizzes.items():
            # one may have been made in the panel before Franky connected
            quiz, _ = FrankyQuiz.objects.get_or_create(name=name)
            FrankyQuestion.objects.bulk_create(
                FrankyQuestion(quiz=quiz, question=question, answers=answers) for question, answers in rows
            )
        config.quizzes_imported_at = timezone.now()
        config.save(update_fields=("quizzes_imported_at",))
    return len(quizzes), total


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
aimport_quizzes = sync_to_async(import_quizzes)
aart = sync_to_async(art)
