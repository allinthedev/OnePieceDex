"""
Cards that move: a special with an animation, a frame whose art is animated, and the still card sent when the
animation cannot be. The real drawing code, on small pictures made here.
"""

import sys

sys.path.insert(0, "/work/battle_tests")
import io  # noqa: E402
import os  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402

import harness as h  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.core.files.base import ContentFile  # noqa: E402
from django.core.files.storage import default_storage  # noqa: E402
from django.core.files.uploadedfile import SimpleUploadedFile  # noqa: E402
from django.test import Client, override_settings  # noqa: E402
from django.urls import reverse  # noqa: E402
from frames.admin import FrameForm  # noqa: E402
from frames.package.cog import FramesCog  # noqa: E402
from PIL import Image  # noqa: E402

from ballsdex.core.image_generator import animation, image_gen  # noqa: E402
from ballsdex.core.image_generator.renderer_default import CARD_SIZE  # noqa: E402
from bd_models.models import Ball, BallInstance, Special  # noqa: E402

BLOCK = 71
r = h.Report("t71_animated_cards")
STAFF = "ZZTEST71"
RED, GREEN, BLUE, DARK, CLEAR = (200, 0, 0), (0, 200, 0), (0, 0, 200), (10, 10, 10), (0, 0, 0, 0)
# in the art square, then in the lower part of the card where nothing is written
ART, LOWER = (0.5, 0.3), (0.5, 0.93)


def still(colour, size=(143, 200), mode="RGB") -> bytes:
    out = io.BytesIO()
    Image.new(mode, size, colour).save(out, "PNG")
    return out.getvalue()


