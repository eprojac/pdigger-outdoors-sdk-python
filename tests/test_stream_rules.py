"""The rules of section 4 one by one: where a stream goes on, what counts as new, when it gives up."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable, Sequence
from typing import Any

import httpx
import pytest

from pdigger_outdoors_sdk import HelloMessage, OutdoorsClient, OutdoorsError, VisitMessage, Yard
from pdigger_outdoors_sdk.testing import FakeExhausted, FakeUnit, make_event, make_visit
from tests import scripted
from tests.support import client_of, frames, yard_of, yard_unit

PLACES = {"items": [{"id": "weighbridge", "zones": [{"id": "scale", "name": "Scale"}]}]}
STREAMS: dict[str, Any] = {"items": [{"id": "cam-a", "place": "weighbridge"}]}
T0 = "2026-12-03T05:00:00.000Z"


# ---- a script of a unit ----------------------------------------------------------------------------------------------
def sse(event: str, data: Any, id: int | str | None = None) -> str:
    return ("" if id is None else f"id: {id}\n") + f"event: {event}\ndata: {json.dumps(data)}\n\n"


def hello(id: int | None, time: str | None = T0, boot: str = "b1") -> str:
    return sse("hello", {"boot": boot, "id": id, "time": time})


def closed(id: int, visit: str, **more: Any) -> str:
    return sse("visit", {"change": "closed", "visit": make_visit(visit, **more)}, id)


def live(*chunks: str, end: str = "close", last: int | None = None, **query: str) -> dict[str, Any]:
    """The live stream is asked for, with this number and these parameters, and gives these pieces."""
    request: dict[str, Any] = {"path": "/api/v3/live", "query": query}
    if last is not None:
        request["last_event_id"] = str(last)
    return {"request": request, "reply": {"chunks": list(chunks), "end": end}}


def get(path: str, reply: Any, *, status: int = 200, query: dict[str, str] | None = None) -> dict[str, Any]:
    """This is asked for, and this is the reply."""
    return {"request": {"path": f"/api/v3{path}", "query": query or {}}, "reply": {"status": status, "json": reply}}


def history(since: str, *visits: dict[str, Any], start: str | None = None) -> dict[str, Any]:
    """The closed visits since then are asked for; the page is of the time from `start` on."""
    query = {"kind": "vehicle", "state": "closed", "from": since, "order": "asc", "limit": "200"}
    return get("/visits", {"items": list(visits), "next": None, "from": start, "to": T0}, query=query)


NAMES = [get("/places", PLACES), get("/streams", STREAMS)]
NO_NAMES = [get("/places", {"error": {"code": "no_data"}}, status=404)]


def play(call: str, *exchanges: dict[str, Any], **args: Any) -> list[str]:
    """What the script gives; it must be asked exactly what it says, by both clients."""
    client = args.pop("client", {})
    vector = {"call": call, "args": args, "client": client, "exchanges": list(exchanges)}
    got = asyncio.run(scripted.arun(vector))
    assert (got["wrong"], got["end"], got["requests"]) == ([], "script", len(exchanges))
    if call in ("follow", "watch"):
        assert scripted.run(vector) == got
    return [i.split(",")[0].rpartition(" ")[2] for i in got["items"]]


# ---- 2.3 pages -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("wanted", [1, 199, 200, 201, 250, 399, 400, 401, 450])
def test_so_many_of_several_pages(wanted: int) -> None:
    fake = FakeUnit()
    for n in range(450):
        fake.add_visit(make_visit(f"v{n:04d}", start=f"2026-12-03T05:{n // 60:02d}:{n % 60:02d}.000Z"))
    visits = yard_of(fake).visits(limit=wanted)
    assert [v.id for v in visits] == [f"v{n:04d}" for n in range(450 - wanted, 450)]
    asked = [r.params["limit"] for r in fake.requests if r.operation == "listVisits"]
    assert [int(a) for a in asked] == [min(200, wanted - 200 * k) for k in range(-(-wanted // 200))]


# ---- 4.2 connecting again --------------------------------------------------------------------------------------------
def test_what_comes_after_bye_waits_for_the_next_connection() -> None:
    """`bye` is the end, also when the connection stays open; what came in the same piece is still given."""
    bye = sse("bye", {"reason": "max_s"})
    items = play(
        "follow",
        live(hello(1), closed(2, "v2") + bye + closed(3, "v3"), closed(4, "v4"), kinds="visit"),
        *NAMES,
        live(hello(4), closed(4, "v4"), end="break", kinds="visit", last=3),
        live(hello(4), kinds="visit", last=4),
        kind="all",
    )
    assert items == ["v2", "v3", "v4"]


def test_a_reply_that_refuses_a_stream_is_read() -> None:
    yard = yard_of(yard_unit())
    for ask in (yard.place("nowhere").follow(), yard.place("nowhere").follow(since="-1h"), yard.follow(since="soon")):
        with pytest.raises(OutdoorsError) as e:
            next(ask)
        assert (e.value.code, e.value.status) == ("invalid_param", 400)
        assert e.value.field in ("place", "from")


async def test_a_reply_that_refuses_a_stream_is_read_by_the_client() -> None:
    async with client_of(yard_unit()) as unit:
        for stream in (unit.live(place="nowhere"), unit.follow(place="nowhere"), unit.export(place="nowhere")):
            with pytest.raises(OutdoorsError) as e:
                await stream.take(1)
            assert (e.value.code, e.value.status, e.value.field) == ("invalid_param", 400, "place")


async def test_giving_up_is_for_every_stream() -> None:
    fake = yard_unit(frames={"cam-a": frames()}, stored_frames=20)
    fake.bye_after(1, times=99)
    fake.bye_after(1, "streamFrames", times=99)
    async with client_of(fake) as unit:
        for stream in (
            unit.live(max_reconnects=2),
            unit.follow(max_reconnects=2),
            unit.follow(since="now", max_reconnects=2),
            unit.streams.frames("cam-a", max_reconnects=2),
            unit.streams.packets("cam-a", max_reconnects=2),
        ):
            with pytest.raises(OutdoorsError) as e:
                async for _ in stream:
                    pass
            assert e.value.message == "gave up after 2 reconnects: the unit ends every connection at once"


async def test_one_connection_only() -> None:
    fake = yard_unit(frames={"cam-a": frames()}, stored_frames=20)
    async with client_of(fake) as unit:
        fake.bye_after(2)
        assert len([m async for m in unit.api.live(kinds=["visit"], last_event_id=50)]) == 3
        for stream in (
            lambda: unit.api.stream_frames("cam-a"),
            lambda: unit.streams.frames("cam-a", resume=False),
            lambda: unit.streams.packets("cam-a", resume=False),
        ):
            fake.bye_after(2, "streamFrames")
            assert len([f async for f in stream()]) == 1
        fake.break_after(1)
        with pytest.raises(OutdoorsError) as e:
            await unit.api.live().take(9)
        assert e.value.code == "transport"
    assert sum(r.operation == "live" for r in fake.requests) == 2
    assert sum(r.operation == "streamFrames" for r in fake.requests) == 3


def test_what_is_logged_of_a_break(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, "pdigger_outdoors_sdk")
    fake = FakeUnit()
    fake.break_after(1)
    fake.bye_after(1)
    fake.inject("event: visit\nid: 5\ndata: {}\n\n")
    with pytest.raises(FakeExhausted):
        next(yard_of(fake).follow())
    said = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(said) == 2
    assert said[0].startswith("a 'visit' message was skipped: decode: ")
    assert said[1].startswith("the stream broke (transport: ReadError: the connection broke); connecting again in 0.")


# ---- 4.3 messages ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("kind", "number", "id"),
    [
        ("event", "7", 7),
        ("event", "999999999999999999", 999999999999999999),
        ("event", "1000000000000000000", None),
        ("event", chr(0x667), None),
        ("event", chr(0xB2), None),
        ("event", "-7", None),
        ("event", "7.0", None),
        ("now", "7", None),
        ("odd", "7", None),
        ("hello", "7", None),
    ],
)
async def test_numbers_of_messages(kind: str, number: str, id: int | None) -> None:
    data = {**make_event(), "place": "weighbridge", "boot": "b", "id": 1}
    text = sse(kind, data, number)
    transport = httpx.MockTransport(lambda r: httpx.Response(200, content=text.encode()))
    async with OutdoorsClient("http://x", transport=transport) as unit:
        (message,) = await unit.api.live().take(2)
    assert (message.kind, message.id) == (kind, id)


def test_a_number_that_does_not_count_is_no_place_to_go_on() -> None:
    event = make_event(time=T0)
    items = play(
        "live",
        *NAMES,
        live(hello(3), sse("event", event, 4), sse("now", {"place": "p"}, 90), sse("event", {}, 91), end="break"),
        live(hello(4), sse("event", event, 5), last=4),
    )
    assert len(items) == 3


def test_a_visit_that_the_log_tells_again() -> None:
    """The same number is not another log: versions that were given are still known."""
    items = play(
        "live",
        *NAMES,
        live(hello(3), closed(4, "v1", rev=2), end="break"),
        live(hello(4), closed(5, "v1", rev=2), closed(6, "v1", rev=1), closed(7, "v1", rev=3), end="break", last=4),
        live(hello(7), last=7),
    )
    assert items == ["v1", "v1"]


def test_a_log_that_starts_over() -> None:
    items = play(
        "live",
        *NAMES,
        live(hello(3), closed(4, "v1"), end="break"),
        live(hello(0), closed(1, "v1"), end="break", last=4),
        live(hello(1), last=1),
    )
    assert items == ["v1", "v1"]


def test_a_log_that_starts_over_below_the_highest_number_told() -> None:
    """A hello below the highest number told is another log, also when it is above the newest message given: its visits
    come again, the stream goes on from the newest message given, and the next hello forgets nothing again."""
    items = play(
        "live",
        *NAMES,
        live(hello(3), closed(4, "v1"), end="break"),
        live(hello(20), end="break", last=4),
        live(hello(19), closed(20, "v1"), end="break", last=4),
        live(hello(20), closed(21, "v1"), end="break", last=20),
        live(hello(21), last=21),
    )
    assert items == ["v1", "v1"]


def test_a_follower_keeps_the_highest_number_seen() -> None:
    """An older message told again does not lower the number that a falling hello is held against."""
    for rev in ({}, {"rev": None}):
        items = play(
            "follow",
            live(hello(7), closed(8, "v1", **rev), end="break", kinds="visit"),
            *NAMES,
            live(hello(20), closed(15, "v2", **rev), end="break", kinds="visit", last=8),
            live(hello(19), closed(20, "v1", **rev), end="break", kinds="visit", last=15),
            live(hello(20), kinds="visit", last=20),
        )
        assert items == ["v1", "v2", "v1"]


def test_a_list_whose_first_cursor_comes_again_is_found_out() -> None:
    """2.3: a cursor that was given before is a decode error, also when the first page of a list was asked for alone
    (the visits of one camera that are counted, and the history that follow reads first)."""
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v3")
        if path in ("/places", "/streams"):
            return httpx.Response(200, json=PLACES if path == "/places" else STREAMS)
        if path == "/live":
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=hello(1))
        cursor = request.url.params.get("cursor")
        asked.append(cursor or "-")
        item = make_visit("v1" if cursor is None else "v2", end=T0)
        return httpx.Response(
            200, json={"items": [item], "next": "A" if len(asked) < 3 else None, "from": T0, "to": T0}
        )

    asks: list[Callable[[Yard], object]] = [
        lambda yard: yard.stream("cam-a").counts(kind="all"),
        lambda yard: next(yard.follow(since=T0)),
    ]
    for ask in asks:
        asked.clear()
        yard = Yard("http://unit", transport=httpx.MockTransport(answer), sleep=lambda s: None)
        with pytest.raises(OutdoorsError) as e:
            ask(yard)
        assert (e.value.code, asked) == ("decode", ["-", "A"])


def test_a_hello_without_a_number() -> None:
    items = play(
        "live",
        *NAMES,
        live(hello(None), end="break"),
        live(hello(None), closed(4, "v1"), end="break"),
        live(hello(None), closed(4, "v1"), closed(5, "v1"), end="break", last=4),
        live(hello(5), last=5),
    )
    assert items == ["v1"]


# ---- 4.5 follow ------------------------------------------------------------------------------------------------------
def test_a_follower_is_not_confused_by_a_hello_without_a_number() -> None:
    old = {"rev": None}
    items = play(
        "follow",
        live(hello(7), closed(8, "v1", **old), end="break", kinds="visit"),
        *NAMES,
        live(hello(None), closed(9, "v1", **old), end="break", kinds="visit", last=8),
        live(hello(9), closed(10, "v1", **old), end="break", kinds="visit", last=9),
        live(hello(10), kinds="visit", last=10),
    )
    assert items == ["v1"]


def test_a_follower_forgets_when_the_log_starts_over() -> None:
    """Below the newest number seen, be it a message's or only a hello's."""
    items = play(
        "follow",
        live(hello(7), closed(8, "v1"), end="break", kinds="visit"),
        *NAMES,
        live(hello(20), end="break", kinds="visit", last=8),
        live(hello(19), closed(20, "v1"), end="break", kinds="visit", last=8),
        live(hello(20), kinds="visit", last=20),
    )
    assert items == ["v1", "v1"]
    items = play(
        "follow",
        live(hello(7), closed(8, "v1"), end="break", kinds="visit"),
        *NAMES,
        live(hello(7, boot="b2"), closed(8, "v1"), end="break", kinds="visit", last=8),
        *NAMES,
        live(hello(8, boot="b2"), kinds="visit", last=8),
    )
    assert items == ["v1", "v1"]


def test_names_that_could_not_be_read_are_read_at_the_next_connection() -> None:
    zones = [{"zone": "scale", "start": T0, "end": T0, "duration_s": 5}]
    exchanges = [
        live(hello(1), closed(2, "v2", zones=zones), end="break", kinds="visit"),
        *NAMES,
        live(hello(2, boot="b2"), closed(3, "v3", zones=zones), end="break", kinds="visit", last=2),
        *NO_NAMES,
        live(hello(3, boot="b2"), closed(4, "v4", zones=zones), end="break", kinds="visit", last=3),
        *NAMES,
        live(hello(4, boot="b2"), closed(5, "v5", zones=zones), end="break", kinds="visit", last=4),
        live(hello(5, boot="b2"), kinds="visit", last=5),
    ]
    assert play("follow", *exchanges) == ["v2", "v3", "v4", "v5"]
    yard = Yard("http://x", transport=scripted.Script(exchanges), sleep=lambda s: None)
    reports = yard.follow()
    zone = [next(reports).describe().splitlines()[1].split()[1] for _ in range(4)]
    assert zone == ["Scale", "scale", "Scale", "Scale"]


def test_a_gap_before_any_visit() -> None:
    """The history is read from the first hello's time, less the minute in which a visit closes."""
    items = play(
        "follow",
        live(hello(1), end="break", kinds="visit"),
        *NAMES,
        live(hello(9, "2026-12-03T06:00:00.000Z"), sse("gap", {"missed": 3}), kinds="visit", last=1),
        history("2026-12-03T04:59:00.000Z", make_visit("v1")),
        live(hello(9), kinds="visit", last=1),
    )
    assert items == ["v1"]


