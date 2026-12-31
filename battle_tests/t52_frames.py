"""
Frames: one frame for a period, what it says about specials, changing it, and the merge of the old ones.

A frame for a month was one entry a day. It is now one entry with a first and a last day. A frame can give a
special to a treasure that has none, and can ask for the art of some specials not to be drawn over it. A frame
changed in the panel is written again on the cards that wear it. The panel is driven here the way a browser
drives it, logged in as a superuser, with the uploads going to a folder of this run.

One treasure of the scratch dex with no frame is borrowed: what it held is put back at the end.
"""

import io
import sys
import tempfile
from datetime import date, timedelta
from types import SimpleNamespace

sys.path.insert(0, "/work/battle_tests")
import harness as h  # noqa: E402
from asgiref.sync import sync_to_async  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.core.files.base import ContentFile  # noqa: E402
from django.core.files.storage import default_storage  # noqa: E402
from django.core.files.uploadedfile import SimpleUploadedFile  # noqa: E402
from django.core.management import call_command  # noqa: E402
from django.test import Client, override_settings  # noqa: E402
from django.urls import reverse  # noqa: E402
from frames import utils as fu  # noqa: E402
from frames.package import cog as frames_cog  # noqa: E402
from PIL import Image  # noqa: E402

from bd_models.models import Ball, BallInstance, Player, Special, frame_entry, specials  # noqa: E402

BLOCK = 52
r = h.Report("t52_frames")
DISCORD_ID = h.ID_ROOT + 52_000_001
STAFF = "t52-frames-staff"
D0 = date(2031, 3, 1)


def day(offset: int) -> date:
    return D0 + timedelta(days=offset)


def stamp(offset: int) -> str:
    return day(offset).strftime("%m-%d-%Y")


def png(colour: tuple[int, int, int]) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (8, 8), colour).save(out, "PNG")
    return out.getvalue()


def upload(name: str, colour=(200, 30, 30)) -> SimpleUploadedFile:
    return SimpleUploadedFile(name, png(colour), content_type="image/png")


