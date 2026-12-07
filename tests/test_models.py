"""Reading leniently: wrong types read as missing, unknown fields are kept, and only what an object cannot do without
is required."""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable
from datetime import datetime
from typing import Any

import pytest

from pdigger_outdoors_sdk import (
    Alignment,
    Counts,
    Event,
    Frame,
    Health,
    Now,
    OutdoorsError,
    Page,
    Path,
    Place,
    Root,
    Stream,
    TrailerLoad,
    Visit,
    VisitMessage,
)
from pdigger_outdoors_sdk import models as all_models
from pdigger_outdoors_sdk._calls import Reply
from pdigger_outdoors_sdk._json import loads, read_int, read_num
from pdigger_outdoors_sdk.messages import read_message
from pdigger_outdoors_sdk.models import FrameObject, Load, Model, Person, YardObject
from pdigger_outdoors_sdk.times import iso, parse_time
from tests.goldens import CALLS
from tests.support import FIXTURES, load

T = "2026-12-03T05:31:20.250Z"
NEEDED: list[tuple[Callable[[Any], Any], dict[str, Any]]] = [
    (Stream.read, {"id": "s"}),
    (Place.read, {"id": "p"}),
    (YardObject.read, {"id": "o"}),
    (Now.read, {"place": "p"}),
    (Visit.read, {"id": "v", "state": "open", "start": T}),
    (Event.read, {"time": T, "kind": "moving"}),
    (Path.read, {"visit": "v"}),
    (Alignment.read, {"place": "p", "state": "single"}),
    (Frame.read, {"stream": "s", "g": 5, "time": T}),
    (Counts.read, {}),
    (Root.read, {}),
    (Health.read, {}),
    (TrailerLoad.read, {"position": "front"}),
]


@pytest.mark.parametrize(("read", "least"), NEEDED)
def test_what_is_needed(read: Callable[[Any], Any], least: dict[str, Any]) -> None:
    full = {**least, "future": {"x": [1]}}
    model = read(full)
    assert model.raw is full
    copied = model.to_dict()
    assert copied == full
    copied["future"]["x"].append(2)
    assert full["future"] == {"x": [1]}
    for key in least:
        wrongs: tuple[Any, ...] = (None, [], {}, True)
        for wrong in wrongs:
            with pytest.raises(OutdoorsError) as e:
                read({**least, key: wrong})
            assert e.value.code == "decode"
    with pytest.raises(OutdoorsError):
        read([])


def test_wrong_types_read_as_missing() -> None:
    v = Visit.read(
        {
            "id": "v",
            "state": "closed",
            "start": T,
            "end": 5,
            "duration_s": "long",
            "type": 7,
            "trailers": 1.5,
            "load": "full",
            "stops": {"a": 1},
            "zones": [5, {"zone": "z"}, {"zone": "z", "start": T, "end": "x"}],
            "cameras": [{"stream": "a", "tracks": ["v1", 5]}, {}],
            "doubts": [{"code": "gap"}, {"text": "x"}],
            "complete": "yes",
            "picture": 1,
            "rev": True,
            "colors": {"cab": 5, "body": "red"},
            "model": {"name": "m"},
        }
    )
    assert (v.end, v.duration_s, v.type, v.trailers, v.load, v.stops, v.rev, v.picture) == (
        *(None, None, None, None, None, ()),
        *(None, False),
    )
    assert [(z.zone, z.end) for z in v.zones] == [("z", None)]
    assert [(c.stream, c.tracks) for c in v.cameras] == [("a", ("v1",))]
    assert ([d.code for d in v.doubts], v.complete) == (["gap"], False)
    assert v.colors is not None
    assert (v.colors.cab, v.colors.body, v.model) == (None, "red", "m")


