"""How to test your own program without a unit: `pytest test_my_program.py`."""

from pdigger_outdoors_sdk import Yard
from pdigger_outdoors_sdk.testing import FakeUnit, make_visit


def trucks_that_left_loaded(yard: Yard) -> list[str]:
    """The program to test."""
    return [r.id for r in yard.visits(last="2h", type="semi_trailer") if r.load_left not in (None, "empty")]


def test_trucks_that_left_loaded() -> None:
    fake = FakeUnit()
    loaded = {"time": "2026-12-03T05:34:02.000Z", "seen": True, "load": {"state": "loaded", "band": [75, 100]}}
    fake.close_visit(make_visit("weighbridge-V000001", left=loaded))
    fake.close_visit(make_visit("weighbridge-V000002"))
    fake.fail("listVisits", 503, "not_ready", retry_ms=500)  # the unit is starting: the SDK tries again
    yard = Yard("http://fake", transport=fake, sleep=fake.time.sleep)
    assert trucks_that_left_loaded(yard) == ["weighbridge-V000001"]
    assert len(fake.time.slept) == 1  # it waited once (and the test did not have to)
