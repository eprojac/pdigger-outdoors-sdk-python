"""Simple mode's results: a report for every visit, lists of them, and a summary of many (SDK-DESIGN.md, section 6)."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol, SupportsIndex, TypeVar, overload

from . import text
from .models import Doubt, GateCrossing, Stop, Visit, ZoneStay
from .text import NO_NAMES, Names
from .times import iso

__all__ = ["Described", "Results", "Summary", "VisitReport", "Visits", "summarize"]


class Described(Protocol):
    """What every result has."""

    def describe(self) -> str: ...
    def to_dict(self) -> dict[str, Any]: ...


R = TypeVar("R", bound=Described)
L = TypeVar("L", bound="Results[Any]")


class Results(list[R]):
    """A list of results that describes itself."""

    nothing = "nothing"
    """What an empty list says."""

    @overload
    def __getitem__(self, i: SupportsIndex, /) -> R: ...

    @overload
    def __getitem__(self: L, i: slice, /) -> L: ...

    def __getitem__(self, i: SupportsIndex | slice, /) -> Any:
        """One result; of a slice a list like this one."""
        return type(self)(super().__getitem__(i)) if isinstance(i, slice) else super().__getitem__(i)

    def describe(self) -> str:
        """Every result's text, one after the other."""
        return "\n".join(item.describe() for item in self) or self.nothing

    def to_dict(self) -> dict[str, Any]:
        """`{"items": [...]}`."""
        return {"items": [item.to_dict() for item in self]}


