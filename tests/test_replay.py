"""A recording answers as the unit does."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import timedelta
from typing import Any, cast

import pytest

from pdigger_outdoors_sdk import OutdoorsError, Replay
from pdigger_outdoors_sdk.testing import make_event, make_visit
from pdigger_outdoors_sdk.times import parse_time
from tests.support import FIXTURES, VISIT, YARD, yard_of, yard_unit

HEADER = {"schema": "om3-record-1"}
MANY = "more than 1000 buckets: ask for a shorter time or bucket=day"


def lines(*messages: tuple[str, object], header: dict[str, object] | None = None) -> Replay:
    rows = [json.dumps({**HEADER, **(header or {})})]
    rows += [json.dumps({"id": n, "kind": kind, "data": data}) for n, (kind, data) in enumerate(messages, 1)]
    return Replay.of_lines(rows)


def closed(visit: dict[str, object]) -> tuple[str, object]:
    return "visit", {"change": "closed", "visit": visit}


def test_the_recording_itself() -> None:
    replay = Replay.open(YARD)
    assert replay.source == str(YARD)
    assert replay.header is not None
    assert replay.header.unit_id == "yard-unit"
    assert (len(replay.messages), replay.skipped) == (72, 0)
    assert replay.to_dict() == {
        "unit_id": "yard-unit",
        "unit_name": "Yard unit",
        "places": 3,
        "streams": 6,
        "messages": 72,
        "visits": 19,
        "start": "2026-10-27T08:15:00.000Z",
        "end": "2026-12-03T07:00:00.000Z",
    }
    empty = Replay.of_lines([json.dumps(HEADER)])
    assert empty.source == "recording"
    assert empty.describe() == "recording: 0 places, 0 streams, 0 messages, 0 visits"
    assert (empty.to_dict()["start"], empty.to_dict()["end"]) == (None, None)
    assert empty.visits().describe() == "no visits"


def test_a_recording_and_its_unit_say_the_same() -> None:
    replay, yard = Replay.open(YARD), yard_of(yard_unit())
    for of_replay, of_yard in (
        (replay, yard),
        (replay.place("weighbridge"), yard.place("weighbridge")),
        (replay.stream("cam-c"), yard.stream("cam-c")),
    ):
        assert of_replay.visits(kind="all").to_dict() == of_yard.visits(kind="all").to_dict()
        assert of_replay.visits(since="-1h", limit=2).to_dict() == of_yard.visits(since="-1h", limit=2).to_dict()
        assert of_replay.visits(day="2026-12-03").describe() == of_yard.visits(day="2026-12-03").describe()
        assert of_replay.events().to_dict() == of_yard.events().to_dict()
        assert of_replay.events(last="1h", limit=3).to_dict() == of_yard.events(last="1h", limit=3).to_dict()
        assert of_replay.places().to_dict() == of_yard.places().to_dict()
        assert of_replay.streams().to_dict() == of_yard.streams().to_dict()
        assert of_replay.counts(bucket="day").to_dict() == of_yard.counts(bucket="day").to_dict()
        for kind in ("vehicle", "person", "all"):
            assert of_replay.counts(kind=kind).describe() == of_yard.counts(kind=kind).describe()
    for time in ("2026-12-03T05:33:00Z", "-10m", "now"):
        assert replay.at(time, "weighbridge").to_dict() == yard.at(time, "weighbridge").to_dict()
    assert replay.visit(VISIT).to_dict() == yard.visit(VISIT).to_dict()
    assert replay.alignment("north-gate").to_dict() == yard.alignment("north-gate").to_dict()
    with pytest.raises(OutdoorsError) as e:
        replay.alignment("nowhere")
    assert (e.value.code, e.value.field, e.value.message) == ("not_found", "place", "no place 'nowhere'")


def test_narrowing() -> None:
    replay = Replay.open(YARD)
    assert replay.place("north-gate").now().place == "north-gate"
    assert replay.stream("gate-b").alignment().place == "north-gate"
    assert len(replay.place("weighbridge").visits(stream="cam-c")) == 3
    assert len(replay.stream("cam-c").visits("north-gate")) == 2
    assert [o.id for o in replay.stream("cam-c").at("2026-12-03T06:16:18Z").objects] == [
        "weighbridge-V000021",
        "weighbridge-V000022",
    ]
    assert replay.place("north-gate").header is replay.header
    for wrong, code, field in (
        (lambda: replay.place("x"), "not_found", "place"),
        (lambda: replay.now("x"), "not_found", "place"),
        (lambda: replay.stream("x"), "not_found", "stream"),
        (lambda: replay.visits("x"), "invalid_param", "place"),  # (a list's filter, as the unit says)
        (lambda: replay.visits(stream="x"), "invalid_param", "stream"),
    ):
        with pytest.raises(OutdoorsError) as e:
            wrong()
        assert (e.value.code, e.value.field) == (code, field)
    with pytest.raises(OutdoorsError) as e:
        replay.now()
    assert e.value.code == "which_place"


def test_the_only_place_need_not_be_named() -> None:
    replay = lines(closed(make_visit()))
    assert replay.now().place == "weighbridge"
    assert [p.id for p in replay.places()] == ["weighbridge"]
    assert [s.id for s in replay.streams()] == ["cam-a"]


def test_a_stream_without_a_place() -> None:
    replay = lines(closed(make_visit(cameras=["x"])), header={"streams": [{"id": "x"}], "places": [{"id": "p"}]})
    with pytest.raises(OutdoorsError) as e:
        replay.stream("x").now()
    assert e.value.code == "which_place"


def test_times() -> None:
    replay = Replay.open(YARD)
    assert replay.at("-15m", "weighbridge").time == replay.at("2026-12-03T06:45:00Z", "weighbridge").time
    assert len(replay.visits(since="2026-10-27", until="2026-10-27")) == 4
    with pytest.raises(OutdoorsError) as e:
        replay.visits(since="2026-12-03", until="2026-10-27")
    assert (e.value.code, e.value.field) == ("invalid_param", "from")
    with pytest.raises(OutdoorsError) as e:
        replay.at("2020-01-01", "weighbridge")
    assert (e.value.code, e.value.status) == ("no_data", 404)
    with pytest.raises(OutdoorsError) as e:
        replay.visits(kind="boat")
    assert (e.value.code, e.value.field) == ("invalid_param", "kind")
    with pytest.raises(OutdoorsError) as e:
        replay.visits(limit=0)
    assert (e.value.code, e.value.field) == ("invalid_param", "limit")


def test_filters_that_the_unit_refuses_are_refused() -> None:
    """A state the unit does not know, and a shortest stay that is no number of seconds from 0 to 1e8, are refused in
    the unit's words; the counts look at the shortest stay last."""
    replay, odd = Replay.open(YARD), cast(Any, "x")
    asked: list[tuple[Callable[[], object], str, str]] = [
        (lambda: replay.visits(state="gone"), "state", "state is open, closed, merged, not 'gone'"),
        (lambda: replay.visits(min_s=-1), "min_s", "min_s is a number of seconds from 0 to 1e+08, not '-1'"),
        (lambda: replay.visits(min_s=2e8), "min_s", "min_s is a number of seconds from 0 to 1e+08, not '200000000'"),
        (lambda: replay.counts(min_s=-1.5), "min_s", "min_s is a number of seconds from 0 to 1e+08, not '-1.5'"),
        (lambda: replay.counts(min_s=-1, bucket="week"), "bucket", "bucket is hour or day, not 'week'"),
        (lambda: replay.visits(min_s=odd), "min_s", "min_s is a number of seconds from 0 to 1e+08, not 'x'"),
        (lambda: replay.counts(min_s=odd), "min_s", "min_s is a number of seconds from 0 to 1e+08, not 'x'"),
        (lambda: replay.counts(min_s=odd, since="2020-01-01", until="2026-12-03", bucket="hour"), "bucket", MANY),
    ]
    for call, field, words in asked:
        with pytest.raises(OutdoorsError) as e:
            call()
        assert (e.value.code, e.value.field, e.value.message) == ("invalid_param", field, words)
    closed = replay.visits(min_s=0.5, state="closed")
    assert closed
    assert {v.state for v in closed} == {"closed"}
    ten: Any = "10"  # (as the yard sends it, and the unit reads it)
    assert replay.visits(min_s=ten).to_dict() == replay.visits(min_s=10).to_dict()
    assert replay.counts(min_s=ten).to_dict() == replay.counts(min_s=10).to_dict()


