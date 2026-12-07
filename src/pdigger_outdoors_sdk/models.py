"""The shapes of the unit's API (UNIT.md, section 8.3) as typed, read-only objects.

Reading is lenient (SDK-DESIGN.md, 3.1): a field that is missing, null or of another type reads as `None` (or as an
empty tuple), and an object that lacks one of the few fields it cannot do without is a `decode` error. Every object
keeps the JSON it was read from in `raw`, unknown fields included; `to_dict()` gives a copy of it.

The API's `from` and `to` are `start` and `end` here. Times are `datetime`s in UTC.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Generic, TypeVar

from . import text
from ._json import Reader, decode_error, read_num
from .text import NO_NAMES, Names
from .times import seconds_between

T = TypeVar("T")

__all__ = [
    "Alignment",
    "AlignmentBrief",
    "AlignmentPair",
    "AlignmentStream",
    "CameraView",
    "Cargo",
    "Clock",
    "Colors",
    "CountBucket",
    "Counts",
    "Disagreement",
    "Doubt",
    "Event",
    "Frame",
    "FrameObject",
    "Gate",
    "GateCrossing",
    "Health",
    "Load",
    "Metric",
    "Model",
    "ModelInfo",
    "Now",
    "Page",
    "Path",
    "Person",
    "Place",
    "PlaceCamera",
    "Point",
    "Root",
    "Sighting",
    "Stop",
    "Stream",
    "TrailerLoad",
    "Visit",
    "YardObject",
    "Zone",
    "ZoneStay",
]


@dataclass(frozen=True, kw_only=True)
class Model:
    """What every object of the API has."""

    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)
    """The JSON object as the unit sent it."""

    def to_dict(self) -> dict[str, Any]:
        """A copy of the JSON object as the unit sent it."""
        return copy.deepcopy(self.raw)


# ---- small parts -----------------------------------------------------------------------------------------------------
@dataclass(frozen=True, kw_only=True)
class ModelInfo(Model):
    """The neural network that reads the pictures."""

    name: str | None = None
    version: str | None = None

    @classmethod
    def read(cls, data: Any) -> ModelInfo:
        r = Reader(data, "ModelInfo")
        return cls(name=r.text("name"), version=r.text("version"), raw=r.o)


@dataclass(frozen=True, kw_only=True)
class Clock(Model):
    """Where a stream's times come from."""

    source: str | None = None
    verified: bool | None = None
    """False: the times are nominal (a recording whose true start time is not known)."""

    @classmethod
    def read(cls, data: Any) -> Clock:
        r = Reader(data, "Clock")
        return cls(source=r.text("source"), verified=r.flag("verified"), raw=r.o)


@dataclass(frozen=True, kw_only=True)
class AlignmentBrief(Model):
    """How well a place's cameras are tied together, in short."""

    state: str | None = None
    text: str | None = None

    @classmethod
    def read(cls, data: Any) -> AlignmentBrief:
        r = Reader(data, "AlignmentBrief")
        return cls(state=r.text("state"), text=r.text("text"), raw=r.o)


@dataclass(frozen=True, kw_only=True)
class TrailerLoad(Model):
    """The load of one trailer of a rig of two (`Load.per_trailer`)."""

    position: str
    """`front` or `rear`."""
    state: str | None = None
    """`loaded`, `empty`, `covered`, `hidden` (out of sight), or `None` (not established)."""
    band: tuple[float, float] | None = None
    """How full, in percent: lowest and highest."""
    text: str | None = None
    """The unit's own words, such as `loaded, about 75-100 % full`."""

    @classmethod
    def read(cls, data: Any) -> TrailerLoad:
        r = Reader(data, "TrailerLoad")
        band = r.nums("band", 2)
        return cls(
            position=r.need_text("position"),
            state=r.text("state"),
            band=None if band is None else (band[0], band[1]),
            text=r.text("text"),
            raw=r.o,
        )


@dataclass(frozen=True, kw_only=True)
class Load(Model):
    """What a vehicle carries in the bed, as seen."""

    state: str | None = None
    """`loaded`, `empty`, `covered` (under a sheet), `hidden` (out of sight), or `None` (not established)."""
    band: tuple[float, float] | None = None
    """How full, in percent: lowest and highest."""
    sure: float | None = None
    """How sure the unit is, 0 to 1."""
    text: str | None = None
    per_trailer: tuple[TrailerLoad, ...] = ()
    """Of a rig of two trailers whose load is established: each trailer's load, front first; else empty."""

    @classmethod
    def read(cls, data: Any) -> Load:
        r = Reader(data, "Load")
        band = r.nums("band", 2)
        return cls(
            state=r.text("state"),
            band=None if band is None else (band[0], band[1]),
            sure=r.num("sure"),
            text=r.text("text"),
            per_trailer=r.many("per_trailer", TrailerLoad.read),
            raw=r.o,
        )