@dataclass(frozen=True)
class VisitReport:
    """One visit in plain English, and as a flat row for a table (`to_dict()`). Everything the unit knows about the
    visit is in `visit`."""

    visit: Visit
    names: Names = field(default=NO_NAMES, repr=False, compare=False)

    @property
    def id(self) -> str:
        """The visit's id, such as `weighbridge-V000017`."""
        return self.visit.id

    @property
    def place(self) -> str | None:
        return self.visit.place

    @property
    def kind(self) -> str | None:
        """`vehicle` or `person`."""
        return self.visit.kind

    @property
    def type(self) -> str | None:
        """The type's code, such as `semi_trailer`; `None` when it is not known."""
        return self.visit.type

    @property
    def noun(self) -> str:
        """The type in words, such as `semi-trailer`; without a type, `vehicle` or `person`."""
        return text.noun(self.visit.type, self.visit.kind)

    @property
    def state(self) -> str:
        """`open` (still here), `closed` or `merged`."""
        return self.visit.state

    @property
    def start(self) -> datetime:
        return self.visit.start

    @property
    def end(self) -> datetime | None:
        """When it was last seen; `None` while it is still here."""
        return self.visit.end

    @property
    def duration_s(self) -> float | None:
        """How long it stayed, in seconds."""
        return self.visit.duration_s

    @property
    def complete(self) -> bool:
        """Closed, and nothing in doubt (notes do not count)."""
        return self.visit.complete

    @property
    def doubts(self) -> tuple[Doubt, ...]:
        return self.visit.doubts

    @property
    def why(self) -> list[str]:
        """Why it is not complete, in words."""
        return text.doubt_words(text.visit_doubts(self.visit)[0])

    @property
    def notes(self) -> list[str]:
        """What else to know about it, in words, such as `only one camera saw it where two should`."""
        return text.doubt_words(text.visit_doubts(self.visit)[1])

    @property
    def load_came(self) -> str | None:
        """The load when it came, in words, such as `50-75 % full`; `None` when it is not known."""
        return text.load_facts(self.visit).came

    @property
    def load_left(self) -> str | None:
        """The load when it left, in words."""
        return text.load_facts(self.visit).left

    @property
    def load(self) -> str | None:
        """The load of the visit as a whole, in words."""
        return text.load_facts(self.visit).at_all

    @property
    def load_change(self) -> str | None:
        """What happened to the load here: `loaded_here`, `unloaded_here`, `none`, or `None` (not known)."""
        return self.visit.load_change

    @property
    def load_sure(self) -> float | None:
        """How sure the loads are, 0 to 1: the less sure of the two readings, else the only one's."""
        return text.load_facts(self.visit).sure

    @property
    def cargo(self) -> str | None:
        """The cargo in words, such as `14 block trays`."""
        return text.cargo_words(self.visit.cargo)

    @property
    def stops(self) -> tuple[Stop, ...]:
        return self.visit.stops

    @property
    def stopped_s(self) -> float:
        """How long it stood still in all, in seconds."""
        return _round3(_total(s.duration_s or 0.0 for s in self.visit.stops))

    @property
    def passes(self) -> list[ZoneStay]:
        """The stays in a zone in which it did not stop meanwhile."""
        return text.passes(self.visit)

    @property
    def gates(self) -> tuple[GateCrossing, ...]:
        return self.visit.gates

    @property
    def cameras(self) -> list[str]:
        """The streams that saw it."""
        return text.visit_cameras(self.visit)

    @property
    def clock_verified(self) -> bool:
        """False when its times are nominal: a recording's true start is not known."""
        return not any(c in self.names.unverified for c in self.cameras)

    def describe(self) -> str:
        """Plain English: a line for the visit, then one for each thing to know about it."""
        return text.describe_visit(self.visit, self.names)

    def to_dict(self) -> dict[str, Any]:
        """A flat row: the keys are the same in every language (SDK-DESIGN.md, 6.2)."""
        v, load = self.visit, text.load_facts(self.visit)
        return {
            "id": v.id,
            "place": v.place,
            "kind": v.kind,
            "type": v.type,
            "noun": self.noun,
            "state": v.state,
            "start": iso(v.start),
            "end": _iso(v.end),
            "duration_s": v.duration_s,
            "complete": v.complete,
            "doubts": [d.code for d in v.doubts],
            "why": self.why,
            "notes": self.notes,
            "load_came": load.came,
            "load_left": load.left,
            "load": load.at_all,
            "load_change": v.load_change,
            "load_sure": load.sure,
            "cargo": self.cargo,
            "trays": v.cargo.count if v.cargo is not None and v.cargo.kind == "block_trays" else None,
            "cab": v.colors.cab if v.colors is not None else None,
            "body": v.colors.body if v.colors is not None else None,
            "trailers": v.trailers,
            "hi_vis": v.person.hi_vis if v.person is not None else None,
            "hard_hat": v.person.hard_hat if v.person is not None else None,
            "posture": v.person.posture if v.person is not None else None,
            "stops": [
                {
                    "start": iso(s.start),
                    "end": _iso(s.end),
                    "duration_s": s.duration_s,
                    "zone": s.zone,
                    "zone_name": None if s.zone is None else self.names.zone(v.place, s.zone),
                    "whole": None if s.zone is None else text.whole_vehicle(v, s),
                }
                for s in v.stops
            ],
            "stopped_s": self.stopped_s,
            "passes": [
                {
                    "start": iso(z.start),
                    "end": _iso(z.end),
                    "duration_s": z.duration_s,
                    "zone": z.zone,
                    "zone_name": self.names.zone(v.place, z.zone),
                }
                for z in self.passes
            ],
            "gates": [
                {
                    "gate": g.gate,
                    "gate_name": None if g.gate is None else self.names.gate(v.place, g.gate),
                    "time": iso(g.time),
                    "direction": g.direction,
                }
                for g in v.gates
            ],
            "cameras": self.cameras,
            "clock_verified": self.clock_verified,
            "text": self.describe(),
        }


class Visits(Results[VisitReport]):
    """The reports of many visits."""

    nothing = "no visits"

    def summary(self) -> Summary:
        """All of them in a few lines."""
        return summarize(self)


