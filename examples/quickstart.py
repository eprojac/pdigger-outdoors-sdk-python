"""What is in the yard now, and what came in the last two hours."""

from pdigger_outdoors_sdk import Yard


def main() -> None:
    with Yard() as yard:
        for place in yard.places():
            print(yard.now(place.id).describe())
        print(yard.visits(last="2h").describe())


if __name__ == "__main__":
    main()