@dataclass(frozen=True, kw_only=True)
class Cargo(Model):
    """What kind of cargo it is, and how many block trays when it is those."""

    kind: str | None = None
    count: int | None = None
    fixed: bool = False
    """Whether the count is settled for the visit."""
    text: str | None = None

    @classmethod
    def read(cls, data: Any) -> Cargo:
        r = Reader(data, "Cargo")
        return cls(
            kind=r.text("kind"),
            count=r.whole("count"),
            fixed=r.flag("fixed") or False,
            text=r.text("text"),
            raw=r.o,
        )


# ---- streams and places ----------------------------------------------------------------------------------------------
@dataclass(frozen=True, kw_only=True)
class Stream(Model):
    """One camera's view over time: a live camera, or a recording gathered earlier."""

    id: str
    name: str | None = None
    place: str | None = None
    kind: str | None = None
    """`camera` or `recording`."""
    state: str | None = None
    """`live`, `connecting`, `no_signal`, `offline`, `idle`, `replaying` or `stored`."""
    state_since: datetime | None = None
    fps: float | None = None
    """Frames a second, measured over the last 10 s."""
    width: int | None = None
    height: int | None = None
    start: datetime | None = None
    """The first data there is (the API's `from`)."""
    end: datetime | None = None
    """The newest data there is (the API's `to`)."""
    duration_s: float | None = None
    clock: Clock | None = None
    calibrated: bool | None = None
    """Whether the camera's place in the yard was measured."""
    picture: bool = False
    """Whether there are pictures of it."""
    visits: int | None = None
    """How many visits it saw."""
    model: str | None = None
    """The name of the neural network that reads its pictures."""

    @classmethod
    def read(cls, data: Any) -> Stream:
        r = Reader(data, "Stream")
        return cls(
            id=r.need_text("id"),
            name=r.text("name"),
            place=r.text("place"),
            kind=r.text("kind"),
            state=r.text("state"),
            state_since=r.time("state_since"),
            fps=r.num("fps"),
            width=r.whole("width"),
            height=r.whole("height"),
            start=r.time("from"),
            end=r.time("to"),
            duration_s=r.num("duration_s"),
            clock=r.one("clock", Clock.read),
            calibrated=r.flag("calibrated"),
            picture=r.flag("picture") or False,
            visits=r.whole("visits"),
            model=_model_name(r),
            raw=r.o,
        )

    def describe(self) -> str:
        """One line of plain English."""
        return text.describe_stream(self)


@dataclass(frozen=True, kw_only=True)
class Zone(Model):
    """A marked area of a place, such as the scale."""

    id: str
    name: str | None = None
    polygon: tuple[tuple[float, float], ...] = ()

    @classmethod
    def read(cls, data: Any) -> Zone:
        r = Reader(data, "Zone")
        return cls(id=r.need_text("id"), name=r.text("name"), polygon=_points(r, "polygon"), raw=r.o)


@dataclass(frozen=True, kw_only=True)
class Gate(Model):
    """A marked line of a place, such as a barrier."""

    id: str
    name: str | None = None
    line: tuple[tuple[float, float], ...] = ()

    @classmethod
    def read(cls, data: Any) -> Gate:
        r = Reader(data, "Gate")
        return cls(id=r.need_text("id"), name=r.text("name"), line=_points(r, "line"), raw=r.o)


@dataclass(frozen=True, kw_only=True)
class PlaceCamera(Model):
    """Where a camera stands and where it looks, in the place's coordinates."""

    stream: str
    x: float | None = None
    y: float | None = None
    height: float | None = None
    fov_deg: float | None = None
    looks_deg: float | None = None

    @classmethod
    def read(cls, data: Any) -> PlaceCamera:
        r = Reader(data, "PlaceCamera")
        return cls(
            stream=r.need_text("stream"),
            x=r.num("x"),
            y=r.num("y"),
            height=r.num("height"),
            fov_deg=r.num("fov_deg"),
            looks_deg=r.num("looks_deg"),
            raw=r.o,
        )