def test_what_follows_from_the_rest() -> None:
    v = Visit.read({"id": "v", "state": "closed", "start": T, "end": "2026-12-03T05:31:30.750Z"})
    assert (v.duration_s, v.complete) == (10.5, True)
    assert Visit.read({"id": "v", "state": "closed", "start": T, "duration_s": -5}).duration_s == 0
    now = Now.read({"place": "p", "objects": [{"id": "a", "kind": "vehicle"}, {"id": "b", "kind": "person"}]})
    assert (now.vehicles, now.people) == (1, 1)
    assert Now.read({**now.raw, "vehicles": 4, "people": 0}).vehicles == 4
    assert Person.read({"hi_vis": 0.5, "hard_hat": 0.49}) == Person(hi_vis=True, hard_hat=False)
    assert Person.read({"hi_vis": True, "hard_hat": "yes"}) == Person(hi_vis=True)


def test_each_trailer_of_a_rig() -> None:
    rigs = [Visit.read(v) for v in load("api/visits-pieces.json")["items"]]
    rows = [[(t.position, t.state, t.band, t.text) for t in v.load.per_trailer] for v in rigs if v.load is not None]
    assert rows == [
        [("front", "empty", (0, 10), "empty"), ("rear", "empty", (0, 10), "empty")],
        [
            ("front", "loaded", (50, 75), "loaded, about 50-75 % full"),
            ("rear", "hidden", None, "load not visible from here"),
        ],
        [("front", "covered", None, "covered"), ("rear", None, None, "load not established")],
    ]
    assert [v.complete for v in rigs] == [True, False, True]
    second = rigs[1].load
    assert second is not None
    assert second.to_dict()["per_trailer"][1]["position"] == "rear"
    assert second.per_trailer[0].to_dict() == load("api/visits-pieces.json")["items"][1]["load"]["per_trailer"][0]
    for odd in (None, "two", {"position": "front"}, [5, {"state": "loaded"}]):
        assert Visit.read({"id": "v", "state": "closed", "start": T, "load": {"per_trailer": odd}}).load == Load()
    older = Visit.read(load("api/visit.json"))
    assert older.load is not None
    assert older.load.per_trailer == ()


def test_objects_and_frames() -> None:
    o = YardObject.read(
        {
            "id": "o",
            "position": {"x": 1, "y": "far"},
            "size_m": [1, 2],
            "tracks": {"a": "v1", "b": 5},
            "boxes": {"a": [0, 0, 1, 1], "b": [0, 0, 1], "c": [0, 0, 1, "x"]},
        }
    )
    assert (o.x, o.y, o.size_m, o.tracks, o.boxes) == (1, None, None, {"a": "v1"}, {"a": (0, 0, 1, 1)})
    assert o.position is None
    for read in (YardObject.read, FrameObject.read):
        assert read({"id": "o", "position": {"x": 11.5, "y": 0}}).position == (11.5, 0.0)
        assert read({"id": "o", "position": None}).position is None
    f = Frame.read({"stream": "s", "g": 5.0, "time": T, "objects": [{"id": "x", "box": [0, 0, 1, 1]}, 5], "raw": 5})
    assert (f.g, f.run, f.packet, f.objects[0].box) == (5, 0, None, (0, 0, 1, 1))


def test_points_of_zones() -> None:
    zones = [{"id": "z", "polygon": [[0, 1], [2], "x", [3, 4.5]]}]
    assert Place.read({"id": "p", "zones": zones}).zones[0].polygon == ((0, 1), (3, 4.5))


def test_pages() -> None:
    page = Page.read_items({"items": [{"id": "a"}, {}, 5], "next": "n", "from": T}, Stream.read)
    assert ([s.id for s in page.items], page.next, page.start is None, page.end) == (["a"], "n", False, None)
    wrongs: tuple[Any, ...] = ({"items": {}}, {}, [])
    for wrong in wrongs:
        with pytest.raises(OutdoorsError):
            Page.read_items(wrong, Stream.read)


