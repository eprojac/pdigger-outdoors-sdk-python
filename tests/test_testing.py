"""The fake unit: that it answers and misbehaves as it says, to blocking and asyncio clients."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from pdigger_outdoors_sdk import OutdoorsError, Recording, read_recording
from pdigger_outdoors_sdk._calls import BASE
from pdigger_outdoors_sdk.testing import FakeExhausted, FakeUnit, make_event, make_visit
from pdigger_outdoors_sdk.times import parse_time
from tests.support import FIXTURES, VISIT, YARD, client_of, frames, yard_of, yard_unit


def get(fake: FakeUnit, path: str, **headers: str) -> httpx.Response:
    with httpx.Client(transport=fake) as client:
        return client.get(f"http://fake{BASE}{path}", headers=headers)


@pytest.mark.parametrize(
    ("path", "field"),
    [
        ("/visits?color=red", "color"),
        ("/visits?place=weighbridge&place=loading-yard", "place"),
        ("/visits?place=", "place"),
        ("/visits?place=nowhere", "place"),
        ("/visits?stream=nothing", "stream"),
        ("/visits?kind=boat", "kind"),
        ("/visits?type=boat", "type"),
        ("/visits?load=full", "load"),
        ("/visits?state=gone", "state"),
        ("/visits?complete=yes", "complete"),
        ("/visits?min_s=-1", "min_s"),
        ("/visits?zone=nowhere", "zone"),
        ("/visits?place=loading-yard&zone=scale", "zone"),
        ("/counts?zone=nowhere", "zone"),
        ("/counts?min_s=-1", "min_s"),
        ("/visits?from=soon", "from"),
        ("/visits?from=2026-12-03&to=2026-12-01", "from"),
        ("/visits?order=up", "order"),
        ("/visits?limit=0", "limit"),
        ("/visits?limit=201", "limit"),
        ("/visits?limit=x", "limit"),
        ("/visits?cursor=abc", "cursor"),
        ("/visits?cursor=W10=", "cursor"),
        ("/events?kind=odd", "kind"),
        ("/counts?bucket=week", "bucket"),
        ("/streams?kind=x", "kind"),
        ("/streams/cam-a/frames?layers=all", "layers"),
        ("/streams/cam-a/frames?layers=raw,raw", "layers"),
        ("/streams/cam-a/frames?every=x", "every"),
        ("/streams/cam-a/frames/x", "g"),
        ("/streams/cam-a/live?max_s=3601", "max_s"),
        ("/live?kinds=visit,odd", "kinds"),
        ("/live?max_s=0", "max_s"),
        ("/live?max_s=3601", "max_s"),
        ("/export?kinds=now", "kinds"),
        (f"/visits/{VISIT}/picture?when=later", "when"),
        ("/places/weighbridge/now?kind=x", "kind"),
        ("/visits?place=loading-yard&stream=cam-a", "stream"),
        ("/events?place=weighbridge&stream=yard-a", "stream"),
        ("/live?place=loading-yard&stream=cam-a", "stream"),
        ("/visits?min_s=100000000.5", "min_s"),
        ("/counts?min_s=100000000.5", "min_s"),
        ("/streams/cam-a/frames?every=86400.5", "every"),
        (f"/visits/{VISIT}/path?step=3600.5", "step"),
        ("/events?visit=a%20b", "visit"),
        (f"/events?visit={'x' * 200}", "visit"),
    ],
)
def test_parameters_are_checked(path: str, field: str) -> None:
    reply = get(yard_unit(), path)
    assert reply.status_code == 400
    error = reply.json()["error"]
    assert (error["code"], error["field"]) == ("invalid_param", field)
    assert reply.headers["X-OM3-Boot"]


@pytest.mark.parametrize(
    "path",
    [
        "/visits?place=weighbridge&stream=cam-a&min_s=100000000",
        "/events?place=loading-yard&stream=yard-a&visit=nothing.1:2-3_4",
        "/counts?min_s=100000000",
        "/streams/cam-a/frames?every=86400",
        f"/visits/{VISIT}/path?step=3600",
    ],
)
def test_parameters_at_the_edge(path: str) -> None:
    assert get(yard_unit(), path).status_code == 200


@pytest.mark.parametrize(
    ("path", "code"),
    [
        *(("/nothing", "not_found"), ("/visits/x/y/z", "not_found"), ("/visits/nothing", "not_found")),
        *(("/streams/x", "not_found"), ("/streams/x/live", "not_found"), ("/places/x/now", "not_found")),
        *(("/streams/x/frames", "not_found"), ("/streams/x/frames/latest", "not_found")),
        *(("/streams/cam-a/frames/7", "no_data"), ("/streams/cam-a/frames/latest", "no_data")),
        *(("/streams/cam-a/picture?at=2020-01-01", "no_data"), ("/places/weighbridge/now?at=2020-01-01", "no_data")),
        (f"/visits/{VISIT.replace('17', '24')}/picture", "no_data"),
    ],
)
def test_what_is_not_there(path: str, code: str) -> None:
    reply = get(yard_unit(), path)
    assert (reply.status_code, reply.json()["error"]["code"]) == (404, code)


def test_only_reading() -> None:
    fake = FakeUnit()
    with httpx.Client(transport=fake) as client:
        reply = client.post(f"http://fake{BASE}/visits")
    assert (reply.status_code, reply.json()["error"]["code"]) == (405, "method_not_allowed")
    assert fake.requests[0].operation == ""
    assert get(fake, "").json()["api"] == "pdigger-outdoors"


def test_cursors_belong_to_their_query() -> None:
    fake = yard_unit()
    first = get(fake, "/visits?limit=3&kind=vehicle").json()
    second = get(fake, f"/visits?limit=2&kind=vehicle&cursor={first['next']}").json()
    assert [v["id"] for v in (*first["items"], *second["items"])] == [
        v["id"] for v in get(fake, "/visits?limit=5&kind=vehicle").json()["items"]
    ]
    wrong = get(fake, f"/visits?limit=3&kind=person&cursor={first['next']}").json()["error"]
    assert wrong["message"] == "this cursor belongs to another query"
    down = get(fake, "/visits?limit=3&order=desc").json()
    more = get(fake, f"/visits?limit=3&order=desc&cursor={down['next']}").json()
    ids = [v["id"] for v in (*down["items"], *more["items"])]
    assert ids == [v["id"] for v in get(fake, "/visits?limit=6&order=desc").json()["items"]]
    assert get(fake, "/events?from=2026-12-03&limit=200").json()["next"] is None


@pytest.mark.parametrize(
    ("bounds", "found"),
    [
        ({}, "abcd"),
        ({"from_": "2026-12-02T23:59:59.500Z", "to": "2026-12-03T00:00:00.500Z"}, "bcd"),
        ({"from_": "2026-12-02T23:59:59.501Z", "to": "2026-12-03T00:00:00.499Z"}, "c"),
        ({"from_": "2026-12-03T00:00:00.500Z", "to": "2026-12-03T00:00:00.500Z"}, "d"),
        ({"to": "2026-12-02"}, "ab"),
        ({"from_": "2026-12-03"}, "cd"),
    ],
)
async def test_an_interval_takes_in_both_its_ends_but_no_midnight(bounds: dict[str, Any], found: str) -> None:
    times = [f"2026-12-0{t}Z" for t in ("2T23:00:00.000", "2T23:59:59.500", "3T00:00:00.000", "3T00:00:00.500")]
    rows = enumerate(zip("abcd", times, strict=True), 1)
    log = [{"id": n, "time": t, "kind": "event", "data": make_event(id=id, time=t)} for n, (id, t) in rows]
    stream = {"id": "cam-a", "place": "weighbridge"}
    header = {"schema": "om3-record-1", "streams": [stream], "places": [{"id": "weighbridge"}]}
    stored = [{"stream": "cam-a", "g": n, "time": t, "objects": []} for n, t in enumerate(times)]
    fake = FakeUnit([json.dumps(m) for m in (header, *log)], frames={"cam-a": stored})

    async with client_of(fake) as unit:
        _, *lines = [json.loads(line) async for line in unit.api.export_log(**bounds)]
        events = await unit.api.list_events(**bounds)
        kept = await unit.api.list_stream_frames("cam-a", **bounds)
    assert "".join(line["data"]["id"] for line in lines) == found
    assert "".join(e.id or "" for e in events.items) == found
    assert "".join("abcd"[f.g or 0] for f in kept.items) == found


def test_paths() -> None:
    fake = yard_unit(
        paths={
            VISIT: [
                {"time": "2026-12-03T05:31:20Z", "x": 1},
                {"time": "2026-12-03T05:31:21Z"},
                {"time": "2026-12-03T05:31:22.5Z"},
            ]
        }
    )
    assert len(get(fake, f"/visits/{VISIT}/path").json()["points"]) == 3
    assert len(get(fake, f"/visits/{VISIT}/path?step=2").json()["points"]) == 2
    assert len(get(fake, f"/visits/{VISIT}/path?step=1").json()["points"]) == 3
    fake = FakeUnit()
    fake.add_visit(make_visit("x", place="elsewhere", end=None))
    assert get(fake, "/visits/x/path").json()["units"] is None


def test_a_path_is_thinned_as_the_unit_thins_it() -> None:
    """A point at least `step` after the last one kept, in whole milliseconds; the first and the last point always."""
    fake = yard_unit(paths={VISIT: [{"time": f"2026-12-03T05:31:2{s}Z"} for s in ("0", "1", "1.5", "2.2")]})
    for step, kept in (("1.0004", ["0", "1", "2.2"]), ("2", ["0", "2.2"]), ("5", ["0", "2.2"])):
        points = get(fake, f"/visits/{VISIT}/path?step={step}").json()["points"]
        assert [p["time"].removeprefix("2026-12-03T05:31:2").removesuffix("Z") for p in points] == kept
    fake = yard_unit(paths={VISIT: [{"time": "2026-12-03T05:31:22Z"}, {"time": "2026-12-03T05:31:21Z"}]})
    assert len(get(fake, f"/visits/{VISIT}/path").json()["points"]) == 2  # (without a step: every point)
    reply = get(fake, "/visits/nothing/path?step=x")  # (the step is looked at before the visit)
    assert (reply.status_code, reply.json()["error"]["field"]) == (400, "step")


def test_the_history_of_a_fake_counts_only_at_places_it_knows() -> None:
    """The unit's `/counts` checks the place first; `FakeUnit.history`'s own `counts` does so too, before it looks for
    data (else an unknown place would be `no_data`, also in a recording saved without visits)."""
    for recording in (YARD, FIXTURES / "replay" / "events-only-synthetic.ndjson"):
        with pytest.raises(OutdoorsError) as e:
            FakeUnit(recording).history.counts("nope", None, None, None, None)
        assert (e.value.code, e.value.field, e.value.message) == ("not_found", "place", "no place 'nope'")
        reply = get(FakeUnit(recording), "/counts?place=nope")
        assert (reply.status_code, reply.json()["error"]["code"]) == (400, "invalid_param")


def test_what_a_fake_is_made_from() -> None:
    lines = YARD.read_text("utf-8").splitlines()
    of_lines, of_recording = FakeUnit(lines), FakeUnit(read_recording(YARD))
    assert get(of_lines, "/visits").json() == get(of_recording, "/visits").json()
    assert FakeUnit(Recording()).header.unit_id == "yard-unit"
    assert len(get(FakeUnit(lines, stored=3), "/visits").json()["items"]) == 2
    assert len(get(FakeUnit(lines, stored=1000), "/visits").json()["items"]) == 19
    plain = FakeUnit(['{"schema":"om3-record-1","time":"2026-12-03T05:00:00Z"}'])
    assert get(plain, "/").json()["time"] == "2026-12-03T05:00:00.000Z"
    assert get(plain, "/").json()["model"] is None
    assert get(FakeUnit(), "/").json()["time"] == "2026-12-03T05:30:00.000Z"


def test_live_numbers() -> None:
    fake = FakeUnit()
    assert fake.publish("now", {"place": "weighbridge", "time": "2026-12-03T05:00:00Z", "objects": []}) is None
    assert fake.publish("odd", {}) is None
    assert fake.close_visit(make_visit()) == 1
    assert fake.publish("event", make_event()) == 2
    assert fake.advance() is False


def events(fake: FakeUnit, path: str, **headers: str) -> list[tuple[str, dict[str, Any]]]:
    """The events of a stream until the fake has nothing left."""
    out: list[tuple[str, dict[str, Any]]] = []
    name = ""
    with httpx.Client(transport=fake) as client:
        try:
            with client.stream("GET", f"http://fake{BASE}{path}", headers=headers) as response:
                for line in response.iter_lines():
                    if line.startswith("event: "):
                        name = line[7:]
                    elif line.startswith("data: "):
                        out.append((name, json.loads(line[6:])))
        except (FakeExhausted, httpx.ReadError):
            pass
    return out


def test_where_a_log_goes_on() -> None:
    fake = FakeUnit()
    for n in range(1, 7):
        fake.publish("event", make_event(id=f"e{n}", time=f"2026-12-03T05:0{n}:00.000Z"))

    def kinds(path: str, **headers: str) -> list[str]:
        return [k for k, _ in events(fake, path, **headers)]

    assert kinds("/live?kinds=event") == ["hello"]
    assert kinds("/live?kinds=event&since=2026-12-03T05:04:00Z") == ["hello", *["event"] * 3]
    assert kinds("/live?kinds=event&since=now") == ["hello", "event"]
    assert kinds("/live?kinds=event&since=2026-12-04") == ["hello"]
    assert kinds("/live?kinds=event", **{"Last-Event-ID": "4"}) == ["hello", "event", "event"]
    assert kinds("/live?kinds=event", **{"Last-Event-ID": "99"}) == ["hello", "gap"]
    fake.forget(3)
    assert events(fake, "/live?kinds=event", **{"Last-Event-ID": "2"})[1] == ("gap", {"missed": 1})
    assert kinds("/live?kinds=event&since=2026-12-03T05:01:00Z") == ["hello", "gap", *["event"] * 3]
    assert kinds("/live?kinds=event&since=2026-12-03T05:04:00Z") == ["hello", *["event"] * 3]
    fake.forget(99)
    assert kinds("/live?kinds=event&since=2026-12-03T05:04:00Z") == ["hello", "gap"]
    fake.forget(1)
    assert get(fake, "/live", **{"Last-Event-ID": "x"}).json()["error"]["field"] == "Last-Event-ID"
    boot = fake.boot
    fake.restart()
    assert fake.boot != boot
    fake.boot = "odd"
    fake.restart(wiped=True)
    assert fake.boot == "odd-2"
    assert fake.publish("event", make_event()) == 1


def test_what_a_stream_of_the_unit_is_asked_for() -> None:
    fake = FakeUnit(YARD, stored=0)
    kinds = [k for k, _ in events(fake, "/live?stream=cam-c")]
    assert set(kinds) == {"hello", "stream", "visit", "alignment", "event", "now"}
    fake = FakeUnit(YARD, stored=0)
    about = [d for k, d in events(fake, "/live?place=north-gate&kinds=event,alignment")][1:]
    assert {d["place"] for d in about} == {"north-gate"}
    fake = FakeUnit()
    assert events(fake, "/live?stream=cam-a&kinds=visit,alignment") == [
        ("hello", {"boot": "fake-boot-1", "id": 0, "time": "2026-12-03T05:30:00.000Z", "replayed_from": None})
    ]
    for stream in ("cam-b", "cam-a"):
        fake.publish("event", make_event("crossed", stream=stream, time="2026-12-03T05:32:00.000Z"))
        fake.publish("stream", {"id": stream, "place": "weighbridge"})
    ((_, hello), *seen) = events(fake, "/live?stream=cam-a&since=2026-12-03")
    assert hello["replayed_from"] == "2026-12-03T00:00:00.000Z"
    assert [d["id"] for k, d in seen if k == "stream"] == ["cam-a"]
    assert [d["stream"] for k, d in seen if k == "event"] == ["cam-a"]


def test_a_stream_since_a_moment_still_to_come() -> None:
    fake = FakeUnit()
    fake.publish("event", make_event(id="before"))
    to_do = [lambda: fake.publish("event", make_event(id="after"), time=parse_time("2026-12-05T00:00:00Z"))]
    fake.on_idle = lambda: to_do.pop()() if to_do else None
    seen = events(fake, "/live?kinds=event&since=2026-12-04")
    assert [d["id"] for k, d in seen if k == "event"] == ["after"]
    *_, last = get(fake, "/export").text.splitlines()
    assert json.loads(last)["time"] == "2026-12-05T00:00:00.000Z"


def test_messages_that_come_when_nothing_is_left() -> None:
    fake = FakeUnit()
    to_do: list[Callable[[], Any]] = [
        lambda: fake.publish("now", {"place": "weighbridge", "time": "2026-12-03T05:00:00Z", "objects": []}),
        lambda: fake.publish(
            "alignment", {"place": "weighbridge", "state": "aligned", "streams": [{"stream": "cam-a"}]}
        ),
        lambda: fake.publish("visit", {"visit": {**make_visit(), "cameras": None}}),
        lambda: fake.close_visit(make_visit("b")),
    ]
    fake.on_idle = lambda: to_do.pop(0)() if to_do else None
    assert [k for k, _ in events(fake, "/live?stream=cam-a")] == ["hello", "now", "alignment", "visit"]


def test_live_frames_wait_for_more() -> None:
    fake = yard_unit(frames={"cam-a": frames()[:1]})
    more: list[dict[str, Any]] = frames()[1:3]
    fake.on_idle = lambda: fake.add_frame("cam-a", more.pop(0)) if more else None
    assert [d["g"] for k, d in events(fake, "/streams/cam-a/live") if k == "frame"] == [26342, 26343]
    more[:] = frames()[1:3]
    fake.on_idle = lambda: fake.add_frame("cam-b", more.pop(0)) if more else None
    assert [d["g"] for k, d in events(fake, "/streams/cam-b/live") if k == "frame"] == [26342, 26343]


def test_one_frame() -> None:
    fake = yard_unit(frames={"cam-a": frames()[:3]}, stored_frames=2)
    numbers = [f["g"] for f in frames()[:3]]
    assert [get(fake, f"/streams/cam-a/frames/{g}").json().get("g") for g in numbers] == [*numbers[:2], None]
    assert get(fake, "/streams/cam-a/frames/latest").json()["g"] == numbers[1]
    fake.add_frame("cam-a", {**frames()[0], "g": 5})
    fake.add_frame("cam-a", {**frames()[0], "g": 6})
    assert get(fake, "/streams/cam-a/frames/latest").json()["g"] == 6
    assert [f["g"] for f in get(fake, "/streams/cam-a/frames").json()["items"]] == [*numbers[:2], 5, 6]


def test_frames_as_far_apart_as_asked() -> None:
    times = [f"2026-12-03T05:30:0{n}.000Z" for n in range(6)]
    fake = yard_unit(frames={"cam-a": [{**frames()[0], "g": n, "time": t} for n, t in enumerate(times)]})
    assert [f["g"] for f in get(fake, "/streams/cam-a/frames?every=2").json()["items"]] == [0, 2, 4]


def test_pages_stay_within_the_interval() -> None:
    fake = yard_unit(frames={"cam-a": [{**f, "g": g} for g, f in enumerate(frames()[:30])]})
    times = [f["time"] for f in frames()[:30]]
    for path in ("/events?from=2026-12-03T05:20:00Z&to=2026-12-03T05:40:00Z", f"/streams/cam-a/frames?to={times[20]}"):
        whole, page, n = get(fake, f"{path}&limit=200").json()["items"], get(fake, f"{path}&limit=2").json(), 0
        items = page["items"]
        while page["next"] is not None:
            page, n = get(fake, f"{path}&limit=2&cursor={page['next']}").json(), n + 1
            items += page["items"]
        assert (items, n > 2) == (whole, True)


def test_what_a_reply_is() -> None:
    fake = yard_unit(frames={"cam-a": frames()[:3]})
    with httpx.Client(transport=fake) as client:
        for path, type in (("/live", "text/event-stream"), ("/export", "application/x-ndjson")):
            with client.stream("GET", f"http://fake{BASE}{path}") as reply:
                assert reply.headers["Content-Type"] == type
    for path in (f"/visits/{VISIT}/picture", "/streams/cam-a/picture"):
        assert get(fake, path).headers["Content-Type"] == "image/jpeg"
    limits = {"page": 200, "page_default": 50, "live_s": 3600}
    assert get(fake, "/").json()["limits"] == limits


def test_live_frames() -> None:
    fake = yard_unit(frames={"cam-a": frames()[:3]}, stored_frames=1)
    assert [k for k, _ in events(fake, "/streams/cam-a/live?layers=raw")] == ["stream", "frame", "frame"]
    assert [k for k, _ in events(fake, "/streams/cam-b/live")] == ["stream"]


@pytest.mark.parametrize(("retry_ms", "seconds"), [(None, None), (0, "1"), (1, "1"), (1000, "1"), (1001, "2")])
def test_a_busy_unit_says_when_to_come_back(retry_ms: int | None, seconds: str | None) -> None:
    fake = FakeUnit()
    fake.fail("listVisits", 429, "busy", retry_ms=retry_ms)
    reply = get(fake, "/visits")
    assert (reply.status_code, reply.headers.get("Retry-After")) == (429, seconds)
    assert reply.json()["error"]["retry_ms"] == retry_ms


def test_what_is_there_without_asking_for_more() -> None:
    fake = yard_unit(frames={"cam-a": [{**frames()[0], "g": g} for g in range(60)]})
    assert len(get(fake, "/streams/cam-a/frames").json()["items"]) == 50
    now = get(FakeUnit(), "/places/weighbridge/now").json()
    assert (now["time"], now["vehicles"], now["people"], now["objects"]) == (None, 0, 0, [])
    assert (now["live"], now["age_s"]) == (False, None)
    empty = FakeUnit(['{"schema":"om3-record-1"}'])
    reply = get(empty, "/visits?from=now")
    assert (reply.status_code, reply.json()["error"]["code"]) == (404, "no_data")
    head = json.loads(get(fake, "/export?from=2026-12-03T05:00:00Z&to=2026-12-03T06:00:00Z").text.splitlines()[0])
    assert (head["from"], head["to"]) == ("2026-12-03T05:00:00.000Z", "2026-12-03T06:00:00.000Z")


def test_streams_that_break() -> None:
    fake = FakeUnit()
    fake.break_after(1)
    fake.bye_after(1, reason="shutdown")
    assert [k for k, _ in events(fake, "/live")] == ["hello"]
    assert events(fake, "/live")[-1] == ("bye", {"reason": "shutdown"})
    with pytest.raises(ValueError, match="no operation 'nothing'"):
        fake.fail("nothing")
    with pytest.raises(ValueError, match="no operation 'nothing'"):
        fake.break_after(1, "nothing")


def test_a_unit_that_starts_anew() -> None:
    fake = FakeUnit()
    fake.close_visit(make_visit("weighbridge-V000001"))
    seen: list[str] = []
    steps = iter(range(3))

    def more() -> None:
        step = next(steps, 9)
        if step == 0:
            fake.close_visit(make_visit("weighbridge-V000002", type="car"))
        elif step == 1:
            fake.restart(wiped=True)
            fake.close_visit(make_visit("weighbridge-V000002", type="tractor", rev=2))
            raise httpx.ReadError("the unit is gone")

    fake.on_idle = more
    with pytest.raises(FakeExhausted):
        seen.extend(f"{r.id} {r.type}" for r in yard_of(fake).follow())
    assert seen == ["weighbridge-V000002 car", "weighbridge-V000002 tractor"]


def test_visits_and_events_to_test_with() -> None:
    whole = make_visit(start="2026-12-03T05:00:00Z", end="2026-12-03T05:10:00Z", cameras=["cam-a", "cam-b"])
    assert (whole["arrived"]["time"], whole["arrived"]["stream"]) == (whole["start"], "cam-a")
    assert (whole["left"]["time"], whole["left"]["stream"]) == (whole["end"], "cam-b")
    assert (whole["duration_s"], whole["arrived"]["seen"], whole["left"]["seen"]) == (600.0, True, True)
    assert make_visit(end=None)["left"] is None
    open_visit = make_visit(end=None, cameras=(), type=None)
    assert (open_visit["state"], open_visit["label"], open_visit["duration_s"]) == ("open", "Vehicle", 0.0)
    assert [d["code"] for d in open_visit["doubts"]] == ["still_here"]
    person = make_visit(kind="person")
    assert (person["type"], person["label"]) == ("human", "Person")
    assert make_visit(kind="person", type=None)["type"] is None
    assert make_visit(kind="person", type="car")["type"] == "car"
    odd = make_visit(start="soon", doubts=["gap", "odd"], type="odd")
    assert (odd["duration_s"], odd["complete"], odd["doubts"][1]) == (None, False, {"code": "odd", "text": "odd"})
    assert make_event(visit=None)["id"] == "weighbridge-stopped-2026-12-03T05:32:00.000Z"
    assert make_event(id="e", zone="scale")["zone"] == "scale"


async def test_the_fake_with_an_asyncio_client() -> None:
    fake = FakeUnit(chunk=3)
    fake.close_visit(make_visit())
    fake.disconnect("listVisits")
    async with client_of(fake) as unit:
        assert [v.id async for v in unit.visits()] == ["weighbridge-V000001"]
        fake.reply("getRoot", httpx.Response(200, json={"api": "other"}))
        assert (await unit.api.get_root()).api == "other"
        with pytest.raises(OutdoorsError):
            await unit.api.get_frame("cam-a", 5)
    assert len(fake.time.slept) == 1