@dataclass(frozen=True, kw_only=True)
class Place(Model):
    """One location of the yard, seen by one or more streams."""

    id: str
    name: str | None = None
    units: str | None = None
    """`m`, `relative`, or `None`."""
    streams: tuple[str, ...] = ()
    live: bool | None = None
    start: datetime | None = None
    end: datetime | None = None
    zones: tuple[Zone, ...] = ()
    gates: tuple[Gate, ...] = ()
    cameras: tuple[PlaceCamera, ...] = ()
    alignment: AlignmentBrief | None = None

    @classmethod
    def read(cls, data: Any) -> Place:
        r = Reader(data, "Place")
        return cls(
            id=r.need_text("id"),
            name=r.text("name"),
            units=r.text("units"),
            streams=r.texts("streams"),
            live=r.flag("live"),
            start=r.time("from"),
            end=r.time("to"),
            zones=r.many("zones", Zone.read),
            gates=r.many("gates", Gate.read),
            cameras=r.many("cameras", PlaceCamera.read),
            alignment=r.one("alignment", AlignmentBrief.read),
            raw=r.o,
        )

    def describe(self) -> str:
        """One line of plain English."""
        return text.describe_place(self)


# ---- now -------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True, kw_only=True)
class YardObject(Model):
    """A vehicle or a person at a place (the API's `Object`)."""

    id: str
    visit: str | None = None
    kind: str | None = None
    """`vehicle` or `person`."""
    type: str | None = None
    label: str | None = None
    type_sure: float | None = None
    description: str | None = None
    x: float | None = None
    y: float | None = None
    """Where it is, in the place's coordinates. Both as a pair: `position`."""
    heading_deg: float | None = None
    size_m: tuple[float, float, float] | None = None
    """Length, width, height."""
    speed_mps: float | None = None
    state: str | None = None
    """`moving`, `standing` or `unknown`."""
    since: datetime | None = None
    """When its present state (moving, standing) began."""
    seen: datetime | None = None
    """When it was last seen."""
    cameras: tuple[str, ...] = ()
    """The streams that see it now."""
    tracks: dict[str, str] = field(default_factory=dict)
    boxes: dict[str, tuple[float, float, float, float]] = field(default_factory=dict)
    zones: tuple[str, ...] = ()
    load: Load | None = None
    cargo: Cargo | None = None

    @property
    def position(self) -> tuple[float, float] | None:
        """Where it is, as a pair (x, y); `None` when that is not known."""
        return _pair(self.x, self.y)

    @classmethod
    def read(cls, data: Any) -> YardObject:
        r = Reader(data, "Object")
        position = Reader(r.obj("position") or {}, "Object.position")
        size = r.nums("size_m", 3)
        boxes: dict[str, tuple[float, float, float, float]] = {}
        sent = Reader(r.obj("boxes") or {}, "Object.boxes")
        for stream in sent.o:
            box = sent.nums(stream, 4)
            if box is not None:
                boxes[stream] = (box[0], box[1], box[2], box[3])
        return cls(
            id=r.need_text("id"),
            visit=r.text("visit"),
            kind=r.text("kind"),
            type=r.text("type"),
            label=r.text("label"),
            type_sure=r.num("type_sure"),
            description=r.text("description"),
            x=position.num("x"),
            y=position.num("y"),
            heading_deg=r.num("heading_deg"),
            size_m=None if size is None else (size[0], size[1], size[2]),
            speed_mps=r.num("speed_mps"),
            state=r.text("state"),
            since=r.time("since"),
            seen=r.time("seen"),
            cameras=r.texts("cameras"),
            tracks={k: v for k, v in (r.obj("tracks") or {}).items() if isinstance(v, str)},
            boxes=boxes,
            zones=r.texts("zones"),
            load=r.one("load", Load.read),
            cargo=r.one("cargo", Cargo.read),
            raw=r.o,
        )


@dataclass(frozen=True, kw_only=True)
class Now(Model):
    """What is at a place at one time."""

    place: str
    time: datetime | None = None
    """`None`: the place has no data yet."""
    live: bool = False
    """False: what the history holds for that time."""
    age_s: float | None = None
    vehicles: int
    people: int
    objects: tuple[YardObject, ...] = ()
    alignment: AlignmentBrief | None = None
    names: Names = field(default=NO_NAMES, repr=False, compare=False)

    @classmethod
    def read(cls, data: Any, names: Names = NO_NAMES) -> Now:
        r = Reader(data, "Now")
        objects = r.many("objects", YardObject.read)
        vehicles, people = r.whole("vehicles"), r.whole("people")
        return cls(
            place=r.need_text("place"),
            time=r.time("time"),
            live=r.flag("live") or False,
            age_s=r.num("age_s"),
            vehicles=sum(o.kind == "vehicle" for o in objects) if vehicles is None else vehicles,
            people=sum(o.kind == "person" for o in objects) if people is None else people,
            objects=objects,
            alignment=r.one("alignment", AlignmentBrief.read),
            names=names,
            raw=r.o,
        )

    def describe(self) -> str:
        """Plain English: a line for the place and one for everything there."""
        return text.describe_now(self, self.names)