def utils_section():
    r.section("a frame runs for a period")
    month = {"card": "a.png", "credits": "x", "until": stamp(29)}
    single = {"card": "b.png", "credits": "x"}
    r.check("the period goes from the day in the key to `until`", fu.frame_period(stamp(0), month), (day(0), day(29)))
    r.check("a frame with no `until` runs for its one day", fu.frame_period(stamp(0), single), (day(0), day(0)))
    r.check(
        "an `until` before the first day, or unreadable, is ignored",
        (
            fu.frame_period(stamp(5), {"card": "a", "until": stamp(1)}),
            fu.frame_period(stamp(5), {"card": "a", "until": "soon"}),
        ),
        ((day(5), day(5)), (day(5), day(5))),
    )
    r.check("a named frame has no period", fu.frame_period("haki", single), None)
    r.check(
        "it runs on its first day, its last day and between, and not around them",
        [fu.runs_on(stamp(0), month, day(n)) for n in (-1, 0, 15, 29, 30)],
        [False, True, True, True, False],
    )
    r.check(
        "the period reads as one day or as two",
        (fu.period_label(stamp(0), single), fu.period_label(stamp(0), month)),
        (stamp(0), f"{stamp(0)} → {stamp(29)}"),
    )

    capacity = {
        stamp(0): {**month, "name": "All month"},
        f"{stamp(10)}:7": {"card": "c.png", "credits": "x", "until": stamp(12), "name": "For seven"},
        f"{stamp(10)}:0": {"card": "d.png", "credits": "x", "name": "Plain only"},
        "haki": {"card": "e.png", "credits": "x", "name": "Haki"},
        "not a frame": {"something": "else"},
    }

    def names(found):
        return sorted(entry["name"] for entry in found)

    r.check(
        "in the middle of the month, the frame of every treasure runs",
        names(fu.frames_of_day(capacity, day(20), None)),
        ["All month"],
    )
    r.check("the day after its last day, it does not", names(fu.frames_of_day(capacity, day(30), None)), [])
    r.check(
        "a frame kept for a special runs for its own period only",
        [names(fu.frames_of_day(capacity, day(n), 7)) for n in (9, 10, 12, 13)],
        [[], ["For seven"], ["For seven"], []],
    )
    r.check("a named frame is never rolled", names(fu.frames_of_day(capacity, day(10), None)), ["All month"])
    r.check(
        "whether the day depends on the special is read from the periods",
        [fu.frames_depend_on_special(capacity, day(n)) for n in (5, 10, 11, 12, 13)],
        [False, True, True, True, False],
    )
    h.script_random(roll=0.0)
    try:
        r.check(
            "a catch of that special in its period gets the frame kept for it, before the one of every treasure",
            (fu.pick_frame(capacity, 7, day(11)) or {}).get("name"),
            "For seven",
        )
        r.check(
            "a catch of another special gets the frame of every treasure",
            (fu.pick_frame(capacity, 9, day(11)) or {}).get("name"),
            "All month",
        )
        r.check("outside every period there is no frame", fu.pick_frame(capacity, None, day(40)), None)
    finally:
        h.real_randomness()

    r.section("a spawn whose frame depends on the special")
    today = date.today().strftime("%m-%d-%Y")
    seven = SimpleNamespace(pk=7)

    def spawning(rolled, logic):
        asked = []

        def roll(guild_id=None):
            asked.append(guild_id)
            return rolled

        view = SimpleNamespace(
            forced_frame=None,
            ballinstance=None,
            special=None,
            model=SimpleNamespace(capacity_logic=logic),
            get_random_special=roll,
        )
        return view, asked

    kept_for_seven = {f"{today}:7": {"card": "c.png", "credits": "x", "name": "For seven"}}
    h.script_random(roll=0.0)
    try:
        view, asked = spawning(seven, kept_for_seven)
        shown = frames_cog.pick_spawn_frame(view, 123)
        r.check("the special is rolled at the spawn, with the boosts of its server", asked, [123])
        r.check("the spawn shows the frame kept for that special", (shown or {}).get("name"), "For seven")
        r.check(
            "the catch, which names its server, gets the special the spawn rolled, without rolling again",
            (view.get_random_special(123), view.get_random_special(None), view.get_random_special(), asked),
            (seven, seven, seven, [123]),
        )
        view, asked = spawning(None, kept_for_seven)
        r.check("a spawn that rolled no special shows no frame", frames_cog.pick_spawn_frame(view, 123), None)
        r.check("and its catch has no special either", (view.get_random_special(123), asked), (None, [123]))
        view, asked = spawning(seven, {today: {"card": "a.png", "credits": "x", "name": "Every treasure"}})
        frames_cog.pick_spawn_frame(view, 123)
        r.check("a frame that does not depend on the special leaves the roll to the catch", asked, [])
    finally:
        h.real_randomness()

    r.section("what a card keeps of its frame")
    entry = {"id": "abc", "card": "a.png", "credits": "x", "chance": 40, "gives_special": 3, "hide_overlays": [3]}
    r.check(
        "everything but the chance and the special it gives",
        fu.instance_copy(entry),
        {"id": "abc", "card": "a.png", "credits": "x", "hide_overlays": [3]},
    )
    r.check("two new frames never share an id", len({fu.new_frame_id() for _ in range(500)}), 500)


