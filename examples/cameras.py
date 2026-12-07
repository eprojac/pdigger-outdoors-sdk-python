"""Do the cameras of every place agree, and how much of each visit did each of them see?"""

from pdigger_outdoors_sdk import Yard


def main() -> None:
    with Yard() as yard:
        for place in yard.places():
            print(yard.alignment(place.id).describe())
        for report in yard.visits(last="1h"):
            shares = [f"{c.stream} {c.share:.0%}" for c in report.visit.cameras if c.share is not None]
            print(report.id, ", ".join(shares))


if __name__ == "__main__":
    main()
