import random
import string
import zipfile
from collections.abc import AsyncIterable
from enum import StrEnum
from io import BytesIO
from typing import TYPE_CHECKING, NamedTuple, cast

import discord
from discord import ButtonStyle, SeparatorSpacing
from discord.ui import (
    ActionRow,
    Button,
    Container,
    Label,
    Section,
    Select,
    Separator,
    TextDisplay,
    TextInput,
    Thumbnail,
    button,
)
from discord.utils import format_dt

from ballsdex.core.discord import Modal, View
from ballsdex.core.game_events import Event, EventContext, bus
from ballsdex.core.utils.buttons import ConfirmChoiceView
from ballsdex.core.utils.emojis import usable_emoji
from bd_models.models import (
    BerryPolicy,
    Block,
    DonationPolicy,
    FriendPolicy,
    Friendship,
    MentionPolicy,
    Player,
    PlayerDataDeletion,
    PrivacyPolicy,
    TradeCooldownPolicy,
)
from settings.models import settings

from .utils import get_items_csv, get_trades_csv

if TYPE_CHECKING:
    from crew_app.membership import Seats
    from crew_app.models import Crew
    from django.db.models import QuerySet

    from ballsdex.core.bot import BallsDexBot

type Interaction = discord.Interaction["BallsDexBot"]


class Row(NamedTuple):
    row: ActionRow
    setting: str
    buttons: dict[int, Button]


class ExportCategory(StrEnum):
    BALLS = "balls"
    TRADES = "trades"
    ALL = "all"


class ExportModal(Modal, title="Data export"):
    category = Label(
        text="Category",
        description="Choose the type of data you want to export.",
        component=Select(
            options=[
                discord.SelectOption(
                    label=settings.collectible_name.title(),
                    description=f"Export all of your {settings.plural_collectible_name}.",
                    value=ExportCategory.BALLS,
                ),
                discord.SelectOption(
                    label="Trades", description="Export your trade history.", value=ExportCategory.TRADES
                ),
                discord.SelectOption(label="All", description="Export everything.", value=ExportCategory.ALL),
            ]
        ),
    )
    footer = TextDisplay(
        f"-# Check the [privacy policy]({settings.privacy_policy}) for more informations about your data."
    )

    async def on_submit(self, interaction: Interaction):
        player = await Player.objects.aget_or_none(discord_id=interaction.user.id)
        if player is None:
            await interaction.response.send_message("You don't have any player data to export.", ephemeral=True)
            return
        await interaction.response.defer()
        files: list[tuple[str, BytesIO]] = []
        category = cast(Select, self.category.component).values[0]
        if category == ExportCategory.BALLS or category == ExportCategory.ALL:
            data = await get_items_csv(player)
            filename = f"{interaction.user.id}_{settings.collectible_name}.csv"
            files.append((filename, data))
        if category == ExportCategory.TRADES or category == ExportCategory.ALL:
            data = await get_trades_csv(player)
            filename = f"{interaction.user.id}_trades.csv"
            files.append((filename, data))
        zip_file = BytesIO()
        with zipfile.ZipFile(zip_file, "w") as z:
            for filename, file in files:
                z.writestr(filename, file.getvalue())
        zip_file.seek(0)
        if zip_file.tell() > 25_000_000:
            await interaction.followup.send(
                "Your data is too large to export. Please contact the bot support for more information.", ephemeral=True
            )
            return
        try:
            await interaction.user.send("Here is your player data:", file=discord.File(zip_file, "player_data.zip"))
            await interaction.followup.send("Your player data has been sent via DMs.", ephemeral=True)
        except discord.Forbidden:
            await interaction.followup.send(
                "I couldn't send the player data to your DMs. "
                "Either you blocked me or you disabled DMs in this server.",
                ephemeral=True,
            )


CONFIRMATION_CODE_CHARS = "".join(c for c in string.ascii_uppercase + string.digits if c not in "0O1IL")