@pytest.mark.parametrize(
    ("v", "number", "whole"),
    [
        *((5, 5.0, 5), (5.0, 5.0, 5), (5.5, 5.5, None), (True, None, None), ("5", None, None), (None, None, None)),
        *((2**53 + 1, None, None), (1e13, None, 10**13), (float("nan"), None, None), (1e300, None, None)),
        *((2**53 - 1, None, 2**53 - 1), (1 - 2**53, None, 1 - 2**53), (2**53, None, None), (-(2**53), None, None)),
        *((float(2**53), None, None), (10**400, None, None), (-1e12, -1e12, -(10**12))),
    ],
)
def test_numbers(v: Any, number: float | None, whole: int | None) -> None:
    assert read_num(v) == number
    assert read_int(v) == whole


def test_json_only() -> None:
    assert loads('{"a": 1}') == {"a": 1}
    assert loads(r'["\ud83d\ude00", "\\ud800"]') == ["\U0001f600", "\\ud800"]
    half = r'{"\ud800": ["a\uDFFF", {"b": "\udbff\ud800", "c": 1}]}'
    assert loads(half) == {"\ufffd": ["a\ufffd", {"b": "\ufffd\ufffd", "c": 1}]}
    nested = "[" * 100 + r'"\ud800"' + "]" * 100
    assert json.dumps(loads(nested)) == nested.replace("ud800", "ufffd")
    assert loads('"a\ud800b"') == "a\ufffdb"  # (a text handed to the SDK may hold the half itself)
    assert loads('{"\udc00": 1}') == {"\ufffd": 1}
    assert loads('"\U0001f600"') == "\U0001f600"
    for text in ("NaN", "[Infinity]", "{", "[" * 100_000, "[" * 101 + "]" * 101):
        with pytest.raises(ValueError, match=r"."):
            loads(text)


def test_messages() -> None:
    visit = {"id": "v", "state": "closed", "start": T, "end": T}
    message = read_message("visit", {"change": "closed", "visit": visit}, id=5)
    assert isinstance(message, VisitMessage)
    assert (message.id, message.change, message.visit.id) == (5, "closed", "v")
    assert message.describe() == "visit closed: object v, 2026-12-03 05:31:20Z to 05:31:20Z (0 s), complete"
    assert read_message("visit", {"visit": visit}).describe().startswith("visit closed: ")
    line = json.loads(json.dumps(message.to_dict()))
    assert line == {"id": 5, "time": None, "kind": "visit", "data": {"change": "closed", "visit": visit}}
    for kind, data in (("visit", {}), ("visit", {"visit": 5}), ("event", {}), ("stream", {}), ("odd", 5)):
        with pytest.raises(OutdoorsError):
            read_message(kind, data)


@pytest.mark.parametrize(
    ("kind", "data", "id", "time"),
    [
        ("visit", {"change": "opened", "visit": {"id": "v", "state": "open", "start": T}}, 7, T),
        ("event", {"time": T, "kind": "moving"}, 7, T),
        ("alignment", {"place": "p", "state": "single"}, 7, T),
        ("stream", {"id": "s"}, 7, T),
        ("now", {"place": "p"}, None, T),
        ("gap", {"missed": 3}, None, T),
        ("hello", {"boot": "b", "id": 5, "time": T}, None, None),
        ("bye", {"reason": "slow"}, None, None),
        ("weather", {"rain": True}, 7, T),
    ],
)
def test_a_message_keeps_what_came(kind: str, data: dict[str, Any], id: int | None, time: str | None) -> None:
    message = read_message(kind, data, id=7, time=parse_time(T))
    assert message.to_dict() == {"id": id, "time": time, "kind": kind, "data": data}


