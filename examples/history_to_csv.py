"""The visits of a day as a table.

python history_to_csv.py 2026-11-06 visits.csv
"""

import csv
import sys

from pdigger_outdoors_sdk import Yard

COLUMNS = ["id", "place", "noun", "start", "end", "duration_s", "load_came", "load_left", "load_change", "complete"]


def main(day: str, path: str) -> None:
    with Yard() as yard:
        visits = yard.visits(day=day)
    with open(path, "w", newline="") as fh:
        table = csv.DictWriter(fh, COLUMNS, extrasaction="ignore")
        table.writeheader()
        table.writerows(report.to_dict() for report in visits)
    print(f"{len(visits)} visits in {path}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