@dataclass(frozen=True)
class Summary:
    """Many visits in a few lines (visits merged into others do not count)."""

    visits: int = 0
    vehicles: int = 0
    people: int = 0
    open: int = 0
    closed: int = 0
    complete: int = 0
    """Closed, and nothing in doubt (notes do not count)."""
    first: datetime | None = None
    """The earliest start."""
    last: datetime | None = None
    """The latest time anything was there."""
    types: dict[str, int] = field(default_factory=dict)
    """The vehicles by type (`unknown` when it is not known)."""
    loads: dict[str, int] = field(default_factory=dict)
    """The visits with a load to ask for, by its state: `loaded`, `empty`, `covered`, `hidden`, or `unknown`."""
    load_changes: dict[str, int] = field(default_factory=dict)
    """Those of them that are closed, by what happened to the load here: `loaded_here`, `unloaded_here`, `none` (it did
    not change), or `unknown`."""
    mean_s: float | None = None
    longest_s: float | None = None
    longest_id: str | None = None
    stops: int = 0
    stopped_s: float = 0.0
    stop_zones: dict[str, int] = field(default_factory=dict)
    """The stops on a zone, by the zone's name."""
    cameras: dict[str, int] = field(default_factory=dict)
    """The visits every stream saw."""
    places: dict[str, int] = field(default_factory=dict)
    doubts: dict[str, int] = field(default_factory=dict)
    """Why closed visits are not complete, by code."""

    def describe(self) -> str:
        """A few lines of plain English."""
        return text.describe_summary(self)

    def to_dict(self) -> dict[str, Any]:
        """The same as data (SDK-DESIGN.md, 6.5)."""
        return {
            "visits": self.visits,
            "vehicles": self.vehicles,
            "people": self.people,
            "open": self.open,
            "closed": self.closed,
            "complete": self.complete,
            "not_complete": self.closed - self.complete,
            "first": _iso(self.first),
            "last": _iso(self.last),
            "types": dict(self.types),
            "loads": dict(self.loads),
            "load_changes": dict(self.load_changes),
            "mean_s": self.mean_s,
            "longest_s": self.longest_s,
            "longest_id": self.longest_id,
            "stops": self.stops,
            "stopped_s": self.stopped_s,
            "stop_zones": dict(self.stop_zones),
            "cameras": dict(self.cameras),
            "places": dict(self.places),
            "doubts": dict(self.doubts),
        }


def summarize(reports: Iterable[VisitReport]) -> Summary:
    """The summary of these visits, in their order."""
    kept = [r for r in reports if r.state != "merged"]
    closed = [r for r in kept if r.state == "closed"]
    types: dict[str, int] = {}
    loads: dict[str, int] = {}
    changes: dict[str, int] = {}
    zones: dict[str, int] = {}
    cameras: dict[str, int] = {}
    places: dict[str, int] = {}
    doubts: dict[str, int] = {}
    stays = [(r.duration_s, r.id) for r in closed if r.duration_s is not None]
    stopped = 0.0
    for r in kept:
        if r.kind == "vehicle":
            _add(types, r.type or "unknown")
        if text.has_load(r.visit):
            _add(loads, text.load_state(r.visit, "unknown"))
            if r.state == "closed":
                _add(changes, r.load_change if r.load_change in text.CHANGE_WORDS else "unknown")
        for s in r.stops:
            stopped += s.duration_s or 0.0
            if s.zone:
                _add(zones, r.names.zone(r.place, s.zone))
        for c in r.cameras:
            _add(cameras, c)
        if r.place is not None:
            _add(places, r.place)
    for r in closed:
        if not r.complete:
            for code in dict.fromkeys(d.code for d in text.visit_doubts(r.visit)[0]):
                _add(doubts, code)
    longest = max(stays, key=lambda s: s[0], default=(None, None))
    return Summary(
        visits=len(kept),
        vehicles=sum(r.kind == "vehicle" for r in kept),
        people=sum(r.kind == "person" for r in kept),
        open=sum(r.state == "open" for r in kept),
        closed=len(closed),
        complete=sum(r.complete for r in closed),
        first=min((r.start for r in kept), default=None),
        last=max((r.end or r.start for r in kept), default=None),
        types=types,
        loads=loads,
        load_changes=changes,
        mean_s=_round3(_total(seconds for seconds, _ in stays) / len(stays)) if stays else None,
        longest_s=longest[0],
        longest_id=longest[1],
        stops=sum(len(r.stops) for r in kept),
        stopped_s=_round3(stopped),
        stop_zones=zones,
        cameras=cameras,
        places=places,
        doubts=doubts,
    )


def _add(counts: dict[str, int], key: str) -> None:
    counts[key] = counts.get(key, 0) + 1


def _total(seconds: Iterable[float]) -> float:
    """The sum, in order, as every language adds (Python's own `sum` of floats corrects its rounding since 3.12)."""
    total = 0.0
    for s in seconds:
        total += s
    return total


def _iso(t: datetime | None) -> str | None:
    return None if t is None else iso(t)


def _round3(x: float) -> float:
    return math.floor(x * 1000 + 0.5) / 1000