def specials_section(ball: Ball, player: Player):
    r.section("a frame that gives a special")
    real = [s for s in specials.values() if s.name.lower() != "frame"]
    given, other = real[0], real[1]
    patch = frames_cog.FramesCog(h.SimpleNamespace() if hasattr(h, "SimpleNamespace") else object())
    try:
        frame = {"id": "f1", "card": "a.png", "credits": "x", "chance": 100, "gives_special": given.pk}

        def make(special=None, extra=None):
            made = BallInstance.objects.create(ball=ball, player=player, special=special, extra_data=extra or {})
            made.refresh_from_db()
            return made

        plain = make(extra=dict(frame))
        r.check("a treasure with no special becomes one of that special", plain.special_id, given.pk)
        r.check(
            "and keeps the frame without the chance or the special it gives",
            plain.extra_data,
            {"id": "f1", "card": "a.png", "credits": "x"},
        )
        already = make(special=other, extra=dict(frame))
        r.check("a treasure that already rolled a special keeps its own", already.special_id, other.pk)
        unknown = make(extra={**frame, "gives_special": 987_654})
        r.check("a special the bot does not know is not given, and the treasure exists", unknown.special_id, None)
        nothing = make(extra={"id": "f2", "card": "a.png", "credits": "x"})
        r.check("a frame that gives nothing changes no special", nothing.special_id, None)
        unframed = make()
        r.check("a treasure with no frame is left alone", (unframed.special_id, unframed.extra_data), (None, {}))
        # the sleigh and the Secret Santa build a card again from the copy it kept: no second special
        again = make(extra=dict(plain.extra_data))
        r.check("a card rebuilt from its copy is not given the special again", again.special_id, None)

        stored = {**frame, "name": "Snow"}
        ball.capacity_logic = {**ball.capacity_logic, "snow": stored}
        handed = frame_entry(ball, "Snow")
        r.check("a frame handed out on purpose still says what it gives", (handed or {}).get("gives_special"), given.pk)
        reward = make(extra=dict(handed))
        r.check("so a reward card becomes one of that special too", reward.special_id, given.pk)
    finally:
        patch.cog_unload()
    late = BallInstance.objects.create(ball=ball, player=player, extra_data=dict(frame))
    r.check("with the package unloaded nothing is patched any more", late.special_id, None)

    r.section("the art of a special left off a frame")
    over = next((s for s in specials.values() if s.overlay and s.background), None)
    behind = next((s for s in specials.values() if not s.overlay and s.background), None)
    r.check("the scratch dex has a special drawn over the card, or this proves nothing", over is not None, True)
    if over is not None:
        base = {"card": "a.png", "credits": "x"}
        shown = BallInstance(ball=ball, special=over, extra_data=dict(base))
        hidden = BallInstance(ball=ball, special=over, extra_data={**base, "hide_overlays": [over.pk]})
        elsewhere = BallInstance(ball=ball, special=over, extra_data={**base, "hide_overlays": [over.pk + 100_000]})
        r.check("on a frame that says nothing, the special is drawn over it", shown.special_overlay is not None, True)
        r.check("on a frame that leaves it off, it is not drawn", hidden.special_overlay, None)
        r.check("the treasure is still of that special", hidden.special_id, over.pk)
        r.check("a frame leaving another special off changes nothing", elsewhere.special_overlay is not None, True)
        unframed = BallInstance(ball=ball, special=over, extra_data={})
        r.check("a card with no frame is drawn as before", unframed.special_overlay is not None, True)
    if behind is not None:
        hidden = BallInstance(ball=ball, special=behind, extra_data={"card": "a", "hide_overlays": [behind.pk]})
        shown = BallInstance(ball=ball, special=behind, extra_data={"card": "a"})
        r.check(
            "a special drawn behind the card is left off the same way",
            (shown.special_background is not None, hidden.special_background),
            (True, None),
        )


