"""
The player side of poneglyph hunts: see the stones, hand a set in, hold the stone.

Nothing about progress is stored until a set is handed in. Whether a player can claim is
worked out from the treasures they own at that moment, and the claim itself is the only write.
The database, not the button, is what stops the same stone being claimed twice.
"""

import logging
from datetime import datetime
from typing import TYPE_CHECKING

import discord
from asgiref.sync import sync_to_async
from crew_app.models import Crew, CrewMembership, CrewWarRule
from crew_app.scoring import score_quietly
from currency_app.models import BerryTransaction
from discord import app_commands
from discord.ext import commands, tasks
from django.db import IntegrityError
from django.utils import timezone

from ballsdex.core.discord import View
from ballsdex.core.game_events import Event, EventContext, bus
from ballsdex.core.utils.broadcast import announce_to_spawn_channels
from bd_models.models import BallInstance, Player
from hunt_app import handin, headstart
from hunt_app.models import Hunt, HuntCompletion, Poneglyph, PoneglyphClaim
from hunt_app.rewards import split_reward
from settings.models import settings
from settings.utils import format_currency

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot

log = logging.getLogger("ballsdex.packages.hunt")

HELD = "✅"
MISSING = "⬜"
# a stone that has not surfaced yet, and one whose window has passed. Both are listed rather
# than hidden: a hunt reads as a calendar that way, and a latecomer can see what they missed
LOCKED = "🔒"
CLOSED = "⌛"

# what one select menu can list, and so how many copies are offered at a time
PAGE = 25
# a line taking up to this many copies has each of them written out in full before the hand-in.
# Past it only their ids are, which still says which ones go. It is also how many ids are left
# of a line once a set has grown too long to name them all
SPELLED_OUT = 5
# how long the list of what goes may be: it sits in the description of an embed, which holds 4096
# characters, and the line saying how much was left out has to fit after it
LISTING_BUDGET = 3900
# how long the list of special copies in the second question may be. It sits in the message itself,
# which holds 2000 characters, with the question around it and the answer appended after it
PRIZED_BUDGET = 1300


def stone_icon(stone: Poneglyph, held: bool, at=None) -> str:
    """The single character standing for what this stone is doing right now."""
    if held:
        return HELD
    if not stone.has_surfaced(at):
        return LOCKED
    if stone.has_closed(at):
        return CLOSED
    return MISSING


def stone_note(stone: Poneglyph, at=None) -> str:
    """What to say beside a stone's name in an embed: when it opens, or when it closed."""
    if not stone.has_surfaced(at):
        return f" — surfaces {discord.utils.format_dt(stone.opens_at, style='R')}"  # pyright: ignore[reportArgumentType]
    if stone.has_closed(at):
        return f" — closed {discord.utils.format_dt(stone.closes_at, style='R')}"  # pyright: ignore[reportArgumentType]
    if stone.closes_at:
        return f" — until {discord.utils.format_dt(stone.closes_at, style='R')}"
    return ""


def media_url(field) -> str | None:
    """The public URL of an uploaded image, or None when nothing was uploaded."""
    return f"{settings.site_base_url}/media/{field.name}" if field else None


async def crew_of(player: Player) -> Crew | None:
    membership = await CrewMembership.objects.filter(player=player).select_related("crew").afirst()
    return membership.crew if membership else None


async def stones_held(hunt: Hunt, player: Player, crew: Crew | None) -> set[int]:
    """The ids of the poneglyphs already held, by the crew in a crew hunt or by the player."""
    claims = PoneglyphClaim.objects.filter(poneglyph__hunt=hunt)
    claims = claims.filter(crew=crew) if hunt.is_crew_hunt else claims.filter(player=player, crew__isnull=True)
    return {poneglyph_id async for poneglyph_id in claims.values_list("poneglyph_id", flat=True)}


async def progress_of(poneglyph: Poneglyph, player: Player) -> list[tuple[str, int, int, bool]]:
    """
    What the player has towards this stone: `(label, owned, needed, consumed)` per line.
    """
    rows = []
    async for requirement in poneglyph.requirements.select_related("ball", "special").all():
        owned = await requirement.matching(player).acount()
        label = requirement.cached_ball.country
        if special := requirement.cached_special:
            label += f" ({special.name})"
        rows.append((label, owned, requirement.amount, requirement.consume))
    return rows


def card_label(card: BallInstance) -> str:
    """
    One copy told apart from its twins: the marks and the id the rest of the dex shows it under,
    then whatever makes it more than a plain copy, by name.
    """
    label = card.short_description(is_trade=True)
    traits = [special.name] if (special := card.specialcard) else []
    if card.framed:
        traits.append(f"{card.frame_name} frame" if card.frame_name else "framed")
    return label + (f" ({', '.join(traits)})" if traits else "")


def card_stats(card: BallInstance) -> str:
    return f"ATK:{card.attack_bonus:+d}% HP:{card.health_bonus:+d}%"


