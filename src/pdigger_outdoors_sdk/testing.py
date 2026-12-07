"""Tests without a unit: `FakeUnit` answers the unit's API inside your process, from a recording or from what you give.

```python
from pdigger_outdoors_sdk import Yard
from pdigger_outdoors_sdk.testing import FakeUnit, make_visit

fake = FakeUnit()
fake.close_visit(make_visit("weighbridge-V000001", type="car"))
yard = Yard("http://fake", transport=fake)
assert yard.visits()[0].type == "car"
```

It is an httpx transport for blocking and for asyncio clients alike. It answers all 22 operations, checks parameters as
the unit does, and can misbehave on request: refuse (`fail`), drop connections (`disconnect`, `break_after`), end
streams (`bye_after`), send nonsense (`inject`), forget old messages (`forget`) and start anew (`restart`).

A live stream never ends by itself. When it has nothing left to send, the fake calls `on_idle`; unless that brings
something new, it raises `FakeExhausted`, which ends the test's loop.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import re
import zlib
from collections import deque
from collections.abc import AsyncIterator, Callable, Generator, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl, unquote

import httpx

from ._calls import BASE, PAGE
from ._defaults import Defaults, install
from ._history import STATE_RANK, UNKNOWN, EventAsk, History, VisitAsk, last_ms, round_half_up
from .errors import OutdoorsError
from .messages import LOGGED, NowMessage, read_message
from .models import Frame, Visit
from .recording import SCHEMA, Recording, RecordingHeader, read_recording
from .text import DOUBT_TEXT, NOTES, NOUNS
from .times import from_ms, iso, parse_time, to_ms

__all__ = ["FakeExhausted", "FakeTime", "FakeUnit", "Seen", "make_event", "make_visit", "use_fake"]

JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDABQODxIPDRQSEBIXFRQYHjIhHhwcHj0sLiQySUBMS0dARkVQWnNiUFVtVkVGZIhlbXd7gYKBTmCNl4x9"
    "lnN+gXz/2wBDARUXFx4aHjshITt8U0ZTfHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHz/wAARCAAJABAD"
    "ASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAP/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAFQEBAQAAAAAAAAAAAAAAAAAAAAH/xAAUEQEA"
    "AAAAAAAAAAAAAAAAAAAA/9oADAMBAAIRAxEAPwCYCD//2Q=="
)
"""The fake's only picture: 16 x 9 grey pixels."""
PICTURE_S = 10.0
KINDS = ("vehicle", "person")
BY_KIND = "(by the kind)"
"""No type was said: a vehicle is a semi-trailer, a person has the type `human`."""
MOST_S = {"min_s": 1e8, "every": 86400.0, "step": 3600.0}
VISIT_ID = re.compile("[A-Za-z0-9][A-Za-z0-9_.:@-]{0,95}")
MESSAGE_KINDS = (*LOGGED, "now")
EVENT_KINDS = (
    *("arrived", "left", "moving", "stopped", "reversing", "entered", "exited", "crossed", "load", "type", "cargo"),
    *("stream_up", "stream_down", "aligned", "alignment_weak"),
)
OPERATIONS: dict[str, tuple[str, tuple[str, ...]]] = {
    "getRoot": ("/", ()),
    "getOpenApi": ("/openapi.json", ()),
    "getHealth": ("/health", ()),
    "getMetrics": ("/metrics", ()),
    "listStreams": ("/streams", ("place", "kind")),
    "getStream": ("/streams/{stream}", ()),
    "listStreamFrames": ("/streams/{stream}/frames", ("from", "to", "limit", "cursor", "layers", "every")),
    "getFrame": ("/streams/{stream}/frames/{g}", ("layers",)),
    "streamFrames": ("/streams/{stream}/live", ("layers", "max_s")),
    "getStreamPicture": ("/streams/{stream}/picture", ("at",)),
    "listPlaces": ("/places", ()),
    "getPlace": ("/places/{place}", ()),
    "getNow": ("/places/{place}/now", ("at", "kind")),
    "getAlignment": ("/places/{place}/alignment", ()),
    "listVisits": (
        "/visits",
        (
            *("place", "stream", "kind", "type", "load", "state", "zone", "complete", "min_s"),
            *("from", "to", "order", "limit", "cursor"),
        ),
    ),
    "getVisit": ("/visits/{visit}", ()),
    "getVisitPath": ("/visits/{visit}/path", ("step",)),
    "getVisitPicture": ("/visits/{visit}/picture", ("when",)),
    "listEvents": (
        "/events",
        ("place", "stream", "visit", "kind", "from", "to", "order", "limit", "cursor"),
    ),
    "getCounts": ("/counts", ("place", "kind", "zone", "min_s", "from", "to", "bucket")),
    "live": ("/live", ("place", "stream", "kinds", "since", "max_s")),
    "exportLog": ("/export", ("place", "from", "to", "kinds")),
}
"""Every operation: its path and its parameters."""


class FakeExhausted(Exception):
    """A live stream has nothing left to send."""


class FakeTime:
    """Waits that take no time."""

    def __init__(self) -> None:
        self.slept: list[float] = []
        """Every wait asked for, in seconds."""

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)

    async def asleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        await asyncio.sleep(0)


@contextlib.contextmanager
def use_fake(fake: FakeUnit, *, seed: int = 0) -> Iterator[FakeUnit]:
    """Within the block every `Yard`, `OutdoorsClient` and `Replay` made without a transport uses the fake, in threads
    that are started there too: for code that makes its own, such as an example script."""
    with install(Defaults(transport=fake, sleep=fake.time.sleep, asleep=fake.time.asleep, seed=seed)):
        yield fake