def test_nothing_to_tell_of() -> None:
    empty = lines(
        header={"places": [{"id": "p", "alignment": {"state": "single"}}, {"id": "q"}], "streams": [{"id": "s"}]}
    )
    for wrong, what in (
        (lambda: empty.now("p"), "place 'p' has no data"),
        (lambda: empty.at("now", "p"), "no data"),
        (lambda: empty.counts(), "there is no data"),
        (lambda: empty.counts("p"), "place 'p' has no data"),
        (lambda: empty.stream("s").counts(), "stream 's' has no data"),
        (lambda: empty.visits(last="1h"), "no data"),
        (lambda: empty.alignment("q"), "place 'q' has no alignment"),
        (lambda: empty.picture(), ""),
    ):
        with pytest.raises(OutdoorsError) as e:
            wrong()
        assert e.value.code == "no_data"
        assert what in str(e.value)
        assert (e.value.status == 404) is (" has no " in what or what == "there is no data")
    assert empty.alignment("p").state == "single"
    assert empty.events().describe() == "nothing"
    assert list(empty.follow()) == []


@pytest.mark.parametrize(
    ("since", "ids"),
    [("05:10:00.000", "abc"), ("05:10:00.001", "bc"), ("05:20:00.500", "bc"), ("05:20:00.501", "c"), ("05:31", "")],
)
def test_follow_since_a_moment(since: str, ids: str) -> None:
    """The visits whose last time (the end, or the start and the length) is that moment or later."""
    a = make_visit("a", start="2026-12-03T05:00:00Z", end="2026-12-03T05:10:00Z")
    b = make_visit("b", start="2026-12-03T05:00:00Z", end=None, duration_s=1200.4996, state="closed")
    c = make_visit("c", start="2026-12-03T05:00:00Z", end="2026-12-03T05:30:00Z")
    replay = lines(closed(a), closed(b), closed(c))
    assert sorted(r.id for r in replay.follow(since=f"2026-12-03T{since}Z")) == list(ids)