# ---- every field -----------------------------------------------------------------------------------------------------
ELSEWHERE = {
    **{(c, f): (k,) for c in ("Stream", "Place", "Counts", "Page") for f, k in (("start", "from"), ("end", "to"))},
    **{(c, f): ("position", f) for c in ("YardObject", "FrameObject") for f in ("x", "y")},
    **{("Event", f): ("data", f) for f in ("seen", "duration_s", "direction", "type", "load", "load_change", "cargo")},
    **{("Event", f): ("data", f) for f in ("state", "reason")},
    ("AlignmentStream", "disagreement"): ("disagreement_m",),
    ("Frame", "packet"): ("raw",),
    ("Root", "unit_id"): ("unit", "id"),
    ("Root", "unit_name"): ("unit", "name"),
}
"""Where the unit's JSON has the fields it does not have under their own name."""


def what_was_sent(model: Model, field: str) -> Any:
    value: Any = model.raw
    for key in ELSEWHERE.get((type(model).__name__, field), (field,)):
        value = (value or {}).get(key)
    if type(model).__name__ == "Event" and field == "duration_s" and model.raw["kind"] == "moving":
        return model.raw.get("data", {}).get("stopped_s")
    return value


def says(value: Any, sent: Any, seen: set[str]) -> bool:
    """Whether a value that was read is what the unit sent."""
    if sent is None:
        return not value
    if isinstance(value, Model):
        check_fields(value, seen)
        return bool(value.raw == sent)
    if isinstance(value, datetime):
        return bool(iso(value) == sent)
    if isinstance(value, tuple):
        return len(value) == len(sent) and all(says(v, s, seen) for v, s in zip(value, sent, strict=True))
    if isinstance(value, dict):
        return value.keys() == sent.keys() and all(says(v, sent[k], seen) for k, v in value.items())
    if isinstance(sent, dict):
        return bool(value == sent["name"])  # the model is an object or a name
    return bool(value == sent)


def check_fields(model: Model, seen: set[str]) -> None:
    for f in dataclasses.fields(model):
        if f.name not in ("raw", "names"):
            value, sent = getattr(model, f.name), what_was_sent(model, f.name)
            name = f"{type(model).__name__}.{f.name}"
            assert says(value, str(sent) if name == "Event.id" else sent, seen), f"{name}: {value!r} is not {sent!r}"
            if value:
                seen.add(name)


def test_every_field_says_what_the_unit_sent() -> None:
    load_, cargo = {"state": "full"}, {"kind": "trays", "count": 2}
    person = {"hi_vis": True, "hard_hat": True, "posture": "standing"}
    visit = {"id": "v", "state": "open", "start": T, "notes": [{"code": "identity"}], "person": person}
    data = {"stopped_s": 5.5, "load": load_, "load_change": "filled", "cargo": cargo, "state": "weak", "reason": "few"}
    event = {"id": 5, "time": T, "kind": "moving", "data": data}
    streams = [{"stream": "s", "reason": "nothing shared"}]
    seen: set[str] = set()
    for model in (
        Visit.read(visit),
        Event.read(event),
        Event.read({**event, "kind": "stopped", "data": {"duration_s": 2.5}}),
        YardObject.read({"id": "o", "speed_mps": 1.5}),
        Alignment.read({"place": "p", "state": "partial", "streams": streams}),
    ):
        check_fields(model, seen)
    for reply in load("api/INDEX.json")["replies"]:
        good = reply["status"] == 200 and not reply["name"].startswith("error")
        if good and reply["operation"] in CALLS and reply["name"] != "visits-odd":
            content = (FIXTURES / "api" / reply["file"]).read_bytes()
            call = CALLS[reply["operation"]](reply["path"].removeprefix("/api/v3/").strip("/").split("/"))
            read = call.read(Reply(200, reply["reply_headers"], content))
            for model in read if isinstance(read, tuple) else (read,):
                if isinstance(model, Model):
                    check_fields(model, seen)
    fields = {
        f"{name}.{f.name}"
        for name, c in vars(all_models).items()
        if isinstance(c, type) and issubclass(c, Model)
        for f in dataclasses.fields(c)
        if f.name not in ("raw", "names")
    }
    assert sorted(fields - seen) == []
