"""
Presets: what a saved character and its items are worth today.

A preset keeps the ids of up to three cards and nothing else. Between the day it was saved and the day it
is used, any of them can have been traded away, deleted, retired from the dex or moved to another group.
So a preset is never trusted as it is: everything that shows one or uses one (the list, the choices
offered under an argument, `/battle add`) reads its cards here first, and gets for each of them either the
card as it is now or the reason it can no longer be used. One place decides that, so the list never calls
fine a preset that `/battle add` then turns away.
"""

from dataclasses import dataclass
from typing import Iterable

from django.db.models import QuerySet, Value
from django.db.models.functions import Lower

from bd_models.models import BallInstance

from ..models import BattlePreset, BattleSettings, retired, role_of

# the parts of a preset, in the order they are shown, and what a player reads for each
ROLE_NAMES = {"character": "character", "weapon": "weapon", "fruit": "devil fruit"}


def clean_name(raw: str) -> str:
    """A preset's name as it is kept: no space at either end, and one at most between two words."""
    return " ".join(raw.split())


def named(player_id: int, name: str) -> "QuerySet[BattlePreset]":
    """
    The preset of this player going by this name, whatever the capitals.

    Both sides are lowered by the database, the way its unique index does it: lowered in Python, a name
    could be found free here and still be refused by the index.
    """
    return BattlePreset.objects.alias(key=Lower("name")).filter(player_id=player_id, key=Lower(Value(name)))


@dataclass
class SavedCard:
    """One card of a preset: the row as it is now, None when it is gone, and why it cannot be used."""

    role: str
    instance_id: int
    card: BallInstance | None
    problem: str | None

    @property
    def name(self) -> str:
        return self.card.countryball.country if self.card is not None else f"#{self.instance_id:0X}"

    @property
    def tag(self) -> str:
        """The card as it reads everywhere else in the bot, or its bare id once the row is gone."""
        if self.card is None:
            return f"#{self.instance_id:0X}"
        return self.card.description(short=True)


@dataclass
class LoadedPreset:
    preset: BattlePreset
    cards: dict[str, SavedCard]

    @property
    def character(self) -> SavedCard:
        return self.cards["character"]

    @property
    def problems(self) -> list[str]:
        return [saved.problem for saved in self.cards.values() if saved.problem]

    def label(self) -> str:
        """One line of plain text for the list Discord shows under an argument."""
        if self.problems:
            return f"⚠ {self.preset.name} — broken: {self.problems[0]}".replace("*", "").replace("`", "")
        text = f"{self.preset.name} — {self.character.name}"
        held = [saved.name for role, saved in self.cards.items() if role != "character"]
        if held:
            text += " — holds " + ", ".join(held)
        return text

    def lines(self) -> list[str]:
        """The preset as `/battle preset list` shows it: what it holds, then what is wrong with it."""
        parts = [f"`{self.character.tag}`"]
        parts += [f"{ROLE_NAMES[role]} `{saved.tag}`" for role, saved in self.cards.items() if role != "character"]
        mark = "⚠️ " if self.problems else ""
        text = [f"{mark}**{self.preset.name}** — " + " · ".join(parts)]
        text += [f"-# ┗ Broken: {problem}" for problem in self.problems]
        return text


def problem_with(
    card: BallInstance | None, instance_id: int, role: str, player_id: int, battle_settings: BattleSettings
) -> str | None:
    """Why a card saved in a preset to play `role` cannot do so today, None when it can."""
    kind = ROLE_NAMES[role]
    if card is None:
        return f"The {kind} card `#{instance_id:0X}` no longer exists."
    name = card.countryball.country
    if card.player_id != player_id:
        return f"**{name}** (`#{instance_id:0X}`) is no longer yours."
    if reason := retired(card):
        return reason
    if role_of(card.ball_id, battle_settings) != role:
        # the groups a treasure belongs to are the panel's to change: a sword saved as a weapon may not
        # be one any more, and it must not slip into the other slot because it now sits in that group
        return f"**{name}** is no longer a {kind}."
    return None


async def load(presets: Iterable[BattlePreset], battle_settings: BattleSettings) -> list[LoadedPreset]:
    """Read the cards of these presets as they are now, all of them in one query."""
    presets = list(presets)
    wanted = {
        pk for preset in presets for pk in (preset.character_id, preset.weapon_id, preset.fruit_id) if pk is not None
    }
    # the default manager leaves out the cards marked as deleted, which is what is wanted: such a card is
    # gone for its player, even if its row is still there
    found = {
        card.pk: card async for card in BallInstance.objects.filter(pk__in=wanted).select_related("ball", "player")
    }
    loaded = []
    for preset in presets:
        cards = {}
        for role in ROLE_NAMES:
            instance_id = getattr(preset, f"{role}_id")
            if instance_id is None:
                continue
            card = found.get(instance_id)
            problem = problem_with(card, instance_id, role, preset.player_id, battle_settings)
            cards[role] = SavedCard(role, instance_id, card, problem)
        loaded.append(LoadedPreset(preset, cards))
    return loaded