def test_a_gap_before_any_visit_with_since() -> None:
    """The time is that of the hello of the live stream, not of the one that only told the number."""
    items = play(
        "follow",
        live(hello(1, "2026-12-03T05:00:00.000Z"), kinds="visit"),
        *NAMES,
        history("2026-12-03", start="2026-12-03T01:00:00.000Z"),
        live(hello(1, "2026-12-03T05:20:00.000Z"), sse("gap", {}), end="break", kinds="visit", last=1),
        history("2026-12-03T05:10:00.000Z", start="2026-12-03T05:10:00.000Z"),
        live(hello(1), sse("gap", {}), kinds="visit", last=1),
        history("2026-12-03T05:10:00.000Z", start="2026-12-03T05:10:00.000Z"),
        live(hello(1), kinds="visit", last=1),
        since="2026-12-03",
    )
    assert items == []


def test_a_gap_is_filled_from_ten_minutes_before_the_newest_time() -> None:
    """The newest time any visit told of, not the last one: an open visit counts too."""
    open_visit = make_visit("v9", start="2026-12-03T07:00:00.000Z", end=None, duration_s=600.0)
    items = play(
        "follow",
        live(
            hello(1),
            sse("visit", {"change": "updated", "visit": open_visit}, 2),
            closed(3, "v1"),
            sse("gap", {}),
            kinds="visit",
        ),
        *NAMES,
        history("2026-12-03T07:00:00.000Z", make_visit("v1"), make_visit("v2")),
        live(hello(3), kinds="visit", last=3),
    )
    assert items == ["v1", "v2"]


