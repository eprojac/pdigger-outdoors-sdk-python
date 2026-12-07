"""Advanced mode on a fake unit."""

from __future__ import annotations

import asyncio
import inspect
import json
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from decimal import Decimal
from fractions import Fraction
from functools import partial
from pathlib import Path
from typing import Any

import httpx
import pytest

from pdigger_outdoors_sdk import (
    AlignmentMessage,
    AsyncStream,
    ByeMessage,
    EventMessage,
    GapMessage,
    HelloMessage,
    Message,
    NowMessage,
    OtherMessage,
    OutdoorsClient,
    OutdoorsError,
    StreamMessage,
    Visit,
    VisitMessage,
    _live,
)
from pdigger_outdoors_sdk._flow import Policy
from pdigger_outdoors_sdk._live import Cursor
from pdigger_outdoors_sdk._save import Writer
from pdigger_outdoors_sdk.api import Api
from pdigger_outdoors_sdk.messages import read_message
from pdigger_outdoors_sdk.streams import Streams
from pdigger_outdoors_sdk.testing import OPERATIONS, FakeExhausted, FakeUnit, make_event, make_visit, use_fake
from tests.support import VISIT, YARD, Float64, client_of, frames, yard_unit


async def everything(stream: AsyncStream[Any]) -> list[Any]:
    """All a stream of a fake unit gives until the fake has nothing left."""
    out = []
    try:
        async for item in stream:
            out.append(item)
    except FakeExhausted:
        return out
    raise AssertionError("the stream ended")


async def test_every_operation() -> None:
    fake = yard_unit(frames={"cam-a": frames()}, stored_frames=20)
    async with client_of(fake) as unit:
        api = unit.api
        assert (await api.get_root()).boot == fake.boot
        assert len((await api.get_open_api())["paths"]) == 22
        assert (await api.get_health()).status == "ok"
        metrics = await api.get_metrics()
        assert metrics.items[0].name == "outdoors_visits"
        assert len(await api.list_streams(place="weighbridge", kind="camera")) == 3
        assert (await api.get_stream("cam-a")).name == "Gatehouse"
        page = await api.list_stream_frames("cam-a", from_="2026-12-03T06:57:00Z", to="now", limit=5, every=0.5)
        assert [f.g for f in page.items] == [26341, 26344, 26347, 26350, 26353]
        page = await api.list_stream_frames(
            "cam-a", from_="2026-12-03T06:57:00Z", to="now", every=0.5, cursor=page.next
        )
        assert [f.g for f in page.items] == [26356, 26359]
        assert page.next is None
        assert (await api.get_frame("cam-a")).g == 26360
        assert (await api.get_frame("cam-a", 26350, layers=["clean", "raw"])).packet is not None
        assert [f.g for f in await api.stream_frames("cam-a", layers=("clean",), max_s=60).take(2)] == [26361, 26362]
        assert (await api.get_stream_picture("cam-a", at="now")).time is not None
        assert len(await api.list_places()) == 3
        assert (await api.get_place("weighbridge")).units == "m"
        assert (await api.get_now("weighbridge", at="2026-12-03T05:33:00Z", kind="vehicle")).vehicles == 1
        assert (await api.get_alignment("weighbridge")).reference == "cam-a"
        visits = await api.list_visits(
            place="weighbridge",
            stream="cam-a",
            kind="vehicle",
            type="semi_trailer",
            load="loaded",
            state="closed",
            zone="scale",
            complete=True,
            min_s=1,
            from_="2026-12-03",
            to="2026-12-03",
            order="desc",
            limit=1,
        )
        assert visits.items[0].id == "weighbridge-V000018"
        assert visits.next is not None
        assert (await api.get_visit(VISIT)).id == VISIT
        assert len((await api.get_visit_path(VISIT, step=1)).points) == 2
        assert (await api.get_visit_picture(VISIT, when="best")).jpeg
        events = await api.list_events(
            place="weighbridge",
            stream="cam-b",
            visit=VISIT,
            kind="left",
            from_="2026-12-03",
            to="now",
            order="asc",
            limit=9,
        )
        assert [e.id for e in events.items] == [f"{VISIT}-e11"]
        assert (await api.get_counts(place="weighbridge", kind="vehicle", from_="-3d", to="now", bucket="day")).buckets
        some = await api.get_counts(zone="scale", min_s=100)
        assert 0 < some.total.arrived < (await api.get_counts(zone="scale")).total.arrived
        assert (await api.get_counts()).total.arrived > some.total.arrived
        hello = (await api.live(place="weighbridge", kinds=["visit"], since="-1h", max_s=60).take(1))[0]
        assert isinstance(hello, HelloMessage)
        more = await api.live(stream="cam-a", kinds=["visit"], last_event_id=50).take(3)
        assert [m.kind for m in more] == ["hello", "visit", "visit"]
        assert min(m.id or 0 for m in more[1:]) > 50
        lines = await api.export_log(place="weighbridge", from_="2026-12-03", to="now", kinds=["event"]).take(2)
        assert json.loads(lines[0])["schema"] == "om3-record-1"
        assert {r.operation for r in fake.requests} == set(OPERATIONS)


