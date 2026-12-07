"""The API's operations as calls: the path, the parameters, and how the reply is read (SDK-DESIGN.md, 3.3).

A call does nothing by itself; `_flow` sends it. So the sync and the async client share every path and every parameter.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Generic, TypeVar
from urllib.parse import quote

from ._json import decode_error, loads, read_text
from .errors import OutdoorsError
from .models import (
    Alignment,
    Counts,
    Event,
    Frame,
    Health,
    Metric,
    Now,
    Page,
    Path,
    Place,
    Root,
    Stream,
    Visit,
)
from .text import NO_NAMES, Names, describe_picture
from .times import TimeLike, iso, parse_time, time_param

T = TypeVar("T")
U = TypeVar("U")

BASE = "/api/v3"
PAGE = 200
"""The largest page the API gives."""
_METRIC = re.compile(r"([A-Za-z_:][\w:]*) ?(?:\{(.*)\})?[ \t]+(\S+)", re.ASCII)
_LABEL = re.compile(r'[ ,]*([A-Za-z_]\w*)="((?:[^"\\]|\\.)*)"[ ,]*', re.ASCII)
_ESCAPED = re.compile(r'\\(["\\n])')
_NUMBER = re.compile(r"[+-]?(?:(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?|inf(?:inity)?|nan)", re.ASCII | re.IGNORECASE)

Layers = Sequence[str] | None
Kinds = Sequence[str] | None


@dataclass(frozen=True)
class Reply:
    """An HTTP reply, whole."""

    status: int
    headers: Mapping[str, str]
    content: bytes


@dataclass(frozen=True)
class Picture:
    """A picture (JPEG)."""

    jpeg: bytes = field(repr=False)
    time: datetime | None = None
    """When it was taken; `None` when the unit does not say."""
    source: str = ""
    """The stream, or the visit and the moment."""

    def describe(self) -> str:
        """One line of plain English."""
        return describe_picture(self.source, self.time, len(self.jpeg))

    def to_dict(self) -> dict[str, Any]:
        """The same as data, without the picture itself."""
        return {"source": self.source, "time": None if self.time is None else iso(self.time), "bytes": len(self.jpeg)}

    def save(self, path: str) -> None:
        """Write the picture to a file."""
        with open(path, "wb") as fh:
            fh.write(self.jpeg)


@dataclass(frozen=True)
class Metrics:
    """The unit's metrics: as it sent them, and read."""

    text: str
    items: tuple[Metric, ...]


@dataclass(frozen=True)
class Call(Generic[T]):
    """One request."""

    operation: str
    path: str
    read: Callable[[Reply], T]
    params: tuple[tuple[str, str], ...] = ()
    headers: tuple[tuple[str, str], ...] = ()
    accept: str = "application/json"

    def with_param(self, name: str, value: str) -> Call[T]:
        """The same call with another parameter."""
        return replace(self, params=(*(p for p in self.params if p[0] != name), (name, value)))

    def with_header(self, name: str, value: str) -> Call[T]:
        """The same call with another header."""
        return replace(self, headers=(*self.headers, (name, value)))


