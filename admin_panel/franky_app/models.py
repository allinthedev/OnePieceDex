"""
What Franky, the helper bot, reads from this one.

Franky is a separate bot. It shows players how rare a treasure is, and it answers in the chat with lines and
trigger words. Its lists used to be copied by hand; it now asks for them here every few minutes, so the
treasures of the panel and the lines below are the only copy anybody edits.
"""

from asgiref.sync import sync_to_async
from django.core.exceptions import ValidationError
from django.db import models

from bd_models.models import BallGroup

# what a message holds
MESSAGE_LIMIT = 2000
# what the option of a slash command holds
QUIZ_NAME_LIMIT = 100

# the lists of Franky, and the group each is read from when the settings name none
CATEGORIES = {"fruit": "Devil fruits", "character": "Characters", "ship": "Ships", "weapon": "Weapons"}


def _group(what: str):
    return models.ForeignKey(
        BallGroup,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text=f"The {what} Franky lists: the enabled treasures of this group.",
    )


class FrankySettings(models.Model):
    """The one row of settings of the bridge. Read on every request, so a change takes at once."""

    enabled = models.BooleanField(
        default=False,
        help_text="Let Franky read. Off, it is answered 503 and goes on with the last lists it was given.",
    )
    shared_secret = models.CharField(
        max_length=128,
        blank=True,
        default="",
        help_text="The value Franky has as OPDEX_BRIDGE_SECRET. A long random string. Empty: nobody can read.",
    )
    fruit_group = _group("devil fruits")
    fruit_group_id: int | None
    character_group = _group("characters")
    character_group_id: int | None
    ship_group = _group("ships")
    ship_group_id: int | None
    weapon_group = _group("weapons")
    weapon_group_id: int | None
    lines_imported_at = models.DateTimeField(null=True, blank=True, editable=False)
    quizzes_imported_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        managed = True
        db_table = "frankysettings"
        verbose_name = "Franky settings"
        verbose_name_plural = "Franky settings"

    def __str__(self) -> str:
        return "Franky settings"

    @classmethod
    def load(cls) -> "FrankySettings":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @classmethod
    async def aload(cls) -> "FrankySettings":
        return await sync_to_async(cls.load)()


class FrankyLine(models.Model):
    """Something Franky says by itself, about once every fifty messages, in the channels it is set up in."""

    text = models.TextField(max_length=MESSAGE_LIMIT, help_text="Discord formatting works. 2000 characters at most.")
    enabled = models.BooleanField(default=True, help_text="Off: kept here, and Franky does not say it.")

    class Meta:
        managed = True
        db_table = "frankyline"
        verbose_name = "line"
        ordering = ("pk",)

    def __str__(self) -> str:
        return self.text if len(self.text) <= 80 else f"{self.text[:77]}..."


class FrankyTrigger(models.Model):
    """Words Franky answers to. One of the responses is picked at random."""

    words = models.TextField(
        help_text="One per line. A word that starts with a dot, like .boost, is answered in every channel; any "
        "other one only in the channels Franky's lines are set up in. It is found anywhere in a message, so "
        "avoid short ones."
    )
    enabled = models.BooleanField(default=True, help_text="Off: kept here, and Franky does not answer.")

    responses: "models.QuerySet[FrankyResponse]"

    class Meta:
        managed = True
        db_table = "frankytrigger"
        verbose_name = "trigger"
        ordering = ("pk",)

    @property
    def word_list(self) -> list[str]:
        return [word.strip() for word in self.words.splitlines() if word.strip()]

    def clean(self):
        super().clean()
        words = self.word_list
        if not words:
            raise ValidationError({"words": "Give at least one word."})
        if short := [word for word in words if len(word) < 2]:
            raise ValidationError({"words": f"Too short, it would answer to nearly everything: {', '.join(short)}"})
        mine = {word.lower() for word in words}
        for other in FrankyTrigger.objects.exclude(pk=self.pk):
            if taken := mine.intersection(word.lower() for word in other.word_list):
                raise ValidationError({"words": f"Already used by another trigger: {', '.join(sorted(taken))}"})

    def __str__(self) -> str:
        return ", ".join(self.word_list)


class FrankyResponse(models.Model):
    trigger = models.ForeignKey(FrankyTrigger, on_delete=models.CASCADE, related_name="responses")
    trigger_id: int
    text = models.TextField(max_length=MESSAGE_LIMIT, help_text="2000 characters at most.")

    class Meta:
        managed = True
        db_table = "frankyresponse"
        verbose_name = "response"
        ordering = ("pk",)

    def __str__(self) -> str:
        return self.text if len(self.text) <= 80 else f"{self.text[:77]}..."


class FrankyQuiz(models.Model):
    """A topic players pick in /start_quiz. Each round asks one of its questions at random."""

    name = models.CharField(
        max_length=QUIZ_NAME_LIMIT, unique=True, help_text="Shown to players in the list of /start_quiz."
    )
    enabled = models.BooleanField(default=True, help_text="Off: kept here, and players cannot start it.")

    questions: "models.QuerySet[FrankyQuestion]"

    class Meta:
        managed = True
        db_table = "frankyquiz"
        verbose_name = "quiz"
        verbose_name_plural = "quizzes"
        ordering = ("name",)

    def __str__(self) -> str:
        return self.name


class FrankyQuestion(models.Model):
    quiz = models.ForeignKey(FrankyQuiz, on_delete=models.CASCADE, related_name="questions")
    quiz_id: int
    question = models.TextField(max_length=MESSAGE_LIMIT, help_text="2000 characters at most.")
    answers = models.TextField(
        max_length=MESSAGE_LIMIT,
        help_text="One accepted answer per line. The first one is shown when the round ends. Capitals do not "
        "matter, but the rest must be typed exactly: add the other spellings players may use.",
    )
    enabled = models.BooleanField(default=True, help_text="Off: kept here, and never asked.")

    class Meta:
        managed = True
        db_table = "frankyquestion"
        verbose_name = "quiz question"
        ordering = ("pk",)

    @property
    def answer_list(self) -> list[str]:
        return [answer.strip() for answer in self.answers.splitlines() if answer.strip()]

    def clean(self):
        super().clean()
        if not self.answer_list:
            raise ValidationError({"answers": "Give at least one answer."})

    def __str__(self) -> str:
        return self.question if len(self.question) <= 80 else f"{self.question[:77]}..."
