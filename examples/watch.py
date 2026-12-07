"""What is at a place, as it changes.

python watch.py weighbridge
"""

import sys

from pdigger_outdoors_sdk import Yard


def main(place: str) -> None:
    shown = ""
    with Yard() as yard:
        for now in yard.watch(place):
            objects = "\n".join(now.describe().splitlines()[1:])
            if objects != shown:
                shown = objects
                print(now.describe(), flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