# ---- visits ----------------------------------------------------------------------------------------------------------
@dataclass(frozen=True, kw_only=True)
class Colors(Model):
    """The colours of a vehicle."""

    cab: str | None = None
    body: str | None = None

    @classmethod
    def read(cls, data: Any) -> Colors:
        r = Reader(data, "Colors")
        return cls(cab=r.text("cab"), body=r.text("body"), raw=r.o)


@dataclass(frozen=True, kw_only=True)
class Sighting(Model):
    """How something came or left: when, and whether that was seen."""

    time: datetime | None = None
    seen: bool | None = None
    """Whether it was seen coming (or leaving) at an edge of a view."""
    edge: str | None = None
    stream: str | None = None
    load: Load | None = None

    @classmethod
    def read(cls, data: Any) -> Sighting:
        r = Reader(data, "Sighting")
        return cls(
            time=r.time("time"),
            seen=r.flag("seen"),
            edge=r.text("edge"),
            stream=r.text("stream"),
            load=r.one("load", Load.read),
            raw=r.o,
        )


@dataclass(frozen=True, kw_only=True)
class Stop(Model):
    """A stretch of standing still."""

    start: datetime
    end: datetime | None = None
    duration_s: float | None = None
    zone: str | None = None

    @classmethod
    def read(cls, data: Any) -> Stop:
        r = Reader(data, "Stop")
        start, end = r.need_time("start"), r.time("end")
        return cls(start=start, end=end, duration_s=_duration(r, start, end), zone=r.text("zone"), raw=r.o)


@dataclass(frozen=True, kw_only=True)
class ZoneStay(Model):
    """A stretch inside a zone."""

    zone: str
    start: datetime
    end: datetime | None = None
    duration_s: float | None = None
    whole: bool | None = None
    """Whether the whole vehicle was inside."""

    @classmethod
    def read(cls, data: Any) -> ZoneStay:
        r = Reader(data, "ZoneStay")
        start, end = r.need_time("start"), r.time("end")
        return cls(
            zone=r.need_text("zone"),
            start=start,
            end=end,
            duration_s=_duration(r, start, end),
            whole=r.flag("whole"),
            raw=r.o,
        )


@dataclass(frozen=True, kw_only=True)
class GateCrossing(Model):
    """A line that was crossed."""

    time: datetime
    gate: str | None = None
    """The place's gate; `None`: the line drawn in a camera's own picture."""
    direction: str | None = None
    """`left_to_right` or `right_to_left`."""

    @classmethod
    def read(cls, data: Any) -> GateCrossing:
        r = Reader(data, "GateCrossing")
        return cls(time=r.need_time("time"), gate=r.text("gate"), direction=r.text("direction"), raw=r.o)


@dataclass(frozen=True, kw_only=True)
class CameraView(Model):
    """One camera's part in a visit."""

    stream: str
    start: datetime | None = None
    end: datetime | None = None
    tracks: tuple[str, ...] = ()
    share: float | None = None
    """The share of the visit this camera saw, 0 to 1."""

    @classmethod
    def read(cls, data: Any) -> CameraView:
        r = Reader(data, "CameraView")
        return cls(
            stream=r.need_text("stream"),
            start=r.time("start"),
            end=r.time("end"),
            tracks=r.texts("tracks"),
            share=r.num("share"),
            raw=r.o,
        )


@dataclass(frozen=True, kw_only=True)
class Doubt(Model):
    """Something about a visit that is not sure, or a note about it."""

    code: str
    text: str | None = None

    @classmethod
    def read(cls, data: Any) -> Doubt:
        r = Reader(data, "Doubt")
        return cls(code=r.need_text("code"), text=r.text("text"), raw=r.o)


@dataclass(frozen=True, kw_only=True)
class Person(Model):
    """What a person wears and does. `True` worn, `False` not worn, `None` not known."""

    hi_vis: bool | None = None
    hard_hat: bool | None = None
    posture: str | None = None

    @classmethod
    def read(cls, data: Any) -> Person:
        r = Reader(data, "Person")
        return cls(hi_vis=_worn(r, "hi_vis"), hard_hat=_worn(r, "hard_hat"), posture=r.text("posture"), raw=r.o)


