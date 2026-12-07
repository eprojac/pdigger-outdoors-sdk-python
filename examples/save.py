"""Save a day to a file, and read it again without the unit.

python save.py 2026-11-06 day.ndjson.gz
"""

import sys

from pdigger_outdoors_sdk import Replay, Yard


def main(day: str, path: str) -> None:
    with Yard() as yard:
        print(yard.save(path, day=day).describe())
    print(Replay.open(path).summary().describe())


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
