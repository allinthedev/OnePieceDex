from typing import TYPE_CHECKING

from .cog import Vote
from .webhook import start_webhook_server

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot


async def setup(bot: "BallsDexBot"):
    from ..models import VoteSettings

    vote_settings = await VoteSettings.aload()
    # the server first: if it cannot start, the command must not stay behind promising a reward
    server = await start_webhook_server(bot, vote_settings)
    await bot.add_cog(Vote(bot, vote_settings, server))