def short(v: Any) -> str:
    """A parameter's value as text, a number as short as possible."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() else repr(float(v))  # numpy's float64 writes itself `np.float64(2.5)`
    return str(v)


def _params(**given: Any) -> tuple[tuple[str, str], ...]:
    """What was given (`from_` is `from`); a list is joined with commas."""
    out = []
    for name, v in given.items():
        if v is None:
            continue
        text = ",".join(v) if isinstance(v, (list, tuple)) else short(v)
        out.append((name.rstrip("_"), text))
    return tuple(out)


def _time(value: TimeLike | None, field: str) -> str | None:
    return None if value is None else time_param(value, field)


def _json(reply: Reply, what: str) -> Any:
    try:
        return loads(reply.content.decode("utf-8-sig"))
    except ValueError as e:
        raise decode_error(f"{what}: the reply is not JSON ({e})") from None


def _get(operation: str, path: str, read: Callable[[Any], T], params: tuple[tuple[str, str], ...] = ()) -> Call[T]:
    return Call(operation, path, lambda reply: read(_json(reply, operation)), params)


def _seg(name: str) -> str:
    return quote(name, safe="")


def _page(read: Callable[[Any], U]) -> Callable[[Any], Page[U]]:
    return lambda data: Page.read_items(data, read)


def _items(read: Callable[[Any], U]) -> Callable[[Any], tuple[U, ...]]:
    return lambda data: Page.read_items(data, read).items


def _object(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise decode_error("not a JSON object")
    return data


# ---- the operations, in the order of UNIT.md 8.2 ---------------------------------------------------------------------
def get_root() -> Call[Root]:
    return _get("getRoot", "/", Root.read)


def get_open_api() -> Call[dict[str, Any]]:
    return _get("getOpenApi", "/openapi.json", _object)


def get_health() -> Call[Health]:
    return _get("getHealth", "/health", Health.read)


def get_metrics() -> Call[Metrics]:
    return Call(
        "getMetrics", "/metrics", lambda r: read_metrics(r.content.decode("utf-8", "replace")), accept="text/plain"
    )


def list_streams(place: str | None = None, kind: str | None = None) -> Call[tuple[Stream, ...]]:
    return _get("listStreams", "/streams", _items(Stream.read), _params(place=place, kind=kind))


def get_stream(stream: str) -> Call[Stream]:
    return _get("getStream", f"/streams/{_seg(stream)}", Stream.read)


def list_stream_frames(
    stream: str,
    *,
    from_: TimeLike | None = None,
    to: TimeLike | None = None,
    limit: int | None = None,
    cursor: str | None = None,
    layers: Layers = None,
    every: float | None = None,
) -> Call[Page[Frame]]:
    params = _params(
        from_=_time(from_, "from"), to=_time(to, "to"), limit=limit, cursor=cursor, layers=layers, every=every
    )
    return _get("listStreamFrames", f"/streams/{_seg(stream)}/frames", _page(Frame.read), params)


def get_frame(stream: str, g: int | str = "latest", *, layers: Layers = None) -> Call[Frame]:
    return _get("getFrame", f"/streams/{_seg(stream)}/frames/{_seg(str(g))}", Frame.read, _params(layers=layers))


def stream_frames(stream: str, *, layers: Layers = None, max_s: int | None = None) -> Call[None]:
    params = _params(layers=layers, max_s=max_s)
    return Call("streamFrames", f"/streams/{_seg(stream)}/live", _nothing, params, accept="text/event-stream")


def get_stream_picture(stream: str, *, at: TimeLike | None = None) -> Call[Picture]:
    return Call(
        "getStreamPicture",
        f"/streams/{_seg(stream)}/picture",
        lambda r: _picture(r, stream),
        _params(at=_time(at, "at")),
        accept="image/jpeg",
    )


def list_places() -> Call[tuple[Place, ...]]:
    return _get("listPlaces", "/places", _items(Place.read))


def get_place(place: str) -> Call[Place]:
    return _get("getPlace", f"/places/{_seg(place)}", Place.read)


def get_now(place: str, *, at: TimeLike | None = None, kind: str | None = None, names: Names = NO_NAMES) -> Call[Now]:
    return _get(
        "getNow",
        f"/places/{_seg(place)}/now",
        lambda data: Now.read(data, names),
        _params(at=_time(at, "at"), kind=kind),
    )


def get_alignment(place: str) -> Call[Alignment]:
    return _get("getAlignment", f"/places/{_seg(place)}/alignment", Alignment.read)


def list_visits(
    *,
    place: str | None = None,
    stream: str | None = None,
    kind: str | None = None,
    type: str | None = None,
    load: str | None = None,
    state: str | None = None,
    zone: str | None = None,
    complete: bool | None = None,
    min_s: float | None = None,
    from_: TimeLike | None = None,
    to: TimeLike | None = None,
    order: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> Call[Page[Visit]]:
    params = _params(
        place=place,
        stream=stream,
        kind=kind,
        type=type,
        load=load,
        state=state,
        zone=zone,
        complete=complete,
        min_s=min_s,
        from_=_time(from_, "from"),
        to=_time(to, "to"),
        order=order,
        limit=limit,
        cursor=cursor,
    )
    return _get("listVisits", "/visits", _page(Visit.read), params)


def get_visit(visit: str) -> Call[Visit]:
    return _get("getVisit", f"/visits/{_seg(visit)}", Visit.read)


def get_visit_path(visit: str, *, step: float | None = None) -> Call[Path]:
    return _get("getVisitPath", f"/visits/{_seg(visit)}/path", Path.read, _params(step=step))


def get_visit_picture(visit: str, *, when: str | None = None) -> Call[Picture]:
    moment = {None: "best view", "best": "best view", "arrived": "as it came", "left": "as it left"}.get(
        when, str(when)
    )
    return Call(
        "getVisitPicture",
        f"/visits/{_seg(visit)}/picture",
        lambda r: _picture(r, f"{visit} ({moment})"),
        _params(when=when),
        accept="image/jpeg",
    )


def list_events(
    *,
    place: str | None = None,
    stream: str | None = None,
    visit: str | None = None,
    kind: str | None = None,
    from_: TimeLike | None = None,
    to: TimeLike | None = None,
    order: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
    names: Names = NO_NAMES,
) -> Call[Page[Event]]:
    params = _params(
        place=place,
        stream=stream,
        visit=visit,
        kind=kind,
        from_=_time(from_, "from"),
        to=_time(to, "to"),
        order=order,
        limit=limit,
        cursor=cursor,
    )
    return _get("listEvents", "/events", _page(lambda data: Event.read(data, names)), params)


def get_counts(
    *,
    place: str | None = None,
    kind: str | None = None,
    zone: str | None = None,
    min_s: float | None = None,
    from_: TimeLike | None = None,
    to: TimeLike | None = None,
    bucket: str | None = None,
) -> Call[Counts]:
    params = _params(
        place=place, kind=kind, zone=zone, min_s=min_s, from_=_time(from_, "from"), to=_time(to, "to"), bucket=bucket
    )
    return _get("getCounts", "/counts", Counts.read, params)


def live(
    *,
    place: str | None = None,
    stream: str | None = None,
    kinds: Kinds = None,
    since: TimeLike | None = None,
    max_s: int | None = None,
    last_event_id: int | None = None,
) -> Call[None]:
    params = _params(place=place, stream=stream, kinds=kinds, since=_time(since, "since"), max_s=max_s)
    call = Call("live", "/live", _nothing, params, accept="text/event-stream")
    return call if last_event_id is None else call.with_header("Last-Event-ID", str(last_event_id))


def export_log(
    *,
    place: str | None = None,
    from_: TimeLike | None = None,
    to: TimeLike | None = None,
    kinds: Kinds = None,
) -> Call[None]:
    params = _params(place=place, from_=_time(from_, "from"), to=_time(to, "to"), kinds=kinds)
    return Call("exportLog", "/export", _nothing, params, accept="application/x-ndjson")


# ---- reading replies -------------------------------------------------------------------------------------------------
def _nothing(reply: Reply) -> None:
    """A stream's reply has no body to read at once."""


def _picture(reply: Reply, source: str) -> Picture:
    if not reply.content:
        raise OutdoorsError("decode", f"picture of {source}: the reply is empty", status=reply.status)
    time = read_text(reply.headers.get("X-OM3-Time"))
    return Picture(reply.content, None if time is None else parse_time(time), source)


def read_metrics(text: str) -> Metrics:
    """The Prometheus text format: `name{label="value",...} number`; lines that are not that are left out."""
    items = []
    for line in text.split("\n"):
        m = _METRIC.fullmatch(line.strip(" \t\r"))
        labels = None if m is None else _labels(m[2] or "")
        if m is not None and labels is not None and _NUMBER.fullmatch(m[3]):
            items.append(Metric(m[1], labels, float(m[3])))
    return Metrics(text, tuple(items))


def _labels(text: str) -> dict[str, str] | None:
    """`a="x",b="y"`; `None` when it is not that. A value may hold `\\"`, `\\\\` and `\\n`."""
    out: dict[str, str] = {}
    at = 0
    while at < len(text):
        m = _LABEL.match(text, at)
        if m is None:
            return None
        out[m[1]] = _ESCAPED.sub(lambda e: "\n" if e[1] == "n" else e[1], m[2])
        at = m.end()
    return out
