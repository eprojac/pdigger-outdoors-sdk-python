"""Times: the vectors every SDK has, and what Python takes besides."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

import pytest

from pdigger_outdoors_sdk import OutdoorsError, text
from pdigger_outdoors_sdk.times import iso, parse_time, resolve, seconds_between, time_param, to_ms, window
from tests.support import load

VECTORS = load("vectors/times.json")


def time(words: str) -> datetime:
    t = parse_time(words)
    assert t is not None
    return t


def tried(make: Any) -> Any:
    try:
        return make()
    except OutdoorsError as e:
        return {"error": e.code, "field": e.field}


def test_parse() -> None:
    for words, expected in VECTORS["parse"]:
        t = parse_time(words)
        assert (None if t is None else iso(t)) == expected, words


def test_written_times() -> None:
    for words, expected in VECTORS["day_time"]:
        assert text.day_time(time(words)) == expected
    for words, beside, expected in VECTORS["clock"]:
        assert text.clock(time(words), time(beside)) == expected
    for start, end, expected in VECTORS["span"]:
        assert text.span(time(start), time(end)) == expected


def test_windows() -> None:
    for case in VECTORS["window"]:
        a = case["args"]
        got = tried(lambda a=a: list(window(a.get("since"), a.get("until"), a.get("last"), a.get("day"))))
        assert got == case["result"], a


def test_parameters() -> None:
    for value, expected in VECTORS["param"]:
        assert tried(lambda v=value: time_param(v, "from")) == expected, value


def test_what_a_parameter_means() -> None:
    for case in VECTORS["resolve"]:
        newest = time(case["newest"])
        start = None if case["start"] is None else time(case["start"])
        got = tried(lambda c=case, n=newest, s=start: iso(resolve(c["text"], c["role"], newest=n, start=s)))
        assert got == case["result"], case
    for words, expected in VECTORS["resolve_without_data"]:
        assert tried(lambda w=words: iso(resolve(w, "from", newest=None))) == expected, words


def test_python_times() -> None:
    naive = datetime(2026, 12, 3, 5, 31, 20, 250_900)
    assert iso(naive) == "2026-12-03T05:31:20.250Z"
    assert to_ms(naive) == to_ms(naive.replace(tzinfo=timezone.utc))
    east = datetime(2026, 12, 3, 5, 31, tzinfo=timezone(timedelta(hours=2)))
    assert time_param(east, "from") == "2026-12-03T03:31:00.000Z"
    assert time_param(date(2026, 11, 6), "from") == "2026-11-06"
    assert window(None, None, None, date(2026, 11, 6)) == ("2026-11-06", "2026-11-06")
    assert window(None, None, None, datetime(2026, 11, 6, 9, 30)) == ("2026-11-06", "2026-11-06")
    assert seconds_between(naive, naive + timedelta(milliseconds=1500)) == 1.5


@pytest.mark.parametrize("value", [True, float("nan"), float("inf"), -1e12])
def test_what_is_no_time(value: float) -> None:
    with pytest.raises(OutdoorsError) as e:
        time_param(value, "since")
    assert (e.value.code, e.value.field) == ("invalid_param", "since")
