from __future__ import annotations

import re
from datetime import date
from typing import TYPE_CHECKING, Any

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models.expressions import RawSQL
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path as urlpath
from django.urls import reverse

from ballsdex.core.image_generator.animation import upload_problem
from bd_models.models import FRAME_SPECIAL_NAME, Ball, BallInstance, Special

from .models import FrameBall
from .utils import (
    DAY_FORMAT,
    NO_SPECIAL,
    frame_key,
    frame_period,
    given_special,
    hidden_overlays,
    instance_copy,
    is_frame_entry,
    is_named_key,
    new_frame_id,
    parse_frame_key,
    period_label,
    slugify_frame_name,
)

if TYPE_CHECKING:
    from django.db.models import QuerySet
    from django.http import HttpRequest, HttpResponse

# a frame is recognised by what it holds rather than by its key, so the dated and the named ones both count
HAS_FRAME_SQL = "EXISTS (SELECT 1 FROM jsonb_each(capacity_logic) e WHERE e.value ? 'card' OR e.value ? 'spawn')"
CARD_LAYOUTS = (("artwork", "Artwork square"), ("full_art", "Full art (whole card)"))


def _extension(upload) -> str | None:
    """The file extension of an upload, defaulting to png, or None when nothing was uploaded."""
    if not upload:
        return None
    return upload.name.rsplit(".", 1)[-1] if "." in upload.name else "png"


def _save_art(data: bytes, name: str) -> str:
    """Save bytes to MEDIA_ROOT, returning the stored path."""
    return default_storage.save(name, ContentFile(data))


NO_SPECIAL_LABEL = "No special"


def _real_specials() -> list[tuple[int, str]]:
    # the "Frame" special selects the framed treasures in the commands, it is never given to a treasure
    return list(Special.objects.exclude(name__iexact=FRAME_SPECIAL_NAME).order_by("name").values_list("pk", "name"))


def _special_choices() -> list[tuple[str, str]]:
    return [("", "Every treasure"), (str(NO_SPECIAL), f"{NO_SPECIAL_LABEL} (regular treasures only)")] + [
        (str(pk), name) for pk, name in _real_specials()
    ]


def _given_choices() -> list[tuple[str, str]]:
    return [("", "Nothing: the treasure keeps what it rolled")] + [(str(pk), name) for pk, name in _real_specials()]


def _hidden_choices() -> list[tuple[str, str]]:
    return [(str(pk), name) for pk, name in _real_specials()]


def _special_label(special_id: int | None, names: dict[int, str]) -> str | None:
    if special_id is None:
        return None
    if special_id == NO_SPECIAL:
        return NO_SPECIAL_LABEL
    return names.get(special_id, f"deleted special #{special_id}")


def _frame_label(day: str, special: str | None) -> str:
    return f"{day} ({special})" if special else day


def _frames_of(ball: Ball) -> list[dict[str, Any]]:
    """
    The frames of a ball, by date: the frame of every treasure, then the one of the treasures without special, then
    the frames of a special.
    """
    frames: list[dict[str, Any]] = []
    for key, value in ball.capacity_logic.items():
        if not is_frame_entry(value):
            continue
        parsed = parse_frame_key(key)
        if parsed is not None:
            frames.append({"key": key, "date": parsed[0], "special_id": parsed[1], "data": value})
        elif is_named_key(key):
            # a named frame has no day: it never drops, it is only given on purpose
            frames.append({"key": key, "date": "", "special_id": None, "data": value})
    special_ids = {x["special_id"] for x in frames if x["special_id"]}
    for frame in frames:
        special_ids |= hidden_overlays(frame["data"])
        if given_special(frame["data"]) is not None:
            special_ids.add(given_special(frame["data"]))
    names = dict(Special.objects.filter(pk__in=special_ids).values_list("pk", "name")) if special_ids else {}
    for frame in frames:
        frame["special"] = _special_label(frame["special_id"], names)
        frame["name"] = str(frame["data"].get("name") or "")
        frame["period"] = period_label(frame["key"], frame["data"])
        frame["gives"] = _special_label(given_special(frame["data"]), names)
        frame["hidden"] = ", ".join(
            sorted(names.get(pk, f"deleted special #{pk}") for pk in hidden_overlays(frame["data"]))
        )
        if frame["date"]:
            frame["label"] = _frame_label(frame["period"], frame["special"])
            if frame["name"]:
                frame["label"] = f"{frame['name']} — {frame['label']}"
        else:
            frame["label"] = f"{frame['name'] or frame['key']} (no date)"
    frames.sort(key=_frame_order)
    return frames