@dataclass(frozen=True, kw_only=True)
class Visit(Model):
    """One vehicle's or person's stay at a place, from first to last seen."""

    id: str
    place: str | None = None
    kind: str | None = None
    """`vehicle` or `person`."""
    state: str
    """`open`, `closed` or `merged` (it turned out to be part of `merged_into`)."""
    merged_into: str | None = None
    start: datetime
    end: datetime | None = None
    duration_s: float | None = None
    type: str | None = None
    label: str | None = None
    type_sure: float | None = None
    description: str | None = None
    colors: Colors | None = None
    trailers: int | None = None
    arrived: Sighting | None = None
    left: Sighting | None = None
    load: Load | None = None
    load_change: str | None = None
    """What happened to the load here: `loaded_here`, `unloaded_here`, `none`, or `None` (not known)."""
    cargo: Cargo | None = None
    stops: tuple[Stop, ...] = ()
    zones: tuple[ZoneStay, ...] = ()
    gates: tuple[GateCrossing, ...] = ()
    cameras: tuple[CameraView, ...] = ()
    path_m: float | None = None
    top_speed_mps: float | None = None
    complete: bool = False
    """Closed, and nothing in doubt (notes do not count)."""
    doubts: tuple[Doubt, ...] = ()
    """Visit doubts and assembly notes. The note codes are listed in `text.NOTES`."""
    notes: tuple[Doubt, ...] = ()
    """What else to know about it."""
    person: Person | None = None
    """Of a person."""
    source: str | None = None
    """`unit`, or `precomputed` (imported from a day analysed earlier)."""
    model: str | None = None
    picture: bool = False
    rev: int | None = None
    """Goes up with every change of the visit."""

    @classmethod
    def read(cls, data: Any) -> Visit:
        r = Reader(data, "Visit")
        start, end = r.need_time("start"), r.time("end")
        state, doubts = r.need_text("state"), r.many("doubts", Doubt.read)
        complete = r.flag("complete")
        return cls(
            id=r.need_text("id"),
            place=r.text("place"),
            kind=r.text("kind"),
            state=state,
            merged_into=r.text("merged_into"),
            start=start,
            end=end,
            duration_s=_duration(r, start, end),
            type=r.text("type"),
            label=r.text("label"),
            type_sure=r.num("type_sure"),
            description=r.text("description"),
            colors=r.one("colors", Colors.read),
            trailers=r.whole("trailers"),
            arrived=r.one("arrived", Sighting.read),
            left=r.one("left", Sighting.read),
            load=r.one("load", Load.read),
            load_change=r.text("load_change"),
            cargo=r.one("cargo", Cargo.read),
            stops=r.many("stops", Stop.read),
            zones=r.many("zones", ZoneStay.read),
            gates=r.many("gates", GateCrossing.read),
            cameras=r.many("cameras", CameraView.read),
            path_m=r.num("path_m"),
            top_speed_mps=r.num("top_speed_mps"),
            complete=state == "closed" and all(d.code in text.NOTES for d in doubts) if complete is None else complete,
            doubts=doubts,
            notes=r.many("notes", Doubt.read),
            person=r.one("person", Person.read),
            source=r.text("source"),
            model=_model_name(r),
            picture=r.flag("picture") or False,
            rev=r.whole("rev"),
            raw=r.o,
        )

    def describe(self, names: Names = NO_NAMES) -> str:
        """Plain English: a line for the visit, then what happened in it."""
        return text.describe_visit(self, names)


@dataclass(frozen=True, kw_only=True)
class Event(Model):
    """Something that happened at a time."""

    time: datetime
    kind: str
    """`arrived`, `left`, `moving`, `stopped`, `reversing`, `entered`, `exited`, `crossed`, `load`, `type`, `cargo`,
    `stream_up`, `stream_down`, `aligned` or `alignment_weak`."""
    id: str | None = None
    place: str | None = None
    visit: str | None = None
    object: str | None = None
    zone: str | None = None
    gate: str | None = None
    stream: str | None = None
    text: str | None = None
    """The unit's own words."""
    data: dict[str, Any] = field(default_factory=dict)
    """What belongs to the kind; the fields below are read from it."""
    seen: bool | None = None
    """Of `arrived` and `left`: whether it was seen coming (or leaving) at an edge of a view."""
    duration_s: float | None = None
    """Of `left` the stay, of `exited` the time in the zone, of `moving` the stop that ended."""
    direction: str | None = None
    """Of `crossed`."""
    type: str | None = None
    """Of `type`."""
    load: Load | None = None
    """Of `load`: the load that was made out."""
    load_change: str | None = None
    """Of `load`: `loaded_here` or `unloaded_here`."""
    cargo: Cargo | None = None
    """Of `cargo`."""
    state: str | None = None
    """Of `aligned` and `alignment_weak`: the alignment's state."""
    reason: str | None = None
    """Of `stream_up` and `stream_down`: why, in words."""
    names: Names = field(default=NO_NAMES, repr=False, compare=False)

    @classmethod
    def read(cls, data: Any, names: Names = NO_NAMES) -> Event:
        r = Reader(data, "Event")
        number, kind = r.whole("id"), r.need_text("kind")
        more = Reader(r.obj("data") or {}, "Event.data")
        return cls(
            time=r.need_time("time"),
            kind=kind,
            id=r.text("id") if number is None else str(number),
            place=r.text("place"),
            visit=r.text("visit"),
            object=r.text("object"),
            zone=r.text("zone"),
            gate=r.text("gate"),
            stream=r.text("stream"),
            text=r.text("text"),
            data=more.o,
            seen=more.flag("seen"),
            duration_s=more.num("stopped_s" if kind == "moving" else "duration_s"),
            direction=more.text("direction"),
            type=more.text("type"),
            load=more.one("load", Load.read),
            load_change=more.text("load_change"),
            cargo=more.one("cargo", Cargo.read),
            state=more.text("state"),
            reason=more.text("reason"),
            names=names,
            raw=r.o,
        )

    def describe(self) -> str:
        """One line of plain English."""
        return text.describe_event(self, self.names)


