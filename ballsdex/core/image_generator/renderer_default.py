import logging
import os
import re
import textwrap
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image, ImageDraw, ImageFont, ImageOps

from settings.models import settings

from . import animation

if TYPE_CHECKING:
    from django.db.models.fields.files import ImageFieldFile

    from bd_models.models import BallInstance


log = logging.getLogger("ballsdex.core.image_generator")

SOURCES_PATH = Path(os.path.dirname(os.path.abspath(__file__)), "./src")

CARD_SIZE = (1428, 2000)
COLLECTION_CARD_CORNERS = ((34, 261), (1393, 992))
BALL_HEALTH = (237, 115, 101, 255)
artwork_size = [b - a for a, b in zip(*COLLECTION_CARD_CORNERS)]

GROUP_ICON_SIZE = 100
GROUP_ICON_MARGIN = 30

# ===== TIP =====
#
# If you want to quickly test the image generation, there is a CLI tool to quickly generate
# test images locally, without the bot or the admin panel running:
#
# With Docker: "docker compose run admin-panel django-admin preview > image.png"
# Without: "DJANGO_SETTINGS_MODULE=admin_panel.settings python3 -m django preview"
#
# This will either create a file named "image.png" or directly display it using your system's
# image viewer. There are options available to specify the ball or the special background,
# use the "--help" flag to view all options.

title_font = ImageFont.truetype(str(SOURCES_PATH / "ArsenicaTrial-Extrabold.ttf"), 170)
capacity_name_font = ImageFont.truetype(str(SOURCES_PATH / "Bobby Jones Soft.otf"), 110)
capacity_description_font = ImageFont.truetype(str(SOURCES_PATH / "OpenSans-Semibold.ttf"), 75)
stats_font = ImageFont.truetype(str(SOURCES_PATH / "Bobby Jones Soft.otf"), 130)
credits_font = ImageFont.truetype(str(SOURCES_PATH / "arial.ttf"), 40)

credits_color_cache = {}
CREDITS_COLOUR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def open_image(image_file: "ImageFieldFile") -> Image.Image:
    """
    Load an image from a model's file field as RGBA, releasing the underlying file descriptor.

    Pillow only takes ownership of the file (and closes it once the image is loaded) when it is
    given a path. Handing it the field file directly makes Pillow treat it as a borrowed file
    object, and the descriptor stays open on the model instance instead. Balls, regimes,
    economies and specials are kept in caches living for the whole lifetime of the bot, so those
    descriptors would never be released, eventually exhausting the process' limit.
    """
    return Image.open(image_file.path).convert("RGBA")


def parse_credits_colour(value: str | None) -> tuple[int, int, int, int] | None:
    """
    The RGBA of the "#RRGGBB" set on a special or a regime, None when nothing is set there.

    Without one the colour is read off the bottom of the finished card, which only ever lands on
    black or white: on a busy or mid-bright strip both of those can clash with the art or vanish
    into it, and this is the way out.
    """
    value = (value or "").strip()
    if not CREDITS_COLOUR_RE.match(value):
        return None
    return (int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16), 255)


def get_credit_color(image: Image.Image, region: tuple) -> tuple:
    image = image.crop(region)
    brightness = sum(image.convert("L").getdata()) / image.width / image.height  # type: ignore
    return (0, 0, 0, 255) if brightness > 100 else (255, 255, 255, 255)


def draw_card_blackscreen(ball_instance: "BallInstance") -> tuple[Image.Image, dict[str, Any]]:
    image = Image.new(mode="RGB", size=(200, 200))
    return image, {"format": "webp"}


def draw_card_fullart(ball_instance: "BallInstance") -> tuple[Image.Image, dict[str, Any]]:
    ball = ball_instance.countryball

    artwork = open_image(ball_instance.collection_card)
    image = ImageOps.fit(artwork, CARD_SIZE)
    artwork.close()
    cache_key = f"variant-{ball_instance.cached_variant.pk}" if ball_instance.cached_variant else ball.country
    if lay_overlay(ball_instance, image):
        cache_key += f" + {ball_instance.specialcard}"
    return put_card_info(ball_instance, image, cache_key)