def test_a_gap_when_no_time_is_known() -> None:
    items = play(
        "follow",
        live(hello(1, None), sse("gap", {}), end="break", kinds="visit"),
        *NAMES,
        live(hello(1, None), closed(2, "v1"), sse("gap", {}), end="break", kinds="visit", last=1),
        history("2026-12-03T05:24:02.000Z", make_visit("v2")),
        live(hello(2, None), kinds="visit", last=2),
    )
    assert items == ["v1", "v2"]


def test_stored_visits_come_in_the_order_they_ended() -> None:
    a = make_visit("a", start="2026-12-03T05:00:00Z", end="2026-12-03T05:50:00Z")
    b = make_visit("b", start="2026-12-03T05:10:00Z", end="2026-12-03T05:20:00Z")
    c = make_visit("c", start="2026-12-03T05:30:00Z", end=None, state="closed")
    d = make_visit("d", start="2026-12-03T05:15:00Z", end="2026-12-03T05:20:00Z")
    items = play(
        "follow",
        live(hello(1), kinds="visit"),
        *NAMES,
        history("-2h", a, d, b, c, start=T0),
        live(hello(1), kinds="visit", last=1),
        since="-2h",
    )
    assert items == ["b", "d", "c", "a"]


def test_only_the_first_message_tells_where_the_log_is() -> None:
    """The connection that tells the number is closed again: nothing more is read of it."""
    items = play(
        "follow",
        live(hello(1) + closed(2, "v2"), closed(3, "v3"), kinds="visit"),
        *NAMES,
        history("-2h", start=T0),
        live(hello(3), closed(2, "v2"), closed(3, "v3"), kinds="visit", last=1),
        live(hello(3), kinds="visit", last=3),
        since="-2h",
    )
    assert items == ["v2", "v3"]


