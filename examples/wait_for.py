"""Wait until a vehicle stands on the scale (advanced mode).

`zones` are the zones its middle is in. Whether all of it is on the scale is told by its visit (`whole`).
"""

import asyncio

from pdigger_outdoors_sdk import Message, NowMessage, OutdoorsClient


def on_the_scale(message: Message) -> bool:
    return isinstance(message, NowMessage) and any(
        o.kind == "vehicle" and o.state == "standing" and "scale" in o.zones for o in message.now.objects
    )


async def main() -> None:
    async with OutdoorsClient() as unit:
        message = await unit.wait_for(on_the_scale, kinds=["now"], timeout=3600)
        assert isinstance(message, NowMessage)
        print(message.now.describe())


if __name__ == "__main__":
    asyncio.run(main())