def draw_card_default(
    ball_instance: "BallInstance",
    *,
    artwork: str | None = None,
    full_art: str | None = None,
    artwork_credits: str | None = None,
    animation_over: str | None = None,
) -> tuple[Image.Image, dict[str, Any]]:
    """
    Draw the regular card of a countryball instance.

    The card is stacked in layers: a background (the regime's, the special's or a full art), the card art in its
    square, then the special's own art when it asked to sit over the card rather than behind it. The name,
    ability, stats, credits and icons are written last, above every layer.

    Parameters
    ----------
    artwork: str | None
        Path of an image drawn in the artwork square instead of the countryball's card art. An animated one makes
        the whole card an animation, and so does an animated `full_art`.
    full_art: str | None
        Path of an image covering the whole card, drawn instead of the background and the artwork square. The name,
        ability, stats and credits are written over it.
    artwork_credits: str | None
        Author of the artwork drawn, instead of the countryball's artwork author.
    animation_over: str | None
        Path of an animation with transparency played over the whole card and under the text, above the one of the
        special when both have one.
    """
    regime = ball_instance.countryball.cached_regime
    special = ball_instance.specialcard

    # the credits color is read from the finished card and cached under this name, one per look
    cache_key: str | None
    if background := ball_instance.special_background:
        image = open_image(background)
        cache_key = special.name if special else regime.name
    else:
        image = open_image(regime.background)
        cache_key = regime.name

    moving_art = open_moving_art(image, artwork, full_art)

    if full_art:
        with Image.open(full_art) as art:
            image = ImageOps.fit(art.convert("RGBA"), image.size)
        # every full art needs its own credits color
        cache_key = None
    else:
        # the collection card is a model file field, so it goes through open_image to release its
        # descriptor; `artwork` is a plain path, which Pillow closes on its own
        with Image.open(artwork) if artwork else open_image(ball_instance.collection_card) as art:
            image.paste(ImageOps.fit(art.convert("RGBA"), artwork_size), COLLECTION_CARD_CORNERS[0])  # pyright: ignore[reportArgumentType]

    overlay = lay_overlay(ball_instance, image)
    if moving_art and overlay:
        with open_image(ball_instance.special_overlay) as layer:  # type: ignore[arg-type]
            moving_art.over = ImageOps.fit(layer, image.size)
    if overlay and cache_key is not None:
        # an overlay hides part of the background, the credits strip included, so the two layers together are
        # the look the credits color is cached for
        cache_key = f"{cache_key} + {special}"

    return put_card_info(
        ball_instance,
        image,
        cache_key,
        artwork_credits=artwork_credits,
        # the background of the special isn't shown under a full art
        credit_special=not full_art or overlay,
        # the regime's colour is for the cards that actually show its background
        regime_colour=not full_art and not background,
        moving_art=moving_art,
        animation_over=animation_over,
    )


def open_moving_art(under: Image.Image, artwork: str | None, full_art: str | None) -> animation.MovingArt | None:
    """
    The art given to the card when it is an animation, None when it is a still picture or cannot be read. `under` is
    the card before any art is on it.
    """
    corner, size = ((0, 0), under.size) if full_art else (COLLECTION_CARD_CORNERS[0], tuple(artwork_size))
    left, top, width, height = animation.scaled_box(corner, size, under.size)  # type: ignore[arg-type]
    try:
        clip = animation.open_clip(full_art or artwork, (width, height))
    except Exception:
        log.exception("Could not read the animation %s, drawing a still card", full_art or artwork)
        return None
    return animation.MovingArt(clip, under.copy(), (left, top)) if clip else None


def lay_animation(path: str, image: Image.Image) -> animation.Clip | None:
    """
    Read an animation played over the card and lay its first picture over the card, which is what a still card shows
    and what the color of the credits is read from. None when there is nothing to animate.
    """
    try:
        with Image.open(path) as first:
            image.alpha_composite(ImageOps.fit(first.convert("RGBA"), image.size))
        return animation.open_clip(path, animation.ANIMATED_CARD_SIZE)
    except Exception:
        log.exception("Could not read the animation %s, leaving it out", path)
        return None


def lay_overlay(ball_instance: "BallInstance", image: Image.Image) -> bool:
    """
    Lay the special's upper layer over the card, for the specials that have one. It covers the background and the
    card art, but not what is written next. Returns whether there was one.
    """
    overlay = ball_instance.special_overlay
    if not overlay:
        return False
    with open_image(overlay) as layer:
        image.alpha_composite(ImageOps.fit(layer, image.size))
    return True