# ---- 4.4 frames ------------------------------------------------------------------------------------------------------
def frame(g: int, ms: int) -> dict[str, Any]:
    minute, rest = divmod(ms, 60_000)
    return {"stream": "cam-a", "g": g, "time": f"2026-12-03T05:{minute:02d}:{rest // 1000:02d}.{rest % 1000:03d}Z"}


def frames_of(times: Sequence[int], **args: Any) -> list[int]:
    chunks = [sse("stream", {"id": "cam-a"}), *(sse("frame", frame(g, ms)) for g, ms in enumerate(times))]
    vector = {
        "call": "frames",
        "args": {"stream": "cam-a", **args},
        "exchanges": [{"request": {"path": "/api/v3/streams/cam-a/live", "query": {}}, "reply": {"chunks": chunks}}],
    }
    got = asyncio.run(scripted.arun(vector))
    assert got["wrong"] == []
    return [int(i.split()[1]) for i in got["items"]]


@pytest.mark.parametrize(
    ("times", "every", "given"),
    [
        ([0, 398, 399], 0.4, [0, 2]),
        ([0, 399, 798], 0.4, [0, 1, 2]),
        ([0, 399, 797], 0.4, [0, 1]),
        ([0, 400, 400, 399, 800], 0.4, [0, 1, 4]),
        ([0, 999, 1998, 2996, 2997], 1, [0, 1, 2, 4]),
        ([0, 1, 2], 0.0, [0, 1, 2]),
    ],
)
def test_frames_at_most_so_often(times: list[int], every: float, given: list[int]) -> None:
    assert frames_of(times, every=every) == given


