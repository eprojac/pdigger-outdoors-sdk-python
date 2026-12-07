"""Numbers and words: the vectors every SDK has, and the sentences no recording brings out."""

from __future__ import annotations

import json
from typing import Any

import pytest

from pdigger_outdoors_sdk import (
    Alignment,
    Counts,
    Event,
    Names,
    Now,
    Picture,
    Place,
    Root,
    Stream,
    Summary,
    Visit,
    VisitReport,
    summarize,
    text,
)
from pdigger_outdoors_sdk.errors import loads
from pdigger_outdoors_sdk.models import Cargo, Load
from pdigger_outdoors_sdk.testing import make_event, make_visit
from tests.support import load

NUMBERS = load("vectors/numbers.json")
WORDS = load("vectors/words.json")


def test_numbers() -> None:
    for x, d, expected in NUMBERS["fmt"]:
        assert text.fmt(x, d) == expected, (x, d)
    for x, expected in NUMBERS["percent"]:
        assert text.percent(x) == expected, x
    for x, expected in NUMBERS["duration"]:
        assert text.duration(x) == expected, x
    for n, expected in NUMBERS["count"]:
        assert text.count(n, "vehicle", "vehicles") == expected, n


def test_json_lines() -> None:
    """Depth and numbers that no double holds: every language reads a line alike."""
    for line, expected in NUMBERS["json"]:
        try:
            got = json.dumps(loads(line), ensure_ascii=False, separators=(",", ":"))
        except ValueError:
            got = "error"
        assert got == expected, line[:40]


def test_made_visit_rounds_halves_up() -> None:
    for seconds, expected in NUMBERS["made"]:
        made = make_visit("weighbridge-P000001", kind="person", end=None, duration_s=seconds)
        assert made["cameras"][0]["end"] == expected, seconds


def test_words() -> None:
    for data, expected in WORDS["load"]:
        assert text.load_words(Load.read(data)) == expected, data
    for data, expected in WORDS["cargo"]:
        assert text.cargo_words(Cargo.read(data)) == expected, data
    for type, kind, expected in WORDS["noun"]:
        assert text.noun(type, kind) == expected, (type, kind)
    for type, expected in WORDS["plural"]:
        assert text.plural(type) == expected, type
    for kind, expected in WORDS["kind"]:
        assert text.kind_words(kind) == expected, kind
    for items, expected in WORDS["join"]:
        assert text.join_and(items) == expected, items
    for counts, expected in WORDS["ranked"]:
        assert [list(x) for x in text.ranked(counts)] == expected, counts


def test_load_and_cargo_of_nothing() -> None:
    assert text.load_words(None) is None
    assert text.cargo_words(None) is None


READERS: dict[str, Any] = {
    "root": Root.read,
    "stream": Stream.read,
    "place": Place.read,
    "now": Now.read,
    "visit": Visit.read,
    "event": Event.read,
    "alignment": Alignment.read,
    "counts": Counts.read,
}


def test_descriptions() -> None:
    for what, data, expected in load("vectors/describe.json"):
        assert READERS[what](data).describe() == expected, (what, data)


def test_names() -> None:
    place = Place.read(
        {"id": "p", "zones": [{"id": "z", "name": "Zone"}, {"id": "y"}], "gates": [{"id": "g", "name": "Gate"}]}
    )
    streams = [Stream.read({"id": s, "clock": {"verified": v}}) for s, v in (("a", True), ("b", False), ("c", None))]
    names = Names.of([place], streams)
    assert (names.zone("p", "z"), names.zone("p", "y"), names.zone("q", "z")) == ("Zone", "y", "z")
    assert (names.gate("p", "g"), names.gate(None, "g")) == ("Gate", "g")
    assert names.unverified == {"b"}


def test_a_stop_takes_the_whole_vehicle_from_the_longest_stay() -> None:
    stay = {"zone": "z", "start": "2026-12-03T05:00:00Z", "end": "2026-12-03T05:00:30Z", "whole": False}
    stop = {"start": "2026-12-03T05:00:10Z", "end": "2026-12-03T05:00:50Z", "duration_s": 40, "zone": "z"}
    zones = [stay, {**stay, "start": "2026-12-03T05:00:35Z", "end": "2026-12-03T05:01:00Z", "whole": True}]
    v = Visit.read({"id": "v", "state": "closed", "start": "2026-12-03T05:00:00Z", "stops": [stop], "zones": zones})
    assert text.whole_vehicle(v, v.stops[0]) is False


