"""How many vehicles came and left in the last two days, hour by hour."""

from pdigger_outdoors_sdk import Yard


def main() -> None:
    with Yard() as yard:
        print(yard.counts(last="2d").describe())
        print(yard.visits(last="2d").summary().describe())


if __name__ == "__main__":
    main()
