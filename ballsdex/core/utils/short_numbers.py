"""
Amounts of berries typed the way players write them: 15000, 15 000, 15,000, 15k, 15 K, 1.5m, 2b.

The reading itself is `settings.utils.parse_currency`, the one place that knows what an amount looks like;
this module only plugs it into the commands. A slash option that takes an amount becomes a text field, since
Discord's own number field refuses "15k" before the bot ever sees it. That means Discord no longer checks
the minimum either, so the minimum is checked here and said in words.

    amount: app_commands.Transform[int, ShortAmount(1)]     a slash command, 1 at least
    amount: ShortAmountConverter                             a hybrid or text command, such as the admin ones
"""

import discord
from discord import app_commands
from discord.ext import commands

from settings.utils import parse_currency

HELP = "Write it in full or shortened: `15000`, `15k`, `1.5m`."
# what a 64-bit balance can hold: past it the database refuses the amount, so it is refused here in words
MAX_AMOUNT = 2**63 - 1


def read_amount(text: str, minimum: int = 0) -> int:
    """
    The amount written in `text`, at least `minimum`. Raises `commands.BadArgument` carrying the line to show
    whoever typed it, which the bot's error handler sends as it is.
    """
    # shown inside a code span, where the only character that can break out is the backtick itself
    shown = text.strip()[:32].replace("`", "'")
    try:
        amount = parse_currency(text)
    except ValueError:
        raise commands.BadArgument(f"`{shown}` is not an amount. {HELP}") from None
    if amount < minimum:
        raise commands.BadArgument(f"The amount must be at least {minimum:,}.")
    if amount > MAX_AMOUNT:
        raise commands.BadArgument(f"`{shown}` is more than anybody can hold.")
    return amount


class ShortAmount(app_commands.Transformer):
    """A slash command option holding an amount, read with `read_amount`."""

    def __init__(self, minimum: int = 0):
        self.minimum = minimum

    @property
    def type(self) -> discord.AppCommandOptionType:
        return discord.AppCommandOptionType.string

    @property
    def max_value(self) -> int:
        # for a text option this is its length: nobody needs more to write an amount
        return 32

    async def transform(self, interaction: discord.Interaction, value: str) -> int:
        return read_amount(value, self.minimum)


class ShortAmountConverter(commands.Converter[int]):
    """The same for hybrid and text commands. Zero is let through: each command says what it makes of it."""

    async def convert(self, ctx: commands.Context, argument: str) -> int:
        return read_amount(argument)