@pytest.mark.parametrize(
    ("stop", "stays", "whole"),
    [
        (("05:10", None), [("05:00", "05:30", False), ("05:40", None, True)], True),
        (("05:10", None), [("05:00", None, True), ("05:20", "05:50", False)], True),
        (("05:10", None), [("05:00", "05:30", True), ("05:40", "05:59", False)], True),
        (("05:10", None), [("05:00", "05:10", True)], True),
        (("05:10", None), [("05:00", "05:09", True)], None),
        (("05:10", "05:30"), [("05:00", "05:15", False), ("05:20", None, True)], True),
        (("05:10", "05:30"), [("05:00", "05:21", False), ("05:20", None, True)], False),
        (("05:10", "05:30"), [("05:00", "05:20", False), ("05:20", None, True)], False),
    ],
)
def test_a_stay_or_a_stop_without_an_end_goes_on(stop: Any, stays: Any, whole: bool | None) -> None:
    def part(start: str, end: str | None) -> dict[str, Any]:
        return {"zone": "z", "start": f"2026-12-03T{start}Z", "end": end and f"2026-12-03T{end}Z"}

    v = Visit.read(
        {
            "id": "v",
            "state": "open",
            "start": "2026-12-03T05:00:00Z",
            "stops": [part(*stop)],
            "zones": [{**part(start, end), "whole": w} for start, end, w in stays],
        }
    )
    assert text.whole_vehicle(v, v.stops[0]) is whole


def test_a_summary_of_nothing() -> None:
    s = summarize([])
    assert s.describe() == "no visits"
    assert (s.first, s.last, s.mean_s, s.longest_s, s.longest_id) == (None, None, None, None, None)


def test_an_alignment_is_of_the_place() -> None:
    e = Event.read(make_event("aligned", visit=None, stream="cam-b", place="weighbridge"))
    assert e.describe() == "2026-12-03 05:32:00Z weighbridge: cameras aligned"


@pytest.mark.parametrize(
    ("kind", "says"),
    [
        ("arrived", "v arrived"),
        ("left", "v left after 1 min 5 s"),
        ("moving", "v moved off from z after 1 min 10 s"),
        ("stopped", "v stopped on z"),
        ("reversing", "v is reversing"),
        ("entered", "v entered z"),
        ("exited", "v left z after 1 min 5 s"),
        ("crossed", "v crossed g (a to b)"),
        ("load", "v: load 5-10 % full (40 % sure)"),
        ("type", "v is a van"),
        ("cargo", "v carries stone trays, 3"),
        ("stream_up", "stream s started (timeout)"),
        ("stream_down", "stream s stopped (timeout)"),
        ("aligned", "p: cameras only roughly aligned"),
        ("alignment_weak", "p: cameras only roughly aligned"),
        ("other_kind", "v: other kind"),
    ],
)
def test_an_event_says_what_its_kind_is_about(kind: str, says: str) -> None:
    """Only that, whatever else it carries."""
    data = {
        "seen": True,
        "duration_s": 65.0,
        "stopped_s": 70.0,
        "direction": "a_to_b",
        "type": "van",
        "load": {"state": "loaded", "band": [5, 10], "sure": 0.4},
        "load_change": "none",
        "cargo": {"kind": "stone_trays", "count": 3},
        "state": "weak",
        "reason": "timeout",
    }
    where = {"place": "p", "visit": "v", "zone": "z", "gate": "g", "stream": "s"}
    e = Event.read({"time": "2026-12-03T05:32:00Z", "kind": kind, **where, "data": data})
    assert text.event_sentence(e) == says


@pytest.mark.parametrize(
    ("came", "went", "sure"),
    [(0.5, None, ""), (None, 0.5, ""), (0.5, 0.4, ", 40 % sure"), (0.3, 0.4, ", 30 % sure")],
)
def test_a_load_is_as_sure_as_the_less_sure_end(came: float | None, went: float | None, sure: str) -> None:
    def end(sure: float | None) -> dict[str, Any]:
        return {"load": {"state": "loaded", "band": [50, 75], "sure": sure}}

    v = make_visit(type="semi_trailer", arrived=end(came), left=end(went), load_change="none")
    assert Visit.read(v).describe().splitlines()[1] == f"  load: 50-75 % full (no change{sure})"


def test_stops_without_a_length() -> None:
    stops = [{"start": f"2026-12-03T05:0{n}:00Z", "duration_s": None if n in (0, 4) else n + 1.0} for n in range(6)]
    v = {"id": "v", "state": "closed", "start": "2026-12-03T05:00:00Z", "stops": stops, "complete": True}
    assert Visit.read(v).describe().splitlines()[1:] == [
        *("  standing since 05:02:00Z", "  standing since 05:03:00Z", "  standing since 05:05:00Z"),
        "  and 3 more stops, 2 s in all",
    ]


