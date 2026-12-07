"""What to do when something goes wrong."""

from pdigger_outdoors_sdk import ErrorCode, OutdoorsError, Yard


def main() -> None:
    with Yard() as yard:
        try:
            print(yard.now().describe())
        except OutdoorsError as error:
            if error.code == ErrorCode.WHICH_PLACE:
                print("several places:", ", ".join(p.id for p in yard.places()))
            elif error.code in (ErrorCode.TRANSPORT, ErrorCode.NOT_READY):
                print("the unit does not answer; try again later")
            else:
                raise


if __name__ == "__main__":
    main()