# ---- building blocks -------------------------------------------------------------------------------------------------
def make_visit(
    id: str = "weighbridge-V000001",
    *,
    place: str = "weighbridge",
    kind: str = "vehicle",
    type: str | None = BY_KIND,
    state: str | None = None,
    start: str = "2026-12-03T05:31:20.000Z",
    end: str | None = "2026-12-03T05:34:02.000Z",
    cameras: Sequence[str] = ("cam-a",),
    doubts: Sequence[str] = (),
    rev: int = 1,
    **more: Any,
) -> dict[str, Any]:
    """A visit as the unit sends it: say what matters to your test, the rest is filled in (a vehicle is a semi-trailer,
    a person has the type `human`). Without an `end` it is still open."""
    if type == BY_KIND:
        type = "human" if kind == "person" else "semi_trailer"
    state = state or ("open" if end is None else "closed")
    if state == "open":
        doubts = (*doubts, "still_here")
    first, last = parse_time(start), parse_time(end or start)
    stay = (to_ms(last) - to_ms(first)) / 1000 if first is not None and last is not None else None
    came = {"time": start, "seen": True, "edge": "left", "stream": cameras[0] if cameras else None, "load": None}
    gone = {"time": end, "seen": True, "edge": "right", "stream": cameras[-1] if cameras else None, "load": None}
    seen = end or start
    if end is None and first is not None:
        seen = iso(from_ms(to_ms(first) + round_half_up(1000 * (more.get("duration_s") or 0))))
    views = [{"stream": c, "start": start, "end": seen, "tracks": ["v1"], "share": 1.0} for c in cameras]
    visit: dict[str, Any] = {
        "id": id,
        "place": place,
        "kind": kind,
        "state": state,
        "merged_into": None,
        "start": start,
        "end": end,
        "duration_s": stay,
        "type": type,
        "label": NOUNS[type][0].capitalize() if type in NOUNS else "Vehicle",
        "type_sure": None if type is None else 0.95,
        "description": None,
        "colors": {"cab": None, "body": None},
        "trailers": None,
        "arrived": came,
        "left": None if end is None else gone,
        "load": None,
        "load_change": None,
        "cargo": None,
        "stops": [],
        "zones": [],
        "gates": [],
        "cameras": views,
        "path_m": None,
        "top_speed_mps": None,
        "complete": state == "closed" and NOTES.issuperset(doubts),
        "doubts": [{"code": d, "text": DOUBT_TEXT.get(d, d)} for d in doubts],
        "person": None,
        "source": "unit",
        "model": None,
        "picture": False,
        "rev": rev,
    }
    return {**visit, **more}


def make_event(
    kind: str = "stopped",
    *,
    time: str = "2026-12-03T05:32:00.000Z",
    id: str | None = None,
    place: str = "weighbridge",
    visit: str | None = "weighbridge-V000001",
    **more: Any,
) -> dict[str, Any]:
    """An event as the unit sends it."""
    event: dict[str, Any] = {
        "id": id or f"{visit or place}-{kind}-{time}",
        "time": time,
        "place": place,
        "visit": visit,
        "object": visit,
        "kind": kind,
        "zone": None,
        "gate": None,
        "stream": None,
        "text": kind.replace("_", " "),
        "data": {},
    }
    return {**event, **more}


def _default_header() -> RecordingHeader:
    """One place with two cameras, one zone and one gate."""
    streams = [
        {
            "id": id,
            "name": name,
            "place": "weighbridge",
            "kind": "camera",
            "state": "live",
            "fps": 5.0,
            "clock": {"source": "received", "verified": True},
            "calibrated": True,
            "picture": True,
            "model": "fake-model",
        }
        for id, name in (("cam-a", "Gatehouse"), ("cam-b", "Scale house"))
    ]
    place = {
        "id": "weighbridge",
        "name": "Weighbridge",
        "units": "m",
        "streams": ["cam-a", "cam-b"],
        "live": True,
        "zones": [{"id": "scale", "name": "Scale", "polygon": [[4.0, -1.5], [19.0, -1.5], [19.0, 1.5], [4.0, 1.5]]}],
        "gates": [{"id": "barrier", "name": "Barrier", "line": [[20.0, -3.0], [20.0, 3.0]]}],
        "cameras": [],
        "alignment": {"state": "aligned", "text": "2 cameras agree within 0.6 m."},
    }
    unit = {"id": "yard-unit", "name": "Yard unit"}
    return RecordingHeader.read({"schema": SCHEMA, "unit": unit, "places": [place], "streams": streams})


@dataclass(frozen=True)
class Seen:
    """A request that came."""

    operation: str
    path: str
    params: dict[str, str]
    headers: dict[str, str]


