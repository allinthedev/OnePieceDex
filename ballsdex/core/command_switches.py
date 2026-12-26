"""
Turning commands off from the panel, without a restart.

The bot writes the list of its slash commands in the panel, staff untick the ones they do not want used, and the
bot reads the answer back every half minute. It is read from memory on each command, never from the database.

A command turned off is still shown by Discord and answers that it is disabled. A command that is hidden is also
left out of what is sent to Discord, so players stop seeing it. Only a whole command can be hidden here, not one
of its subcommands.

`/admin` is never listed and can never be turned off: staff cannot lock themselves out.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands, tasks

from settings.models import CommandSwitch

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot

log = logging.getLogger("ballsdex.core.command_switches")

REFRESH_SECONDS = 30
# after Discord refused a sync, how long before asking again
RETRY_SECONDS = 600
PROTECTED = "admin"
DISABLED_MESSAGE = "This command is disabled for now."

SUBCOMMAND_TYPES = (discord.AppCommandOptionType.subcommand.value, discord.AppCommandOptionType.subcommand_group.value)


def invoked_name(data: dict[str, Any]) -> str:
    """The full name of the slash command in the payload of an interaction, like "shop admin give"."""
    names = [data.get("name", "")]
    options = data.get("options") or []
    while options and options[0].get("type") in SUBCOMMAND_TYPES:
        names.append(options[0]["name"])
        options = options[0].get("options") or []
    return " ".join(names)


class CommandSwitches:
    """What is turned off and what is hidden, as of the last refresh."""

    def __init__(self):
        self.off: frozenset[str] = frozenset()
        self.hidden: frozenset[str] = frozenset()
        # what the last successful sync left out, to know when Discord has to be told again
        self.synced_hidden: frozenset[str] | None = None
        self.listed: dict[str, str] = {}

    def is_off(self, name: str) -> bool:
        """Whether this command, or a group it belongs to, is turned off."""
        parts = name.split(" ")
        if not self.off or parts[0] == PROTECTED:
            return False
        return any(" ".join(parts[: i + 1]) in self.off for i in range(len(parts)))

    async def refresh(self):
        """Read the switches. A command that is hidden is off too: some players still have it on screen."""
        off, hidden = set(), set()
        async for switch in CommandSwitch.objects.exclude(enabled=True, hidden=False).exclude(name=PROTECTED):
            off.add(switch.name)
            if switch.hidden and " " not in switch.name:
                hidden.add(switch.name)
        self.off, self.hidden = frozenset(off), frozenset(hidden)

    async def register(self, tree_commands: Iterable[app_commands.Command | app_commands.Group]):
        """
        Write the commands the bot has in the panel, leaving what staff chose alone.

        A command that is gone is only marked as such: a package that fails to load once must not come back with
        everything turned on again.
        """
        found = {
            command.qualified_name: command.description[:100]
            for command in tree_commands
            if command.qualified_name.split(" ")[0] != PROTECTED
        }
        if found == self.listed:
            return
        await CommandSwitch.objects.abulk_create(
            [CommandSwitch(name=name, description=description) for name, description in found.items()],
            update_conflicts=True,  # pyright: ignore[reportArgumentType]
            unique_fields=("name",),
            update_fields=("description", "present"),
        )
        await CommandSwitch.objects.exclude(name__in=found).aupdate(present=False)
        self.listed = found


class CommandSwitchesCog(commands.Cog, name="Command switches"):
    """Keeps the switches current while the bot runs."""

    def __init__(self, bot: "BallsDexBot"):
        self.bot = bot
        self.retry_at = 0.0

    async def cog_unload(self):
        self.tick.cancel()

    async def update(self):
        """List the commands and read the switches. The bot must start and keep going without them."""
        try:
            await self.bot.switches.register(self.bot.tree.walk_commands())
            await self.bot.switches.refresh()
        except Exception:
            log.exception("Could not update the command switches, keeping the previous ones.")

    @tasks.loop(seconds=REFRESH_SECONDS)
    async def tick(self):
        await self.update()
        switches = self.bot.switches
        if self.bot.skip_tree_sync or switches.hidden == switches.synced_hidden:
            return
        if time.monotonic() < self.retry_at:
            return
        log.info("The hidden commands have changed, syncing global commands...")
        try:
            await self.bot.tree.sync()
        except discord.HTTPException, app_commands.AppCommandError:
            self.retry_at = time.monotonic() + RETRY_SECONDS
            log.exception("Could not sync the commands, trying again later.")
