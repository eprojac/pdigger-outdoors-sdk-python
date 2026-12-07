"""A picture of every vehicle of the last hour, as it came.

python pictures.py [folder]
"""

import os
import sys

from pdigger_outdoors_sdk import OutdoorsError, Yard


def main(folder: str = "pictures") -> None:
    os.makedirs(folder, exist_ok=True)
    with Yard() as yard:
        for report in yard.visits(last="1h"):
            try:
                picture = yard.picture(visit=report.id, when="arrived")
            except OutdoorsError as error:
                print(report.id, error.code)
                continue
            picture.save(os.path.join(folder, f"{report.id}.jpg"))
            print(picture.describe())


if __name__ == "__main__":
    main(*sys.argv[1:2])