def _frame_order(frame: dict[str, Any]) -> tuple:
    day, special_id = frame["date"], frame["special_id"]
    target = 0 if special_id is None else 1 if special_id == NO_SPECIAL else 2
    # the named frames have no day, they are listed first; the dated ones go by year, then month and day
    return ("" if not day else "1", day[6:], day[:5], target, frame["special"] or "", frame["key"])


# ── Forms ─────────────────────────────────────────────────────────────────────


class FrameForm(forms.Form):
    """Everything one frame holds. Used to add a frame to a treasure and to change one that exists."""

    name = forms.CharField(
        max_length=64,
        required=False,
        help_text="What this frame is called, shown to players on a framed treasure and used to give it as a "
        'reward: a pass can then ask for "Haki" instead of a date. Required for a frame with no date.',
    )
    emoji = forms.CharField(
        max_length=64,
        required=False,
        help_text="Shown next to the name on a framed treasure. Write a server emoji in full, like <:Haki:1234567890>.",
    )
    no_date = forms.BooleanField(
        required=False,
        label="No date",
        help_text="A frame with no date never drops on a catch. It is only given on purpose, as a pass reward or "
        "with an admin spawn. The dates below are then ignored.",
    )
    date_from = forms.DateField(
        required=False,
        label="First day",
        widget=forms.DateInput(attrs={"type": "date"}),
        help_text='First day the frame can drop. Tick "No date" above for a frame that never drops.',
    )
    date_to = forms.DateField(
        required=False,
        label="Last day",
        widget=forms.DateInput(attrs={"type": "date"}),
        help_text="Last day the frame can drop, that day included. Leave blank for a single day. A frame for a "
        "month is one frame with these two dates, changed in one go: not one frame a day.",
    )
    special = forms.TypedChoiceField(
        choices=_special_choices,
        coerce=int,
        empty_value=None,
        required=False,
        label="Who can get it",
        help_text="Every treasure, only the treasures that rolled this special, or only the treasures without "
        "special. On the same day, the frames kept for a special go before the frames of every treasure.",
    )
    gives_special = forms.TypedChoiceField(
        choices=_given_choices,
        coerce=int,
        empty_value=None,
        required=False,
        label="Special it gives",
        help_text="A treasure with no special that gets this frame becomes a treasure of this special: it counts "
        "as one everywhere, in the collection and in the quests. A treasure that already rolled a special keeps "
        "its own. Not for a frame kept for the treasures of one special, which have theirs already.",
    )
    hide_linked_overlay = forms.BooleanField(
        required=False,
        initial=True,
        label="Leave that special's art off",
        help_text="Do not draw the art of the special picked above (the one the frame is kept for, or the one it "
        "gives) on a card wearing this frame. This is what a frame painted for an event wants: its art already "
        "is the event's look. Untick to have that special drawn over the frame like on any card.",
    )
    hide_overlays = forms.TypedMultipleChoiceField(
        choices=_hidden_choices,
        coerce=int,
        required=False,
        widget=forms.CheckboxSelectMultiple,
        label="Other specials whose art is left off",
        help_text="The art of every special ticked here is not drawn on a card wearing this frame either. Every "
        "special left unticked is drawn over the frame as usual.",
    )
    spawn_art = forms.ImageField(
        required=False,
        help_text="Spawn art image (same format as a regular ball wild card). Leave blank to keep existing.",
    )
    card_art = forms.ImageField(
        required=False,
        help_text="Collection card art image (same format as a regular ball collection card). "
        "Leave blank to keep existing. An animated WebP, GIF or PNG makes the card move.",
    )
    card_layout = forms.ChoiceField(
        choices=CARD_LAYOUTS,
        initial="artwork",
        widget=forms.RadioSelect,
        help_text="Where the card art goes: in the artwork square of the regular card, or over the whole card "
        "with the name, ability and stats written on top.",
    )
    animation = forms.ImageField(
        required=False,
        help_text="Animated WebP, GIF or PNG with transparency, played over the whole card and under the text. "
        "Without a card art above, it plays over the treasure's own card art, in the artwork square. "
        "Leave blank to keep existing.",
    )
    remove_animation = forms.BooleanField(
        required=False, help_text="Take the animation off this frame. Does nothing when a new one is uploaded above."
    )
    credits = forms.CharField(max_length=256, help_text="Artwork credits line.")
    catch_phrase = forms.CharField(
        max_length=512,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Text appended to the catch message during this frame window.",
    )
    chance = forms.IntegerField(
        min_value=1,
        max_value=100,
        initial=100,
        required=False,
        help_text="Probability (1–100) that a new treasure gets this frame, decided when it spawns. "
        "Defaults to 100 (always).",
    )

    def clean_card_art(self):
        art = self.cleaned_data.get("card_art")
        if art and (problem := upload_problem(art)):
            raise ValidationError(problem)
        return art

    def clean_animation(self):
        file = self.cleaned_data.get("animation")
        if file and (problem := upload_problem(file, needs_transparency=True)):
            raise ValidationError(problem)
        return file

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean()
        date_from = cleaned.get("date_from")
        date_to = cleaned.get("date_to")
        if cleaned.get("no_date"):
            if not slugify_frame_name(cleaned.get("name") or ""):
                self.add_error("name", "A frame with no date needs a name: that name is how you give it.")
        elif not date_from:
            self.add_error("date_from", 'Give a first day, or tick "No date" for a frame that never drops.')
        if date_from and date_to and date_to < date_from:
            self.add_error("date_to", "The last day must be on or after the first day.")
        if cleaned.get("chance") is None:
            cleaned["chance"] = 100
        special = None if cleaned.get("no_date") else cleaned.get("special")
        gives = cleaned.get("gives_special")
        if gives and special:
            self.add_error(
                "gives_special",
                "This frame is kept for the treasures of one special: they already have theirs, so it cannot "
                'give another. Pick "Every treasure" or "No special" above, or give nothing.',
            )
        # one list is stored: the special this frame is about, when its box is ticked, and the others ticked
        hidden = set(cleaned.get("hide_overlays") or [])
        linked = gives or special
        if linked and cleaned.get("hide_linked_overlay"):
            hidden.add(linked)
        cleaned["hidden"] = sorted(hidden)
        return cleaned