class PoneglyphView(discord.ui.View):
    """One stone on its own: what it asks for, what the player has, and the hand-in button."""

    def __init__(self, cog: "HuntCog", hunt: Hunt, poneglyph: Poneglyph, player: Player, crew: Crew | None):
        super().__init__(timeout=180)
        self.cog = cog
        self.hunt = hunt
        self.poneglyph = poneglyph
        self.player = player
        self.crew = crew
        self.rows: list[tuple[str, int, int, bool]] = []
        self.held = False
        self.surfaced = True
        self.closed = False
        # set while this player is still in the wait of someone who claimed in the previous hunt
        self.waiting: tuple[datetime, Hunt] | None = None

    async def load(self):
        now = timezone.now()
        self.waiting = await sync_to_async(headstart.held_back)(self.hunt, self.player, now)
        self.surfaced = self.poneglyph.has_surfaced(now)
        self.closed = self.poneglyph.has_closed(now)
        self.held = self.poneglyph.pk in await stones_held(self.hunt, self.player, self.crew)
        # a stone that has not surfaced keeps its set to itself: that is the whole point of a
        # release date, and reading it off a disabled button would give the game away
        self.rows = await progress_of(self.poneglyph, self.player) if self.surfaced else []
        complete = bool(self.rows) and all(owned >= needed for _, owned, needed, _ in self.rows)

        self.hand_in.disabled = True
        if self.held:
            self.hand_in.label = "Already held"
        elif not self.surfaced:
            self.hand_in.label = "Not surfaced yet"
        elif self.closed:
            self.hand_in.label = "This stone has closed"
        elif self.hunt.is_crew_hunt and self.crew is None:
            self.hand_in.label = "Pick a crew first"
        elif complete:
            self.hand_in.disabled = False
        return self

    def embed(self) -> discord.Embed:
        embed = discord.Embed(
            title=f"{stone_icon(self.poneglyph, self.held)} {self.poneglyph.name}",
            colour=settings.embed_colour,
            description=self.poneglyph.hint or None,
        )
        if not self.surfaced:
            embed.add_field(
                name="Not surfaced yet",
                value="This stone has not been read yet. It surfaces "
                f"{discord.utils.format_dt(self.poneglyph.opens_at, style='R')}, and only then does it say "  # pyright: ignore[reportArgumentType]
                "what it asks for.",
                inline=False,
            )
            if url := media_url(self.hunt.poneglyph_image):
                embed.set_thumbnail(url=url)
            return embed
        if self.closed:
            embed.add_field(
                name="Closed",
                value=f"This stone closed {discord.utils.format_dt(self.poneglyph.closes_at, style='R')}. "  # pyright: ignore[reportArgumentType]
                "Whatever it asked for, it is no longer taking it.",
                inline=False,
            )
        elif self.poneglyph.closes_at:
            embed.add_field(
                name="Closes", value=discord.utils.format_dt(self.poneglyph.closes_at, style="R"), inline=False
            )
        if self.rows:
            embed.add_field(
                name="Bring these",
                value="\n".join(
                    f"{HELD if owned >= needed else MISSING} **{label}** — {min(owned, needed)}/{needed}"
                    + (" *(consumed)*" if consumed else "")
                    for label, owned, needed, consumed in self.rows
                )[:1024],
                inline=False,
            )
        else:
            embed.add_field(name="Bring these", value="Nothing has been set for this stone yet.", inline=False)
        if self.waiting and not self.held and not self.closed:
            # said here because this message is only ever shown to the player it is about: the
            # hunt itself, which everybody in the channel reads, says nothing of who is waiting
            until, previous = self.waiting
            embed.add_field(
                name="Head start for the others",
                value=f"You claimed a stone in **{previous.name}**, so you can hand a set in for this hunt "
                f"{discord.utils.format_dt(until, style='R')}.",
                inline=False,
            )
        if url := media_url(self.hunt.poneglyph_image):
            embed.set_thumbnail(url=url)
        return embed

    @discord.ui.button(label="Hand the set in", style=discord.ButtonStyle.success)
    async def hand_in(self, interaction: discord.Interaction["BallsDexBot"], button: discord.ui.Button):
        # before any copy is listed or chosen: there is no point in asking which cards go for a
        # hand-in that is about to be refused. `handin.take` asks again, and is what decides
        if waiting := await sync_to_async(headstart.held_back)(self.hunt, self.player):
            await interaction.response.send_message(headstart.refusal(*waiting), ephemeral=True)
            return
        try:
            # read now rather than when the stone was opened: the copies named in the question
            # below are the very ones that go, so they have to be the ones held at this moment
            lines = await sync_to_async(handin.lines_of)(self.poneglyph, self.player)
        except handin.Refused as refusal:
            await interaction.response.send_message(str(refusal), ephemeral=True)
            return
        confirm = HandInView(interaction, self.hunt, self.poneglyph, self.crew, lines)
        listed = confirm.embed()
        await interaction.response.send_message(
            confirm.content(),
            view=confirm,
            ephemeral=True,
            **({"embed": listed} if listed else {}),  # pyright: ignore[reportArgumentType]
        )
        await confirm.wait()
        if not confirm.value:
            return
        # the confirming click has already answered its own message, so the outcome of the claim
        # goes out as a follow-up of that click rather than of the button above
        answer = confirm.interaction_response
        claimed, message = await self.cog.claim(
            self.hunt, self.poneglyph, self.player, self.crew, interaction.guild_id, confirm.picks()
        )
        # the player hears the outcome first: everything below is decoration, and decoration
        # must never be the reason an answer never arrives
        await answer.followup.send(message, ephemeral=True)
        if not claimed:
            return

        button.disabled = True
        button.label = "Held"
        try:
            # this view was sent ephemerally, so it can only be edited back through the
            # follow-up. Message.edit has no real message to act on and answers 404
            await interaction.followup.edit_message(interaction.message.id, view=self)  # pyright: ignore[reportOptionalMemberAccess]
        except (discord.HTTPException, AttributeError):
            pass