WHEN = {"from_": "-1h", "to": "2026-12-03"}
SENT_WHEN = {"from": "-1h", "to": "2026-12-03"}
SEEN = {"kind": "vehicle", "zone": "z 1", "min_s": 2.5}
PAGED = {"order": "desc", "limit": 7, "cursor": "a+b="}
SENDS: dict[str, tuple[dict[str, Any], str, dict[str, str]]] = {
    "get_root": ({}, "/", {}),
    "get_open_api": ({}, "/openapi.json", {}),
    "get_health": ({}, "/health", {}),
    "get_metrics": ({}, "/metrics", {}),
    "list_streams": ({"place": "p", "kind": "camera"}, "/streams", {"place": "p", "kind": "camera"}),
    "get_stream": ({"stream": "a/b c"}, "/streams/a%2Fb%20c", {}),
    "list_stream_frames": (
        {"stream": "a/b", **WHEN, "limit": 7, "cursor": "a+b=", "layers": ["clean", "raw"], "every": 0.4},
        "/streams/a%2Fb/frames",
        {**SENT_WHEN, "limit": "7", "cursor": "a+b=", "layers": "clean,raw", "every": "0.4"},
    ),
    "get_frame": ({"stream": "a/b", "g": 5, "layers": ("raw",)}, "/streams/a%2Fb/frames/5", {"layers": "raw"}),
    "stream_frames": (
        {"stream": "a/b", "layers": ["raw"], "max_s": 60},
        "/streams/a%2Fb/live",
        {"layers": "raw", "max_s": "60"},
    ),
    "get_stream_picture": ({"stream": "a/b", "at": "now"}, "/streams/a%2Fb/picture", {"at": "now"}),
    "list_places": ({}, "/places", {}),
    "get_place": ({"place": "a/b"}, "/places/a%2Fb", {}),
    "get_now": (
        {"place": "a/b", "at": "-5m", "kind": "person"},
        "/places/a%2Fb/now",
        {"at": "-5m", "kind": "person"},
    ),
    "get_alignment": ({"place": "a/b"}, "/places/a%2Fb/alignment", {}),
    "list_visits": (
        {
            "place": "p",
            "stream": "s",
            "type": "car",
            "load": "none",
            "state": "open",
            "complete": False,
            **SEEN,
            **WHEN,
            **PAGED,
        },
        "/visits",
        {
            "place": "p",
            "stream": "s",
            "type": "car",
            "load": "none",
            "state": "open",
            "complete": "false",
            "kind": "vehicle",
            "zone": "z 1",
            "min_s": "2.5",
            **SENT_WHEN,
            "order": "desc",
            "limit": "7",
            "cursor": "a+b=",
        },
    ),
    "get_visit": ({"visit": "a/b"}, "/visits/a%2Fb", {}),
    "get_visit_path": ({"visit": "a/b", "step": 2.0}, "/visits/a%2Fb/path", {"step": "2"}),
    "get_visit_picture": ({"visit": "a/b", "when": "left"}, "/visits/a%2Fb/picture", {"when": "left"}),
    "list_events": (
        {"place": "p", "stream": "s", "visit": "v", "kind": "left", **WHEN, **PAGED},
        "/events",
        {
            "place": "p",
            "stream": "s",
            "visit": "v",
            "kind": "left",
            **SENT_WHEN,
            "order": "desc",
            "limit": "7",
            "cursor": "a+b=",
        },
    ),
    "get_counts": (
        {"place": "p", **SEEN, **WHEN, "bucket": "day"},
        "/counts",
        {"place": "p", "kind": "vehicle", "zone": "z 1", "min_s": "2.5", **SENT_WHEN, "bucket": "day"},
    ),
    "live": (
        {"place": "p", "stream": "s", "kinds": ["visit", "now"], "since": "-1h", "max_s": 60, "last_event_id": 5},
        "/live",
        {"place": "p", "stream": "s", "kinds": "visit,now", "since": "-1h", "max_s": "60"},
    ),
    "export_log": (
        {"place": "p", **WHEN, "kinds": ("event",)},
        "/export",
        {"place": "p", **SENT_WHEN, "kinds": "event"},
    ),
}


def test_the_operations_are_all_here() -> None:
    assert set(SENDS) == {name for name in vars(Api) if not name.startswith("_")}