class FrameAddForm(FrameForm):
    """The global 'Add Frame' page: the same frame, with the treasure it is for picked first."""

    ball = forms.ModelChoiceField(
        queryset=Ball.objects.all().order_by("country"), help_text="The countryball this frame applies to."
    )
    field_order = ["ball"]


# what the address of the "Add Frame" page may fill in: who and when, never the art
PREFILLED = ("ball", "name", "date_from", "date_to", "special", "gives_special")


def _initial_from(query: Any) -> dict[str, Any]:
    """
    What a new frame opens with when its page is reached from a link that says who it is for, like the
    birthdays of the home page: ?ball=12&date_from=2026-05-05&gives_special=79. Everything else keeps its
    default, so the art of the special it gives stays off the framed card unless the box is unticked.
    """
    return {name: query[name] for name in PREFILLED if query.get(name)}


def _initial_of(key: str, entry: dict[str, Any]) -> dict[str, Any]:
    """What the form of an existing frame opens with."""
    period = frame_period(key, entry)
    parsed = parse_frame_key(key)
    special_id = parsed[1] if parsed else None
    gives = given_special(entry)
    hidden = hidden_overlays(entry)
    linked = gives or special_id
    return {
        "name": entry.get("name") or "",
        "emoji": entry.get("emoji") or "",
        "no_date": period is None,
        "date_from": period[0] if period else None,
        "date_to": period[1] if period and period[1] != period[0] else None,
        "special": "" if special_id is None else str(special_id),
        "gives_special": "" if gives is None else str(gives),
        # with no special picked yet the box stays ticked, so that picking one later leaves its art off
        "hide_linked_overlay": linked in hidden if linked else True,
        "hide_overlays": [str(pk) for pk in sorted(hidden - {linked})],
        "card_layout": "full_art" if entry.get("full_art") else "artwork",
        "credits": entry.get("credits") or "",
        "catch_phrase": entry.get("catch") or "",
        "chance": entry.get("chance", 100),
    }


# ── Helpers ───────────────────────────────────────────────────────────────────