def test_follow_and_watch() -> None:
    replay = Replay.open(YARD)
    ids = [r.id for r in replay.follow(kind="all")]
    assert (len(ids), len(set(ids)), ids[0]) == (17, 17, "loading-yard-V000002")
    assert [r.id for r in replay.follow("loading-yard", since="2026-10-27T10:00:00Z")] == [
        "loading-yard-V000003",
        "loading-yard-V000004",
    ]
    seen = list(replay.place("weighbridge").watch(kind="person"))
    assert [(n.vehicles, n.people) for n in seen] == [(0, 1), (0, 0), (0, 0), (0, 0), (0, 1)]
    assert list(replay.watch("loading-yard")) == []


def test_the_last_version_of_a_visit_counts() -> None:
    replay = lines(
        closed(make_visit(rev=3, type="car")),
        closed(make_visit(rev=2, type="tractor")),
        ("visit", {"change": "merged", "visit": make_visit(rev=3, state="merged", type="utv")}),
        closed(make_visit("b", rev=1)),
    )
    assert [v.id for v in replay.visits()] == ["b"]
    assert [(v.id, v.type) for v in replay.visits(state="merged")] == [("weighbridge-V000001", "utv")]
    # follow gives every visit as it was when it first closed, as the live stream did
    assert [(r.id, r.type) for r in replay.follow()] == [("b", "semi_trailer"), ("weighbridge-V000001", "car")]


def test_places_and_streams_only_the_messages_name() -> None:
    replay = lines(
        closed(make_visit("a", place="yard", cameras=["cam-x"])),
        ("alignment", {"place": "gate", "state": "single"}),
        ("now", {"place": "shed", "time": "2026-12-03T05:00:00Z", "objects": []}),
        ("now", {"place": "nowhere"}),
        ("stream", {"id": "cam-y", "place": "gate", "kind": "camera"}),
        closed({**make_visit("b"), "place": None}),
    )
    assert replay.places().describe() == ("yard: 1 stream (cam-x)\ngate: 1 stream (cam-y)\nshed: 0 streams")
    assert replay.streams().describe() == (
        "cam-y: camera at gate\ncam-x: recording at yard, stored\ncam-a: recording, stored"
    )
    assert replay.alignment("gate").describe() == "gate: one camera, nothing to align"