def panel_section(ball: Ball, player: Player, client: Client):
    change_url = reverse("admin:frames_frameball_change", args=[ball.pk])
    real = list(Special.objects.exclude(name__iexact="Frame").order_by("pk")[:3])
    kept_for, given, third = real[0], real[1], real[2]

    def frames():
        ball.refresh_from_db()
        return {key: value for key, value in ball.capacity_logic.items() if fu.is_frame_entry(value)}

    def post(url, **data):
        data.setdefault("credits", "Artist")
        data.setdefault("catch_phrase", "Framed!")
        data.setdefault("card_layout", "artwork")
        return client.post(url, data)

    def edit_url(key):
        return reverse("admin:frames_frameball_edit", args=[ball.pk, key])

    r.section("the panel: one frame for a month")
    response = post(
        change_url,
        name="Winter",
        date_from=day(0).isoformat(),
        date_to=day(29).isoformat(),
        hide_linked_overlay="on",
        card_art=upload("card.png"),
        spawn_art=upload("spawn.png"),
    )
    stored = frames()
    r.check("the frame is saved", (response.status_code, list(stored)), (302, [stamp(0)]))
    winter = stored.get(stamp(0), {})
    r.check("as one entry, with its last day", winter.get("until"), stamp(29))
    r.check(
        "it has an id, and its art",
        (bool(winter.get("id")), bool(winter.get("card")), bool(winter.get("spawn"))),
        (True, True, True),
    )
    r.check("with no special picked, nothing is left off", winter.get("hide_overlays"), None)
    r.check("it drops in the middle of the month", len(fu.frames_of_day(stored, day(14), None)), 1)

    wearing = [
        BallInstance.objects.create(ball=ball, player=player, extra_data=fu.instance_copy(winter)) for _ in range(2)
    ]
    stranger = BallInstance.objects.create(
        ball=ball, player=player, extra_data={"card": "old.png", "credits": "Someone"}
    )

    r.section("the panel: changing a frame")
    page = client.get(edit_url(stamp(0)))
    body = page.content.decode()
    r.check("the page of the frame opens", page.status_code, 200)
    r.check("it says how many cards wear it", "<strong>2</strong> cards already wear this frame" in body, True)
    r.check(
        "and opens on what the frame holds",
        ('value="Winter"' in body, f'value="{day(29).isoformat()}"' in body),
        (True, True),
    )

    response = post(
        edit_url(stamp(0)),
        name="Winter Night",
        emoji="❄️",
        date_from=day(0).isoformat(),
        date_to=day(9).isoformat(),
        gives_special=str(given.pk),
        hide_linked_overlay="on",
        hide_overlays=[str(third.pk)],
        credits="Another artist",
        chance="50",
    )
    stored = frames()
    changed = stored.get(stamp(0), {})
    r.check(
        "the change is saved on the same frame",
        (response.status_code, list(stored), changed.get("id")),
        (302, [stamp(0)], winter["id"]),
    )
    r.check(
        "name, period, credits and chance are the new ones",
        (changed.get("name"), changed.get("until"), changed.get("credits"), changed.get("chance")),
        ("Winter Night", stamp(9), "Another artist", 50),
    )
    r.check(
        "the art not uploaded again is kept",
        (changed.get("card"), changed.get("spawn")),
        (winter["card"], winter["spawn"]),
    )
    r.check("it gives the special picked", changed.get("gives_special"), given.pk)
    r.check(
        "and leaves off that special's art and the other ticked",
        changed.get("hide_overlays"),
        sorted([given.pk, third.pk]),
    )
    for card in wearing:
        card.refresh_from_db()
    r.check(
        "the cards that wore it took the new name, credits and settings",
        [(c.extra_data.get("name"), c.extra_data.get("credits"), c.extra_data.get("hide_overlays")) for c in wearing],
        [("Winter Night", "Another artist", sorted([given.pk, third.pk]))] * 2,
    )
    r.check(
        "without the chance or the special it gives",
        ["chance" in c.extra_data or "gives_special" in c.extra_data for c in wearing],
        [False, False],
    )
    r.check("their own special did not change", [c.special_id for c in wearing], [None, None])
    stranger.refresh_from_db()
    r.check(
        "a card wearing another frame was not touched", stranger.extra_data, {"card": "old.png", "credits": "Someone"}
    )

    response = post(
        edit_url(stamp(0)),
        name="Winter Night",
        date_from=day(3).isoformat(),
        date_to=day(9).isoformat(),
        card_art=upload("new.png", (10, 200, 10)),
    )
    stored = frames()
    moved = stored.get(stamp(3), {})
    r.check(
        "changing the first day moves the frame, it leaves no copy",
        (response.status_code, list(stored), moved.get("id")),
        (302, [stamp(3)], winter["id"]),
    )
    r.check("new art replaces the old one", moved.get("card") not in (None, winter["card"]), True)
    wearing[0].refresh_from_db()
    r.check("and the cards follow the new art", wearing[0].extra_data.get("card"), moved.get("card"))
    r.check(
        "the box unticked, the special it gave is given no more",
        (moved.get("gives_special"), moved.get("hide_overlays")),
        (None, None),
    )

    r.section("the panel: who gets it, and what is left off")
    post(change_url, name="For one", date_from=day(3).isoformat(), special=str(kept_for.pk), hide_linked_overlay="on")
    stored = frames()
    key_for = f"{stamp(3)}:{kept_for.pk}"
    r.check(
        "a frame kept for a special leaves that special's art off by default",
        stored.get(key_for, {}).get("hide_overlays"),
        [kept_for.pk],
    )
    post(edit_url(key_for), name="For one", date_from=day(3).isoformat(), special=str(kept_for.pk))
    r.check("the box unticked, it is drawn again", frames().get(key_for, {}).get("hide_overlays"), None)
    response = post(
        edit_url(key_for),
        name="For one",
        date_from=day(3).isoformat(),
        special=str(kept_for.pk),
        gives_special=str(given.pk),
    )
    r.check(
        "a frame kept for a special cannot give another",
        (response.status_code, "cannot" in response.content.decode(), frames().get(key_for, {}).get("gives_special")),
        (200, True, None),
    )
    response = post(edit_url(key_for), name="Winter Night", date_from=day(3).isoformat())
    r.check(
        "a change that would land on another frame is refused, and nothing moves",
        (response.status_code, "Another frame of this treasure" in response.content.decode(), sorted(frames())),
        (200, True, sorted([stamp(3), key_for])),
    )
    post(change_url, name="Rival", date_from=day(3).isoformat())
    r.check(
        "two frames of every treasure can start the same day, each under its name",
        sorted(frames()),
        sorted([stamp(3), key_for, f"{stamp(3)}#rival"]),
    )
    r.check("the page of a key carrying a name opens", client.get(edit_url(f"{stamp(3)}#rival")).status_code, 200)

    r.section("the panel: a frame with no date")
    post(change_url, name="Haki Aura", no_date="on", gives_special=str(given.pk), hide_linked_overlay="on")
    named = frames().get("haki-aura", {})
    r.check(
        "it is stored under its name, with no period",
        (bool(named), "until" in named, fu.frame_period("haki-aura", named)),
        (True, False, None),
    )
    r.check(
        "and can give a special too", (named.get("gives_special"), named.get("hide_overlays")), (given.pk, [given.pk])
    )
    response = post(edit_url("haki-aura"), name="Haki Aura", date_from=day(50).isoformat(), date_to=day(51).isoformat())
    stored = frames()
    r.check(
        "given dates, it becomes a frame that drops",
        ("haki-aura" in stored, stored.get(stamp(50), {}).get("id")),
        (False, named.get("id")),
    )
    response = post(change_url, no_date="on")
    r.check("a frame with no date and no name is refused", response.status_code, 200)

    r.section("the panel: the other pages")
    listing = client.get(reverse("admin:frames_frameball_changelist"))
    r.check(
        "the list of framed treasures opens and shows the period",
        (listing.status_code, f"{stamp(3)} → {stamp(9)}" in listing.content.decode()),
        (200, True),
    )
    table = client.get(change_url).content.decode()
    r.check("the page of the treasure links to each frame's change page", table.count(">Change</a>"), len(frames()))
    r.check("the add page opens", client.get(reverse("admin:frames_frameball_add")).status_code, 200)
    r.check("a frame that does not exist is a 404", client.get(edit_url(stamp(200))).status_code, 404)
    client.get(reverse("admin:frames_frameball_delete_date", args=[ball.pk, stamp(3)]))
    wearing[0].refresh_from_db()
    r.check(
        "deleting a frame leaves the cards that wear it as they were",
        (stamp(3) in frames(), wearing[0].extra_data.get("name")),
        (False, "Winter Night"),
    )