def _dated_key(day: date, special_id: int | None, name: str, capacity: dict[str, Any]) -> str:
    """
    The key a dated frame is stored under: its first day and who it is for.

    When that key is free, or already held by a frame of this same name, it is used as it is: adding a frame
    again under the same name and first day writes over itself. Only when it is held by a frame called
    something else does the name go into the key, and the two then sit side by side and are drawn between.
    """
    variant = slugify_frame_name(name)
    plain = frame_key(day, special_id)
    held = capacity.get(plain)
    taken_by_another = is_frame_entry(held) and slugify_frame_name(str(held.get("name") or "")) != variant  # pyright: ignore[reportOptionalMemberAccess]
    return frame_key(day, special_id, variant) if taken_by_another and variant else plain


def store_frame(ball: Ball, cleaned: dict[str, Any], *, replacing: str | None = None) -> tuple[str, dict, int]:
    """
    Write one frame on a treasure, and write it again on every card that already wears it.

    `replacing` is the key of the frame being changed: it is taken out first, so that changing its first day,
    who it is for or its name moves it rather than leaving a copy behind. Without it this is an addition, which
    still writes over a frame of the same name starting the same day, as adding always did.

    Art that is not uploaded again is kept. The frame keeps its `id` through every change: the cards players
    hold carry that id, and it is how they are found and given the new art, name and credits. Returns the key,
    the entry and how many cards followed.

    Raises `ValidationError` when the change would land on another frame.
    """
    capacity: dict[str, Any] = dict(ball.capacity_logic)
    previous = capacity.pop(replacing, None) if replacing else None
    previous = previous if is_frame_entry(previous) else None
    name = (cleaned.get("name") or "").strip()
    emoji = (cleaned.get("emoji") or "").strip()
    no_date = bool(cleaned.get("no_date"))
    date_from: date | None = cleaned.get("date_from")
    date_to: date | None = cleaned.get("date_to") or date_from
    special_id: int | None = None if no_date else cleaned.get("special")

    if no_date or date_from is None:
        key = slugify_frame_name(name)
    else:
        key = _dated_key(date_from, special_id, name, capacity)
    existing = capacity.get(key) if is_frame_entry(capacity.get(key)) else None
    if previous is not None and existing is not None:
        raise ValidationError(
            "Another frame of this treasure already has this name and first day, for the same treasures. "
            "Change one of the three, or change that other frame instead."
        )
    kept = previous or existing or {}

    entry: dict[str, Any] = {
        "id": kept.get("id") or new_frame_id(),
        "credits": cleaned["credits"],
        "catch": cleaned["catch_phrase"],
        "chance": cleaned.get("chance") or 100,
        "full_art": cleaned.get("card_layout") == "full_art",
    }
    if name:
        entry["name"] = name
    if emoji:
        entry["emoji"] = emoji
    if not no_date and date_from is not None and date_to is not None and date_to > date_from:
        entry["until"] = date_to.strftime(DAY_FORMAT)
    if cleaned.get("gives_special"):
        entry["gives_special"] = cleaned["gives_special"]
    if cleaned.get("hidden"):
        entry["hide_overlays"] = list(cleaned["hidden"])

    safe_name = re.sub(r"[^a-z0-9]+", "_", ball.country.lower()).strip("_")
    file_key = re.sub(r"[^a-z0-9_-]+", "_", key)
    for field, part in (("spawn_art", "spawn"), ("card_art", "card"), ("animation", "animation")):
        upload = cleaned.get(field)
        if upload:
            entry[part] = _save_art(upload.read(), f"frame_{safe_name}_{file_key}_{part}.{_extension(upload)}")
        elif kept.get(part) and not (part == "animation" and cleaned.get("remove_animation")):
            entry[part] = kept[part]
    if entry.get("animation") and not entry.get("card"):
        # a card is known as framed by its card art, so the treasure's own is written down
        entry["card"] = ball.collection_card.name
        entry["full_art"] = False

    capacity[key] = entry
    with transaction.atomic():
        ball.capacity_logic = capacity
        ball.save(update_fields=["capacity_logic"])
        followed = BallInstance.objects.filter(ball_id=ball.pk, extra_data__id=entry["id"]).update(
            extra_data=instance_copy(entry)
        )
    return key, entry, followed


def _saved_message(verb: str, ball: Ball, key: str, followed: int) -> str:
    label = next((x["label"] for x in _frames_of(ball) if x["key"] == key), key)
    text = f"{verb} frame for {ball.country}: {label}."
    if followed:
        text += f" {followed} card(s) already wearing it were updated."
    return text