def put_card_info(
    ball_instance: "BallInstance",
    image: Image.Image,
    cache_key: str | None,
    *,
    artwork_credits: str | None = None,
    credit_special: bool = True,
    regime_colour: bool = False,
    moving_art: animation.MovingArt | None = None,
    animation_over: str | None = None,
) -> tuple[Image.Image, dict[str, Any]]:
    """
    Write the name, ability, stats, credits and icons of a card over its finished art.

    Parameters
    ----------
    cache_key: str | None
        The look the color of the credits is cached for, None to read it off this card without caching it.
    artwork_credits: str | None
        Author of the artwork drawn, instead of the countryball's artwork author.
    credit_special: bool
        Whether the art of the special is visible, and its author credited.
    regime_colour: bool
        Whether the credits may use the colour set on the regime.
    moving_art: MovingArt | None
        The art of the card when it is animated. `image` then holds its first picture.
    animation_over: str | None
        Path of an animation played over the card, above the one of the special.
    """
    ball = ball_instance.countryball
    special = ball_instance.specialcard
    variant = ball_instance.cached_variant

    ball_credits = artwork_credits or ball.credits

    special_credits = ""
    if credit_special and special and special.credits:
        special_credits += f" • Special Author: {special.credits}"
    if variant and variant.credits and not artwork_credits:
        special_credits += f" • Variant Author: {variant.credits}"

    economy_icon = open_image(ball.cached_economy.icon) if ball.cached_economy else None

    # what moves goes under the text, so on a moving card the text is written on a layer of its own
    special_animation = ball_instance.special_animation
    special_path = special_animation.path if special_animation else None
    paths = [path for path in (special_path, animation_over) if path]
    card = image.copy() if paths else image
    clips = [clip for path in paths if (clip := lay_animation(path, image))]
    if animation_over:
        # like a full art, every animation given here needs its own credits color
        cache_key = None
    elif special_animation and cache_key is not None:
        cache_key += " + animation"
    finished_art = image
    if clips or moving_art:
        image = Image.new("RGBA", image.size)

    draw = ImageDraw.Draw(image)
    draw.text((50, 20), ball.short_name or ball.country, font=title_font, stroke_width=2, stroke_fill=(0, 0, 0, 255))

    cap_name = textwrap.wrap(ball.capacity_name, width=26)

    for i, line in enumerate(cap_name):
        draw.text(
            (100, 1050 + 100 * i),
            line,
            font=capacity_name_font,
            fill=(230, 230, 230, 255),
            stroke_width=2,
            stroke_fill=(0, 0, 0, 255),
        )

    capacity_description_lines = (
        wrapped_line
        for newline in ball.capacity_description.splitlines()
        for wrapped_line in textwrap.wrap(newline, 32)
    )

    for i, line in enumerate(capacity_description_lines):
        draw.text(
            (60, 1100 + 100 * len(cap_name) + 80 * i),
            line,
            font=capacity_description_font,
            stroke_width=1,
            stroke_fill=(0, 0, 0, 255),
        )

    draw.text(
        (320, 1670),
        str(ball_instance.health),
        font=stats_font,
        fill=BALL_HEALTH,
        stroke_width=1,
        stroke_fill=(0, 0, 0, 255),
    )
    draw.text(
        (1120, 1670),
        str(ball_instance.attack),
        font=stats_font,
        fill=(252, 194, 76, 255),
        stroke_width=1,
        stroke_fill=(0, 0, 0, 255),
        anchor="ra",
    )
    if settings.show_rarity:
        draw.text((1200, 50), str(ball.rarity), font=stats_font, stroke_width=2, stroke_fill=(0, 0, 0, 255))
    # a colour set by hand wins over the one read off the card, and is never cached: changing it in
    # the admin panel then takes effect on the next card rather than on the next restart
    forced_colour = parse_credits_colour(special.credits_colour) if special else None
    if forced_colour is None and regime_colour:
        forced_colour = parse_credits_colour(ball.cached_regime.credits_colour)
    if forced_colour is not None:
        credits_color = forced_colour
    elif cache_key is not None and cache_key in credits_color_cache:
        credits_color = credits_color_cache[cache_key]
    else:
        credits_color = get_credit_color(finished_art, (0, int(image.height * 0.8), image.width, image.height))
        if cache_key is not None:
            credits_color_cache[cache_key] = credits_color
    draw.text(
        (30, 1870),
        # Modifying the line below is breaking the licence as you are removing credits
        # If you don't want to receive a DMCA, just don't
        f"Created by El Laggron{special_credits}\nArtwork author: {ball_credits}",
        font=credits_font,
        fill=credits_color,
        stroke_width=0,
        stroke_fill=(255, 255, 255, 255),
    )

    groups_with_icon = (group for group in ball.cached_groups if group.icon)
    for i, group in enumerate(groups_with_icon):
        icon = open_image(group.icon)
        group_icon = ImageOps.fit(icon, (GROUP_ICON_SIZE, GROUP_ICON_SIZE))
        icon.close()

        upper_left_y = COLLECTION_CARD_CORNERS[1][1] - GROUP_ICON_SIZE // 2
        upper_left_x = COLLECTION_CARD_CORNERS[1][0] - (
            GROUP_ICON_MARGIN // 2 + (i + 1) * GROUP_ICON_SIZE + i * GROUP_ICON_MARGIN
        )

        image.paste(group_icon, (upper_left_x, upper_left_y), mask=group_icon)

    if economy_icon:
        economy_icon = ImageOps.fit(economy_icon, (192, 192))
        image.paste(economy_icon, (1200, 30), mask=economy_icon)
        economy_icon.close()

    if clips or moving_art:
        return animation.compose(card, image, moving_art, clips)
    return image, {"format": "WEBP"}