def test_a_past_moment_has_the_alignment_of_its_time() -> None:
    def state(replay: Replay, time: str) -> str | None:
        now = replay.at(time, "weighbridge")
        return None if now.alignment is None else now.alignment.state

    def told(state: str, updated: str | None) -> dict[str, object]:
        return {"place": "weighbridge", "state": state, "updated": updated}

    places = [{"id": "weighbridge", "alignment": {"state": "aligned"}}]
    visit = closed(make_visit(start="2026-12-03T05:00:00Z", end="2026-12-03T06:00:00Z"))
    # what is in the header is how it was when the recording was made
    replay = lines(visit, header={"places": places})
    assert (state(replay, "2026-12-03T05:30:00Z"), replay.alignment().state) == (None, "aligned")
    assert replay.now().alignment is None
    header: dict[str, object] = {"places": places, "alignments": [told("weak", "2026-12-03T05:20:00Z")]}
    replay = lines(visit, ("alignment", told("failed", "2026-12-03T05:40:00Z")), header=header)
    moments = ("05:19:59.999", "05:20:00", "05:39:59", "05:40:00", "06:00:00")
    assert [state(replay, f"2026-12-03T{t}Z") for t in moments] == [None, "weak", "weak", "failed", "failed"]
    assert replay.alignment().state == "failed"
    assert state(replay, "2026-12-03T05:20:00Z") == "weak"
    assert replay.at("2026-12-03T05:20:00Z").describe().endswith("cameras only roughly aligned")
    # one that says no time counts for all times
    replay = lines(visit, header={"places": places, "alignments": [told("learning", None)]})
    assert state(replay, "2026-12-03T05:00:00Z") == "learning"


def test_a_now_message_tells_of_the_next_five_seconds() -> None:
    now = {"place": "weighbridge", "time": "2026-12-03T05:33:00Z", "objects": [{"id": "x", "kind": "vehicle"}]}
    replay = lines(closed(make_visit()), ("now", now))
    assert [o.id for o in replay.at("2026-12-03T05:33:05Z").objects] == ["x"]
    assert [o.id for o in replay.at("2026-12-03T05:33:05.001Z").objects] == ["weighbridge-V000001"]
    assert [o.id for o in replay.at("2026-12-03T05:32:59Z").objects] == ["weighbridge-V000001"]
    assert replay.at("2026-12-03T05:34:07Z").objects == ()
    with pytest.raises(OutdoorsError):
        replay.at("2026-12-03T05:34:07.001Z")


def test_counts() -> None:
    replay = Replay.open(YARD)
    counts = replay.counts("weighbridge", since="2026-12-03T05:00:00Z", until="2026-12-03T07:00:00Z")
    assert [(b.arrived, b.left) for b in counts.buckets] == [(3, 2), (7, 7)]
    with pytest.raises(OutdoorsError) as e:
        replay.counts(bucket="week")
    assert (e.value.code, e.value.field) == ("invalid_param", "bucket")
    with pytest.raises(OutdoorsError) as e:
        replay.counts(since="2020-01-01", bucket="hour")
    assert (e.value.code, e.value.field) == ("invalid_param", "bucket")


def test_counts_at_the_edges() -> None:
    hour = "2026-12-03T05:00:00.000Z"
    visits = [
        make_visit("a", start=hour, end="2026-12-03T06:00:00.000Z"),
        make_visit("b", start="2026-12-03T05:30:00.000Z", end=None),
        make_visit("c", start="2026-12-03T05:59:59.999Z", end="2026-12-03T06:00:00.000Z", duration_s=0.0005),
    ]
    replay = lines(*(closed(v) for v in visits), ("event", make_event(time="2026-12-03T06:30:00.000Z")))
    one = replay.counts(since=hour, until="2026-12-03T06:00:00Z")
    assert [(b.arrived, b.left) for b in one.buckets] == [(3, 0)]
    two = replay.counts(since=hour, until="2026-12-03T06:00:00.001Z")
    assert [(b.arrived, b.left) for b in two.buckets] == [(3, 0), (0, 2)]
    assert (two.total.mean_s, two.total.longest_s) == (1800.001, 3600.0)
    point = replay.counts(since=hour, until=hour)
    assert [(b.arrived, b.left) for b in point.buckets] == [(1, 0)]
    assert len(replay.counts().buckets) == 2


def test_counts_of_a_place_that_is_not_there() -> None:
    with pytest.raises(OutdoorsError) as e:
        Replay.open(YARD).counts("nowhere", since="2026-12-03T05:00:00Z", until="2026-12-03T06:00:00Z")
    assert (e.value.code, e.value.field) == ("invalid_param", "place")


