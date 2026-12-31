"""
Cards that move: a special or a frame with an animation over it, or a frame whose art is animated.

A moving card is the regular card cut in layers. What stays still is drawn once, then each picture of the animation
is slipped between the art and the text, and the whole is saved as an animated WebP. It is smaller than a still
card and has a limited number of pictures: drawing and sending it would take too long otherwise.
"""

from __future__ import annotations

import contextlib
import logging
import math
import os
import threading
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from cachetools import TTLCache
from PIL import Image, ImageOps

if TYPE_CHECKING:
    from collections.abc import Iterator

log = logging.getLogger("ballsdex.core.image_generator.animation")

ANIMATED_CARD_SIZE = (857, 1200)
# above this, only one picture out of two (or three...) is kept, each shown for longer
MAX_FRAMES = 20
# what staff may upload. Every picture has to be read each time a card is drawn
MAX_UPLOAD_FRAMES = 60
MAX_UPLOAD_BYTES = 8_000_000
# Discord refuses 10 MB and more
MAX_CARD_BYTES = 8_000_000

# drawing takes a second or two of processor: past this many at once, the next cards wait, then are sent still
_drawing = threading.BoundedSemaphore(2)
DRAWING_WAIT = 6

# the moving cards drawn lately, about 1 MB each
_cards: TTLCache[Any, bytes] = TTLCache(maxsize=64, ttl=600)
_cards_lock = threading.Lock()

_still: ContextVar[bool] = ContextVar("still_card", default=False)


@dataclass
class Clip:
    """An animation, already at the size it is drawn at. `ends` is when each picture stops, in milliseconds."""

    pictures: list[Image.Image]
    ends: list[int]

    @property
    def length(self) -> int:
        return self.ends[-1]

    def at(self, moment: int) -> Image.Image:
        moment %= self.length
        return next(picture for picture, end in zip(self.pictures, self.ends) if moment < end)


@contextlib.contextmanager
def still() -> Iterator[None]:
    """Draw the cards without moving anything, on their first picture."""
    token = _still.set(True)
    try:
        yield
    finally:
        _still.reset(token)


@lru_cache(maxsize=512)
def _moves(path: str, modified: float) -> bool:
    with Image.open(path) as image:
        return getattr(image, "n_frames", 1) > 1


def moves(path: str | None) -> bool:
    """Whether this file holds an animation. A file that cannot be read does not."""
    if not path:
        return False
    try:
        return _moves(path, os.path.getmtime(path))
    except Exception:
        return False


def open_clip(path: str | None, size: tuple[int, int]) -> Clip | None:
    """Read an animation at this size, or None when there is nothing to animate."""
    if not path or _still.get() or not moves(path):
        return None
    pictures: list[Image.Image] = []
    ends: list[int] = []
    elapsed = 0
    with Image.open(path) as image:
        count = getattr(image, "n_frames", 1)
        step = math.ceil(count / MAX_FRAMES)
        for index in range(count):
            image.seek(index)
            # the duration of a WebP is only known once its picture is read
            image.load()
            elapsed += int(image.info.get("duration") or 100)
            if index % step == 0:
                pictures.append(ImageOps.fit(image.convert("RGBA"), size))
                ends.append(elapsed)
            else:
                ends[-1] = elapsed
    return Clip(pictures, ends)


def scaled_box(corner: tuple[int, int], size: tuple[int, int], card: tuple[int, int]) -> tuple[int, int, int, int]:
    """Where a part of the regular card lands on a moving one: left, top, width, height."""
    x, y = ANIMATED_CARD_SIZE[0] / card[0], ANIMATED_CARD_SIZE[1] / card[1]
    left, top = round(corner[0] * x), round(corner[1] * y)
    return left, top, round((corner[0] + size[0]) * x) - left, round((corner[1] + size[1]) * y) - top


@dataclass
class MovingArt:
    """The art of a card when it is the art that moves: what is under it, where it goes and what is over it."""

    clip: Clip
    under: Image.Image
    corner: tuple[int, int]
    over: Image.Image | None = None


def compose(
    card: Image.Image, text: Image.Image, art: MovingArt | None, animations: list[Clip]
) -> tuple[Image.Image, dict[str, Any]]:
    """
    Put the layers together, once per picture.

    `card` is the finished art of the still card, `text` everything written over it on a transparent layer.
    `animations` are played over the art, the last one on top. The longest animation gives the rhythm, the others loop.
    """
    size = ANIMATED_CARD_SIZE
    clips = [art.clip, *animations] if art else animations
    rhythm = max(clips, key=lambda clip: clip.length)
    text = text.resize(size)
    base = (art.under if art else card).convert("RGBA").resize(size)
    over = art.over.resize(size) if art and art.over else None

    pictures: list[Image.Image] = []
    durations: list[int] = []
    start = 0
    for end in rhythm.ends:
        picture = base.copy()
        if art:
            picture.paste(art.clip.at(start), art.corner)
            if over:
                picture.alpha_composite(over)
        for clip in animations:
            picture.alpha_composite(clip.at(start))
        picture.alpha_composite(text)
        pictures.append(picture.convert("RGB"))
        durations.append(end - start)
        start = end
    return pictures[0], {
        "format": "WEBP",
        "save_all": True,
        "append_images": pictures[1:],
        "duration": durations,
        "loop": 0,
        "quality": 70,
        "method": 0,
    }


def cached_card(key: Any) -> bytes | None:
    with _cards_lock:
        return _cards.get(key)


def keep_card(key: Any, data: bytes):
    with _cards_lock:
        _cards[key] = data


def forget_cards():
    """Called when the caches are reloaded: the art or the text of a card may have changed."""
    with _cards_lock:
        _cards.clear()


@contextlib.contextmanager
def drawing_slot() -> Iterator[bool]:
    """Wait for a turn to draw a moving card. Gives False when there was none in time."""
    got = _drawing.acquire(timeout=DRAWING_WAIT)
    try:
        yield got
    finally:
        if got:
            _drawing.release()


def upload_problem(file: Any, *, needs_transparency: bool = False) -> str | None:
    """What is wrong with an animation staff are uploading, or None. A still picture has nothing to check."""
    try:
        file.seek(0)
        with Image.open(file) as image:
            count = getattr(image, "n_frames", 1)
            see_through = image.convert("RGBA").getchannel("A").getextrema()[0] < 255  # pyright: ignore[reportOperatorIssue]
    except Exception:
        return "This file could not be read as an image."
    finally:
        file.seek(0)
    if needs_transparency:
        if count == 1:
            return "This picture does not move. Upload an animated WebP, GIF or PNG."
        if not see_through:
            return "This animation has no transparency: it would hide the whole card."
    if count > MAX_UPLOAD_FRAMES:
        return f"This animation has {count} pictures, the most is {MAX_UPLOAD_FRAMES}."
    if count > 1 and file.size > MAX_UPLOAD_BYTES:
        return f"This animation weighs {file.size / 1e6:.1f} MB, the most is {MAX_UPLOAD_BYTES // 1_000_000} MB."
    return None