@dataclass(frozen=True, kw_only=True)
class Point(Model):
    """Where a visit's object was at a time."""

    time: datetime
    x: float | None = None
    y: float | None = None
    heading_deg: float | None = None
    speed_mps: float | None = None
    cameras: tuple[str, ...] = ()
    mode: str | None = None
    """`observed`, or `held` (nobody saw it in that moment)."""

    @classmethod
    def read(cls, data: Any) -> Point:
        r = Reader(data, "Point")
        return cls(
            time=r.need_time("time"),
            x=r.num("x"),
            y=r.num("y"),
            heading_deg=r.num("heading_deg"),
            speed_mps=r.num("speed_mps"),
            cameras=r.texts("cameras"),
            mode=r.text("mode"),
            raw=r.o,
        )


@dataclass(frozen=True, kw_only=True)
class Path(Model):
    """The way a visit's object took."""

    visit: str
    units: str | None = None
    points: tuple[Point, ...] = ()

    @classmethod
    def read(cls, data: Any) -> Path:
        r = Reader(data, "Path")
        return cls(visit=r.need_text("visit"), units=r.text("units"), points=r.many("points", Point.read), raw=r.o)


# ---- alignment -------------------------------------------------------------------------------------------------------
@dataclass(frozen=True, kw_only=True)
class Disagreement(Model):
    """How far apart two cameras place the same objects: the middle value before and after the correction, and the
    distance nine in ten stay under."""

    before: float | None = None
    after: float | None = None
    p90: float | None = None

    @classmethod
    def read(cls, data: Any) -> Disagreement:
        r = Reader(data, "Disagreement")
        return cls(before=r.num("before"), after=r.num("after"), p90=r.num("p90"), raw=r.o)


@dataclass(frozen=True, kw_only=True)
class AlignmentStream(Model):
    """How one stream is tied to the place."""

    stream: str
    role: str | None = None
    """`reference` or `member`."""
    state: str | None = None
    method: str | None = None
    """`calibrated`, `learned` or `None`."""
    reason: str | None = None
    clock_offset_s: float | None = None
    clock_state: str | None = None
    """`fixed`, `measured` or `not_identifiable`."""
    range_scale: float | None = None
    shift_m: tuple[float, float] | None = None
    rotation_deg: float | None = None
    disagreement: Disagreement | None = None
    """The API's `disagreement_m`."""
    shared_objects: int | None = None
    shared_s: float | None = None

    @classmethod
    def read(cls, data: Any) -> AlignmentStream:
        r = Reader(data, "AlignmentStream")
        shift = r.nums("shift_m", 2)
        return cls(
            stream=r.need_text("stream"),
            role=r.text("role"),
            state=r.text("state"),
            method=r.text("method"),
            reason=r.text("reason"),
            clock_offset_s=r.num("clock_offset_s"),
            clock_state=r.text("clock_state"),
            range_scale=r.num("range_scale"),
            shift_m=None if shift is None else (shift[0], shift[1]),
            rotation_deg=r.num("rotation_deg"),
            disagreement=r.one("disagreement_m", Disagreement.read),
            shared_objects=r.whole("shared_objects"),
            shared_s=r.num("shared_s"),
            raw=r.o,
        )


@dataclass(frozen=True, kw_only=True)
class AlignmentPair(Model):
    """How well two streams agree."""

    a: str
    b: str
    shared_objects: int | None = None
    shared_s: float | None = None
    median_m: float | None = None
    p90_m: float | None = None
    state: str | None = None

    @classmethod
    def read(cls, data: Any) -> AlignmentPair:
        r = Reader(data, "AlignmentPair")
        return cls(
            a=r.need_text("a"),
            b=r.need_text("b"),
            shared_objects=r.whole("shared_objects"),
            shared_s=r.num("shared_s"),
            median_m=r.num("median_m"),
            p90_m=r.num("p90_m"),
            state=r.text("state"),
            raw=r.o,
        )