@pytest.mark.parametrize("name", SENDS)
async def test_an_operation_sends_all_it_is_given(name: str) -> None:
    args, path, query = SENDS[name]
    sent = []

    def refuse(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(404, json={"error": {"code": "not_found"}})

    async with OutdoorsClient("http://unit/prefix", transport=httpx.MockTransport(refuse)) as unit:
        method = getattr(unit.api, name)
        assert set(inspect.signature(method).parameters) == set(args)
        asked = method(**args)
        with pytest.raises(OutdoorsError, match="not_found"):
            await (asked.take(1) if isinstance(asked, AsyncStream) else asked)
    (request,) = sent
    assert request.method == "GET"
    assert request.url.raw_path.decode().partition("?")[0] == f"/prefix/api/v3{path}"
    assert sorted(request.url.params.multi_items()) == sorted(query.items())
    assert request.headers.get("Last-Event-ID") == ("5" if name == "live" else None)


SPAN = {"since": "-1h", "until": "2026-12-03"}
WHERE = {"place": "p", "stream": "s"}
HISTORY = {"order": "desc", "limit": "200"}
PASSES: dict[str, tuple[dict[str, Any], str, dict[str, str]]] = {
    "live": (
        {**WHERE, "kinds": ["now", "visit"], "since": "-1h"},
        "/live",
        {**WHERE, "kinds": "now,visit", "since": "-1h"},
    ),
    "follow": (
        {**WHERE, "kind": "person", "zone": "z", "since": "-1h"},
        "/visits",
        {**WHERE, "kind": "person", "state": "closed", "zone": "z", "from": "-1h", "order": "asc", "limit": "200"},
    ),
    "watch": ({**WHERE, "kind": "person"}, "/live", {"place": "p", "kinds": "now"}),
    "wait_for": (
        {"what": "left", **WHERE, "kinds": ["event", "visit"], "since": "-1h", "timeout": None},
        "/live",
        {**WHERE, "kinds": "event,visit", "since": "-1h"},
    ),
    "visits": (
        {
            **WHERE,
            "type": "car",
            "load": "none",
            "state": "open",
            "complete": False,
            "order": "desc",
            **SEEN,
            **SPAN,
            "limit": None,
        },
        "/visits",
        {
            **WHERE,
            "type": "car",
            "load": "none",
            "state": "open",
            "complete": "false",
            "kind": "vehicle",
            "zone": "z 1",
            "min_s": "2.5",
            **SENT_WHEN,
            **HISTORY,
        },
    ),
    "events": (
        {**WHERE, "visit": "v", "kind": "left", **SPAN, "order": "desc", "limit": 300},
        "/events",
        {**WHERE, "visit": "v", "kind": "left", **SENT_WHEN, **HISTORY},
    ),
    "path": ({"visit": "v", "step": 0.5}, "/visits/v/path", {"step": "0.5"}),
    "export": (
        {"place": "p", **SPAN, "kinds": ["event", "visit"]},
        "/export",
        {"place": "p", **SENT_WHEN, "kinds": "event,visit"},
    ),
    "save": (
        {"path": "x.ndjson", "place": "p", **SPAN, "kinds": ["event"]},
        "/export",
        {"place": "p", **SENT_WHEN, "kinds": "event"},
    ),
    "streams.list": ({"place": "p", "kind": "camera"}, "/streams", {"place": "p", "kind": "camera"}),
    "streams.frames": (
        {"stream": "s", "since": "-1h", "layers": ["raw"], "every": 0.5},
        "/streams/s/frames",
        {"from": "-1h", "layers": "raw", "every": "0.5", "limit": "200"},
    ),
    "streams.history": (
        {"stream": "s", **SPAN, "layers": ["raw"], "every": 0.5, "limit": 7},
        "/streams/s/frames",
        {**SENT_WHEN, "layers": "raw", "every": "0.5", "limit": "7"},
    ),
    "streams.packets": (
        {"stream": "s", "since": "-1h"},
        "/streams/s/frames",
        {"from": "-1h", "layers": "clean,raw", "limit": "200"},
    ),
    "streams.picture": ({"stream": "s", "at": "-5m"}, "/streams/s/picture", {"at": "-5m"}),
}
ELSEWHERE = {"last_id", "resume", "max_reconnects"}


def test_the_calls_are_all_here() -> None:
    calls = {name for name in vars(OutdoorsClient) if not name.startswith("_")} - {"aclose", "io", "names", "record"}
    streams = {f"streams.{name}" for name in vars(Streams) if not name.startswith("_")}
    assert set(PASSES) == calls | streams


@pytest.mark.parametrize("name", PASSES)
async def test_a_call_passes_on_all_it_is_given(name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    args, path, query = PASSES[name]
    sent = []

    def refuse(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        if request.url.path in ("/api/v3/places", "/api/v3/streams") and not request.url.query:
            return httpx.Response(200, json={"items": []})
        if request.url.path == "/api/v3/live" and name == "follow":
            assert dict(request.url.params) == {**WHERE, "kinds": "visit"}
            hello = 'event: hello\ndata: {"id": 1, "time": "2026-12-03T05:00:00Z"}\n\n'
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=hello)
        return httpx.Response(404, json={"error": {"code": "x"}})

    async with OutdoorsClient("http://unit", transport=httpx.MockTransport(refuse)) as unit:
        method = getattr(unit.streams if "." in name else unit, name.rpartition(".")[2])
        assert set(inspect.signature(method).parameters) - ELSEWHERE == set(args)
        asked = method(**args)
        with pytest.raises(OutdoorsError, match="HTTP 404 x"):
            await (asked.take(1) if isinstance(asked, AsyncStream) else asked)
    request = sent[-1]
    assert request.url.path == f"/api/v3{path}"
    assert sorted(request.url.params.multi_items()) == sorted(query.items())


async def test_a_recording_is_of_what_was_asked_for(tmp_path: Path) -> None:
    fake = FakeUnit()
    async with client_of(fake) as unit:
        args: dict[str, Any] = {"place": "weighbridge", "stream": "cam-a", "kinds": ["visit", "now"], "since": "-1h"}
        assert set(inspect.signature(unit.record).parameters) - {"path", "seconds", "messages"} == set(args)
        fake.close_visit(make_visit())
        await unit.record(tmp_path / "x.ndjson", messages=1, **args)
    sent = next(r for r in fake.requests if r.operation == "live")
    assert sent.params == {"place": "weighbridge", "stream": "cam-a", "kinds": "visit,now", "since": "-1h"}


async def test_a_client_is_closed_after_its_block() -> None:
    async with client_of(yard_unit()) as unit:
        await unit.api.get_root()
    with pytest.raises(OutdoorsError, match="closed"):
        await unit.api.get_root()


async def test_errors_of_operations() -> None:
    async with client_of(yard_unit()) as unit:
        with pytest.raises(OutdoorsError) as e:
            await unit.api.get_visit("nothing")
        assert (e.value.code, e.value.status) == ("not_found", 404)
        with pytest.raises(OutdoorsError) as e:
            await unit.api.list_events(from_=True)
        assert (e.value.code, e.value.field) == ("invalid_param", "from")


async def test_a_time_that_is_none_is_named_like_its_argument_and_nothing_is_sent(tmp_path: Path) -> None:
    fake = yard_unit()
    async with client_of(fake) as unit:
        asked: list[tuple[str, Callable[..., Any]]] = [
            ("since until", unit.visits),
            ("since until", unit.events),
            ("since until", unit.export),
            ("since until", partial(unit.streams.history, "cam-a")),
            ("since until", partial(unit.save, tmp_path / "a.ndjson")),
            ("since", unit.live),
            ("since", unit.follow),
            ("since", partial(unit.record, tmp_path / "a.ndjson")),
            ("since", partial(unit.streams.frames, "cam-a")),
            ("since", partial(unit.streams.packets, "cam-a")),
            ("since", partial(unit.wait_for, "visit")),
        ]

        async def call(ask: Callable[..., Any], name: str) -> None:
            started = ask(**{name: float("nan")})
            if isinstance(started, Awaitable):
                await started

        for names, ask in asked:
            for name in names.split():
                with pytest.raises(OutdoorsError) as e:
                    await call(ask, name)
                assert (e.value.code, e.value.field) == ("invalid_param", name)
    assert fake.requests == []


async def test_a_closed_client_says_so() -> None:
    unit = client_of(yard_unit())
    await unit.aclose()
    with pytest.raises(OutdoorsError) as e:
        await unit.api.get_root()
    assert (e.value.code, e.value.message) == ("stream_closed", "getRoot: the client is closed")


async def test_names_are_read_once() -> None:
    fake = yard_unit()
    async with client_of(fake) as unit:
        fake.fail("listPlaces", 404, "not_found")
        assert not (await unit.names()).zones
        assert (await unit.names()).zone("weighbridge", "scale") == "Scale"
        assert (await unit.names()).gate("weighbridge", "barrier") == "Barrier"
        assert sum(r.operation == "listPlaces" for r in fake.requests) == 2


async def test_live() -> None:
    fake = FakeUnit(YARD, stored=15)
    async with client_of(fake) as unit:
        messages = await everything(unit.live(place="weighbridge"))
    assert {type(m) for m in messages} == {VisitMessage, EventMessage, NowMessage, AlignmentMessage, StreamMessage}
    ids = [m.id for m in messages if m.id is not None]
    assert ids == sorted(set(ids))
    assert min(ids) > 15
    event = next(m for m in messages if isinstance(m, EventMessage))
    assert event.event.names.zone("weighbridge", "scale") == "Scale"


async def test_live_survives_everything() -> None:
    fake = FakeUnit(YARD, stored=30, chunk=7)
    fake.break_after(4)
    fake.bye_after(5)
    fake.inject("event: odd_kind\ndata: {}\n\nevent: visit\nid: 9999\ndata: {}\n\n: hb\n\n", after=3)
    async with client_of(fake) as unit:
        messages = await everything(unit.live(since="2026-12-03T05:00:00Z"))
    ids = [m.id for m in messages if m.id is not None]
    assert ids == sorted(set(ids))
    logged = [id for id, _, kind, _ in fake._log if id >= ids[0]]
    assert ids == logged
    assert sum(isinstance(m, OtherMessage) for m in messages) == 1
    assert not any(isinstance(m, (HelloMessage, ByeMessage)) for m in messages)
    assert len(fake.time.slept) == 2
    assert any(isinstance(m, NowMessage) for m in messages)


async def test_messages_of_streams() -> None:
    async with client_of(FakeUnit(YARD, stored=0)) as unit:
        messages = await unit.live(kinds=["stream"]).take(1)
    assert isinstance(messages[0], StreamMessage)
    assert messages[0].stream.id == "cam-c"


async def test_a_log_that_forgot() -> None:
    fake = FakeUnit(YARD, stored=40)
    fake.forget(20)
    async with client_of(fake) as unit:
        messages = await everything(unit.live(last_id=5, kinds=["visit", "event"]))
    assert isinstance(messages[0], GapMessage)
    assert messages[0].missed == 15
    assert messages[0].describe() == "15 messages missed"


async def test_live_without_resuming_ends() -> None:
    fake = FakeUnit(YARD, stored=40)
    fake.bye_after(3)
    async with client_of(fake) as unit:
        assert len([m async for m in unit.live(resume=False)]) == 2
        fake.break_after(1)
        with pytest.raises(OutdoorsError) as e:
            await unit.live(resume=False).take(1)
        assert e.value.code == "transport"
        fake.fail("live", 403, "forbidden")
        with pytest.raises(OutdoorsError) as e:
            await unit.live().take(1)
        assert e.value.code == "forbidden"


async def test_giving_up() -> None:
    fake = FakeUnit()
    fake.break_after(1, times=9)
    async with client_of(fake) as unit:
        with pytest.raises(OutdoorsError) as e:
            await unit.live(max_reconnects=2).take(1)
        assert e.value.code == "stream_closed"
        assert e.value.message == "gave up after 2 reconnects: transport: ReadError: the connection broke"
    fake = FakeUnit()
    fake.bye_after(1, times=9)
    async with client_of(fake) as unit:
        with pytest.raises(OutdoorsError) as e:
            await unit.live(max_reconnects=0).take(1)
        assert e.value.message == "gave up after 0 reconnects: the unit ends every connection at once"


async def test_a_stream_is_closed_when_left() -> None:
    fake = FakeUnit(YARD, stored=40)
    async with client_of(fake) as unit:
        async with unit.live() as messages:
            async for _ in messages:
                break
            assert fake.open_streams == 1
        assert fake.open_streams == 0
        assert len(await unit.live().take(3)) == 3
        assert fake.open_streams == 0
        stream = unit.live()
        await anext(stream)
        await stream.aclose()
        assert await stream.take(1) == []


async def test_follow() -> None:
    fake = FakeUnit(YARD, stored=40)
    fake.break_after(5, times=3)
    async with client_of(fake) as unit:
        reports = await everything(unit.follow(since="2026-10-27"))
        assert len(reports) == len({r.id for r in reports}) == 17
        with pytest.raises(OutdoorsError) as e:
            unit.follow(kind="boat")
        assert e.value.field == "kind"
    async with client_of(FakeUnit(YARD, stored=10)) as unit:
        reports = await everything(unit.follow(place="weighbridge", stream="cam-c", kind="vehicle"))
        assert [r.id for r in reports] == ["weighbridge-V000018", "weighbridge-V000022", "weighbridge-V000021"]


async def test_follow_when_the_unit_ends_the_first_connection() -> None:
    fake = FakeUnit()
    fake.bye_after(0)
    fake.close_visit(make_visit())
    async with client_of(fake) as unit:
        reports = await everything(unit.follow(since="-1h"))
    assert [r.id for r in reports] == ["weighbridge-V000001"]


async def test_follow_when_the_first_connection_says_nothing() -> None:
    fake = FakeUnit()
    fake.close_visit(make_visit())
    fake.reply("live", httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=b""))
    async with client_of(fake) as unit:
        reports = await everything(unit.follow(since="-1h", kind="all"))
    assert [r.id for r in reports] == ["weighbridge-V000001"]


async def test_watch() -> None:
    async with client_of(FakeUnit(YARD, stored=60)) as unit:
        seen = await everything(unit.watch("weighbridge", kind="person"))
        assert all(n.vehicles == 0 for n in seen)
        assert len(seen) == 6


async def test_wait_for() -> None:
    fake = FakeUnit()
    fake.on_idle = lambda: fake.publish("event", make_event("stopped", zone="scale"))
    async with client_of(fake) as unit:
        message = await unit.wait_for("stopped")
        assert message.describe() == "2026-12-03 05:32:00Z weighbridge-V000001 stopped on Scale"
        fake.on_idle = lambda: fake.close_visit(make_visit())
        assert isinstance(await unit.wait_for("visit", place="weighbridge"), VisitMessage)

        def big(m: Message) -> bool:
            return isinstance(m, VisitMessage) and m.visit.type == "semi_trailer"

        message = await unit.wait_for(big, kinds=["visit"], since="2026-12-03", stream="cam-a", timeout=5)
        assert isinstance(message, VisitMessage)
    assert fake.open_streams == 0
    asked = [r.params.get("kinds") for r in fake.requests if r.operation == "live"]
    assert asked == ["event", "visit", "visit"]


async def test_wait_for_among_other_kinds() -> None:
    fake = FakeUnit()

    def more() -> None:
        fake.close_visit(make_visit())
        fake.publish("event", make_event("stopped"))

    fake.on_idle = more
    async with client_of(fake) as unit:
        message = await unit.wait_for("stopped", kinds=["visit", "event"])
        assert message.kind == "event"
        message = await unit.wait_for("event", kinds=["visit", "event"])
        assert message.kind == "event"
    asked = [r.params.get("kinds") for r in fake.requests if r.operation == "live"]
    assert asked == ["visit,event", "visit,event"]


async def test_waiting_in_vain() -> None:
    class Silent(httpx.AsyncByteStream):
        async def __aiter__(self) -> Any:
            yield b": hb\n\n"
            await asyncio.sleep(60)

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/live"):
            return httpx.Response(200, stream=Silent())
        return httpx.Response(404, text="no names")

    async with OutdoorsClient("http://unit", transport=httpx.MockTransport(answer)) as unit:
        with pytest.raises(OutdoorsError) as e:
            await unit.wait_for("stopped", timeout=0.05)
        assert (e.value.code, e.value.message) == ("timeout", "waited 0.05 s for a 'stopped' event")


async def test_history() -> None:
    fake = yard_unit()
    async with client_of(fake) as unit:
        visits = [
            v
            async for v in unit.visits(
                place="weighbridge",
                stream="cam-a",
                kind="all",
                state="closed",
                complete=True,
                since="2026-12-03",
                until="2026-12-03",
                order="desc",
                limit=3,
            )
        ]
        assert [v.id for v in visits] == ["weighbridge-V000020", "weighbridge-V000018", "weighbridge-P000003"]
        assert len([v async for v in unit.visits(type="semi_trailer", load="loaded", min_s=0.0)]) == 3
        on_it = [v async for v in unit.visits(zone="scale")]
        assert on_it
        assert all("scale" in {z.zone for z in v.zones} for v in on_it)
        events = [e async for e in unit.events(visit=VISIT, kind="stopped", place="weighbridge")]
        assert [e.describe() for e in events] == ["2026-12-03 05:31:40Z weighbridge-V000017 stopped on Scale"]
        assert len([e async for e in unit.events(stream="cam-b", since="-3d", until="now", order="desc", limit=1)]) == 1
        assert (await unit.path(VISIT, step=2.5)).units == "m"
        lines = [line async for line in unit.export(place="weighbridge", since="-1h", until="now", kinds=["event"])]
        assert json.loads(lines[0])["kinds"] == ["event"]
        with pytest.raises(OutdoorsError) as e:
            unit.visits(limit=0)
        assert e.value.field == "limit"


async def test_an_export_without_a_last_line_end() -> None:
    fake = FakeUnit()
    fake.reply("exportLog", httpx.Response(200, content=b"a\nb"))
    async with client_of(fake) as unit:
        assert [line async for line in unit.export()] == ["a", "b"]


async def test_frames() -> None:
    fake = yard_unit(frames={"cam-a": frames()}, stored_frames=8)
    fake.break_after(4, "streamFrames")
    async with client_of(fake) as unit:
        assert [s.id for s in await unit.streams.list(place="north-gate", kind="recording")] == ["gate-b"]
        seen = await everything(unit.streams.frames("cam-a", since="2026-12-03T06:57:00Z"))
        assert [f.g for f in seen] == list(range(26341, 26366))
        stored = [f.g async for f in unit.streams.history("cam-a", since="2026-12-03", until="now", every=1, limit=3)]
        assert stored == [26341, 26346, 26351]
        packets = await everything(unit.streams.packets("cam-a", since="2026-12-03T06:57:04Z"))
        assert [p["g"] for p in packets] == [26361, 26362, 26363, 26364, 26365]
        assert (await unit.streams.picture("cam-a", at="now")).source == "cam-a"


async def test_frames_that_are_none() -> None:
    fake = yard_unit(frames={"cam-a": frames()}, stored_frames=20)
    fake.inject("event: frame\ndata: x\n\nevent: odd\ndata: {}\n\n", operation="streamFrames")
    fake.bye_after(3, "streamFrames")
    async with client_of(fake) as unit:
        seen = [f.g async for f in unit.api.stream_frames("cam-a")]
        assert seen == [26361, 26362]
        packets = await everything(unit.streams.packets("cam-a"))
        assert len(packets) == 3


async def test_frames_without_resuming_end() -> None:
    fake = yard_unit(frames={"cam-a": frames()}, stored_frames=20)
    fake.bye_after(2, "streamFrames")
    async with client_of(fake) as unit:
        assert [f.g async for f in unit.streams.frames("cam-a", resume=False)] == [26361]


async def test_code_that_makes_its_own_client() -> None:
    fake = yard_unit()
    fake.fail("getRoot")
    with use_fake(fake):
        async with OutdoorsClient() as unit:
            assert unit.url == "http://outdoors-orin.local:8130"
            assert (await unit.api.get_root()).unit_id == "yard-unit"
    assert len(fake.time.slept) == 1


async def test_replies_that_break() -> None:
    class Body(httpx.AsyncByteStream):
        async def __aiter__(self) -> Any:
            yield b"{"
            raise httpx.ReadError("cut off")

    def client(status: int) -> OutdoorsClient:
        transport = httpx.MockTransport(lambda r: httpx.Response(status, stream=Body()))
        return OutdoorsClient("http://x", transport=transport, retries=0)

    with pytest.raises(OutdoorsError) as e:
        await client(200).api.get_root()
    assert (e.value.code, e.value.message) == ("transport", "getRoot: ReadError: cut off")
    with pytest.raises(OutdoorsError) as e:
        await client(403).api.get_root()
    assert (e.value.code, e.value.message) == ("forbidden", "HTTP 403")


async def test_reading_on_after_the_end() -> None:
    io = client_of(FakeUnit()).io()
    assert await io._receive() == b""


async def test_a_document_that_is_none() -> None:
    fake = FakeUnit()
    fake.reply("getOpenApi", httpx.Response(200, json=[]))
    async with client_of(fake) as unit:
        with pytest.raises(OutdoorsError) as e:
            await unit.api.get_open_api()
        assert e.value.code == "decode"


async def test_frames_without_packets() -> None:
    fake = yard_unit(frames={"cam-a": [{k: v for k, v in f.items() if k != "raw"} for f in frames()]})
    async with client_of(fake) as unit:
        assert await everything(unit.streams.packets("cam-a", since="2026-12-03T06:57:00Z")) == []


def hello(**data: Any) -> HelloMessage:
    message = read_message("hello", data)
    assert isinstance(message, HelloMessage)
    return message


def test_a_unit_that_does_not_number_its_log() -> None:
    cursor = Cursor()
    cursor.hello(hello(boot="b"), replaying=False)
    assert cursor.last_id is None
    visit = make_visit()
    del visit["rev"]
    message = read_message("visit", {"visit": visit})
    assert cursor.is_new(message)
    assert cursor.is_new(message)


def test_only_so_many_visits_are_remembered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_live, "REMEMBERED", 2)
    cursor = Cursor()
    visits = [Visit.read(make_visit(f"v{n}")) for n in range(3)]
    assert [cursor.is_newer(v) for v in visits] == [True] * 3
    assert [cursor.is_newer(v) for v in visits] == [True, True, True]
    fake = FakeUnit()
    for n in range(3):
        fake.close_visit(make_visit(f"v{n}"))
    follower = _live._Follower(Policy(), _live.FollowAsk())
    given = [len(list(follower.report(v))) for v in visits]
    assert given == [1, 1, 1]
    assert list(follower.seen) == ["v1", "v2"]


