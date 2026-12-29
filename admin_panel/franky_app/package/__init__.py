from typing import TYPE_CHECKING

from .webhook import FrankyDoor

if TYPE_CHECKING:
    from ballsdex.core.bot import BallsDexBot

_door: FrankyDoor | None = None


async def setup(bot: "BallsDexBot"):
    global _door
    _door = FrankyDoor(bot)
    await _door.open()


async def teardown(bot: "BallsDexBot"):
    global _door
    if _door is not None:
        await _door.close()
        _door = None