@dataclass(frozen=True, kw_only=True)
class Alignment(Model):
    """How a place's streams are tied together in time and space."""

    place: str
    state: str
    """`single`, `learning`, `aligned`, `weak`, `failed` or `off`."""
    reference: str | None = None
    units: str | None = None
    updated: datetime | None = None
    text: str | None = None
    streams: tuple[AlignmentStream, ...] = ()
    pairs: tuple[AlignmentPair, ...] = ()

    @classmethod
    def read(cls, data: Any) -> Alignment:
        r = Reader(data, "Alignment")
        return cls(
            place=r.need_text("place"),
            state=r.need_text("state"),
            reference=r.text("reference"),
            units=r.text("units"),
            updated=r.time("updated"),
            text=r.text("text"),
            streams=r.many("streams", AlignmentStream.read),
            pairs=r.many("pairs", AlignmentPair.read),
            raw=r.o,
        )

    def describe(self) -> str:
        """Plain English: a line for the place and one for every camera tied to its reference."""
        return text.describe_alignment(self)


# ---- frames ----------------------------------------------------------------------------------------------------------
@dataclass(frozen=True, kw_only=True)
class FrameObject(Model):
    """One object as one stream sees it in one frame."""

    id: str
    object: str | None = None
    """The id of the place's object it belongs to."""
    kind: str | None = None
    type: str | None = None
    label: str | None = None
    box: tuple[float, float, float, float] | None = None
    """Left, top, right, bottom, as shares of the picture (0 to 1)."""
    mode: str | None = None
    score: float | None = None
    x: float | None = None
    y: float | None = None
    heading_deg: float | None = None
    size_m: tuple[float, float, float] | None = None
    action: str | None = None
    load: dict[str, Any] | None = None
    """What the model itself says about the load (not the `Load` of a visit)."""

    @property
    def position(self) -> tuple[float, float] | None:
        """Where it is, as a pair (x, y); `None` when that is not known."""
        return _pair(self.x, self.y)

    @classmethod
    def read(cls, data: Any) -> FrameObject:
        r = Reader(data, "FrameObject")
        position = Reader(r.obj("position") or {}, "FrameObject.position")
        box, size = r.nums("box", 4), r.nums("size_m", 3)
        return cls(
            id=r.need_text("id"),
            object=r.text("object"),
            kind=r.text("kind"),
            type=r.text("type"),
            label=r.text("label"),
            box=None if box is None else (box[0], box[1], box[2], box[3]),
            mode=r.text("mode"),
            score=r.num("score"),
            x=position.num("x"),
            y=position.num("y"),
            heading_deg=r.num("heading_deg"),
            size_m=None if size is None else (size[0], size[1], size[2]),
            action=r.text("action"),
            load=r.obj("load"),
            raw=r.o,
        )


@dataclass(frozen=True, kw_only=True)
class Frame(Model):
    """One interpreted picture of one stream."""

    stream: str
    g: int
    """The frame's number."""
    run: int
    """The stream's unbroken stretch it belongs to (0 when the unit does not say)."""
    time: datetime
    t: float | None = None
    """Seconds from the stream's start."""
    objects: tuple[FrameObject, ...] = ()
    packet: dict[str, Any] | None = None
    """The model's raw packet (the API's `raw`), when it was asked for."""

    @classmethod
    def read(cls, data: Any) -> Frame:
        r = Reader(data, "Frame")
        return cls(
            stream=r.need_text("stream"),
            g=r.need_whole("g"),
            run=r.whole("run") or 0,
            time=r.need_time("time"),
            t=r.num("t"),
            objects=r.many("objects", FrameObject.read),
            packet=r.obj("raw"),
            raw=r.o,
        )


# ---- counts ----------------------------------------------------------------------------------------------------------
@dataclass(frozen=True, kw_only=True)
class CountBucket(Model):
    """What came and left in a stretch of time."""

    start: datetime | None = None
    end: datetime | None = None
    arrived: int = 0
    left: int = 0
    by_type: dict[str, int] = field(default_factory=dict)
    by_load: dict[str, int] = field(default_factory=dict)
    longest_s: float | None = None
    mean_s: float | None = None

    @classmethod
    def read(cls, data: Any) -> CountBucket:
        r = Reader(data, "CountBucket")
        return cls(
            start=r.time("start"),
            end=r.time("end"),
            arrived=r.whole("arrived") or 0,
            left=r.whole("left") or 0,
            by_type=_counts(r, "by_type"),
            by_load=_counts(r, "by_load"),
            longest_s=r.num("longest_s"),
            mean_s=r.num("mean_s"),
            raw=r.o,
        )