def moving(colours, duration=100, top_only=False, form="WEBP", size=(143, 200)) -> bytes:
    """One plain picture per colour. With `top_only` the lower half is see-through."""
    pictures = []
    for colour in colours:
        picture = Image.new("RGBA", size, CLEAR)
        if top_only:
            # a soft edge, like any real animation: Pillow reads a WebP made of plain rectangles as opaque
            picture.paste((*colour, 90), (20, size[1] // 2, 60, size[1] // 2 + 10))
        picture.paste((*colour, 255), (0, 0, size[0], size[1] // 2 if top_only else size[1]))
        pictures.append(picture)
    out = io.BytesIO()
    options = {"lossless": True} if form == "WEBP" else {"disposal": 2}
    pictures[0].save(out, form, save_all=True, append_images=pictures[1:], duration=duration, loop=0, **options)
    return out.getvalue()


def store(name: str, data: bytes) -> str:
    return default_storage.save(name, ContentFile(data))


def read(data) -> tuple[tuple[int, int], int, list[int]]:
    """Size, number of pictures and durations of a card."""
    image = Image.open(io.BytesIO(data))
    durations = []
    for index in range(image.n_frames):
        image.seek(index)
        image.load()
        durations.append(image.info.get("duration"))
    return image.size, image.n_frames, durations


def colour(data, index: int, at) -> str:
    """The main colour of a spot in one picture of a card, WebP being only close to what was drawn."""
    image = Image.open(io.BytesIO(data))
    image.seek(index)
    pixel = image.convert("RGB").getpixel((int(at[0] * image.width), int(at[1] * image.height)))
    if max(pixel) < 60:
        return "dark"
    return ("red", "green", "blue")[pixel.index(max(pixel))]


def cards():
    regime = h.bd.Regime(pk=-71, name="t71", background=store("bg.png", still(DARK, CARD_SIZE)))
    ball = Ball(
        pk=-71, country="T71", regime=regime, health=1, attack=1, rarity=1, credits="me",
        capacity_name="Name", capacity_description="Text", collection_card=store("art.png", still(RED)),
    )  # fmt: skip
    h.bd.balls[ball.pk], h.bd.regimes[regime.pk] = ball, regime

    def card(special=None, **more) -> bytes:
        animation.forget_cards()
        return BallInstance(ball=ball, special=special, **more).draw_card().getvalue()

    def special(pk: int, **more) -> Special:
        made = Special(pk=pk, name=f"t71 {pk}", rarity=0, **more)
        h.bd.specials[pk] = made
        return made

    blink = store("blink.webp", moving([GREEN, BLUE], top_only=True))
    veil = Image.new("RGBA", CARD_SIZE, CLEAR)
    veil.paste((*BLUE, 255), (0, 1800, *CARD_SIZE))
    out = io.BytesIO()
    veil.save(out, "PNG")
    overlay = store("overlay.png", out.getvalue())
    try:
        r.section("cards that do not move")
        plain = card()
        r.check("a plain card is as before", read(plain)[:2], (CARD_SIZE, 1))
        r.check("so is a special without animation", read(card(special(-1, background=overlay)))[:2], (CARD_SIZE, 1))

        r.section("a special that only has an animation")
        only = special(-2, animation=blink)
        data = card(only)
        r.check("the card moves", read(data), (animation.ANIMATED_CARD_SIZE, 2, [100, 100]))
        r.check("the animation is over the art", [colour(data, i, ART) for i in (0, 1)], ["green", "blue"])
        r.check("the regime's background stays", colour(data, 0, LOWER), "dark")

        r.section("a special with an image and an animation over it")
        for pk, layer in ((-3, "foreground"), (-4, "background")):
            data = card(special(pk, background=overlay, layer=layer, animation=blink))
            r.check(f"{layer}: the card moves", read(data)[1], 2)
            r.check(f"{layer}: the image shows under it", colour(data, 0, LOWER), "blue")
            r.check(f"{layer}: the animation plays", [colour(data, i, ART) for i in (0, 1)], ["green", "blue"])

        r.section("the text")
        whole = special(-5, animation=store("whole.webp", moving([GREEN, BLUE])))
        one, two = (Image.open(io.BytesIO(card(whole))) for _ in range(2))
        two.seek(1)
        box = (30, 10, 400, 110)  # the name
        whites = [sum(p > 200 for p in im.convert("L").crop(box).getdata()) for im in (one, two)]  # type: ignore
        r.ok("it stays over the animation on every picture", min(whites) > 500, whites)

        r.section("frames")
        art = store("frame.webp", moving([GREEN, BLUE, RED], duration=70))
        for full in (True, False):
            name = "full art" if full else "square"
            look = {"card": art, "full_art": full}
            instance = BallInstance(ball=ball, extra_data=look)
            r.ok(f"{name}: known as moving", instance.animated_card)
            path = default_storage.path(art)
            options = {"full_art": path} if full else {"artwork": path}
            image, kwargs = image_gen.draw_card(instance, **options)
            out = io.BytesIO()
            image.save(out, **kwargs)
            data = out.getvalue()
            r.check(f"{name}: pictures and rhythm", read(data)[1:], (3, [70, 70, 70]))
            r.check(f"{name}: the art moves", [colour(data, i, ART) for i in range(3)], ["green", "blue", "red"])
            r.check(f"{name}: the rest of the card", colour(data, 1, LOWER), "blue" if full else "dark")
        framed = BallInstance(ball=ball, special=special(-6, background=overlay, layer="foreground"))
        image, kwargs = image_gen.draw_card(framed, full_art=default_storage.path(art))
        out = io.BytesIO()
        image.save(out, **kwargs)
        r.check("the image of the special stays over moving art", colour(out.getvalue(), 0, LOWER), "blue")
        both = BallInstance(ball=ball, special=only)
        image, kwargs = image_gen.draw_card(both, full_art=default_storage.path(art))
        out = io.BytesIO()
        image.save(out, **kwargs)
        r.check("both can move, at the rhythm of the longer one", read(out.getvalue())[1], 3)

        r.section("an animation over a frame")
        over = default_storage.path(blink)
        flat = default_storage.path(store("flat.png", still(RED)))
        for name, options in (("full art", {"full_art": flat}), ("square", {"artwork": flat}), ("no art", {})):
            image, kwargs = image_gen.draw_card(BallInstance(ball=ball), animation_over=over, **options)
            out = io.BytesIO()
            image.save(out, **kwargs)
            data = out.getvalue()
            r.check(f"{name}: it plays", [colour(data, i, ART) for i in (0, 1)], ["green", "blue"])
            r.check(f"{name}: the card shows under it", colour(data, 1, LOWER), "red" if name == "full art" else "dark")
        image, kwargs = image_gen.draw_card(both, full_art=default_storage.path(art), animation_over=over)
        out = io.BytesIO()
        image.save(out, **kwargs)
        r.check("with moving art and a moving special", read(out.getvalue())[1], 3)
        with animation.still():
            image, kwargs = image_gen.draw_card(BallInstance(ball=ball), full_art=flat, animation_over=over)
        r.check("sent still, it has one picture", (image.size, "save_all" in kwargs), (CARD_SIZE, False))
        look = {"card": store("f2.png", still(RED)), "animation": blink}
        r.ok("the card is known as moving", BallInstance(ball=ball, extra_data=look).animated_card)
        # the way the bot draws it: from what the card holds, the art being read from ./media
        here = os.getcwd()
        patch = FramesCog(object())  # type: ignore[arg-type]
        try:
            with tempfile.TemporaryDirectory() as folder:
                os.symlink(default_storage.path(""), os.path.join(folder, "media"))
                os.chdir(folder)
                for full in (True, False):
                    data = card(extra_data={**look, "full_art": full})
                    r.check(f"drawn by the bot, full art {full}: it moves", read(data)[1], 2)
                    r.check("over the frame's art", colour(data, 0, LOWER), "red" if full else "dark")
                os.chdir(here)
        finally:
            os.chdir(here)
            patch.cog_unload()

        hides = {"card": store("f.png", still(RED)), "full_art": True, "hide_overlays": [only.pk]}
        r.ok(
            "a frame that hides the special hides its animation",
            BallInstance(ball=ball, special=only, extra_data=hides).special_animation is None,
        )

        r.section("other files")
        gif = special(-7, animation=store("a.gif", moving([GREEN, BLUE], top_only=True, form="GIF")))
        r.check("a GIF works", read(card(gif))[1], 2)
        many = special(-8, animation=store("many.webp", moving([GREEN, BLUE] * 25, duration=40, top_only=True)))
        size, count, durations = read(card(many))
        r.ok("50 pictures are thinned out", count <= animation.MAX_FRAMES, count)
        r.check("without changing how long it lasts", sum(durations), 2000)

        r.section("when it cannot move")
        broken = special(-9, animation=store("broken.webp", b"not a picture"))
        r.check("a broken file gives the still card", read(card(broken))[:2], (CARD_SIZE, 1))
        gone = special(-10, animation="nowhere.webp")
        r.check("so does a missing one", read(card(gone))[:2], (CARD_SIZE, 1))
        limit, animation.MAX_CARD_BYTES = animation.MAX_CARD_BYTES, 10
        data = card(only)
        r.check("a card too heavy is sent still", read(data)[:2], (CARD_SIZE, 1))
        r.check("with the first picture on it", colour(data, 0, ART), "green")
        animation.MAX_CARD_BYTES = limit
        wait, animation.DRAWING_WAIT = animation.DRAWING_WAIT, 0.1
        with animation.drawing_slot(), animation.drawing_slot():
            r.check("too many at once: a still card", read(card(only))[:2], (CARD_SIZE, 1))
        animation.DRAWING_WAIT = wait
        r.check("then moving again", read(card(only))[1], 2)

        r.section("memory")
        drawn = []
        real, h.bd.draw_card = h.bd.draw_card, lambda *a, **k: drawn.append(1) or real(*a, **k)
        animation.forget_cards()
        same = [BallInstance(ball=ball, special=only).draw_card().getvalue() for _ in range(3)]
        r.check("the same card is drawn once", (len(drawn), len(set(same))), (1, 1))
        BallInstance(ball=ball, special=only, attack_bonus=50).draw_card()
        BallInstance(ball=ball, special=whole).draw_card()
        r.ok("another special is another card", len(drawn) >= 2, len(drawn))
        h.bd.draw_card = real
        results = []
        animation.forget_cards()
        threads = [
            threading.Thread(target=lambda i=i: results.append(read(BallInstance(
                ball=ball, special=special(-20 - i, animation=blink)).draw_card().getvalue())[1]))
            for i in range(6)
        ]  # fmt: skip
        start = time.perf_counter()
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        r.check("six at once all come out", len(results), 6)
        r.note(f"six at once took {time.perf_counter() - start:.1f}s, {results.count(2)} moving")
    finally:
        animation.forget_cards()
        h.bd.balls.pop(-71), h.bd.regimes.pop(-71)
        for pk in [pk for pk in h.bd.specials if pk < 0]:
            del h.bd.specials[pk]


def panel():
    r.section("the panel")
    client = Client(HTTP_HOST="localhost")
    client.force_login(get_user_model().objects.create_superuser(STAFF, "", "x"))

    def save(data: bytes | None, name="a.webp"):
        form = {"name": STAFF, "rarity": 0, "layer": "foreground", "credits": "me", "tradeable": "on"}
        if data:
            form["animation"] = SimpleUploadedFile(name, data)
        page = client.post(reverse("admin:bd_models_special_add"), form)
        if page.status_code == 302:
            return "saved"
        return str(page.context_data["adminform"].form.errors.get("animation"))

    r.check("a special without animation", save(None), "saved")
    r.check("an animated WebP", save(moving([GREEN, BLUE], top_only=True)), "saved")
    r.ok("a still picture is refused", "does not move" in save(still((0, 0, 0, 0), mode="RGBA"), "a.png"))
    r.ok("an opaque one too", "no transparency" in save(moving([GREEN, BLUE])))
    long = moving([GREEN, BLUE] * 40, top_only=True)
    r.ok("and one that is too long", "80 pictures" in save(long))
    made = Special.objects.filter(name=STAFF).exclude(animation="").exclude(animation=None).get()
    page = client.get(reverse("admin:bd_models_special_change", args=(made.pk,)))
    r.check("its page opens", page.status_code, 200)
    form = {"name": STAFF, "rarity": 0, "layer": "foreground", "credits": "you", "tradeable": "on"}
    page = client.post(reverse("admin:bd_models_special_change", args=(made.pk,)), form)
    made.refresh_from_db()
    r.check(
        "saving again keeps the animation", (page.status_code, made.credits, bool(made.animation)), (302, "you", True)
    )

    def frame_error(data):
        form = FrameForm({}, {"card_art": SimpleUploadedFile("a.webp", data)})
        form.is_valid()
        return form.errors.get("card_art")

    r.check("a frame takes an animation", frame_error(moving([GREEN, BLUE])), None)
    r.check("and a still picture", frame_error(still(RED)), None)
    r.ok("not one that is too long", frame_error(moving([GREEN, BLUE] * 40)))

    def over_error(data):
        form = FrameForm({}, {"animation": SimpleUploadedFile("a.webp", data)})
        form.is_valid()
        return str(form.errors.get("animation"))

    see_through = moving([GREEN, BLUE], top_only=True)
    r.check("an animation over the card is taken", over_error(see_through), "None")
    r.ok("not an opaque one", "no transparency" in over_error(moving([GREEN, BLUE])))
    r.ok("nor a still one", "does not move" in over_error(still((0, 0, 0, 0), mode="RGBA")))


async def main(w: h.World):
    def everything():
        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            kept = dict(h.bd.specials)
            try:
                # a frame reads its art from ./media, which is this folder here
                moves = animation.moves
                h.bd.animation = _Live(lambda path: moves(path.replace("./media", media)))
                cards()
                panel()
            finally:
                h.bd.animation = animation
                h.bd.specials.clear()
                h.bd.specials.update(kept)
                Special.objects.filter(name=STAFF).delete()
                get_user_model().objects.filter(username=STAFF).delete()

    await h.sync_to_async(everything)()


class _Live:
    """The animation module, looking for the art of the frames in the folder of this test."""

    def __init__(self, moves):
        self.moves = moves

    def __getattr__(self, name):
        return getattr(animation, name)


h.run(BLOCK, main)
r.finish()