def test_days_share_nothing() -> None:
    last, first = "2026-12-02T23:59:59.999Z", "2026-12-03T00:00:00.000Z"
    replay = lines(
        *(closed(make_visit(id, start=t, end=t)) for id, t in (("a", last), ("b", first))),
        *(("event", make_event(id=id, time=t)) for id, t in (("a", last), ("b", first))),
    )
    for day, id in (("2026-12-02", "a"), ("2026-12-03", "b")):
        assert [r.id for r in replay.visits(day=day)] == [id]
        assert [e.id for e in replay.events(day=day)] == [id]


def test_events_of_one_moment_come_by_their_ids() -> None:
    replay = lines(*(("event", {**make_event(), "id": id}) for id in ("b", None, "a")))
    assert [e.id for e in replay.events()] == [None, "a", "b"]


def test_a_visit_without_a_length_is_shorter_than_any() -> None:
    replay = lines(closed(make_visit("a", duration_s=None, end=None)), closed(make_visit("b", duration_s=9)))
    assert [r.id for r in replay.visits(min_s=9)] == ["b"]
    assert [r.id for r in replay.visits(min_s=0)] == ["a", "b"]


def test_nobody_is_still_there_when_nothing_is_known_of_the_place() -> None:
    start, places = "2026-12-03T05:00:00Z", ("played", "seen")
    visits = [make_visit(p, place=p, start=start, end=None, duration_s=60.0) for p in places]
    messages = [("visit", {"change": "opened", "visit": v}) for v in visits]
    streams = [{"id": "a", "place": "played", "kind": "recording"}, {"id": "b", "place": "seen", "kind": "camera"}]
    late = ("event", make_event(place="elsewhere", time="2026-12-03T06:00:00Z", visit=None))
    replay = lines(*messages, late, header={"streams": streams})
    assert [r.id for r in replay.visits(since="2026-12-03T05:01:00Z")] == ["played", "seen"]
    assert [r.id for r in replay.visits(since="2026-12-03T05:01:00.001Z")] == ["seen"]
    assert [r.id for r in replay.visits(since="2026-12-03T06:00:00Z")] == ["seen"]
    assert [r.id for r in replay.visits(since="2026-12-03T06:00:00.001Z")] == []
    assert [r.id for r in replay.visits(until="2026-12-03T07:00:00Z")] == ["played", "seen"]


def test_a_saved_stretch_of_time() -> None:
    gone = closed(make_visit("a", start="2026-12-03T05:00:00Z", end="2026-12-03T05:10:00Z"))
    here = ("visit", {"visit": make_visit("b", start="2026-12-03T05:05:00Z", end=None, duration_s=600.0)})
    since = lines(gone, here, header={"from": "2026-12-03T05:04:00Z"})
    assert since.to_dict()["start"] == "2026-12-03T05:04:00.000Z"
    assert since.to_dict()["end"] == "2026-12-03T05:15:00.000Z"
    assert since.at("2026-12-03T05:15:05Z").vehicles == 1  # without a `to` as of any recording
    until = lines(gone, here, header={"to": "2026-12-03T05:06:00Z"})
    assert until.to_dict()["start"] == "2026-12-03T05:00:00.000Z"
    assert until.to_dict()["end"] == "2026-12-03T05:06:00.000Z"
    assert [r.id for r in until.visits(since="now")] == ["a", "b"]
    assert [r.id for r in until.visits(since="2026-12-03T05:06:00.001Z")] == ["a"]
    with pytest.raises(OutdoorsError) as e:
        until.at("2026-12-03T05:06:00.001Z")
    assert e.value.code == "no_data"
    past = lines(gone, here, header={"from": "2026-12-03T08:00:00Z", "to": "2026-12-03T09:00:00Z"})
    assert past.to_dict()["start"] is None
    assert [r.id for r in past.visits()] == ["a", "b"]
    assert [r.id for r in past.visits(since="2026-12-03T05:00:00Z")] == ["a"]
    with pytest.raises(OutdoorsError) as e:
        past.now()
    assert (e.value.code, e.value.message) == ("no_data", "place 'weighbridge' has no data")


def test_a_version_without_a_number_is_the_oldest() -> None:
    replay = lines(closed(make_visit(rev=1, type="car")), closed({**make_visit(type="utv"), "rev": None}))
    assert [v.type for v in replay.visits()] == ["car"]


