"""Where the fixtures are, and clients of a fake unit."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pdigger_outdoors_sdk import OutdoorsClient, Yard
from pdigger_outdoors_sdk.testing import FakeUnit

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
YARD = FIXTURES / "recordings" / "yard-synthetic.ndjson"
VISIT = "weighbridge-V000017"


def load(name: str) -> Any:
    """A JSON file of the fixtures."""
    return json.loads((FIXTURES / name).read_text("utf-8"))


def frames() -> list[dict[str, Any]]:
    """The frames of cam-a."""
    return [json.loads(line) for line in (FIXTURES / "frames" / "cam-a.ndjson").read_text("utf-8").splitlines()]


def yard_unit(**more: Any) -> FakeUnit:
    """A fake unit that knows the synthetic recording of a yard."""
    return FakeUnit(YARD, **more)


def yard_of(fake: FakeUnit, **more: Any) -> Yard:
    """A yard on a fake unit."""
    return Yard("http://fake", transport=fake, sleep=fake.time.sleep, seed=1, **more)


def client_of(fake: FakeUnit, **more: Any) -> OutdoorsClient:
    """A client on a fake unit."""
    return OutdoorsClient("http://fake", transport=fake, sleep=fake.time.asleep, seed=1, **more)


class Float64(float):
    """A float that writes itself as numpy's `float64` does (`np.float64(2.5)`), without numpy."""

    def __repr__(self) -> str:
        return f"np.float64({float(self)!r})"

    def __str__(self) -> str:
        return repr(float(self))