class _Problem(Exception):
    """An error reply."""

    def __init__(
        self, status: int, code: str, message: str, field: str | None = None, retry_ms: int | None = None
    ) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.field, self.retry_ms = status, code, message, field, retry_ms

    def reply(self) -> httpx.Response:
        error = {"code": self.code, "message": self.message, "field": self.field, "retry_ms": self.retry_ms}
        headers = {} if self.retry_ms is None else {"Retry-After": str(max(1, (self.retry_ms + 999) // 1000))}
        return httpx.Response(self.status, headers=headers, json={"error": error})


def _bad(field: str | None, message: str) -> _Problem:
    return _Problem(400, "invalid_param", message, field)


@dataclass
class _Faults:
    """What goes wrong with the next streams of an operation."""

    replies: deque[httpx.Response | Exception] = field(default_factory=deque)
    breaks: deque[tuple[int, bytes | None]] = field(default_factory=deque)
    """After how many events, and with which last event (`None`: the connection breaks)."""
    extra: deque[tuple[int, bytes]] = field(default_factory=deque)


class _Body(httpx.SyncByteStream, httpx.AsyncByteStream):
    """A body that is made as it is read, by blocking and by asyncio clients."""

    def __init__(self, chunks: Generator[bytes, None, None], size: int | None) -> None:
        self._chunks, self._size = chunks, size

    def _parts(self) -> Iterator[bytes]:
        for chunk in self._chunks:
            size = self._size or max(1, len(chunk))
            for at in range(0, len(chunk), size):
                yield chunk[at : at + size]

    def __iter__(self) -> Iterator[bytes]:
        yield from self._parts()

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for part in self._parts():
            yield part
            await asyncio.sleep(0)

    def close(self) -> None:
        self._chunks.close()

    async def aclose(self) -> None:
        self._chunks.close()


class FakeUnit(httpx.BaseTransport, httpx.AsyncBaseTransport):
    """A unit inside your process.

    Args:
        recording: A recording (a file, an address, its lines, or a `Recording`) that says what there is; without it,
            an empty unit with one place (`weighbridge`) and two cameras (`cam-a`, `cam-b`).
        stored: How many of the recording's messages the unit has already when the test begins; the others come live,
            one by one, as streams read on. Without it, all.
        frames: Frames by stream, as the API sends them.
        stored_frames: How many frames of each stream are stored already; the others come live. Without it, all.
        paths: The points of visits' paths, by visit.
        chunk: Streams come in pieces of so many bytes (to test readers).
    """

    def __init__(
        self,
        recording: str | os.PathLike[str] | Iterable[str] | Recording | None = None,
        *,
        stored: int | None = None,
        frames: Mapping[str, Sequence[dict[str, Any]]] | None = None,
        stored_frames: int | None = None,
        paths: Mapping[str, Sequence[dict[str, Any]]] | None = None,
        chunk: int | None = None,
    ) -> None:
        if recording is None:
            recording = Recording(_default_header())
        elif not isinstance(recording, Recording):
            recording = read_recording(recording)
        self.header = recording.header or _default_header()
        self.boot = self.header.boot or "fake-boot-1"
        self.time = FakeTime()
        """The waits of the code under test; they take no time."""
        self.requests: list[Seen] = []
        """Every request that came."""
        self.open_streams = 0
        """How many live streams are open now."""
        self.on_idle: Callable[[], Any] | None = None
        """Called when a live stream has nothing left to send; it may publish something."""
        self.chunk = chunk
        self.history = History(self.header)
        """What the unit knows so far."""
        self._log: list[tuple[int, datetime, str, dict[str, Any]]] = []
        self._last_id = 0
        self._low = 0
        self._nows: list[dict[str, Any]] = []
        self._future = deque((m.kind, m.data, m.time) for m in recording.messages)
        self._frames = {s: [dict(f) for f in items] for s, items in (frames or {}).items()}
        self._frames_head = {
            s: len(items) if stored_frames is None else min(stored_frames, len(items))
            for s, items in self._frames.items()
        }
        self._paths = dict(paths or {})
        self._faults: dict[str, _Faults] = {}
        for _ in range(len(self._future) if stored is None else min(stored, len(self._future))):
            self.advance()

    # ---- what the unit comes to know ---------------------------------------------------------------------------------
    def advance(self) -> bool:
        """The next of the recording's messages comes; false when there is none left."""
        if not self._future:
            return False
        kind, data, at = self._future.popleft()
        self.publish(kind, data, time=at)
        return True

    def publish(self, kind: str, data: dict[str, Any], *, time: datetime | None = None) -> int | None:
        """A message comes: into the log and to the live streams. Its number in the log (`None` for a `now`)."""
        message = read_message(kind, data)
        self.history.add([message])
        if isinstance(message, NowMessage):
            self._nows.append(data)
            return None
        if kind not in LOGGED:
            return None
        self._last_id += 1
        self._log.append((self._last_id, time or self._newest(), kind, data))
        return self._last_id

    def close_visit(self, visit: dict[str, Any]) -> int | None:
        """A visit closes (a `visit` message in the log)."""
        return self.publish("visit", {"change": "closed", "visit": visit})

    def add_visit(self, visit: dict[str, Any]) -> None:
        """A visit the unit has in its history but not in its log, as it has those of imported days."""
        self.history.add_visit(Visit.read(visit))

    def add_frame(self, stream: str, frame: dict[str, Any]) -> None:
        """A frame comes, as the API sends it."""
        at = self._frames_head.get(stream, 0)
        self._frames.setdefault(stream, []).insert(at, dict(frame))
        self._frames_head[stream] = at + 1

    # ---- what goes wrong ---------------------------------------------------------------------------------------------
    def _fault(self, operation: str) -> _Faults:
        if operation not in OPERATIONS:
            raise ValueError(f"no operation {operation!r}")
        return self._faults.setdefault(operation, _Faults())

    def fail(
        self,
        operation: str,
        status: int = 503,
        code: str = "not_ready",
        *,
        message: str = "the unit is starting",
        retry_ms: int | None = None,
        times: int = 1,
    ) -> None:
        """The next requests of an operation are refused."""
        for _ in range(times):
            self._fault(operation).replies.append(_Problem(status, code, message, None, retry_ms).reply())

    def reply(self, operation: str, response: httpx.Response) -> None:
        """The next request of an operation gets this reply."""
        self._fault(operation).replies.append(response)

    def disconnect(self, operation: str, *, times: int = 1) -> None:
        """The next requests of an operation find no unit."""
        for _ in range(times):
            self._fault(operation).replies.append(httpx.ConnectError("connection refused"))

    def break_after(self, events: int, operation: str = "live", *, times: int = 1) -> None:
        """The next streams of an operation break after so many events."""
        self._fault(operation).breaks.extend([(events, None)] * times)

    def bye_after(self, events: int, operation: str = "live", *, reason: str = "max_s", times: int = 1) -> None:
        """The unit ends the next streams of an operation after so many events."""
        self._fault(operation).breaks.extend([(events, _sse("bye", {"reason": reason}))] * times)

    def inject(self, text: str, *, after: int = 1, operation: str = "live") -> None:
        """The next stream of an operation sends this text (event-stream format) after so many events."""
        self._fault(operation).extra.append((after, text.encode()))

    def forget(self, messages: int) -> None:
        """The log loses its oldest messages."""
        self._low = max(self._low, *(id for id, *_ in self._log[:messages]), 0)
        del self._log[:messages]

    def restart(self, *, wiped: bool = False) -> None:
        """The unit starts anew, with another `boot`. When it was wiped, it has also lost its log and its history, and
        numbers start over."""
        name, _, number = self.boot.rpartition("-")
        self.boot = f"{name}-{int(number) + 1}" if name and number.isdigit() else f"{self.boot}-2"
        if wiped:
            self._log.clear()
            self._last_id = self._low = 0
            self.history = History(self.header)

    # ---- httpx -------------------------------------------------------------------------------------------------------
    def handle_request(self, request: httpx.Request) -> httpx.Response:
        return self._answer(request)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0)
        return self._answer(request)

    def _answer(self, request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode("ascii").partition("?")[0]
        try:
            operation, args, allowed = _route(request.method, path)
            params = _read_params(request.url.query.decode("ascii"), allowed)
        except _Problem as e:
            self.requests.append(Seen("", unquote(path), {}, dict(request.headers)))
            return self._signed(e.reply())
        self.requests.append(Seen(operation, unquote(path), params, dict(request.headers)))
        faults = self._faults.get(operation)
        if faults is not None and faults.replies:
            reply = faults.replies.popleft()
            if isinstance(reply, Exception):
                raise reply
            return self._signed(reply)
        if operation == "live" and "Last-Event-ID" in request.headers:
            params = {**params, "Last-Event-ID": request.headers["Last-Event-ID"]}
        try:
            answer: httpx.Response = getattr(self, f"_{_snake(operation)}")(params, *args)
        except _Problem as e:
            answer = e.reply()
        except OutdoorsError as e:
            status = e.status or (404 if e.code == "no_data" else 400)
            answer = _Problem(status, e.code, e.message, e.field).reply()
        return self._signed(answer)

    def _signed(self, response: httpx.Response) -> httpx.Response:
        response.headers["X-OM3-Boot"] = self.boot
        return response

    # ---- the operations ----------------------------------------------------------------------------------------------
    def _newest(self) -> datetime:
        """The unit's time: that of its newest data."""
        try:
            return self.history.bounds()[1]
        except OutdoorsError:
            return self.header.time or self.header.end or datetime.fromisoformat("2026-12-03T05:30:00+00:00")

    def _get_root(self, q: dict[str, str]) -> httpx.Response:
        unit = {"id": self.header.unit_id or "yard-unit", "name": self.header.unit_name or "Yard unit"}
        model = next((s.model for s in self.history.streams() if s.model), None)
        return _json(
            {
                "api": "pdigger-outdoors",
                "version": "3.0.0",
                "unit": unit,
                "boot": self.boot,
                "time": iso(self._newest()),
                "model": None if model is None else {"name": model, "version": model},
                "links": {"self": BASE, "visits": f"{BASE}/visits", "live": f"{BASE}/live"},
                "limits": {"page": PAGE, "page_default": 50, "live_s": 3600},
            }
        )

    def _get_open_api(self, q: dict[str, str]) -> httpx.Response:
        info = {"title": "pDigger Outdoors, yard unit API", "version": "3.0.0"}
        paths = {p: {"get": {"operationId": op}} for op, (p, _) in OPERATIONS.items()}
        return _json({"openapi": "3.1.0", "info": info, "paths": paths})

    def _get_health(self, q: dict[str, str]) -> httpx.Response:
        streams = {s.id: {"state": s.state, "reason": ""} for s in self.history.streams()}
        return _json(
            {
                "status": "ok",
                "boot": self.boot,
                "time": iso(self._newest()),
                "uptime_s": 60.0,
                "gather": {"connected": True, "model": None},
                "streams": streams,
                "places": {p.id: {"alignment": _state(p.alignment)} for p in self.history.places()},
            }
        )

    def _get_metrics(self, q: dict[str, str]) -> httpx.Response:
        lines = [
            "# TYPE outdoors_visits gauge",
            f"outdoors_visits {sum(v.state != 'merged' for v in self.history.all_visits())}",
        ]
        lines += [f'outdoors_stream_live{{stream="{s.id}"}} {int(s.state == "live")}' for s in self.history.streams()]
        return httpx.Response(200, headers={"Content-Type": "text/plain"}, content="\n".join(lines) + "\n")

    def _list_streams(self, q: dict[str, str]) -> httpx.Response:
        place, kind = self._place_param(q), _choice(q, "kind", ("camera", "recording"))
        found = [s for s in self.history.streams() if place in (None, s.place) and kind in (None, s.kind)]
        return _json({"items": [s.raw for s in found]})

    def _get_stream(self, q: dict[str, str], stream: str) -> httpx.Response:
        return _json(self.history.stream(stream).raw)

    def _list_stream_frames(self, q: dict[str, str], stream: str) -> httpx.Response:
        self.history.stream(stream)
        limit, every, layers = _whole(q, "limit", 50, PAGE), _seconds(q, "every", MOST_S["every"]), _layers(q)
        stored = [Frame.read(f) for f in self._stored_frames(stream)]
        lo, hi, after = self._page_start(q, "listStreamFrames", (stream,), None, stream)
        found: list[dict[str, Any]] = []
        last = after
        more = False
        for frame in stored:
            t = to_ms(frame.time)
            if not _between(frame.time, lo, hi) or (after is not None and t <= int(after[0])):
                continue
            if every is not None and last is not None and t - int(last[0]) < every * 1000 - 1:
                continue
            if len(found) == limit:
                more = True
                break
            last = (str(t), "")
            found.append(_with_layers(frame.raw, layers))
        return self._page("listStreamFrames", (stream,), q, found, last if more else None, lo, hi)

    def _stored_frames(self, stream: str) -> list[dict[str, Any]]:
        return self._frames.get(stream, [])[: self._frames_head.get(stream, 0)]

    def _get_frame(self, q: dict[str, str], stream: str, g: str) -> httpx.Response:
        self.history.stream(stream)
        layers = _layers(q)
        if g != "latest" and not re.fullmatch("[0-9]{1,15}", g):
            raise _bad("g", "g is a frame number or latest")
        stored = self._stored_frames(stream)
        found = stored[-1:] if g == "latest" else [f for f in stored if f["g"] == int(g)]
        if not found:
            raise _Problem(404, "no_data", f"frame {g} of {stream!r} is not kept")
        return _json(_with_layers(found[-1], layers))

    def _stream_frames(self, q: dict[str, str], stream: str) -> httpx.Response:
        raw, layers = self.history.stream(stream).raw, _layers(q)
        _whole(q, "max_s", 900, 3600)
        return self._event_stream("streamFrames", self._frame_events(stream, raw, layers))

    def _frame_events(self, stream: str, raw: dict[str, Any], layers: Sequence[str]) -> Iterator[bytes]:
        yield _sse("stream", raw)
        at = self._frames_head.get(stream, 0)
        while True:
            head = self._frames_head.get(stream, 0)
            if at < head:
                yield _sse("frame", _with_layers(self._frames[stream][at], layers))
                at += 1
            elif head < len(self._frames.get(stream, [])):
                self._frames_head[stream] = head + 1
            else:
                self._idle(f"the live frames of {stream}")

    def _get_stream_picture(self, q: dict[str, str], stream: str) -> httpx.Response:
        self.history.stream(stream)
        first, newest = self.history.bounds(stream=stream)
        at = self._time(q, "at", None, stream) or newest
        if not first - timedelta(seconds=PICTURE_S) <= at <= newest + timedelta(seconds=PICTURE_S):
            raise _Problem(404, "no_data", f"stream {stream!r} has no picture within 10 s of {iso(at)}")
        taken = min(max(at, first), newest)
        return httpx.Response(200, headers={"Content-Type": "image/jpeg", "X-OM3-Time": iso(taken)}, content=JPEG)

    def _list_places(self, q: dict[str, str]) -> httpx.Response:
        return _json({"items": [p.raw for p in self.history.places()]})

    def _get_place(self, q: dict[str, str], place: str) -> httpx.Response:
        return _json(self.history.place(place).raw)

    def _get_now(self, q: dict[str, str], place: str) -> httpx.Response:
        kind = _choice(q, "kind", KINDS)
        self.history.place(place)
        at = self._time(q, "at", place, None)
        return _json(self._now(place, kind) if at is None else self.history.at(place, at, kind).raw)

    def _now(self, place: str, kind: str | None = None) -> dict[str, Any]:
        """The newest picture of a place, live when one of its streams is."""
        try:
            now = self.history.now(place, kind).raw
        except OutdoorsError:
            now = {"place": place, "time": None, "objects": [], "vehicles": 0, "people": 0, "alignment": None}
        live = any(s.state == "live" for s in self.history.streams() if s.place == place) and now["time"] is not None
        with contextlib.suppress(OutdoorsError):
            a = self.history.alignment(place)
            now = {**now, "alignment": now.get("alignment") or {"state": a.state, "text": a.text}}
        return {**now, "live": live, "age_s": 0.5 if live else None}

    def _get_alignment(self, q: dict[str, str], place: str) -> httpx.Response:
        return _json(self.history.alignment(place).raw)

    def _list_visits(self, q: dict[str, str]) -> httpx.Response:
        place, stream = self._where(q)
        asked = VisitAsk(  # the parameters in the unit's order: these, the order, the limit, then the times
            place=place,
            stream=stream,
            kind=_choice(q, "kind", KINDS),
            type=_choice(q, "type", (*NOUNS, UNKNOWN)),
            load=_choice(q, "load", ("loaded", "empty", "covered", "hidden", UNKNOWN)),
            state=_choice(q, "state", ("open", *STATE_RANK)),
            zone=self._zone_param(q, place),
            complete={"true": True, "false": False, None: None}[_choice(q, "complete", ("true", "false"))],
            min_s=_seconds(q, "min_s", MOST_S["min_s"]),
        )
        down, limit = _descending(q), _whole(q, "limit", 50, PAGE)
        lo, hi, after = self._page_start(q, "listVisits", (), place, stream)
        rows = [(to_ms(v.start), v.id, v.raw) for v in self.history.visits(replace(asked, start=lo, end=hi))]
        return self._sorted_page("listVisits", q, rows, after, down, limit, lo, hi)

    def _get_visit(self, q: dict[str, str], visit: str) -> httpx.Response:
        return _json(self.history.visit(visit).raw)

    def _get_visit_path(self, q: dict[str, str], visit: str) -> httpx.Response:
        step = _seconds(q, "step", MOST_S["step"])
        found = self.history.visit(visit)
        points = self._paths.get(visit) or _straight(found)
        keep = list(range(len(points)))
        if step:  # a point at least `step` (in whole ms) after the last one kept, and the last point always
            keep = []
            last: int | None = None
            for i, p in enumerate(points):
                at = parse_time(str(p["time"]))
                ms = None if at is None else to_ms(at)
                if ms is None or last is None or ms - last >= round(step * 1000):
                    keep.append(i)
                    last = ms
            if keep[-1] != len(points) - 1:
                keep.append(len(points) - 1)
        place = next((p for p in self.history.places() if p.id == found.place), None)
        kept = [dict(points[i]) for i in keep]
        return _json({"visit": visit, "units": None if place is None else place.units, "points": kept})

    def _get_visit_picture(self, q: dict[str, str], visit: str) -> httpx.Response:
        _choice(q, "when", ("best", "arrived", "left"))
        if not self.history.visit(visit).picture:
            raise _Problem(404, "no_data", f"visit {visit!r} has no picture of that moment")
        return httpx.Response(200, headers={"Content-Type": "image/jpeg"}, content=JPEG)

    def _list_events(self, q: dict[str, str]) -> httpx.Response:
        place, stream = self._where(q)
        visit = q.get("visit")
        if visit is not None and not VISIT_ID.fullmatch(visit):
            raise _bad("visit", f"{visit!r} is not a visit's id")
        kind = _choice(q, "kind", EVENT_KINDS)
        down, limit = _descending(q), _whole(q, "limit", 50, PAGE)
        lo, hi, after = self._page_start(q, "listEvents", (), place, stream)
        ask = EventAsk(place=place, stream=stream, visit=visit, kind=kind, start=lo, end=hi)
        rows = [(to_ms(e.time), e.id or "", e.raw) for e in self.history.events(ask)]
        return self._sorted_page("listEvents", q, rows, after, down, limit, lo, hi)

    def _get_counts(self, q: dict[str, str]) -> httpx.Response:
        place, kind = self._place_param(q), _choice(q, "kind", KINDS)
        bucket = _choice(q, "bucket", ("hour", "day"))
        lo, hi = self._interval(q, place, None)
        self.history.counts(place, kind, lo, hi, bucket)  # no data and too many buckets come before zone and min_s
        zone, min_s = self._zone_param(q, place), _seconds(q, "min_s", MOST_S["min_s"])
        return _json(self.history.counts(place, kind, lo, hi, bucket, None, zone, min_s).raw)

    # ---- live --------------------------------------------------------------------------------------------------------
    def _live(self, q: dict[str, str]) -> httpx.Response:
        place, stream = self._where(q)
        kinds = _list(q, "kinds", MESSAGE_KINDS)
        _whole(q, "max_s", 900, 3600)
        since = self._time(q, "since", place, stream)
        last = q.get("Last-Event-ID")
        if last is not None and not re.fullmatch("[0-9]{1,18}", last):
            raise _bad("Last-Event-ID", "Last-Event-ID is the id of a message of this stream")
        wants = _wants(place, stream, kinds, self._place_of(stream))
        return self._event_stream("live", self._live_events(wants, since, None if last is None else int(last)))

    def _zone_param(self, q: dict[str, str], place: str | None) -> str | None:
        """The zone parameter: one of the place's zones (of any place's, when none is named)."""
        zones = {z.id for p in self.history.places() if place in (None, p.id) for z in p.zones}
        return _choice(q, "zone", sorted(zones))

    def _place_of(self, stream: str | None) -> str | None:
        return None if stream is None else self.history.stream(stream).place

    def _live_events(
        self, wants: Callable[[str, dict[str, Any]], bool], since: datetime | None, last: int | None
    ) -> Iterator[bytes]:
        head = self._last_id
        replayed = None if last is None and since is None else iso(since or self._newest())
        hello = {"boot": self.boot, "id": head, "time": iso(self._newest()), "replayed_from": replayed}
        yield _sse("hello", hello)
        cursor = head
        if last is not None and last > head:
            yield _sse("gap", {"missed": None})
        elif last is not None:
            if last < self._low:
                yield _sse("gap", {"missed": self._low - last})
            cursor = max(last, self._low)
        elif since is not None:
            if self._low and (not self._log or self._log[0][1] > since):
                yield _sse("gap", {"missed": None})
            cursor = next((id for id, at, *_ in self._log if at >= since), head + 1) - 1
        nows = len(self._nows)
        first = [n for n in (self._now(p.id) for p in self.history.places()) if n["time"] is not None]
        yield from (_sse("now", n) for n in first if wants("now", n))
        while True:
            ready = [m for m in self._log if m[0] > cursor]
            for id, at, kind, data in ready:
                cursor = id
                if wants(kind, data) and (since is None or last is not None or id > head or at >= since):
                    yield _sse(kind, data, id)
            for data in self._nows[nows:]:
                nows += 1
                if wants("now", data):
                    yield _sse("now", data)
            if not ready and nows == len(self._nows) and not self.advance():
                self._idle("the live stream")

    def _idle(self, what: str) -> None:
        """Nothing is left to send: `on_idle` may change that."""
        before = (self._last_id, len(self._nows), sum(self._frames_head.values()), len(self._future))
        if self.on_idle is not None:
            self.on_idle()
        if before == (self._last_id, len(self._nows), sum(self._frames_head.values()), len(self._future)):
            raise FakeExhausted(f"{what} has nothing left to send")

    def _event_stream(self, operation: str, events: Iterator[bytes]) -> httpx.Response:
        faults = self._faults.get(operation, _Faults())
        stop = faults.breaks.popleft() if faults.breaks else None
        extra = list(faults.extra)
        faults.extra.clear()
        body = _Body(self._stream_body(events, stop, extra), self.chunk)
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=body)

    def _stream_body(
        self, events: Iterator[bytes], stop: tuple[int, bytes | None] | None, extra: list[tuple[int, bytes]]
    ) -> Generator[bytes, None, None]:
        self.open_streams += 1
        sent = 0
        try:
            yield b"retry: 3000\n\n"
            while True:
                yield from (text for after, text in extra if after == sent)
                if stop is not None and sent >= stop[0]:
                    if stop[1] is None:
                        raise httpx.ReadError("the connection broke")
                    yield stop[1]
                    return
                yield next(events)
                sent += 1
        finally:
            self.open_streams -= 1

    def _export_log(self, q: dict[str, str]) -> httpx.Response:
        place, kinds = self._place_param(q), _list(q, "kinds", LOGGED)
        lo, hi = self._interval(q, place, None)
        wants = _wants(place, None, kinds, None)
        head = {
            "schema": SCHEMA,
            "unit": {"id": self.header.unit_id or "yard-unit", "name": self.header.unit_name or "Yard unit"},
            "boot": self.boot,
            "time": iso(self._newest()),
            "place": place,
            "from": None if lo is None else iso(lo),
            "to": None if hi is None else iso(hi),
            "kinds": kinds,
        }
        lines: list[dict[str, Any]] = [head]
        for id, at, kind, data in self._log:
            if wants(kind, data) and _between(at, lo, hi):
                lines.append({"id": id, "time": iso(at), "kind": kind, "data": data})
        text = (json.dumps(line, ensure_ascii=False, separators=(",", ":")).encode() + b"\n" for line in lines)
        body = _Body(text, self.chunk)
        return httpx.Response(200, headers={"Content-Type": "application/x-ndjson"}, stream=body)

    # ---- parameters and pages ----------------------------------------------------------------------------------------
    def _place_param(self, q: dict[str, str]) -> str | None:
        return _choice(q, "place", tuple(p.id for p in self.history.places()))

    def _stream_param(self, q: dict[str, str]) -> str | None:
        return _choice(q, "stream", tuple(s.id for s in self.history.streams()))

    def _where(self, q: dict[str, str]) -> tuple[str | None, str | None]:
        """The place and the stream, which must fit each other."""
        place, stream = self._place_param(q), self._stream_param(q)
        if place is not None and self._place_of(stream) not in (None, place):
            raise _bad("stream", f"stream {stream!r} is not at place {place!r}")
        return place, stream

    def _time(self, q: dict[str, str], name: str, place: str | None, stream: str | None) -> datetime | None:
        return None if name not in q else self.history.time(q[name], name, place, stream)

    def _interval(
        self, q: dict[str, str], place: str | None, stream: str | None
    ) -> tuple[datetime | None, datetime | None]:
        lo, hi = self._time(q, "from", place, stream), self._time(q, "to", place, stream)
        if lo is not None and hi is not None and lo > hi:
            raise _bad("from", f"from ({iso(lo)}) is after to ({iso(hi)})")
        return lo, hi

    def _page_start(
        self, q: dict[str, str], operation: str, args: Sequence[str], place: str | None, stream: str | None
    ) -> tuple[datetime | None, datetime | None, tuple[str, str] | None]:
        """The page's interval, and after which item it starts."""
        if "cursor" not in q:
            lo, hi = self._interval(q, place, stream)
            return lo, hi, None
        try:
            binding, start, end, t, id = json.loads(base64.urlsafe_b64decode(q["cursor"]))
        except (ValueError, TypeError):
            raise _bad("cursor", "this is not a cursor of this unit") from None
        if binding != _binding(operation, args, q):
            raise _bad("cursor", "this cursor belongs to another query")
        return _parsed(start), _parsed(end), (t, id)

    def _sorted_page(
        self,
        operation: str,
        q: dict[str, str],
        rows: list[tuple[int, str, dict[str, Any]]],
        after: tuple[str, str] | None,
        down: bool,
        limit: int,
        lo: datetime | None,
        hi: datetime | None,
    ) -> httpx.Response:
        """A page of rows in the order of their time and id (`down`: the newest first)."""
        if after is not None:
            mark = (int(after[0]), after[1])
            rows = [r for r in rows if (r[:2] < mark if down else r[:2] > mark)]
        if down:
            rows = rows[::-1]
        page, more = rows[:limit], len(rows) > limit
        last = (str(page[-1][0]), page[-1][1]) if more else None
        return self._page(operation, (), q, [r[2] for r in page], last, lo, hi)

    def _page(
        self,
        operation: str,
        args: Sequence[str],
        q: dict[str, str],
        items: list[dict[str, Any]],
        last: tuple[str, str] | None,
        lo: datetime | None,
        hi: datetime | None,
    ) -> httpx.Response:
        start, end = None if lo is None else iso(lo), None if hi is None else iso(hi)
        following = None
        if last is not None:
            cursor = json.dumps([_binding(operation, args, q), start, end, *last])
            following = base64.urlsafe_b64encode(cursor.encode()).decode()
        low, high = lo, hi  # the ends as the unit gives them: those given, else the data's
        if lo is None or hi is None:
            with contextlib.suppress(OutdoorsError):
                first, newest = self.history.bounds(q.get("place"), args[0] if args else q.get("stream"))
                low, high = lo or first, hi or newest
                if low > high:  # all the data lies beyond the one given: both are that one
                    low = high = hi if lo is None else lo
        ends = [None if t is None else iso(t) for t in (low, high)]
        return _json({"items": items, "next": following, "from": ends[0], "to": ends[1]})


# ---- small parts -----------------------------------------------------------------------------------------------------
def _snake(name: str) -> str:
    return re.sub("([A-Z])", lambda m: "_" + m[1].lower(), name)


def _route(method: str, path: str) -> tuple[str, list[str], tuple[str, ...]]:
    """The operation of a path, its arguments and the parameters it takes."""
    if method not in ("GET", "HEAD", "OPTIONS"):
        raise _Problem(405, "method_not_allowed", "only GET, HEAD, OPTIONS")
    if path == BASE:
        path = f"{BASE}/"
    parts = path.removeprefix(BASE).split("/") if path.startswith(BASE) else []
    for operation, (template, allowed) in OPERATIONS.items():
        wanted = template.split("/")
        if len(wanted) == len(parts) and all(
            w == p or (w[:1] == "{" and p) for w, p in zip(wanted, parts, strict=True)
        ):
            return operation, [unquote(p) for w, p in zip(wanted, parts, strict=True) if w[:1] == "{"], allowed
    raise _Problem(404, "not_found", "there is nothing here")


def _read_params(query: str, allowed: Sequence[str]) -> dict[str, str]:
    q: dict[str, str] = {}
    for name, value in parse_qsl(query, keep_blank_values=True):
        if name not in allowed:
            raise _bad(name, f"unknown parameter {name!r}")
        if name in q:
            raise _bad(name, f"{name} is given more than once")
        if not value:
            raise _bad(name, f"{name} is empty")
        q[name] = value
    return q


def _choice(q: Mapping[str, str], name: str, values: Sequence[str]) -> str | None:
    v = q.get(name)
    if v is not None and v not in values:
        raise _bad(name, f"{name} is {', '.join(values)}, not {v!r}")
    return v


def _list(q: Mapping[str, str], name: str, values: Sequence[str]) -> list[str]:
    given = q[name].split(",") if name in q else list(values)
    for v in given:
        if v not in values or given.count(v) > 1:
            raise _bad(name, f"{name} takes {', '.join(values)}, not {q[name]!r}")
    return given


def _layers(q: Mapping[str, str]) -> list[str]:
    return _list({"layers": q.get("layers", "clean")}, "layers", ("clean", "raw"))


def _with_layers(frame: dict[str, Any], layers: Sequence[str]) -> dict[str, Any]:
    if "raw" in layers:
        return {"raw": None, **frame}
    return {k: v for k, v in frame.items() if k != "raw"}


def _whole(q: Mapping[str, str], name: str, default: int, most: int) -> int:
    v = q.get(name)
    if v is None:
        return default
    if not re.fullmatch("[0-9]{1,9}", v) or not 1 <= int(v) <= most:
        raise _bad(name, f"{name} is a whole number from 1 to {most}, not {v!r}")
    return int(v)


def _descending(q: Mapping[str, str]) -> bool:
    """Whether a list is asked for the newest first."""
    return _choice(q, "order", ("asc", "desc")) == "desc"


def _seconds(q: Mapping[str, str], name: str, most: float) -> float | None:
    v = q.get(name)
    if v is None:
        return None
    if not re.fullmatch(r"[0-9]{1,9}(\.[0-9]{1,20})?", v) or float(v) > most:
        raise _bad(name, f"{name} is a number of seconds from 0 to {most:g}, not {v!r}")
    return float(v)


def _between(t: datetime, lo: datetime | None, hi: datetime | None) -> bool:
    return (lo is None or t >= lo) and (hi is None or to_ms(t) <= last_ms(hi))


def _parsed(text: Any) -> datetime | None:
    return parse_time(text) if isinstance(text, str) else None


def _binding(operation: str, args: Sequence[str], q: Mapping[str, str]) -> int:
    """What a cursor belongs to: the operation and all its parameters but the cursor and the page's length."""
    given = sorted((k, v) for k, v in q.items() if k not in ("cursor", "limit"))
    return zlib.crc32(json.dumps([operation, list(args), given]).encode())


def _sse(event: str, data: dict[str, Any], id: int | None = None) -> bytes:
    number = "" if id is None else f"id: {id}\n"
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"{number}event: {event}\ndata: {text}\n\n".encode()


def _json(data: Any) -> httpx.Response:
    return httpx.Response(200, json=data)


def _state(brief: Any) -> str | None:
    return None if brief is None else brief.state


def _straight(visit: Visit) -> list[dict[str, Any]]:
    """A path nobody measured: a straight line of two points."""
    ends = (visit.start, visit.end or visit.start)
    return [
        {
            "time": iso(t),
            "x": float(i),
            "y": 0.0,
            "heading_deg": 0.0,
            "speed_mps": None,
            "cameras": [c.stream for c in visit.cameras],
            "mode": "observed",
        }
        for i, t in enumerate(ends)
    ]


def _wants(
    place: str | None, stream: str | None, kinds: Sequence[str], at: str | None
) -> Callable[[str, dict[str, Any]], bool]:
    """Which messages a stream of the unit is asked for (UNIT.md, 8.2)."""

    def wants(kind: str, data: dict[str, Any]) -> bool:
        about = data["visit"] if kind == "visit" else data
        if kind not in kinds or (place is not None and about.get("place") != place):
            return False
        if stream is None:
            return True
        if kind == "visit":
            return any(c.get("stream") == stream for c in about.get("cameras") or ())
        if kind == "alignment":
            return any(s.get("stream") == stream for s in data.get("streams") or ())
        if kind == "now":
            return data.get("place") == at
        return data.get("id" if kind == "stream" else "stream") == stream

    return wants