def test_a_stream_has_its_own_first_and_newest_data() -> None:
    a = make_visit("a", cameras=["cam-a"], start="2026-12-03T05:00:00Z", end="2026-12-03T05:10:00Z")
    b = make_visit("b", cameras=["cam-b"], start="2026-12-03T04:00:00Z", end="2026-12-03T06:00:00Z")
    late = make_event("crossed", stream="cam-b", time="2026-12-03T07:00:00Z")
    replay = lines(closed(a), closed(b), ("event", late))
    of_a = replay.stream("cam-a")
    assert [r.id for r in of_a.visits(last="1m")] == ["a"]
    assert [r.id for r in of_a.visits(since="+00:10:00")] == ["a"]
    assert [r.id for r in of_a.visits(since="+00:10:00.001")] == []
    assert [e.id for e in replay.events(last="1m")] == [late["id"]]
    with pytest.raises(OutdoorsError) as e:
        replay.visits(since="+00:10:00")  # only a stream has a start
    assert (e.value.code, e.value.field) == ("invalid_param", "from")


def test_when_a_visit_was_last_seen_at_a_past_moment() -> None:
    visit = make_visit("a", start="2026-12-03T05:00:00Z", end="2026-12-03T05:10:00Z")
    views = [("05:01", "05:02"), ("05:03", "05:04"), ("05:06", None)]
    visit["cameras"] = [
        {"stream": f"cam-{n}", "start": f"2026-12-03T{start}:00Z", "end": end and f"2026-12-03T{end}:00Z"}
        for n, (start, end) in enumerate(views)
    ]
    replay = lines(closed(visit))
    for time, seen in (("05:00:30", "05:00:00"), ("05:02:30", "05:02:00"), ("05:05:00", "05:04:00")):
        assert [o.raw["seen"] for o in replay.at(f"2026-12-03T{time}Z").objects] == [f"2026-12-03T{seen}.000Z"]


def test_counts_of_a_thousand_buckets_at_most() -> None:
    replay = Replay.open(YARD)
    start, hours = "2026-12-03T05:00:00Z", 1000
    until = parse_time(start)
    assert until is not None
    counts = replay.counts(since=start, until=until + timedelta(hours=hours))
    assert (counts.bucket, len(counts.buckets)) == ("hour", hours)
    longer = until + timedelta(hours=hours, milliseconds=1)
    by_day = replay.counts(since=start, until=longer)  # hours would be too many
    assert (by_day.bucket, len(by_day.buckets)) == ("day", 42)
    assert by_day.to_dict() == replay.counts(since=start, until=longer, bucket="day").to_dict()
    for bucket, since, more in (("hour", start, " or bucket=day"), ("day", "2020-01-01", "")):
        with pytest.raises(OutdoorsError) as e:
            replay.counts(since=since, until=longer, bucket=bucket)
        assert (e.value.code, e.value.field) == ("invalid_param", "bucket")
        assert e.value.message == "more than 1000 buckets: ask for a shorter time" + more


def test_counts_of_a_time_without_data() -> None:
    """What is not given is the data's first or newest time, or the other end where all the data is beyond that."""
    replay = Replay.open(YARD)
    for since, until, at in (
        (None, "2020-01-01T10:00:00Z", "2020-01-01T10:00:00Z"),
        ("2030-01-01", None, "2030-01-01T00:00:00Z"),
    ):
        counts = replay.counts("weighbridge", since=since, until=until)
        assert counts.start == counts.end == parse_time(at)
        assert [(b.arrived, b.left) for b in counts.buckets] == [(0, 0)]
        assert counts.total.arrived == 0


def test_counts_from_or_to_a_moment() -> None:
    replay = Replay.open(YARD)
    whole, moment = replay.counts(bucket="day"), "2026-12-03T05:00:00.000Z"
    later, earlier = replay.counts(since=moment, bucket="day"), replay.counts(until=moment, bucket="day")
    assert (later.start, later.end) == (parse_time(moment), whole.end)
    assert (earlier.start, earlier.end) == (whole.start, parse_time(moment))


def test_a_visit_without_a_length_was_last_seen_when_it_came() -> None:
    start = "2026-12-03T05:00:00.000Z"
    replay = lines(("visit", {"change": "opened", "visit": make_visit(start=start, end=None, duration_s=None)}))
    assert (replay.to_dict()["start"], replay.to_dict()["end"]) == (start, start)


def test_the_busy_recording() -> None:
    replay = Replay.open(FIXTURES / "recordings" / "busy-synthetic.ndjson.gz")
    assert len(replay.visits(kind="all")) == 150
    assert replay.summary().visits == 150
    assert replay.visits().summary().to_dict()["not_complete"] == 31