def test_what_has_no_start_or_no_end_says_no_time() -> None:
    assert Stream.read({"id": "s", "from": "2026-12-03T05:00:00Z"}).describe() == "s: stream"
    assert Stream.read({"id": "s", "to": "2026-12-03T05:00:00Z"}).describe() == "s: stream"
    hour = {"start": "2026-12-03T05:00:00Z", "end": "2026-12-03T06:00:00Z"}
    buckets = [{"arrived": 1}, *({"left": 1, key: hour[key]} for key in hour), {"arrived": 2, **hour}]
    counts = Counts.read({"buckets": buckets, "total": {"arrived": 3, "left": 2}})
    assert counts.describe().splitlines()[1:] == ["  2026-12-03 05:00:00Z to 06:00:00Z: 2 came, 0 left"]


def test_what_stands_does_not_move() -> None:
    """Even with a speed: the state says it."""
    van = {"id": "a", "kind": "vehicle", "type": "van", "state": "standing", "speed_mps": 0.3}
    load = {"state": "loaded", "band": [5, 10]}
    there = [{**van, "since": "2026-12-03T05:30:00Z", "load": load}]
    now = Now.read({"place": "p", "time": "2026-12-03T05:31:00Z", "objects": there})
    assert now.describe().splitlines()[1] == "  van a, standing for 1 min, 5-10 % full"


def test_a_zone_without_a_name_is_none() -> None:
    stop = {"start": "2026-12-03T05:00:10Z", "end": "2026-12-03T05:00:50Z", "zone": ""}
    stays = [{"zone": "", "start": "2026-12-03T05:00:00Z", "end": "2026-12-03T05:00:30Z", "whole": True}]
    start = "2026-12-03T05:00:00Z"
    v = Visit.read({"id": "v", "state": "closed", "start": start, "stops": [stop], "zones": stays, "complete": True})
    assert text.describe_visit(v, Names()).splitlines()[1:] == ["  stopped 40 s"]
    assert summarize([VisitReport(v)]).describe().splitlines()[2:] == ["stops: 1, 40 s in all"]


@pytest.mark.parametrize(
    ("state", "complete", "codes", "why", "notes"),
    [
        ("closed", True, "gap stitched", "", "gap stitched"),
        ("closed", False, "stitched gap merged load_not_sure", "gap load_not_sure", "stitched merged"),
        ("closed", False, "one_camera merged", "one_camera merged", ""),
        ("closed", False, "still_here", "still_here", ""),
        ("closed", None, "one_camera", "", "one_camera"),
        ("closed", None, "one_camera gap", "gap", "one_camera"),
        ("open", False, "still_here stitched", "", "stitched"),
        ("open", False, "still_here gap stitched", "gap", "stitched"),
        ("merged", False, "merged", "merged", ""),
        ("closed", None, "pieces", "", "pieces"),
        ("closed", None, "lost_inside pieces", "lost_inside", "pieces"),
        ("open", False, "still_here pieces", "", "pieces"),
    ],
)
def test_doubts_and_notes(state: str, complete: bool | None, codes: str, why: str, notes: str) -> None:
    visit = Visit.read(
        {
            "id": "v",
            "state": state,
            "start": "2026-12-03T05:31:20Z",
            "complete": complete,
            "doubts": [{"code": c} for c in codes.split()],
        }
    )
    assert tuple(" ".join(d.code for d in part) for part in text.visit_doubts(visit)) == (why, notes)
    report = VisitReport(visit)
    assert report.notes == report.to_dict()["notes"] == text.doubt_words(text.visit_doubts(visit)[1])
    assert report.complete == (complete if complete is not None else not why)
    assert ("note: " in report.describe()) == (bool(notes) and state != "merged")
    assert ("not complete because: " in report.describe()) == (bool(why) and state == "closed")


def test_notes_that_the_unit_sends_by_themselves() -> None:
    visit = make_visit(doubts=("gap", "stitched")) | {
        "notes": [{"code": "stitched", "text": "again"}, {"code": "one_camera"}, {"text": "no code"}, "merged"]
    }
    report = VisitReport(Visit.read(visit))
    assert [d.code for d in report.visit.notes] == ["stitched", "one_camera"]
    assert report.why == ["it was out of sight for over 10 s"]
    assert report.notes == ["two stretches were joined by place and look", "only one camera saw it where two should"]
    assert report.to_dict()["doubts"] == ["gap", "stitched"]
    alone = VisitReport(Visit.read(make_visit() | {"notes": [{"code": "one_camera", "text": "its own words"}]}))
    assert (alone.complete, alone.why, alone.notes) == (True, [], ["its own words"])