class DeleteDataModal(Modal, title="Confirm data deletion"):
    confirmation = Label(
        text="Confirmation code", component=TextInput(style=discord.TextStyle.short, placeholder="Confirmation code")
    )

    def __init__(self, code: str):
        super().__init__()
        self.code = code
        self.confirmation.description = (
            f"This cannot be undone. Type {code} below to confirm."
        )

    async def on_submit(self, interaction: Interaction):
        value = cast(TextInput, self.confirmation.component).value.strip().upper()
        if value != self.code:
            await interaction.response.send_message(
                "The code you entered did not match. Your data was **not** deleted.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True)
        player = await Player.objects.aget_or_none(discord_id=interaction.user.id)
        if player:
            await player.adelete()

        # Recorded after the player row is gone, so it survives the deletion. Deleting a player
        # also clears their reward cooldowns, which was being used to claim /daily and /weekly
        # over and over; the restriction below makes that pointless.
        deletion = await PlayerDataDeletion.objects.acreate(discord_id=interaction.user.id)
        interaction.client.data_deletion_restrictions[interaction.user.id] = deletion.restricted_until

        await interaction.followup.send(
            "Your player data has been permanently deleted.\n\n"
            f"Your account is now restricted until {format_dt(deletion.restricted_until, 'F')} "
            f"({format_dt(deletion.restricted_until, 'R')}).",
            ephemeral=True,
        )


class ConfirmDeleteDataView(View):
    """Second step of the deletion flow, so the warning above is seen before the code prompt."""

    def __init__(self):
        super().__init__(timeout=120)

    @button(label="I understand, delete my data", style=ButtonStyle.danger)
    async def confirm(self, interaction: Interaction, button: Button):
        code = "".join(random.choices(CONFIRMATION_CODE_CHARS, k=6))
        await interaction.response.send_modal(DeleteDataModal(code))


class DataActionRow(ActionRow):
    @button(label="Export")
    async def export(self, interaction: Interaction, button: Button):
        """
        Export your player data.
        """
        await interaction.response.send_modal(ExportModal())

    @button(label="Delete all data")
    async def delete(self, interaction: Interaction, button: Button):
        # The consequences are spelled out here rather than in the modal: a modal label only
        # holds a short line, and this is irreversible enough to deserve being read first.
        await interaction.response.send_message(
            "## Delete all of your data\n"
            "**This is irreversible.** Every "
            f"{settings.plural_collectible_name} in your inventory and all of your data will be "
            "permanently deleted. Nothing can be restored afterwards.\n\n"
            f"Your account will then be **restricted for {PlayerDataDeletion.RESTRICTION_DAYS} days**, "
            "during which you will not be able to use the bot.\n\n"
            "We reserve the right to keep your user ID and the time of the deletion — and nothing "
            "else — to enforce that restriction and prevent abuse.",
            view=ConfirmDeleteDataView(),
            ephemeral=True,
        )



# Discord allows 25 options in one select, and the crew picker spends some of them on itself:
# one to leave a crew, one to turn the page. A dex running more crews than that pages through
# them, which is the only way the ones past the limit are reachable at all.
SELECT_LIMIT = 25
PAGE_TURN = "page"


def crew_page(
    crews: "list[Crew]", current: "Crew | None", page: int | None = None
) -> "tuple[list[Crew], int, int]":
    """
    The crews one select can show, which page that is, and how many pages there are.

    `page` left empty opens on the page holding the crew the player already flies with, so the
    menu comes up where they are rather than wherever the list happens to start.
    """
    room = SELECT_LIMIT - (1 if current is not None else 0)
    if len(crews) <= room:
        return crews, 0, 1
    room -= 1  # the page turn costs an option of its own
    pages = -(-len(crews) // room)
    if page is None:
        found = next((index for index, crew in enumerate(crews) if crew.pk == current.pk), 0) if current else 0
        page = found // room
    page %= pages
    start = page * room
    end = start + room
    return crews[start:end], page, pages


class SettingsContainer(Container):
    title = Section(
        TextDisplay(content="# Player settings"),
        TextDisplay(content="Configure your personal settings here"),
        accessory=Thumbnail(media=""),
    )
    sep1 = Separator(visible=True, spacing=SeparatorSpacing.small)
    inv_text = TextDisplay(content="### Inventory privacy\n-# Who should be able to view your inventory")
    inv_actions = ActionRow()

    donation_text = TextDisplay(
        content=f"### Donation policy\n-# Who should be able to donate {settings.plural_collectible_name}"
    )
    donation_actions = ActionRow()

    berry_text = TextDisplay(
        content=f"### {settings.currency_plural.title()}\n"
        f"-# Who should be able to send you {settings.currency_plural} with the give command"
    )
    berry_actions = ActionRow()

    crew_text = TextDisplay(content="### Crew\n-# The crew you play for, in hunts and wars run between crews")
    crew_actions = ActionRow()

    fr_text = TextDisplay(content="### Friend requests\n-# You can open or close all friend requests")
    fr_actions = ActionRow()

    trade_text = TextDisplay(
        content="### Trade cooldown\n-# Skip all cooldowns in trades if the other player also has this off"
    )
    trade_actions = ActionRow()

    mention_text = TextDisplay(content="### Mention policy\n-# Choose if you want to be mentioned by the bot or not")
    mention_actions = ActionRow()

    sep2 = Separator(visible=True, spacing=SeparatorSpacing.small)

    data_text = TextDisplay(content="## Your data")
    data_actions = DataActionRow()

    player: Player
    bot: "BallsDexBot"

    async def interaction_check(self, interaction: Interaction) -> bool:
        if not await interaction.client.blacklist_check(interaction):
            return False
        if interaction.user.id == self.player.discord_id:
            return True
        await interaction.response.send_message("You are not allowed to interact with this!", ephemeral=True)
        return False

    def configure(
        self,
        interaction: Interaction,
        player: Player,
        crews: "list[Crew] | None" = None,
        current_crew: "Crew | None" = None,
        seats: "Seats | None" = None,
    ):
        self.player = player
        self.bot = interaction.client
        self.title.accessory = discord.ui.Thumbnail(media=interaction.user.display_avatar.url)
        self._configure_crew(player, crews or [], current_crew, seats=seats)

        def fill_select(row: ActionRow, setting: str, choices: dict[int, str], placeholder: str):
            """
            A policy as a dropdown rather than one button per option.

            Four buttons cost four components, and this view sits close to Discord's limit of
            40 for the whole thing. A select costs one, and reads better for four options.
            """
            current = getattr(player, setting)
            select: Select = Select(
                placeholder=placeholder,
                options=[
                    discord.SelectOption(label=label, value=str(value), default=value == current)
                    for value, label in choices.items()
                ],
            )

            async def callback(interaction: Interaction):
                picked = int(select.values[0])
                setattr(player, setting, picked)
                await player.asave(update_fields=(setting,))
                for option in select.options:
                    option.default = int(option.value) == picked
                await interaction.response.edit_message(view=self.view)

            select.callback = callback
            row.clear_items()
            row.add_item(select)

        fill_select(
            self.inv_actions,
            "privacy_policy",
            {
                PrivacyPolicy.ALLOW: "Open to everyone",
                PrivacyPolicy.SAME_SERVER: "Same server only",
                PrivacyPolicy.FRIENDS: "Friends only",
                PrivacyPolicy.DENY: "Private",
            },
            "Who can see your inventory",
        )
        fill_select(
            self.donation_actions,
            "donation_policy",
            {
                DonationPolicy.ALWAYS_ACCEPT: "Always accept",
                DonationPolicy.REQUEST_APPROVAL: "Ask me first",
                DonationPolicy.FRIENDS_ONLY: "Friends only",
                DonationPolicy.ALWAYS_DENY: "Closed",
            },
            f"Who can donate {settings.plural_collectible_name} to you",
        )
        fill_select(
            self.berry_actions,
            "berry_policy",
            {
                BerryPolicy.ALWAYS_ACCEPT: "Always accept",
                BerryPolicy.REQUEST_APPROVAL: "Ask me first",
                BerryPolicy.FRIENDS_ONLY: "Friends only",
                BerryPolicy.ALWAYS_DENY: "Closed",
            },
            f"Who can send you {settings.currency_plural}",
        )

        def button_callback(buttons: dict[int, Button], setting: str, value: int):
            async def callback(interaction: Interaction):
                for v, item in buttons.items():
                    if v == value:
                        item.disabled = True
                        item.style = ButtonStyle.primary
                    else:
                        item.disabled = False
                        item.style = ButtonStyle.secondary
                setattr(player, setting, value)
                await player.asave(update_fields=(setting,))
                await interaction.response.edit_message(view=self.view)

            return callback

        settings_buttons = [
            Row(
                self.fr_actions,
                "friend_policy",
                {FriendPolicy.ALLOW: Button(label="Open"), FriendPolicy.DENY: Button(label="Closed")},
            ),
            Row(
                self.trade_actions,
                "trade_cooldown_policy",
                {
                    TradeCooldownPolicy.COOLDOWN: Button(label="Wait 10s"),
                    TradeCooldownPolicy.BYPASS: Button(label="Bypass"),
                },
            ),
            Row(
                self.mention_actions,
                "mention_policy",
                {MentionPolicy.ALLOW: Button(label="Mentions"), MentionPolicy.DENY: Button(label="No mentions")},
            ),
        ]
        for row, setting, buttons in settings_buttons:
            for value, item in buttons.items():
                item.callback = button_callback(buttons, setting, value)
                if getattr(player, setting) == value:
                    item.disabled = True
                    item.style = ButtonStyle.primary
                row.add_item(item)

    def _configure_crew(
        self,
        player: Player,
        crews: "list[Crew]",
        current: "Crew | None",
        page: int | None = None,
        *,
        seats: "Seats | None" = None,
    ):
        """
        The crew picker. With no crew set up in the panel the whole section disappears, so a dex
        that does not use crews never shows a menu with nothing in it.

        More crews than one select holds are paged through rather than cut off at the limit: a
        crew a player cannot see is a crew they cannot join.

        `seats` is how full the crews were when the menu was drawn. It is only what is shown: whether
        a pick goes through is decided when it is made, since a seat can go in between.
        """
        if not crews:
            self.remove_item(self.crew_text)
            self.remove_item(self.crew_actions)
            return

        standing = f"-# You are flying **{current.label}**" if current else "-# You have not picked one yet"
        if seats is not None:
            if current is None and seats.notice:
                standing = f"-# {seats.notice}: pick the one you fight this war for."
            if seats.limit:
                standing += f"\n-# A crew holds up to **{seats.limit}** members."
        self.crew_text.content = (
            f"### Crew\n-# The crew you play for, in hunts and wars run between crews\n{standing}"
        )

        def about(crew: "Crew") -> str | None:
            """The line under a crew's name: how full it is when crews have a limit, then what it is."""
            if seats is None or not seats.limit:
                return crew.description[:100] or None
            count = f"{'Full' if seats.is_full(crew.pk) else 'Members'}: {seats.count(crew.pk)}"
            return f"{count} - {crew.description}"[:100] if crew.description else count

        shown, page, pages = crew_page(crews, current, page)
        options = [
            discord.SelectOption(
                label=crew.name[:100],
                value=str(crew.pk),
                emoji=usable_emoji(self.bot, crew.emoji),
                description=about(crew),
                default=current is not None and crew.pk == current.pk,
            )
            for crew in shown
        ]
        if current is not None:
            options.append(discord.SelectOption(label="Leave my crew", value="none", emoji="🚪"))
        placeholder = "Pick your crew"
        if pages > 1:
            following = (page + 1) % pages
            placeholder = f"Pick your crew - page {page + 1} of {pages}"
            options.append(
                discord.SelectOption(
                    label=f"Show page {following + 1} of {pages}",
                    value=f"{PAGE_TURN}:{following}",
                    emoji="➡️",
                    description=f"{len(crews)} crews in all, {len(shown)} of them on this page",
                )
            )
        select: Select = Select(placeholder=placeholder, options=options)

        async def callback(interaction: Interaction):
            from crew_app.membership import CrewFull, ajoin, aleave, aseats
            from crew_app.models import CrewMembership
            from crew_app.roles import apply as apply_crew_role

            chosen = select.values[0]
            if chosen.startswith(f"{PAGE_TURN}:"):
                # turning the page picks nothing, so the membership is left exactly as it was
                self._configure_crew(player, crews, current, int(chosen.partition(":")[2]), seats=seats)
                await interaction.response.edit_message(view=self.view)
                return
            joined = None
            if chosen == "none":
                await aleave(player.pk)
                picked = None
            else:
                picked = next(crew for crew in crews if str(crew.pk) == chosen)
                try:
                    joined = await ajoin(player.pk, picked.pk)
                except CrewFull as full:
                    # nothing was written. The menu is drawn again from what is true now, which is not
                    # always what it believed: the crews may have been emptied since it was opened
                    membership = await CrewMembership.objects.filter(player=player).select_related("crew").afirst()
                    still = membership.crew if membership is not None else None
                    self._configure_crew(player, crews, still, page, seats=await aseats())
                    await interaction.response.edit_message(view=self.view)
                    await interaction.followup.send(full.message, ephemeral=True)
                    return
            # the crew's Discord role follows the choice, on the main server and nowhere else.
            # It never raises: a role the bot cannot hand over must not break picking a crew.
            await apply_crew_role(interaction.client, interaction.user.id, picked)
            # whether this is a join is read from where the player really was, not from what this menu
            # last showed: one left open while a war emptied the crews still shows the old flag, and
            # picking that same crew again is a join like any other
            if joined is not None and joined.changed:
                await bus.dispatch(
                    player,
                    Event.CREW_JOIN,
                    context=EventContext(server_id=interaction.guild_id),
                    channel_id=interaction.channel_id,
                )
            self._configure_crew(player, crews, picked, page, seats=await aseats())
            await interaction.response.edit_message(view=self.view)

        select.callback = callback
        self.crew_actions.clear_items()
        self.crew_actions.add_item(select)


class RelationContainer(Container):
    title = TextDisplay("")
    sep1 = Separator()

    async def paginate_relations[M: Friendship | Block](
        self, qs: "QuerySet[M]", player: Player
    ) -> AsyncIterable[Section]:
        assert self.view
        if TYPE_CHECKING:
            assert isinstance(self.view, discord.ui.LayoutView)

        def get_button(relationship: M):
            b = Button(label="Remove", style=discord.ButtonStyle.secondary)

            async def button_callback(interaction: Interaction):
                # should be handled by the view's interaction_check, but just in case
                assert interaction.user.id == player.discord_id

                await interaction.response.defer(ephemeral=True)
                view = ConfirmChoiceView(interaction)
                await interaction.followup.send(
                    "Are you sure you want to remove this "
                    f"{'friend' if isinstance(relationship, Friendship) else 'block'}?",
                    view=view,
                    ephemeral=True,
                )
                await view.wait()
                if view.value is not True:
                    return
                await relationship.adelete()
                b.disabled = True
                b.parent.children[0].content += "-# Removed"  # type: ignore
                await interaction.edit_original_response(view=self.view)

            b.callback = button_callback
            return b

        async for x in qs:
            other = x.player2 if x.player1 == player else x.player1
            yield Section(TextDisplay(f"<@{other.discord_id}>"), accessory=get_button(x))
