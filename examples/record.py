"""Record the live messages for some seconds (advanced mode).

python record.py live.ndjson.gz 60
"""

import asyncio
import sys

from pdigger_outdoors_sdk import OutdoorsClient


async def main(path: str, seconds: float) -> None:
    async with OutdoorsClient() as unit:
        saved = await unit.record(path, seconds=seconds)
        print(saved.describe())


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], float(sys.argv[2])))
