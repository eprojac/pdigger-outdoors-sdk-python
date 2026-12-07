"""What a saved file tells.

python replay.py yard.ndjson.gz
"""

import sys

from pdigger_outdoors_sdk import Replay


def main(path: str) -> None:
    replay = Replay.open(path)
    print(replay.describe())
    print(replay.summary().describe())
    for place in replay.places():
        print(replay.now(place.id).describe())


if __name__ == "__main__":
    main(sys.argv[1])