def veil() -> SimpleUploadedFile:
    """A small animation with transparency."""
    pictures = []
    for colour in ((0, 200, 0), (0, 0, 200)):
        picture = Image.new("RGBA", (143, 200), (0, 0, 0, 0))
        picture.paste((*colour, 90), (20, 100, 60, 110))
        picture.paste((*colour, 255), (0, 0, 143, 100))
        pictures.append(picture)
    out = io.BytesIO()
    pictures[0].save(out, "WEBP", save_all=True, append_images=pictures[1:], duration=100, lossless=True)
    return SimpleUploadedFile("veil.webp", out.getvalue())


def animation_section(ball: Ball, player: Player, client: Client):
    r.section("the panel: an animation over the card")
    key = "zz-t52-veil"
    url = reverse("admin:frames_frameball_change", args=[ball.pk])
    edit = reverse("admin:frames_frameball_edit", args=[ball.pk, key])

    def post(to, **data):
        base = {"name": key, "no_date": "on", "credits": "Me", "catch_phrase": "!", "card_layout": "full_art"}
        status = client.post(to, {**base, **data}).status_code
        ball.refresh_from_db()
        return status, ball.capacity_logic.get(key, {})

    status, entry = post(url, card_art=upload("card.png"), animation=veil())
    r.check("saved with the card art", (status, bool(entry.get("card")), entry.get("full_art")), (302, True, True))
    r.ok("and in a file of its own", entry.get("animation") not in (None, entry.get("card")), entry)
    card = BallInstance.objects.create(ball=ball, player=player, extra_data=fu.instance_copy(entry))
    r.check("a card wearing it carries it", card.extra_data.get("animation"), entry.get("animation"))
    for name, page in (("list", url), ("change", edit)):
        r.ok(f"the {name} page shows it", entry["animation"] in client.get(page).content.decode())
    kept = entry["animation"]
    r.check("saving again keeps it", post(edit)[1].get("animation"), kept)
    entry = post(edit, remove_animation="on")[1]
    r.check("the box takes it off, not the art", ("animation" in entry, bool(entry.get("card"))), (False, True))
    card.refresh_from_db()
    r.check("and off the cards that wear it", "animation" in card.extra_data, False)

    Ball.objects.filter(pk=ball.pk).update(capacity_logic={k: v for k, v in ball.capacity_logic.items() if k != key})
    ball.refresh_from_db()
    entry = post(url, animation=veil())[1]
    r.check(
        "with no card art, the treasure's own is used, in the square",
        (entry.get("card"), entry.get("full_art"), bool(entry.get("animation"))),
        (ball.collection_card.name, False, True),
    )


