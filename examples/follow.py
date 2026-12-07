"""A report of every visit as it ends; the last hour's first.

python follow.py [place]
"""

import sys

from pdigger_outdoors_sdk import Yard


def main(place: str | None = None) -> None:
    with Yard() as yard:
        for report in yard.follow(place, kind="all", since="-1h"):
            print(report.describe(), flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:2])