SIGNED = "https://me:hidden@files.example/x?sig=SECRET"
"""An address with a password and a signature, as a library's words may name it."""


def shown(error: BaseException | None) -> list[str]:
    """The words of an error and of all that a traceback prints with it."""
    words = []
    while error is not None:
        words.append(f"{type(error).__name__}: {error}")
        error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    return words


async def test_a_library_error_that_names_a_secret_is_not_kept() -> None:
    def named(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {SIGNED}")

    def plain(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    for answer, kept in ((named, False), (plain, True)):
        async with OutdoorsClient("http://x", transport=httpx.MockTransport(answer), retries=0) as unit:
            with pytest.raises(OutdoorsError) as e:
                await unit.api.get_root()
        assert not [w for w in shown(e.value) if "hidden" in w or "SECRET" in w]
        assert isinstance(e.value.__cause__, httpx.ConnectError) is kept

    class Cut(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b"{}\n"
            raise httpx.ReadError(f"lost {SIGNED}")

    fake = FakeUnit()
    fake.reply("exportLog", httpx.Response(200, headers={"Content-Type": "application/x-ndjson"}, stream=Cut()))
    async with client_of(fake, retries=0) as unit:
        with pytest.raises(OutdoorsError) as e:
            await unit.export().take(9)
    assert e.value.message == "ReadError: lost https://files.example/x"
    assert not [w for w in shown(e.value) if "hidden" in w or "SECRET" in w]


async def test_no_stream_is_open_while_the_sdk_waits() -> None:
    """A gap's history read is refused: the live stream is closed before the wait, not after it."""
    fake = FakeUnit(YARD, stored=50)
    fake.inject('event: gap\ndata: {"missed": null}\n\n', after=2)
    fake.fail("listVisits", 503, retry_ms=1000)
    open_while_waiting: list[int] = []

    async def sleep(seconds: float) -> None:
        open_while_waiting.append(fake.open_streams)
        await fake.time.asleep(seconds)

    async with OutdoorsClient("http://fake", transport=fake, sleep=sleep, seed=1, retries=0) as unit:
        await everything(unit.follow())
    assert open_while_waiting == [0]


async def test_a_cancelled_request_gives_its_connection_back() -> None:
    closed: list[bool] = []
    reading = asyncio.Event()

    class Slow(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            reading.set()
            await asyncio.sleep(3600)
            yield b"{}"

        async def aclose(self) -> None:
            closed.append(True)

    async with OutdoorsClient(
        "http://x", transport=httpx.MockTransport(lambda r: httpx.Response(200, stream=Slow()))
    ) as unit:
        asked = asyncio.ensure_future(unit.api.get_root())
        await reading.wait()
        asked.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asked
        assert closed == [True]


class Export(httpx.AsyncByteStream):
    """An export that notes when it is closed."""

    def __init__(self, data: bytes) -> None:
        self.data, self.closed = data, False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for line in self.data.splitlines(keepends=True):
            yield line

    async def aclose(self) -> None:
        self.closed = True


async def test_an_export_is_closed_when_a_line_cannot_be_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    written = Writer.write

    def write(writer: Writer, line: dict[str, Any]) -> None:
        if "schema" not in line:
            raise OSError(28, "No space left on device")
        written(writer, line)

    monkeypatch.setattr(Writer, "write", write)
    for data in (YARD.read_bytes(), b'{"schema":"om3-record-2"}\n{}\n'):
        export = Export(data)
        fake = yard_unit()
        fake.reply("exportLog", httpx.Response(200, headers={"Content-Type": "application/x-ndjson"}, stream=export))
        async with client_of(fake) as unit:
            with pytest.raises((OSError, OutdoorsError)):
                await unit.save(tmp_path / "x.ndjson")
            assert export.closed  # at once, not when the garbage is collected
        assert os.listdir(tmp_path) == []


@pytest.mark.parametrize(
    "every",
    [
        *(-1, -0.001, 86400.5, float("nan"), float("inf"), True, "1", 1j, Fraction(-1, 2)),
        *(Decimal("NaN"), Decimal("sNaN"), Decimal("Infinity"), Decimal("86400.001")),
        pytest.param(10**400, id="10**400"),
    ],
    ids=str,
)
async def test_every_is_checked_before_anything_is_asked(every: Any) -> None:
    fake = yard_unit(frames={"cam-a": frames()}, stored_frames=8)
    async with client_of(fake) as unit:
        with pytest.raises(OutdoorsError) as e:
            unit.streams.frames("cam-a", every=every)
        assert (e.value.code, e.value.field) == ("invalid_param", "every")
        assert e.value.message == "every is a number of seconds from 0 to 86400"
        for edge in (0, 86400):
            assert len(await unit.streams.frames("cam-a", every=edge, resume=False).take(1)) == 1
    assert [r.operation for r in fake.requests] == ["streamFrames", "streamFrames"]


async def frames_every(every: Any) -> tuple[list[int], list[str | None]]:
    """The first frames from a time on, `every` that many seconds, and the `every` that the history was asked with."""
    fake = yard_unit(frames={"cam-a": frames()}, stored_frames=8)
    async with client_of(fake) as unit:
        seen = await unit.streams.frames("cam-a", since="2026-12-03T06:57:00Z", every=every, resume=False).take(3)
    return [f.g for f in seen], [r.params.get("every") for r in fake.requests if r.operation == "listStreamFrames"]


@pytest.mark.parametrize(
    "every", [Decimal("0.5"), Fraction(1, 2), Float64(0.5)], ids=["Decimal", "Fraction", "float64"]
)
async def test_every_is_a_number_of_any_type(every: Any) -> None:
    """A number of another type (`Decimal`, `Fraction`, numpy's) is the same number of seconds, sent as such."""
    seen = await frames_every(every)
    assert seen == await frames_every(0.5)
    assert seen[1] == ["0.5"]


async def test_an_export_line_without_an_end(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _live.LINE_MOST == 67108864
    monkeypatch.setattr(_live, "LINE_MOST", 14)
    fake = FakeUnit()
    for data in (b"0123456789\n\n\r\n\xef\xbb\xbf9876543210\r\n", b"0123456789\n012345678901234"):
        fake.reply("exportLog", httpx.Response(200, content=data))
        async with client_of(fake) as unit:
            if data.endswith(b"\n"):
                assert [line async for line in unit.export()] == ["0123456789", "9876543210"]
                continue
            with pytest.raises(OutdoorsError) as e:
                await unit.export().take(9)
        assert (e.value.code, e.value.message) == ("decode", "exportLog: a line is longer than 14 bytes")
