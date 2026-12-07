"""What one camera sees, picture by picture: the last minute, then live (advanced mode).

python frames.py cam-a
"""

import asyncio
import sys

from pdigger_outdoors_sdk import OutdoorsClient


async def main(stream: str) -> None:
    async with OutdoorsClient() as unit:
        async for frame in unit.streams.frames(stream, since="-1m", every=1.0):
            seen = ", ".join(f"{o.id} {o.label}" for o in frame.objects)
            print(f"{frame.time:%H:%M:%S} {seen or 'nothing'}", flush=True)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