def merge_section(ball: Ball, player: Player):
    r.section("the merge of the frames stored one entry a day")

    def art(name: str, colour) -> str:
        return default_storage.save(name, ContentFile(png(colour)))

    red, blue = (200, 30, 30), (30, 30, 200)
    base = {"credits": "Artist", "catch": "Framed!", "chance": 100, "full_art": False, "name": "Month"}
    capacity = {"keep me": {"not": "a frame"}}
    # five days of the same frame, each with its own copy of the same picture
    for n in range(5):
        capacity[stamp(n)] = {**base, "card": art(f"m{n}_card.png", red), "spawn": art(f"m{n}_spawn.png", red)}
    # the next day carries the same frame under a key with its name, as happens when another frame ran that day
    capacity[f"{stamp(5)}#month"] = {**base, "card": art("m5_card.png", red), "spawn": art("m5_spawn.png", red)}
    # same texts, another picture: another frame
    capacity[stamp(6)] = {**base, "card": art("m6_card.png", blue), "spawn": art("m6_spawn.png", red)}
    # same picture again, after a gap of one day
    capacity[stamp(8)] = {**base, "card": art("m8_card.png", red), "spawn": art("m8_spawn.png", red)}
    # same days, kept for the treasures without special: a frame of its own
    capacity[f"{stamp(0)}:0"] = {**base, "card": art("p0_card.png", red)}
    capacity[f"{stamp(1)}:0"] = {**base, "card": art("p1_card.png", red)}
    # same picture, another chance
    capacity[f"{stamp(2)}:0"] = {**base, "chance": 10, "card": art("p2_card.png", red)}
    # two days whose art cannot be read: never merged on a doubt
    capacity[stamp(20)] = {**base, "name": "Lost", "card": "nowhere_a.png"}
    capacity[stamp(21)] = {**base, "name": "Lost", "card": "nowhere_b.png"}
    capacity["haki"] = {**base, "name": "Haki", "card": art("haki_card.png", red)}
    Ball.objects.filter(pk=ball.pk).update(capacity_logic=capacity)

    def card_of(key: str) -> BallInstance:
        entry = capacity[key]
        return BallInstance.objects.create(ball=ball, player=player, extra_data=fu.instance_copy(entry))

    cards = {key: card_of(key) for key in (stamp(0), stamp(3), f"{stamp(5)}#month", stamp(6), "haki", stamp(21))}
    orphan = BallInstance.objects.create(
        ball=ball, player=player, extra_data={"card": "deleted_frame.png", "credits": "Gone"}
    )

    def state():
        ball.refresh_from_db()
        return ball.capacity_logic, {k: BallInstance.objects.get(pk=c.pk).extra_data for k, c in cards.items()}

    before = state()
    out = io.StringIO()
    call_command("merge_frames", "--treasure", str(ball.pk), stdout=out)
    r.check("without --apply nothing is written", state() == before, True)
    r.check(
        "and it says so, with what it would do",
        ("DRY RUN" in out.getvalue(), ball.country in out.getvalue()),
        (True, True),
    )

    call_command("merge_frames", "--apply", "--treasure", str(ball.pk), stdout=io.StringIO())
    after, worn = state()
    r.check("what is not a frame is left as it was", after.get("keep me"), {"not": "a frame"})
    r.check(
        "six days of the same frame are one entry, the day under a named key included",
        (
            after.get(stamp(0), {}).get("until"),
            [key for key in after if key.startswith(stamp(1)[:5]) and key in (stamp(1), stamp(2), stamp(3), stamp(4))],
            f"{stamp(5)}#month" in after,
        ),
        (stamp(5), [], False),
    )
    r.check(
        "another picture stays another frame", (stamp(6) in after, "until" in after.get(stamp(6), {})), (True, False)
    )
    r.check("a gap of a day is not bridged", (stamp(8) in after, "until" in after.get(stamp(8), {})), (True, False))
    r.check(
        "the frames kept for the treasures without special are merged apart from the others",
        (after.get(f"{stamp(0)}:0", {}).get("until"), f"{stamp(1)}:0" in after),
        (stamp(1), False),
    )
    r.check("another chance stays another frame", f"{stamp(2)}:0" in after, True)
    r.check(
        "art that cannot be read is never merged",
        (stamp(20) in after, stamp(21) in after, "until" in after.get(stamp(20), {})),
        (True, True, False),
    )
    ids = [entry.get("id") for entry in after.values() if fu.is_frame_entry(entry)]
    r.check("every frame has an id of its own", (all(ids), len(ids) == len(set(ids))), (True, True))
    merged_id = after[stamp(0)]["id"]
    r.check(
        "the cards of every merged day are linked to the one frame",
        [worn[key].get("id") for key in (stamp(0), stamp(3), f"{stamp(5)}#month")],
        [merged_id] * 3,
    )
    r.check(
        "and wear its art",
        {worn[key].get("card") for key in (stamp(0), stamp(3), f"{stamp(5)}#month")},
        {after[stamp(0)]["card"]},
    )
    r.check(
        "a card of another frame is linked to its own",
        (worn[stamp(6)].get("id"), worn["haki"].get("id")),
        (after[stamp(6)]["id"], after["haki"]["id"]),
    )
    r.check("a card keeps no chance", any("chance" in data for data in worn.values()), False)
    orphan.refresh_from_db()
    r.check(
        "a card whose frame is gone is left exactly as it was",
        orphan.extra_data,
        {"card": "deleted_frame.png", "credits": "Gone"},
    )
    r.check(
        "the merged frame drops on each of its six days and not the seventh",
        [len(fu.frames_of_day(after, day(n), None)) for n in (0, 5, 6, 7)],
        [1, 1, 1, 0],
    )

    again = state()
    out = io.StringIO()
    call_command("merge_frames", "--apply", "--treasure", str(ball.pk), stdout=out)
    r.check("a second run changes nothing", state() == again, True)