class HandInView(View):
    """
    The last question before a set is handed in, and the place to change which copies go.

    The copies about to be consumed are spelled out one by one: handing a set in is the only
    thing in the hunt that destroys anything, and "are you sure" is worth nothing if it does not
    say what is about to go. Where the player holds more copies than a line takes, a menu lets
    them swap the bot's pick for the ones they would rather part with. Left alone the pick
    stands, so somebody who does not care still answers with one click.

    One click, unless a copy that goes wears a special or a frame the stone never asked for.
    Those are the cards nobody means to lose to a line a plain copy would have met, and a list of
    twenty copies is easy to tick without reading. So the tick then asks again, about those
    copies alone, and only the answer to that second question hands anything in.

    Discord gives a menu 25 options and a message five rows, so the choice is made one line of
    the set at a time and one page of copies at a time.
    """

    def __init__(
        self,
        interaction: discord.Interaction["BallsDexBot"],
        hunt: Hunt,
        poneglyph: Poneglyph,
        crew: Crew | None,
        lines: list[handin.Line],
    ):
        super().__init__(timeout=180)
        # the click this question answers: an ephemeral message can only be edited through it
        self.interaction = interaction
        self.hunt = hunt
        self.poneglyph = poneglyph
        self.crew = crew
        self.lines = lines
        choosable = [line for line in lines if line.has_choice]
        # the menu that moves from one line to the next is a menu too, and lists 25 at most
        self.open = choosable[:PAGE]
        self.unlisted = len(choosable) - len(self.open)
        self.current = 0
        self.page = 0
        # whether the second question is the one on screen: the tick was pressed over a special
        self.asking_again = False
        self.answered = False
        self.value: bool | None = None
        self.interaction_response: discord.Interaction["BallsDexBot"]
        self.restrict_author(interaction.user.id)
        self.arrange()

    def picks(self) -> dict[int, list[int]]:
        """The copies agreed to, by line of the set: what the claim is asked to consume."""
        return {line.requirement.pk: list(line.chosen) for line in self.lines}

    def shown(self) -> list[BallInstance]:
        """The copies on the page of the menu being looked at."""
        if not self.open:
            return []
        return self.open[self.current].cards[self.page * PAGE : (self.page + 1) * PAGE]

    # -- what the message says ------------------------------------------------------------------

    def prized(self) -> list[BallInstance]:
        """The copies about to go that wear a special or a frame their line did not ask for."""
        return [card for line in self.lines for card in line.prized()]

    def content(self) -> str:
        """The question, and the small print that goes with it."""
        if self.asking_again:
            return self.second_question()
        text = [f"Hand the set in for **{self.poneglyph.name}**?"]
        if self.lines:
            text.append(
                f"The {settings.plural_collectible_name} listed below are **handed over for good** and will "
                "leave your collection."
            )
        else:
            text.append(f"-# Nothing is consumed — you keep every {settings.collectible_name}.")
        text += self.notes()
        # short of the 2000 a message holds: the answer to the question is appended to it
        return "\n".join(text)[:1950]

    def second_question(self) -> str:
        """
        The question asked again, about the special copies alone.

        Each one is named, since "some of these are special" is no more of a warning than the
        tick was. Past what a message holds the rest are counted: the embed under the question
        still lists every copy that goes.
        """
        prized = self.prized()
        # a special its line asked for is not what the question is about, the frame on that copy is
        specials = any(card.special_id != line.requirement.special_id for line in self.lines for card in line.prized())
        frames = any(card.framed for card in prized)
        wearing = "a special or a frame" if specials and frames else "a frame" if frames else "a special"
        text = [
            f"\N{WARNING SIGN}\N{VARIATION SELECTOR-16} **{len(prized)} of the {settings.plural_collectible_name} "
            f"you are about to hand in for {self.poneglyph.name} "
            + (f"wears {wearing}" if len(prized) == 1 else f"wear {wearing}")
            + ", and the stone does not ask for one:**"
        ]
        rows = [f"- {card_label(card)}" for card in prized]
        used = 0
        for index, row in enumerate(rows):
            if used + len(row) + 1 > PRIZED_BUDGET:
                text.append(f"- and {len(rows) - index} more")
                break
            text.append(row)
            used += len(row) + 1
        text.append(
            ("It is" if len(prized) == 1 else "They are")
            + " **destroyed with the rest of the set** and cannot be given back. Hand the set in anyway?"
        )
        if any(line.has_choice for line in self.lines):
            text.append("-# Going back lets you choose other copies.")
        if self.hunt.is_crew_hunt and self.crew is not None:
            text.append(f"-# The stone goes to **{self.crew.name}**, not to you alone.")
        # short of the 2000 a message holds: the answer to the question is appended to it
        return "\n".join(text)[:1950]

    def embed(self) -> discord.Embed | None:
        """
        What is about to go, copy by copy, or nothing at all for a set that consumes nothing.

        In an embed rather than in the message itself: a stone can ask for 25 treasures, and 25
        copies with their marks and bonuses do not fit in the 2000 characters of a message.
        """
        if not self.lines:
            return None
        return discord.Embed(
            title="Handed over for good", colour=settings.embed_colour, description="\n".join(self.listing())
        )

    def listing(self) -> list[str]:
        """
        The copies about to go, each on its own line while that fits in an embed.

        A set of many lines, or a line of many copies, is told more briefly rather than cut off
        halfway: by ids alone first, then by a few of them, then by how many of what.
        """
        rows: list[str] = []
        for detail in (3, 2, 1, 0):
            rows = [row for line in self.lines for row in self.rows_of(line, detail)]
            if sum(len(row) + 1 for row in rows) <= LISTING_BUDGET:
                return rows
        kept: list[str] = []
        for row in rows:
            if sum(len(above) + 1 for above in kept) + len(row) > LISTING_BUDGET:
                kept.append(f"- and {len(rows) - len(kept)} more")
                break
            kept.append(row)
        return kept

    @staticmethod
    def rows_of(line: handin.Line, detail: int) -> list[str]:
        going = line.going()
        complete = len(going) == line.needed
        if detail == 3 and complete and line.needed <= SPELLED_OUT:
            return [f"- {card_label(card)} {card_stats(card)}" for card in going]
        row = f"- **{line.label}** ×{line.needed}"
        if detail and going:
            named = going if detail >= 2 else going[:SPELLED_OUT]
            row += ": " + ", ".join(f"`#{card.pk:0X}`" for card in named)
            if len(going) > len(named):
                row += f" and {len(going) - len(named)} more"
        if not complete:
            row += f" — **{len(going)} chosen so far**"
        return [row]

    def notes(self) -> list[str]:
        """The small print under the list: what can be changed, and what the player should not miss."""
        notes = []
        favourites = sum(card.favorite for line in self.lines for card in line.going())
        if favourites:
            notes.append(
                f"-# {settings.favorited_collectible_emoji} {favourites} of these "
                + ("is a favourite of yours." if favourites == 1 else "are favourites of yours.")
            )
        if self.open:
            named = ", ".join(f"**{line.label}**" for line in self.open[:3])
            if len(self.open) > 3:
                named += f" and {len(self.open) - 3} more"
            notes.append(
                f"-# You hold more copies of {named} than this stone takes. The menu changes which ones go; "
                "left as it is, the ones listed below are handed in."
            )
        for line in self.open:
            if len(line.chosen) < line.needed:
                notes.append(
                    f"-# Choose {line.needed - len(line.chosen)} more for **{line.label}** before handing the set in."
                )
            if line.spare > len(line.cards):
                notes.append(f"-# Only {len(line.cards)} of your {line.spare} copies of **{line.label}** are listed.")
        if self.unlisted:
            notes.append(
                f"-# The menu holds {PAGE} lines of the set. For the {self.unlisted} it has no room for, the "
                "copies listed below are the ones that go."
            )
        if self.hunt.is_crew_hunt and self.crew is not None:
            notes.append(f"-# The stone goes to **{self.crew.name}**, not to you alone.")
        return notes

    # -- what the message offers ----------------------------------------------------------------

    def arrange(self):
        """Lay the components out for the line and the page being looked at."""
        self.clear_items()
        if self.asking_again:
            # nothing else is offered: the selection is the one being asked about, and changing
            # it under the question would have the player agree to a list they are not reading
            self.add_item(self.final_button)
            self.add_item(self.back_button)
            return
        if self.open:
            line = self.open[self.current]
            if len(self.open) > 1:
                self.line_select.options = [
                    discord.SelectOption(
                        label=other.label[:100],
                        value=str(index),
                        description=f"Takes {other.needed} of your {other.spare} copies",
                        default=index == self.current,
                    )
                    for index, other in enumerate(self.open)
                ]
                self.add_item(self.line_select)

            pages = -(-len(line.cards) // PAGE)
            self.page = max(0, min(self.page, pages - 1))
            shown = self.shown()
            self.card_select.options = [self.option(card, line) for card in shown]
            self.card_select.placeholder = (
                f"{line.label}: the one that goes" if line.needed == 1 else f"{line.label}: the {line.needed} that go"
            )[:150]
            if pages == 1:
                # everything is in front of the player, so Discord itself can hold them to the count
                self.card_select.min_values = self.card_select.max_values = line.needed
            else:
                # the rest of the choice may sit on another page, so a page alone can be left
                # short. The confirm button is what waits for the count to be right
                self.card_select.min_values = 1 if line.needed == 1 else 0
                self.card_select.max_values = min(len(shown), line.needed)
            self.add_item(self.card_select)

            if pages > 1:
                self.previous_page.disabled = self.page == 0
                self.next_page.disabled = self.page >= pages - 1
                self.page_number.label = f"{self.page + 1}/{pages}"
                self.add_item(self.previous_page)
                self.add_item(self.page_number)
                self.add_item(self.next_page)

        self.confirm_button.disabled = any(len(line.chosen) != line.needed for line in self.lines)
        self.add_item(self.confirm_button)
        self.add_item(self.cancel_button)

    @staticmethod
    def option(card: BallInstance, line: handin.Line) -> discord.SelectOption:
        """A copy as the menu shows it, laid out the way the trade menu lists one."""
        described = (
            f"ATK: {card.attack} ({card.attack_bonus:+d}%) • HP: {card.health} ({card.health_bonus:+d}%) "
            f"• {card.catch_date:%Y/%m/%d}"
        )
        if card.favorite:
            described += " • favourite"
        return discord.SelectOption(
            label=card_label(card)[:100],
            value=str(card.pk),
            description=described[:100],
            default=card.pk in line.chosen,
        )

    async def redraw(self, interaction: discord.Interaction["BallsDexBot"]):
        self.arrange()
        await interaction.response.edit_message(content=self.content(), embed=self.embed(), view=self)

    async def interaction_check(self, interaction: discord.Interaction["BallsDexBot"]) -> bool:
        if not await super().interaction_check(interaction):
            return False
        if self.answered:
            await interaction.response.send_message("You've already made a choice.", ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True  # type: ignore
        try:
            await self.interaction.edit_original_response(view=self)
        except discord.HTTPException:
            pass

    @discord.ui.select(placeholder="Change the copies of another treasure", row=0)
    async def line_select(self, interaction: discord.Interaction["BallsDexBot"], select: discord.ui.Select):
        value = select.values[0] if select.values else ""
        if value.isdigit() and int(value) < len(self.open):
            self.current = int(value)
            self.page = 0
        await self.redraw(interaction)

    @discord.ui.select(row=1)
    async def card_select(self, interaction: discord.Interaction["BallsDexBot"], select: discord.ui.Select):
        line = self.open[self.current]
        shown = {card.pk for card in self.shown()}
        picked = [int(value) for value in dict.fromkeys(select.values) if value.isdigit()]
        # a click can be older than the page it lands on. One that names a copy this page does
        # not show was made on another page, or for another line, and changes nothing here. So
        # does one that lands once the second question is up: what was asked about stays as it is
        if not self.asking_again and all(pk in shown for pk in picked):
            elsewhere = [pk for pk in line.chosen if pk not in shown]
            # the copies just picked are the ones meant. When they are more than the line has room
            # left for, what gives way is what was chosen on the pages the player is not looking at
            surplus = len(elsewhere) + len(picked) - line.needed
            line.chosen = elsewhere[max(surplus, 0) :] + picked[: line.needed]
        await self.redraw(interaction)

    @discord.ui.button(label="◀", style=discord.ButtonStyle.secondary, row=2)
    async def previous_page(self, interaction: discord.Interaction["BallsDexBot"], button: discord.ui.Button):
        self.page -= 1
        await self.redraw(interaction)

    @discord.ui.button(label="1/1", style=discord.ButtonStyle.secondary, disabled=True, row=2)
    async def page_number(self, interaction: discord.Interaction["BallsDexBot"], button: discord.ui.Button):
        # never pressed: it sits between the arrows to say which page this is
        await self.redraw(interaction)

    @discord.ui.button(label="▶", style=discord.ButtonStyle.secondary, row=2)
    async def next_page(self, interaction: discord.Interaction["BallsDexBot"], button: discord.ui.Button):
        self.page += 1
        await self.redraw(interaction)

    @discord.ui.button(style=discord.ButtonStyle.success, emoji="\N{HEAVY CHECK MARK}\N{VARIATION SELECTOR-16}", row=3)
    async def confirm_button(self, interaction: discord.Interaction["BallsDexBot"], button: discord.ui.Button):
        # looked at when the tick is pressed, not before: a player who went back and swapped the
        # special copies for plain ones has nothing left to be asked about, and hands in directly
        if self.prized():
            self.asking_again = True
            await self.redraw(interaction)
            return
        await self.answer(interaction, True, "Handing it in…")

    @discord.ui.button(
        style=discord.ButtonStyle.danger, emoji="\N{HEAVY MULTIPLICATION X}\N{VARIATION SELECTOR-16}", row=3
    )
    async def cancel_button(self, interaction: discord.Interaction["BallsDexBot"], button: discord.ui.Button):
        await self.answer(interaction, False, "Nothing was handed in.")

    # the two answers to the second question. On a row of their own: every button is given a place
    # when the view is built, whether it is shown or not, and the other rows are taken
    @discord.ui.button(label="Hand them in for good", style=discord.ButtonStyle.danger, row=4)
    async def final_button(self, interaction: discord.Interaction["BallsDexBot"], button: discord.ui.Button):
        if not self.asking_again:
            # a click older than the choice it lands on: the player went back in the meantime, and
            # what they may have chosen since has not been asked about
            await self.redraw(interaction)
            return
        await self.answer(interaction, True, "Handing it in…")

    @discord.ui.button(label="Back to the choice", style=discord.ButtonStyle.secondary, row=4)
    async def back_button(self, interaction: discord.Interaction["BallsDexBot"], button: discord.ui.Button):
        # the selection, the line and the page are left as they were: only the question changes
        self.asking_again = False
        await self.redraw(interaction)

    async def answer(self, interaction: discord.Interaction["BallsDexBot"], value: bool, said: str):
        # written before anything is awaited: a second click landing right behind this one finds
        # the question already answered, and cannot hand the same set in again
        self.answered = True
        for item in self.children:
            item.disabled = True  # type: ignore
        try:
            await interaction.response.edit_message(content=f"{self.content()}\n{said}", view=self)
            # only once Discord has taken the answer: a click that could not be acknowledged
            # hands nothing in, as it would have gone before
            self.interaction_response = interaction
            self.value = value
        finally:
            self.stop()


class StoneSelect(discord.ui.Select):
    def __init__(self, view: "HuntView"):
        self.hunt_view = view
        super().__init__(
            placeholder="Open a poneglyph",
            options=[
                discord.SelectOption(
                    label=stone.name[:100],
                    value=str(stone.pk),
                    emoji=stone_icon(stone, stone.pk in view.held),
                    description=self.describe(stone)[:100] or None,
                )
                for stone in view.stones[:25]
            ],
        )

    @staticmethod
    def describe(stone: Poneglyph) -> str:
        """
        The grey line under a stone's name in the menu.

        A select option carries no markup, so the dates here are written out plainly rather than
        left to Discord to render the way the embed does.
        """
        if not stone.has_surfaced():
            return f"Surfaces {stone.opens_at:%d %b, %H:%M} UTC"
        if stone.has_closed():
            return f"Closed {stone.closes_at:%d %b, %H:%M} UTC"
        return stone.hint or ""

    async def callback(self, interaction: discord.Interaction["BallsDexBot"]):
        stone = next(s for s in self.hunt_view.stones if str(s.pk) == self.values[0])
        view = await PoneglyphView(
            self.hunt_view.cog, self.hunt_view.hunt, stone, self.hunt_view.player, self.hunt_view.crew
        ).load()
        await interaction.response.send_message(embed=view.embed(), view=view, ephemeral=True)


class HuntView(discord.ui.View):
    def __init__(self, cog: "HuntCog", hunt: Hunt, stones: list[Poneglyph], held: set[int], player, crew):
        super().__init__(timeout=180)
        self.cog = cog
        self.hunt = hunt
        self.stones = stones
        self.held = held
        self.player = player
        self.crew = crew
        if stones:
            self.add_item(StoneSelect(self))

    def embed(self, user: discord.abc.User) -> discord.Embed:
        complete = bool(self.stones) and len(self.held) == len(self.stones)
        embed = discord.Embed(
            title=self.hunt.name, colour=settings.embed_colour, description=self.hunt.description or None
        )
        emoji = self.hunt.poneglyph_emoji or "🗿"
        holder = self.crew.label if self.hunt.is_crew_hunt and self.crew else user.display_name
        embed.add_field(
            name="Stones held", value=f"{emoji} **{len(self.held)}/{len(self.stones)}** — {holder}", inline=False
        )
        if self.stones:
            now = timezone.now()
            embed.add_field(
                name="Poneglyphs",
                value="\n".join(
                    f"{stone_icon(stone, stone.pk in self.held, now)} {stone.name}"
                    + ("" if stone.pk in self.held else stone_note(stone, now))
                    for stone in self.stones
                )[:1024],
                inline=False,
            )
            # the legend only earns its line when there is something in the list to decode
            marks = [f"{LOCKED} not surfaced yet"] if any(not x.has_surfaced(now) for x in self.stones) else []
            if any(x.has_closed(now) for x in self.stones):
                marks.append(f"{CLOSED} closed")
            if marks:
                embed.add_field(name="\u200b", value="-# " + " · ".join(marks), inline=False)
        if self.hunt.is_crew_hunt and self.crew is None:
            embed.add_field(
                name="No crew",
                value="This hunt is run between crews. Pick one in `/player settings` before handing anything in.",
                inline=False,
            )

        rewards = []
        if self.hunt.reward_money:
            rewards.append(format_currency(self.hunt.reward_money, False, self.cog.bot))
        if ball := self.hunt.cached_reward_ball:
            special = self.hunt.cached_reward_special
            rewards.append(f"**{ball.country}**" + (f" ({special.name})" if special else ""))
        if rewards:
            embed.add_field(name="Reward for all of them", value=" and ".join(rewards), inline=False)
        if self.hunt.ends_at:
            embed.add_field(name="Closes", value=discord.utils.format_dt(self.hunt.ends_at, style="R"))

        image = self.hunt.completed_image if complete and self.hunt.completed_image else self.hunt.image
        if url := media_url(image):
            embed.set_image(url=url)
        embed.set_author(name=user.display_name, icon_url=user.display_avatar.url)
        return embed


class HuntCog(commands.Cog):
    """Poneglyph hunts."""

    def __init__(self, bot: "BallsDexBot"):
        self.bot = bot

    async def cog_load(self):
        self.announce_stones.start()

    def cog_unload(self):
        self.announce_stones.cancel()

    async def claim(
        self,
        hunt: Hunt,
        poneglyph: Poneglyph,
        player: Player,
        crew: Crew | None,
        server_id: int | None,
        picks: dict[int, list[int]],
    ) -> tuple[bool, str]:
        """
        Hand a set in and take the stone. Returns whether it changed hands, and what to tell
        the player either way.

        `picks` names the copies to consume, by line of the set, as the player agreed to them.
        Everything is read again in `handin.take`, under a lock: a treasure can leave a
        collection between opening the stone and pressing the button, and the button is not
        what decides. The stone and the copies go together or not at all.
        """
        try:
            consumed = await sync_to_async(handin.take)(poneglyph.pk, player, crew.pk if crew else None, picks)
        except handin.Refused as refusal:
            return False, str(refusal)

        emoji = hunt.poneglyph_emoji or "🗿"
        holder = crew.label if hunt.is_crew_hunt and crew else "you"
        lines = [f"{emoji} **{poneglyph.name}** is now held by {holder}."]
        if consumed:
            lines.append(f"-# {consumed} {settings.plural_collectible_name} were handed over.")

        await score_quietly(player.pk, CrewWarRule.Source.PONEGLYPH_CLAIMED)
        total = await hunt.poneglyphs.acount()
        held = len(await stones_held(hunt, player, crew))
        await bus.dispatch(
            player,
            Event.HUNT_STONE,
            context=EventContext(total=held, for_crew=bool(hunt.is_crew_hunt and crew), server_id=server_id),
        )
        lines.append(f"{emoji} {held}/{total}")
        if held >= total:
            lines.append(await self.finish(hunt, player, crew, server_id))
        log.info(
            f"{player.discord_id} claimed poneglyph {poneglyph.name} of {hunt.name} "
            f"(crew={crew.name if crew else None}, consumed={consumed}).",
            extra={"webhook": True},
        )
        return True, "\n".join(lines)

    async def shares(self, hunt: Hunt, player: Player, crew: Crew | None) -> tuple[dict[int, int], set[int], set[int]]:
        """
        Who is paid for finishing a hunt: the berries owed to each player, who gets the treasure,
        and who claimed a stone.

        A hunt run per player pays the one who finished it, and that is all of it. A crew hunt
        pays every member who claimed a stone in full, because gathering the sets is the work,
        and hands the crew a share on top. Without that the whole reward went to whoever placed
        the last stone, which is usually the easiest one of the hunt.
        """
        if not hunt.is_crew_hunt or crew is None:
            return ({player.pk: hunt.reward_money} if hunt.reward_money else {}), {player.pk}, {player.pk}

        claimers = {
            claimer
            async for claimer in PoneglyphClaim.objects.filter(poneglyph__hunt=hunt, crew=crew)
            .exclude(player__isnull=True)
            .values_list("player_id", flat=True)
        }
        claimers.add(player.pk)
        members = {
            member async for member in CrewMembership.objects.filter(crew=crew).values_list("player_id", flat=True)
        }
        money, cards = split_reward(hunt, claimers, members)
        return money, cards, claimers

    async def finish(self, hunt: Hunt, player: Player, crew: Crew | None, server_id: int | None) -> str:
        """Hand over the reward for a whole hunt, once."""
        try:
            completion = await HuntCompletion.objects.acreate(
                hunt=hunt, player=player, crew=crew if hunt.is_crew_hunt else None
            )
        except IntegrityError:
            return ""
        money, cards, claimers = await self.shares(hunt, player, crew)
        lines = [hunt.completion_message or f"**{hunt.name}** is complete."]

        if ball := hunt.cached_reward_ball:
            for paid in sorted(cards):
                instance = await BallInstance.objects.acreate(
                    player_id=paid,
                    ball_id=ball.pk,
                    special_id=hunt.reward_special_id,
                    attack_bonus=0,
                    health_bonus=0,
                    server_id=server_id,
                )
                if paid == player.pk:
                    # the completion keeps the finisher's copy, as the one it can point at
                    completion.reward_instance = instance
                    await completion.asave(update_fields=("reward_instance",))
            if player.pk in cards:
                lines.append(f"You received **{ball.country}**.")
        async for paid in Player.objects.filter(pk__in=sorted(money)):
            await paid.add_money(
                money[paid.pk],
                reason=BerryTransaction.Reason.ACHIEVEMENT,
                description=f"Hunt reward: {hunt.name}",
                server_id=server_id,
            )
        if mine := money.get(player.pk):
            lines.append(f"You received {format_currency(mine, False, self.bot)}.")
        others = len((cards | set(money)) - {player.pk})
        if others and crew is not None:
            lines.append(f"-# {others} other member(s) of {crew.name} were paid their share.")

        await score_quietly(player.pk, CrewWarRule.Source.HUNT_COMPLETED)
        # everyone paid a share is told, not only whoever handed the last set in: on a crew hunt the
        # hunt was finished by the crew, and that is what a quest asking for one should pay for
        for paid in sorted((cards | set(money)) | {player.pk}):
            try:
                await bus.dispatch(
                    paid,
                    Event.HUNT_COMPLETE,
                    context=EventContext(for_crew=bool(hunt.is_crew_hunt and crew), server_id=server_id),
                )
            except Exception:
                log.exception("hunt: could not say that %s was finished for player %s", hunt.name, paid)
        if hunt.announce_completion:
            await self.announce_completion(hunt, player, crew, claimers)
        log.info(
            f"Hunt {hunt.name} finished by {crew.name if crew else player.discord_id}: "
            f"{len(cards)} treasure(s) and {sum(money.values()):,} berries over {len(money)} player(s).",
            extra={"webhook": True},
        )
        return "\n".join(lines)

    async def announce_completion(
        self, hunt: Hunt, player: Player, crew: Crew | None, claimers: set[int] | None = None
    ) -> None:
        """
        Tell every spawn channel that a hunt has been finished.

        A crew gets its own victory picture when it has one, which is the point of having one
        per crew: the whole server sees whose flag just went up. Without it, the hunt's own
        completion picture stands in.
        """
        emoji = hunt.poneglyph_emoji or "🗿"
        winner = crew.label if crew else f"<@{player.discord_id}>"
        embed = discord.Embed(
            title=f"{emoji} {hunt.name} — complete!",
            colour=settings.embed_colour,
            description=hunt.completion_message or f"{winner} put every poneglyph back together.",
        )
        embed.add_field(name="Finished by", value=winner, inline=False)
        if crew is not None and claimers:
            # mentions inside an embed never ping, so the ones who did the gathering can be
            # named without sending the whole crew a notification
            names = [
                f"<@{discord_id}>"
                async for discord_id in Player.objects.filter(pk__in=sorted(claimers)).values_list(
                    "discord_id", flat=True
                )
            ]
            shown = ", ".join(names[:15])
            if len(names) > 15:
                shown += f" and {len(names) - 15} more"
            embed.add_field(name="Stones claimed by", value=shown[:1024], inline=False)
        rewards = []
        if hunt.reward_money:
            rewards.append(format_currency(hunt.reward_money, False, self.bot))
        if ball := hunt.cached_reward_ball:
            rewards.append(f"**{ball.country}**")
        if rewards:
            value = " and ".join(rewards)
            if crew is not None:
                value += ", to every member who claimed a stone"
                if hunt.crew_share:
                    value += f"\nand {hunt.crew_share}% of it to every member of the crew"
            embed.add_field(name="Reward", value=value[:1024], inline=False)

        picture = (crew.victory_image if crew and crew.victory_image else None) or hunt.completed_image
        if url := media_url(picture):
            embed.set_image(url=url)

        sent, missed = await announce_to_spawn_channels(self.bot, embed, scope=hunt.announce_to)
        log.info(f"Hunt {hunt.name} completion announced to {sent} channels, {missed} missed.", extra={"webhook": True})

    @app_commands.command(name="hunt")
    @app_commands.describe(name="Which hunt, when more than one is running")
    async def hunt(self, interaction: discord.Interaction["BallsDexBot"], name: str | None = None):
        """
        See the poneglyphs of a hunt, and hand a set in to take one.
        """
        await interaction.response.defer(thinking=True)
        live = [hunt async for hunt in Hunt.objects.all() if hunt.is_live()]
        if not live:
            await interaction.followup.send("No hunt is running right now.")
            return
        if name:
            live = [hunt for hunt in live if hunt.name.casefold() == name.casefold()] or live
        hunt = live[0]

        player, _ = await Player.objects.aget_or_create(discord_id=interaction.user.id)
        crew = await crew_of(player) if hunt.is_crew_hunt else None
        # every stone of the hunt, open or not: a locked one shows when it surfaces and a closed
        # one shows that it has gone, which is what turns the list into the hunt's calendar
        stones = [stone async for stone in hunt.poneglyphs.all()]
        held = await stones_held(hunt, player, crew)

        view = HuntView(self, hunt, stones, held, player, crew)
        await interaction.followup.send(embed=view.embed(interaction.user), view=view)

    @hunt.autocomplete("name")
    async def hunt_autocomplete(self, interaction: discord.Interaction["BallsDexBot"], current: str):
        names = [hunt.name async for hunt in Hunt.objects.all() if hunt.is_live()]
        return [app_commands.Choice(name=name, value=name) for name in names if current.casefold() in name.casefold()][
            :25
        ]

    @tasks.loop(minutes=5)
    async def announce_stones(self):
        """
        Announce the poneglyphs that have opened, with the treasures they ask for.

        The date is written before the message goes out, and only when the row is still
        unannounced, so two overlapping runs cannot both announce the same stone.
        """
        now = timezone.now()
        due = Poneglyph.objects.filter(announced_at__isnull=True).select_related("hunt")
        async for stone in due:
            if not stone.hunt.is_live(now) or not stone.is_open(now):
                continue
            if not await Poneglyph.objects.filter(pk=stone.pk, announced_at__isnull=True).aupdate(announced_at=now):
                continue
            wanted = [
                f"**{requirement.cached_ball.country}**"
                + (f" ({special.name})" if (special := requirement.cached_special) else "")
                + (f" ×{requirement.amount}" if requirement.amount > 1 else "")
                async for requirement in stone.requirements.select_related("ball", "special").all()
            ]
            embed = discord.Embed(
                title=f"{stone.hunt.poneglyph_emoji or '🗿'} {stone.name}",
                colour=settings.embed_colour,
                description=stone.hint or f"A poneglyph of **{stone.hunt.name}** has surfaced.",
            )
            embed.add_field(
                name="It asks for", value="\n".join(wanted) or "Nothing has been set for it yet.", inline=False
            )
            embed.add_field(name="Hand it in with", value="`/hunt`", inline=False)
            if url := media_url(stone.hunt.poneglyph_image):
                embed.set_thumbnail(url=url)
            sent, missed = await announce_to_spawn_channels(self.bot, embed, scope=stone.announcement_scope)
            log.info(f"Poneglyph {stone.name} announced to {sent} channels, {missed} missed.", extra={"webhook": True})

    @announce_stones.before_loop
    async def before_announce_stones(self):
        await self.bot.wait_until_ready()