def test_a_camera_whose_clock_was_set_back() -> None:
    assert frames_of([120_000, 60_000, 60_001, 120_001]) == [0, 3]  # 60 s is late, not another timeline
    assert frames_of([120_000, 59_999, 60_000, 59_998]) == [0, 1, 2]
    assert frames_of([120_000, 59_999, 60_000], every=30.0) == [0, 1]


async def test_frames_after_a_break_are_read_from_the_newest_one_on() -> None:
    fake = yard_unit(frames={"cam-a": frames()}, stored_frames=8)
    fake.break_after(3, "streamFrames")
    async with client_of(fake) as unit:
        got = await unit.streams.frames("cam-a").take(17)
    assert [f.g for f in got] == list(range(26349, 26366))
    asked = [r.params.get("from") for r in fake.requests if r.operation == "listStreamFrames"]
    assert asked == ["2026-12-03T06:57:01.840Z"]


async def test_an_event_that_is_no_frame_is_passed_over_in_silence(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, "pdigger_outdoors_sdk")
    fake = yard_unit(frames={"cam-a": frames()}, stored_frames=20)
    fake.inject("event: odd\ndata: {}\n\n", operation="streamFrames")
    fake.bye_after(2, "streamFrames")
    async with client_of(fake) as unit:
        assert len([f async for f in unit.api.stream_frames("cam-a")]) == 1
    assert caplog.records == []


def test_messages_of_one_connection_are_typed() -> None:
    async def ask() -> list[Any]:
        fake = yard_unit()
        fake.bye_after(3)
        async with client_of(fake) as unit:
            return [m async for m in unit.api.live(kinds=["visit"], last_event_id=50)]

    first, *rest, last = asyncio.run(ask())
    assert isinstance(first, HelloMessage)
    assert all(isinstance(m, VisitMessage) for m in rest)
    assert last.kind == "bye"