def everything():
    from django.db.models.expressions import RawSQL

    framed = "EXISTS (SELECT 1 FROM jsonb_each(capacity_logic) e WHERE e.value ? 'card' OR e.value ? 'spawn')"
    ball = Ball.objects.annotate(f=RawSQL(framed, ())).filter(f=False, enabled=True).order_by("pk").first()
    original = ball.capacity_logic
    User = get_user_model()
    User.objects.filter(username=STAFF).delete()
    Player.objects.filter(discord_id=DISCORD_ID).delete()
    staff = User.objects.create_superuser(username=STAFF, password=None)
    player = Player.objects.create(discord_id=DISCORD_ID)
    client = Client()
    client.force_login(staff)
    try:
        with tempfile.TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media, ALLOWED_HOSTS=["*"]):
            utils_section()
            specials_section(ball, player)
            Ball.objects.filter(pk=ball.pk).update(capacity_logic=original)
            ball.refresh_from_db()
            panel_section(ball, player, client)
            Ball.objects.filter(pk=ball.pk).update(capacity_logic=original)
            ball.refresh_from_db()
            animation_section(ball, player, client)
            Ball.objects.filter(pk=ball.pk).update(capacity_logic=original)
            merge_section(ball, player)
    finally:
        Ball.objects.filter(pk=ball.pk).update(capacity_logic=original)
        Player.objects.filter(discord_id=DISCORD_ID).delete()
        User.objects.filter(username=STAFF).delete()
    r.check(
        "the borrowed treasure holds what it held, and nothing of this file is left",
        (
            Ball.objects.get(pk=ball.pk).capacity_logic == original,
            Player.objects.filter(discord_id=DISCORD_ID).exists(),
            User.objects.filter(username=STAFF).exists(),
        ),
        (True, False, False),
    )


async def main(w: h.World):
    await sync_to_async(everything)()


h.run(BLOCK, main)
r.finish()