def trailers(*rows: tuple[str, str | None, list[int] | None]) -> Load:
    return Load.read({"state": "loaded", "per_trailer": [{"position": p, "state": s, "band": b} for p, s, b in rows]})


@pytest.mark.parametrize(
    ("load", "said"),
    [
        (None, None),
        (Load.read({"state": "loaded", "band": [50, 75]}), None),
        (trailers(("front", "loaded", [50, 75]), ("rear", "loaded", [50, 75])), None),
        (trailers(("front", "empty", [0, 10]), ("rear", "empty", None)), None),
        (trailers(("front", "loaded", [50, 75])), None),
        (trailers(("front", "hidden", None)), None),
        (
            trailers(("front", "loaded", [50, 75]), ("rear", "hidden", None)),
            "front trailer 50-75 % full; rear trailer not visible",
        ),
        (
            trailers(("front", "hidden", None), ("rear", "hidden", None)),
            "front trailer not visible; rear trailer not visible",
        ),
        (
            trailers(("front", "loaded", [75, 100]), ("rear", "loaded", [50, 75])),
            "front trailer 75-100 % full; rear trailer 50-75 % full",
        ),
        (trailers(("front", "covered", None), ("rear", None, None)), "front trailer covered; rear trailer not known"),
        (trailers(("front", "", None), ("rear", "empty", None)), "front trailer not known; rear trailer empty"),
    ],
)
def test_the_load_of_each_trailer(load: Load | None, said: str | None) -> None:
    assert text.trailer_words(load) == said
    visit = Visit.read(make_visit() | {"load": None if load is None else load.raw})
    lines = [line for line in visit.describe().splitlines() if line.startswith("  load by trailer: ")]
    assert lines == ([] if said is None else [f"  load by trailer: {said}"])


def test_rigs_in_pieces() -> None:
    reports = [VisitReport(Visit.read(v)) for v in load("api/visits-pieces.json")["items"]]
    assert [r.complete for r in reports] == [True, False, True]
    assert [r.notes for r in reports] == [
        [text.DOUBT_TEXT["pieces"]],
        ["near the camera it was boxed in pieces, and the pieces were joined to it"],
        ["two stretches were joined by place and look", text.DOUBT_TEXT["pieces"]],
    ]
    assert reports[1].why == ["it was last seen inside, not at an edge of the view"]
    assert reports[1].describe().splitlines()[2:4] == [
        "  load: 50-75 % full (no change, 88 % sure)",
        "  load by trailer: front trailer 50-75 % full; rear trailer not visible",
    ]
    assert [r.load for r in reports] == ["empty", "50-75 % full", "covered"]
    assert "load by trailer" not in reports[0].describe()


def test_the_loads_of_a_summary() -> None:
    def report(n: int, load: str | None = None, change: str | None = None, **more: Any) -> VisitReport:
        visit = make_visit(f"v{n}", **more)
        return VisitReport(
            Visit.read({**visit, "load": None if load is None else {"state": load}, "load_change": change})
        )

    s = summarize(
        [
            report(1, "loaded", "loaded_here"),
            report(2, "empty", "unloaded_here"),
            report(3, "loaded", "none"),
            report(4, "hidden", "odd_change"),
            report(5),  # a semi-trailer whose load nobody saw
            report(6, ""),
            report(7, "covered", end=None),  # still here: nobody knows yet what changes
            report(8, type="car"),  # no load to ask for
            report(9, "empty", type="car"),
            report(10, "loaded", type=None),
            report(11, kind="person", type="human"),
            report(12, "loaded", "loaded_here", state="merged"),
        ]
    )
    assert s.loads == {"loaded": 3, "empty": 2, "hidden": 1, "unknown": 2, "covered": 1}
    assert s.load_changes == {"loaded_here": 1, "unloaded_here": 1, "none": 1, "unknown": 5}
    said = s.describe().splitlines()
    assert said[3] == "loads: 3 loaded, 2 empty, 1 covered, 1 not visible, 2 not known"
    assert said[4] == "load changes: 1 loaded here, 1 unloaded here, 1 no change, 5 not known"
    assert s.to_dict()["load_changes"] == s.load_changes


def test_pictures_and_summaries() -> None:
    assert Picture(b"x", None, "cam-a").describe() == "picture of cam-a, 1 byte"
    assert Summary().describe() == "no visits"
    assert Summary(visits=1, closed=1).describe() == "1 visit (kind not known)\n1 finished (0 complete, 1 not complete)"
