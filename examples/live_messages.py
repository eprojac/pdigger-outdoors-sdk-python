"""Everything the unit tells of as it happens, but the pictures of every second (advanced mode)."""

import asyncio

from pdigger_outdoors_sdk import OutdoorsClient


async def main() -> None:
    async with OutdoorsClient() as unit:
        async for message in unit.live(kinds=["visit", "event", "alignment", "stream"]):
            print(message.describe(), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