def _preview(frame: dict[str, Any]) -> dict[str, Any]:
    data = frame["data"]
    return {
        **frame,
        "card_url": f"/media/{data['card']}" if data.get("card") else "",
        "spawn_url": f"/media/{data['spawn']}" if data.get("spawn") else "",
        "animation_url": f"/media/{data['animation']}" if data.get("animation") else "",
    }


# ── Admin ─────────────────────────────────────────────────────────────────────


@admin.register(FrameBall)
class FrameAdmin(admin.ModelAdmin):
    list_display = ("country", "frame_count", "frame_dates_display")
    ordering = ("country",)
    search_fields = ("country",)
    show_full_result_count = False

    # ── Queryset ──────────────────────────────────────────────────────────────

    def get_queryset(self, request: HttpRequest) -> QuerySet[Ball]:
        """Only show balls that have at least one frame entry."""
        return Ball.objects.annotate(has_frames=RawSQL(HAS_FRAME_SQL, ())).filter(has_frames=True)

    # ── Changelist columns ────────────────────────────────────────────────────

    @admin.display(description="Frames")
    def frame_count(self, obj: Ball) -> int:
        return len(_frames_of(obj))

    @admin.display(description="Frames (name, then period MM-DD-YYYY)")
    def frame_dates_display(self, obj: Ball) -> str:
        return ", ".join(x["label"] for x in _frames_of(obj)) or "—"

    # ── Permissions ───────────────────────────────────────────────────────────

    def has_delete_permission(self, request: HttpRequest, obj: Ball | None = None) -> bool:
        # Individual frames are removed via delete_date_view, not the Django delete action.
        return False

    # ── Custom URLs ───────────────────────────────────────────────────────────

    def get_urls(self):
        custom = [
            urlpath(
                "<int:ball_pk>/edit/<str:frame_key>/",
                self.admin_site.admin_view(self.edit_view),
                name="frames_frameball_edit",
            ),
            urlpath(
                "<int:ball_pk>/delete_date/<str:date_key>/",
                self.admin_site.admin_view(self.delete_date_view),
                name="frames_frameball_delete_date",
            ),
            urlpath(
                "<int:ball_pk>/delete_frames/",
                self.admin_site.admin_view(self.delete_frames_view),
                name="frames_frameball_delete_frames",
            ),
        ]
        return custom + super().get_urls()

    def _context(self, request: HttpRequest, title: str, **extra: Any) -> dict[str, Any]:
        return {
            **self.admin_site.each_context(request),
            "title": title,
            "opts": self.model._meta,
            "is_popup": False,
            "save_as": False,
            "has_add_permission": self.has_add_permission(request),
            "has_view_permission": self.has_view_permission(request),
            "has_delete_permission": False,
            "has_editable_inline_admin_formsets": False,
            "media": self.media,
            **extra,
        }

    def _store(self, request: HttpRequest, ball: Ball, form: FrameForm, verb: str, replacing: str | None = None):
        """Save the frame of a valid form. Returns its key, or None with the reason written on the form."""
        try:
            key, _, followed = store_frame(ball, form.cleaned_data, replacing=replacing)
        except ValidationError as refused:
            form.add_error(None, refused)
            return None
        self.message_user(request, _saved_message(verb, ball, key, followed))
        return key

    # ── Add view ──────────────────────────────────────────────────────────────

    def add_view(
        self, request: HttpRequest, form_url: str = "", extra_context: dict[str, Any] | None = None
    ) -> HttpResponse:
        if not self.has_add_permission(request):
            raise PermissionDenied

        if request.method == "POST":
            form = FrameAddForm(request.POST, request.FILES)
            if form.is_valid() and self._store(request, form.cleaned_data["ball"], form, "Added") is not None:
                return redirect(reverse("admin:frames_frameball_changelist"))
        else:
            form = FrameAddForm(initial=_initial_from(request.GET))

        context = self._context(
            request,
            "Add Frame",
            form=form,
            add=True,
            change=False,
            has_change_permission=False,
            **(extra_context or {}),
        )
        return render(request, "admin/frames/frameball/add_form.html", context)

    # ── Change view: the frames of one treasure ───────────────────────────────

    def change_view(
        self, request: HttpRequest, object_id: str, form_url: str = "", extra_context: dict[str, Any] | None = None
    ) -> HttpResponse:
        ball = get_object_or_404(Ball, pk=object_id)

        if request.method == "POST":
            if not self.has_change_permission(request, ball):
                raise PermissionDenied
            form = FrameForm(request.POST, request.FILES)
            if form.is_valid() and self._store(request, ball, form, "Saved") is not None:
                return redirect(".")
        else:
            form = FrameForm()

        context = self._context(
            request,
            f"Frames: {ball.country}",
            ball=ball,
            frames=[_preview(frame) for frame in _frames_of(ball)],
            form=form,
            original=ball,
            object_id=object_id,
            add=False,
            change=True,
            has_change_permission=self.has_change_permission(request, ball),
            **(extra_context or {}),
        )
        return render(request, "admin/frames/frameball/change_form.html", context)

    # ── Edit view: one frame ──────────────────────────────────────────────────

    def edit_view(self, request: HttpRequest, ball_pk: int, frame_key: str) -> HttpResponse:
        """
        Change one frame: its name, its period, who gets it, its art, everything. The cards already wearing it
        are written again with what is saved here.
        """
        ball = get_object_or_404(Ball, pk=ball_pk)
        if not self.has_change_permission(request, ball):
            raise PermissionDenied
        frame = next((x for x in _frames_of(ball) if x["key"] == frame_key), None)
        if frame is None:
            raise Http404(f"{ball.country} has no frame stored under {frame_key!r}")

        if request.method == "POST":
            form = FrameForm(request.POST, request.FILES)
            if form.is_valid() and self._store(request, ball, form, "Changed", replacing=frame_key) is not None:
                return redirect(reverse("admin:frames_frameball_change", args=[ball.pk]))
        else:
            form = FrameForm(initial=_initial_of(frame_key, frame["data"]))

        wearing = BallInstance.objects.filter(ball_id=ball.pk, extra_data__id=frame["data"].get("id") or "-").count()
        context = self._context(
            request,
            f"Change frame: {frame['label']}",
            ball=ball,
            frame=_preview(frame),
            wearing=wearing,
            form=form,
            add=False,
            change=True,
            has_change_permission=True,
        )
        return render(request, "admin/frames/frameball/edit_form.html", context)

    # ── Delete views ──────────────────────────────────────────────────────────

    def delete_date_view(self, request: HttpRequest, ball_pk: int, date_key: str) -> HttpResponse:
        if not self.has_change_permission(request):
            raise PermissionDenied

        # a named frame has no date, it is deleted the same way
        if parse_frame_key(date_key) is None and not is_named_key(date_key):
            self.message_user(request, f"Invalid frame key: {date_key!r}.", level=messages.ERROR)
            return redirect(reverse("admin:frames_frameball_changelist"))

        ball = get_object_or_404(Ball, pk=ball_pk)
        capacity: dict[str, Any] = dict(ball.capacity_logic)
        label = next((x["label"] for x in _frames_of(ball) if x["key"] == date_key), date_key)

        if date_key not in capacity:
            self.message_user(request, f"Frame {label} not found on {ball.country}.", level=messages.WARNING)
        else:
            capacity.pop(date_key)
            ball.capacity_logic = capacity
            ball.save(update_fields=["capacity_logic"])
            self.message_user(request, f"Removed frame {label} from {ball.country}.")

        return redirect(reverse("admin:frames_frameball_change", args=[ball_pk]))

    def delete_frames_view(self, request: HttpRequest, ball_pk: int) -> HttpResponse:
        """
        Remove every ticked frame at once. The cards that wear one keep it as it was: only the frame stops
        being given, and stops being something that can be changed.
        """
        if not self.has_change_permission(request):
            raise PermissionDenied

        ball = get_object_or_404(Ball, pk=ball_pk)
        back = redirect(reverse("admin:frames_frameball_change", args=[ball_pk]))
        if request.method != "POST":
            return back

        labels = {frame["key"]: frame["label"] for frame in _frames_of(ball)}
        # only the keys holding a frame of this treasure, so nothing else in capacity_logic can be posted away
        removed = [key for key in dict.fromkeys(request.POST.getlist("frame")) if key in labels]
        if not removed:
            self.message_user(request, "No frame was ticked.", level=messages.WARNING)
            return back

        gone = set(removed)
        ball.capacity_logic = {key: value for key, value in ball.capacity_logic.items() if key not in gone}
        ball.save(update_fields=["capacity_logic"])
        if len(removed) == 1:
            self.message_user(request, f"Removed frame {labels[removed[0]]} from {ball.country}.")
        else:
            self.message_user(request, f"Removed {len(removed)} frames from {ball.country}.")
        return back