@dataclass(frozen=True, kw_only=True)
class Counts(Model):
    """How many came and left, in all and by the hour or day."""

    place: str | None = None
    kind: str | None = None
    start: datetime | None = None
    end: datetime | None = None
    bucket: str | None = None
    buckets: tuple[CountBucket, ...] = ()
    total: CountBucket = field(default_factory=CountBucket)

    @classmethod
    def read(cls, data: Any) -> Counts:
        r = Reader(data, "Counts")
        return cls(
            place=r.text("place"),
            kind=r.text("kind"),
            start=r.time("from"),
            end=r.time("to"),
            bucket=r.text("bucket"),
            buckets=r.many("buckets", CountBucket.read),
            total=CountBucket.read(r.obj("total") or {}),
            raw=r.o,
        )

    def describe(self) -> str:
        """Plain English: a line with the totals, the types and loads, and a line for every busy bucket."""
        return text.describe_counts(self)


# ---- the unit itself -------------------------------------------------------------------------------------------------
@dataclass(frozen=True, kw_only=True)
class Root(Model):
    """What the unit is."""

    api: str | None = None
    version: str | None = None
    unit_id: str | None = None
    unit_name: str | None = None
    boot: str | None = None
    """Changes whenever the unit starts."""
    time: datetime | None = None
    model: ModelInfo | None = None
    links: dict[str, Any] = field(default_factory=dict)
    limits: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def read(cls, data: Any) -> Root:
        r = Reader(data, "Root")
        unit = Reader(r.obj("unit") or {}, "Root.unit")
        return cls(
            api=r.text("api"),
            version=r.text("version"),
            unit_id=unit.text("id"),
            unit_name=unit.text("name"),
            boot=r.text("boot"),
            time=r.time("time"),
            model=r.one("model", ModelInfo.read),
            links=r.obj("links") or {},
            limits=r.obj("limits") or {},
            raw=r.o,
        )

    def describe(self) -> str:
        """One line of plain English."""
        return text.describe_root(self)


@dataclass(frozen=True, kw_only=True)
class Health(Model):
    """Whether the unit works. The rest of what it says about itself is in `raw`."""

    status: str | None = None
    """`ok`, `starting`, or what is wrong, in a word."""
    boot: str | None = None
    time: datetime | None = None
    uptime_s: float | None = None

    @classmethod
    def read(cls, data: Any) -> Health:
        r = Reader(data, "Health")
        return cls(
            status=r.text("status"), boot=r.text("boot"), time=r.time("time"), uptime_s=r.num("uptime_s"), raw=r.o
        )


@dataclass(frozen=True)
class Metric:
    """One line of the unit's metrics."""

    name: str
    labels: dict[str, str]
    value: float


# ---- pages -----------------------------------------------------------------------------------------------------------
@dataclass(frozen=True, kw_only=True)
class Page(Model, Generic[T]):
    """One page of a list."""

    items: tuple[T, ...] = ()
    next: str | None = None
    """The cursor of the next page; `None` on the last one."""
    start: datetime | None = None
    end: datetime | None = None

    @classmethod
    def read_items(cls, data: Any, read: Callable[[Any], T]) -> Page[T]:
        r = Reader(data, "Page")
        if not isinstance(r.o.get("items"), list):
            raise decode_error("Page: no list 'items'")
        return cls(items=r.many("items", read), next=r.text("next"), start=r.time("from"), end=r.time("to"), raw=r.o)


def _points(r: Reader, key: str) -> tuple[tuple[float, float], ...]:
    """The `[x, y]` pairs of an array (anything else in it is left out)."""
    out = []
    for i, p in enumerate(r.items(key)):
        pair = Reader({str(i): p}, key).nums(str(i), 2)
        if pair is not None:
            out.append((pair[0], pair[1]))
    return tuple(out)


def _pair(x: float | None, y: float | None) -> tuple[float, float] | None:
    return None if x is None or y is None else (x, y)


def _duration(r: Reader, start: datetime, end: datetime | None) -> float | None:
    """`duration_s`, else the time from start to end; never below 0."""
    sent = r.num("duration_s")
    if sent is None and end is not None:
        sent = seconds_between(start, end)
    return None if sent is None else max(0.0, sent)


def _model_name(r: Reader) -> str | None:
    """The model's name: a string, or an object's `name`."""
    info = r.one("model", ModelInfo.read)
    return r.text("model") if info is None else info.name


def _worn(r: Reader, key: str) -> bool | None:
    """Worn or not: a boolean, or a likelihood (0.5 and more is worn)."""
    sure = read_num(r.o.get(key))
    return r.flag(key) if sure is None else sure >= 0.5


def _counts(r: Reader, key: str) -> dict[str, int]:
    """The whole numbers of an object."""
    sent = Reader(r.obj(key) or {}, key)
    return {k: n for k in sent.o if (n := sent.whole(k)) is not None}
