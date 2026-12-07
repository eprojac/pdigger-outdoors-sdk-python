"""What a recording says, on one page: the hub compares the four languages with it (SDK-DESIGN.md, 9.6).

python tools/parity.py describe <recording>
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from tests.goldens import page  # noqa: E402

from pdigger_outdoors_sdk import OutdoorsError  # noqa: E402


def main(args: list[str]) -> int:
    if len(args) != 2 or args[0] != "describe":
        print("usage: parity.py describe <recording>", file=sys.stderr)
        return 2
    try:
        said, status = page(Path(args[1])), 0
    except OutdoorsError as e:
        said, status = f"error {e.code}\n", 1
    sys.stdout.buffer.write(said.encode())
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
