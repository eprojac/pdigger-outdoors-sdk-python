"""Every sentence the SDK writes (SDK-DESIGN.md, sections 5 and 6): the same in every pDigger Outdoors SDK, byte for
byte.

Every function is pure. Numbers never go through Python's float formatting, which rounds ties differently from other
languages: they are rounded with `floor(x * 10^d + 0.5)` in doubles, and the decimal point is put into the whole number.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, TypeVar

from .times import iso, seconds_between, to_ms

if TYPE_CHECKING:
    from .models import (
        Alignment,
        AlignmentStream,
        Cargo,
        CountBucket,
        Counts,
        Doubt,
        Event,
        GateCrossing,
        Load,
        Now,
        Place,
        Root,
        Stop,
        Stream,
        TrailerLoad,
        Visit,
        YardObject,
        ZoneStay,
    )
    from .report import Summary

__all__ = [
    "ALIGNMENT_WORDS",
    "DOUBT_TEXT",
    "NOTES",
    "NOUNS",
    "NO_NAMES",
    "LoadFacts",
    "Names",
    "cargo_words",
    "clock",
    "count",
    "day_time",
    "describe_alignment",
    "describe_counts",
    "describe_event",
    "describe_now",
    "describe_picture",
    "describe_place",
    "describe_recording",
    "describe_root",
    "describe_saved",
    "describe_stream",
    "describe_summary",
    "describe_visit",
    "doubt_words",
    "duration",
    "fmt",
    "has_load",
    "join_and",
    "kind_words",
    "load_facts",
    "load_state",
    "load_words",
    "noun",
    "percent",
    "plural",
    "ranked",
    "span",
    "trailer_words",
    "visit_cameras",
    "visit_doubts",
    "visit_line",
    "whole",
    "words",
]

S = TypeVar("S", "Stop", "ZoneStay")

NOUNS = {
    "semi_trailer": ("semi-trailer", "semi-trailers"),
    "straight_truck": ("straight truck", "straight trucks"),
    "pickup": ("pickup truck", "pickup trucks"),
    "car": ("car", "cars"),
    "utv": ("UTV", "UTVs"),
    "skid_steer": ("skid-steer", "skid-steers"),
    "wheel_loader": ("wheel loader", "wheel loaders"),
    "tractor": ("tractor", "tractors"),
    "forklift": ("forklift", "forklifts"),
    "other_machinery": ("machine", "machines"),
    "freight_rail_wagon": ("rail wagon", "rail wagons"),
    "locomotive": ("locomotive", "locomotives"),
    "human": ("person", "people"),
}
"""A type's word, for one and for several."""

DOUBT_TEXT = {
    "first_seen_inside": "it was already inside when it was first seen",
    "still_here": "it has not left yet",
    "lost_inside": "it was last seen inside, not at an edge of the view",
    "stream_ended": "the stream ended while it was there",
    "type_not_sure": "its type is not sure",
    "load_not_sure": "its load could not be read",
    "gap": "it was out of sight for over 10 s",
    "mixed": "the observed positions leave the object's identity uncertain",
    "split": "it and another one were told as one for a while",
    "same_spot": "another visit was in the same spot at the same time: the two may be one",
    "stitched": "two stretches were joined by place and look",
    "one_camera": "only one camera saw it where two should",
    "alignment": "a camera that saw it did not fit the others",
    "merged": "two objects turned out to be one",
    "pieces": "near the camera it was boxed in pieces, and the pieces were joined to it",
    "camera_id_reused": "a camera reused its track ID and the interpreter separated the two vehicle tracks",
}
"""What a doubt means (the unit sends the same words; these are for a unit that sends only the code)."""
NOTES = frozenset({"one_camera", "stitched", "merged", "pieces", "camera_id_reused"})
"""The doubts that are only notes: a visit can have them and be complete."""

ALIGNMENT_WORDS = {
    "single": "one camera, nothing to align",
    "learning": "still learning how they fit together",
    "aligned": "aligned",
    "weak": "only roughly aligned",
    "failed": "not aligned",
    "off": "not being aligned",
}
"""How a place's cameras fit together."""
REASON_WORDS = {
    "no_evidence": "nothing seen by it and another camera yet",
    "few_objects": "too few objects seen by it and another camera so far",
    "no_fit": "no position fits enough of the objects it and another camera saw so far",
    "one_line": "all that two cameras see goes along one line",
    "ambiguous": "more than one position fits so far",
    "to_confirm": "one position fits, more objects must confirm it",
    "not_met": "one position fits, but the others do not see what it sees",
    "disagree": "it does not agree with the others",
    "not_held": "the position learned for it does not hold",
}
"""Why a camera is not aligned."""
STREAM_WORDS = {"no_signal": "no signal", "replaying": "being replayed"}
CHANGE_WORDS = {"loaded_here": "loaded here", "unloaded_here": "unloaded here", "none": "no change"}
CARGO_BODY = frozenset({"semi_trailer", "straight_truck", "freight_rail_wagon"})
"""The types whose load one wants to know."""
CARGO_WORDS = {
    "block_trays": "block trays",
    "bulk": "bulk load",
    "empty_bed": "empty bed",
    "covered": "covered load",
    "closed_body": "closed body",
    "other_cargo": "other cargo",
}
NOT_KNOWN_KEYS = frozenset({"", "null", "none", "None", "unknown"})
"""The keys of `by_type` and `by_load` that stand for "not known"."""
SHOWN = 3
"""How many stops, passes and crossings of one visit are listed."""
OLD_S = 10.0
"""A live picture of a place that is older than this says so."""


# ---- names -----------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Names:
    """What zones and gates are called, and which streams' clocks are not verified: the API's visits carry ids only."""

    zones: Mapping[tuple[str | None, str], str] = field(default_factory=dict)
    """By place and zone."""
    gates: Mapping[tuple[str | None, str], str] = field(default_factory=dict)
    """By place and gate."""
    unverified: frozenset[str] = frozenset()
    """The streams whose times are nominal."""

    @classmethod
    def of(cls, places: Iterable[Place], streams: Iterable[Stream]) -> Names:
        """The names in these places and streams."""
        zones: dict[tuple[str | None, str], str] = {}
        gates: dict[tuple[str | None, str], str] = {}
        for place in places:
            zones.update({(place.id, z.id): z.name for z in place.zones if z.name})
            gates.update({(place.id, g.id): g.name for g in place.gates if g.name})
        unverified = frozenset(s.id for s in streams if s.clock is not None and s.clock.verified is False)
        return cls(zones, gates, unverified)

    def zone(self, place: str | None, zone: str) -> str:
        """A zone's name, or its id."""
        return self.zones.get((place, zone), zone)

    def gate(self, place: str | None, gate: str) -> str:
        """A gate's name, or its id."""
        return self.gates.get((place, gate), gate)


NO_NAMES = Names()


# ---- numbers, words, times -------------------------------------------------------------------------------------------
def fmt(x: float, d: int) -> str:
    """`x` with `d` decimals: `floor(|x| * 10^d + 0.5)` with the point put in, and a minus sign when the result is not
    zero."""
    n = math.floor(abs(x) * 10**d + 0.5)
    s = str(n).rjust(d + 1, "0")
    s = f"{s[:-d]}.{s[-d:]}" if d else s
    return f"-{s}" if x < 0 and n else s


def whole(x: float) -> str:
    """`x` as a whole number."""
    return fmt(x, 0)


def percent(share: float) -> str:
    """A share of 1 as `81 %`."""
    return f"{whole(share * 100)} %"


def words(code: str) -> str:
    """A code as words: `not_identifiable` is `not identifiable`."""
    return code.replace("_", " ")


def count(n: int, one: str, many: str) -> str:
    """`1 vehicle`, `0 vehicles`, `2 vehicles`."""
    return f"{n} {one if n == 1 else many}"


def join_and(items: Sequence[str]) -> str:
    """`a`, `a and b`, `a, b and c`."""
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def duration(seconds: float) -> str:
    """`42 s`, `2 min 42 s`, `2 min`, `1 h 5 min`, `2 d 3 h`: whole seconds (halves up), then the largest two units
    (what is left over is cut off)."""
    n = math.floor(max(0.0, seconds) + 0.5)
    for size, big, part, small in ((86400, "d", 3600, "h"), (3600, "h", 60, "min"), (60, "min", 1, "s")):
        if n >= size:
            rest = n % size // part
            return f"{n // size} {big}" + (f" {rest} {small}" if rest else "")
    return f"{n} s"


def day_time(t: datetime) -> str:
    """`2026-12-03 05:31:20Z` (the milliseconds are cut off)."""
    s = iso(t)
    return f"{s[:10]} {s[11:19]}Z"


def clock(t: datetime, beside: datetime) -> str:
    """`05:34:02Z` on the same UTC day as `beside`, else `2026-12-04 00:02:02Z`."""
    s = day_time(t)
    return s[11:] if s[:10] == day_time(beside)[:10] else s


def span(start: datetime, end: datetime) -> str:
    """`2026-12-03 05:31:20Z to 05:34:02Z`."""
    return f"{day_time(start)} to {clock(end, start)}"


def noun(type: str | None, kind: str | None) -> str:
    """The word for a type; without one, for the kind."""
    if type:
        return NOUNS[type][0] if type in NOUNS else words(type)
    return words(kind) if kind else "object"


def plural(type: str) -> str:
    """The word for several of a type."""
    return NOUNS[type][1] if type in NOUNS else f"{words(type)}s"


def kind_words(kind: str | None) -> str:
    """`vehicles`, `people`, or both."""
    if kind is None:
        return "vehicles and people"
    return "people" if kind == "person" else f"{words(kind)}s"


def _a(word: str) -> str:
    """`a pickup`, `an excavator`."""
    return f"an {word}" if word[0] in "aeioAEIO" else f"a {word}"


def _named(id: str, name: str | None) -> str:
    return f"{id} ({name})" if name and name != id else id


# ---- loads and cargo -------------------------------------------------------------------------------------------------
def load_words(load: Load | TrailerLoad | None) -> str | None:
    """`50-75 % full`, `loaded`, `empty`, `covered`, `not visible`; `None` when it is not known."""
    if load is None or not load.state:
        return None
    if load.state == "loaded" and load.band is not None:
        low, high = whole(load.band[0]), whole(load.band[1])
        return f"{high} % full" if low == high else f"{low}-{high} % full"
    return "not visible" if load.state == "hidden" else words(load.state)


def trailer_words(load: Load | None) -> str | None:
    """Each trailer's load, such as `front trailer 50-75 % full; rear trailer not visible`, when a rig's trailers are
    not loaded alike or one of them cannot be seen (`per_trailer`); `None` otherwise."""
    rows = () if load is None else load.per_trailer
    said = [load_words(t) for t in rows]
    if len(rows) < 2 or (len(set(said)) == 1 and not any(t.state == "hidden" for t in rows)):
        return None
    return "; ".join(f"{t.position} trailer {w or 'not known'}" for t, w in zip(rows, said, strict=True))


def cargo_words(cargo: Cargo | None) -> str | None:
    """`14 block trays`, `about 14 block trays`, `bulk load`; `None` when there is nothing to say."""
    if cargo is None or not cargo.kind or cargo.kind == "no_cargo_area":
        return None
    what = CARGO_WORDS.get(cargo.kind, words(cargo.kind))
    if cargo.kind != "block_trays":
        return what if cargo.count is None else f"{what}, {cargo.count}"
    if cargo.count is None:
        return f"{what}, number not known"
    return ("" if cargo.fixed else "about ") + count(cargo.count, "block tray", "block trays")


def _sure(sure: float | None) -> list[str]:
    """`81 % sure`, or nothing."""
    return [] if sure is None else [f"{percent(sure)} sure"]


def _notes(notes: Sequence[str]) -> str:
    return f" ({', '.join(notes)})" if notes else ""


@dataclass(frozen=True)
class LoadFacts:
    """What a visit's loads say."""

    came: str | None = None
    """The load when it came, in words."""
    left: str | None = None
    """The load when it left."""
    at_all: str | None = None
    """The load of the visit as a whole."""
    sure: float | None = None
    """How sure: of the less sure of both readings, else of the only one."""
    line: str | None = None
    """The report's line about it."""


def has_load(v: Visit) -> bool:
    """Whether it makes sense to ask for a visit's load: it has one, or it is a vehicle made to carry one."""
    return v.load is not None or (v.kind == "vehicle" and v.type in CARGO_BODY)


def load_state(v: Visit, unknown: str) -> str:
    """The state of a visit's load, or this word when it is not known."""
    return (v.load.state if v.load is not None else None) or unknown


def load_facts(v: Visit) -> LoadFacts:
    """What a visit's loads say, and the line about them (`None` for a visit without any)."""
    came = v.arrived.load if v.arrived is not None else None
    went = v.left.load if v.left is not None else None
    a, b, at_all = load_words(came), load_words(went), load_words(v.load)
    if v.load is None and a is None and b is None:
        return LoadFacts()
    notes = [CHANGE_WORDS.get(v.load_change, words(v.load_change))] if v.load_change else []
    sure: float | None = None
    if came is not None and went is not None and a is not None and b is not None:
        said = a if a == b and v.load_change == "none" else f"{a} when it came, {b} when it left"
        notes = notes or ["change not known"]
        sure = min(came.sure, went.sure) if came.sure is not None and went.sure is not None else None
    elif came is not None and a is not None:
        said = f"{a} when it came" + ("" if v.state == "open" else ", not known when it left")
        sure = came.sure
    elif went is not None and b is not None:
        said = f"not known when it came, {b} when it left"
        sure = went.sure
    elif v.load is not None and at_all is not None:
        said = at_all
        sure = v.load.sure
    else:
        said = "not known"
    return LoadFacts(a, b, at_all, sure, f"load: {said}{_notes([*notes, *_sure(sure)])}")


# ---- visits ----------------------------------------------------------------------------------------------------------
def visit_line(v: Visit) -> str:
    """The first line of a visit's report."""
    stay = "" if v.duration_s is None else duration(v.duration_s)
    if v.end is not None and v.state != "open":
        when = span(v.start, v.end) + (f" ({stay})" if stay else "")
    else:
        when = f"since {day_time(v.start)}" + (f" ({stay} so far)" if stay else "")
    if v.state == "closed":
        status = "complete" if v.complete else "not complete"
    elif v.state == "merged":
        status = f"part of {v.merged_into or 'another visit'}"
    else:
        status = "still here" if v.state == "open" else words(v.state)
    return f"{noun(v.type, v.kind)} {v.id}, {when}, {status}"


def _looks(v: Visit) -> list[str]:
    parts = []
    if v.colors is not None:
        parts += [f"{words(c)} {what}" for c, what in ((v.colors.cab, "cab"), (v.colors.body, "body")) if c]
    if v.trailers is not None:
        parts.append(count(v.trailers, "trailer", "trailers") if v.trailers else "no trailer")
    if v.person is not None:
        worn = ((v.person.hi_vis, "hi-vis vest"), (v.person.hard_hat, "hard hat"))
        parts += [what if on else f"no {what}" for on, what in worn if on is not None]
        parts += [words(v.person.posture)] if v.person.posture else []
    return [f"looks: {', '.join(parts)}"] if parts else []


WITHOUT_END = 10**15
"""Later than any time, in milliseconds."""


def _overlap_ms(stay: ZoneStay, stop: Stop) -> int:
    """How long a stay and a stop overlap, in milliseconds; below 0 when they do not. One without an end goes on."""
    ends = [to_ms(e) for e in (stay.end, stop.end) if e is not None]
    return min(ends, default=WITHOUT_END) - max(to_ms(stay.start), to_ms(stop.start))


def whole_vehicle(v: Visit, stop: Stop) -> bool | None:
    """Whether the whole vehicle stood inside the stop's zone, as the stay in that zone says that overlaps the stop the
    longest (the first of equal ones)."""
    best: ZoneStay | None = None
    longest = -1
    for stay in v.zones:
        overlap = _overlap_ms(stay, stop) if stay.zone == stop.zone else -1
        if overlap > longest:
            best, longest = stay, overlap
    return None if best is None else best.whole


def passes(v: Visit) -> list[ZoneStay]:
    """The stays in a zone in which the visit did not stop meanwhile."""
    return [z for z in v.zones if not any(s.zone == z.zone and _overlap_ms(z, s) >= 0 for s in v.stops)]


def _longest(items: Sequence[S]) -> tuple[list[S], float]:
    """The `SHOWN` longest (the earlier of equal ones) in their order, and the seconds of all the others."""
    order = sorted(range(len(items)), key=lambda i: (-(items[i].duration_s or 0.0), i))
    rest = 0.0
    for i in sorted(order[SHOWN:]):
        rest += items[i].duration_s or 0.0
    return [items[i] for i in sorted(order[:SHOWN])], rest


def _stop_line(v: Visit, s: Stop, names: Names) -> str:
    if s.end is None:
        line = f"standing since {clock(s.start, v.start)}"
    else:
        line = f"stopped {duration(s.duration_s or 0.0)}"
    if not s.zone:
        return line
    inside = None if v.kind == "person" else whole_vehicle(v, s)
    part = "" if inside is None else ", whole vehicle on it" if inside else ", not the whole vehicle on it"
    return f"{line} on {names.zone(v.place, s.zone)}{part}"


def _pass_line(v: Visit, z: ZoneStay, names: Names) -> str:
    how_long = f"since {clock(z.start, v.start)}" if z.end is None else f"for {duration(z.duration_s or 0.0)}"
    return f"on {names.zone(v.place, z.zone)} {how_long}, no stop there"


def _gate_line(v: Visit, g: GateCrossing, names: Names) -> str:
    what = names.gate(v.place, g.gate) if g.gate else "a camera's line"
    return f"crossed {what} at {clock(g.time, v.start)}{_notes([words(g.direction)] if g.direction else [])}"


def visit_doubts(v: Visit) -> tuple[list[Doubt], list[Doubt]]:
    """Why a visit is not complete, and its notes. That an open one has not left yet goes without saying."""
    said = [d for d in v.doubts if v.state != "open" or d.code != "still_here"]
    why = [] if v.complete else [d for d in said if d.code not in NOTES]
    if not (why or v.complete or v.state == "open"):
        why = said
    codes = {d.code for d in said}
    return why, [*(d for d in said if d not in why), *(d for d in v.notes if d.code not in codes)]


def doubt_words(doubts: Iterable[Doubt]) -> list[str]:
    """What these doubts say."""
    return [d.text or DOUBT_TEXT.get(d.code, words(d.code)) for d in doubts]


def visit_cameras(v: Visit) -> list[str]:
    """The streams that saw the visit, each once, in the order sent."""
    return list(dict.fromkeys(c.stream for c in v.cameras))


def _more(n: int, one: str, many: str, seconds: float) -> list[str]:
    """`and 2 more stops, 40 s in all`, when more than `SHOWN` there are."""
    return [f"and {count(n - SHOWN, one, many)}, {duration(seconds)} in all"] if n > SHOWN else []


def describe_visit(v: Visit, names: Names = NO_NAMES) -> str:
    """The report of a visit: a line for the visit, then one for each thing to know about it, indented two spaces."""
    load, by_trailer, cargo = load_facts(v).line, trailer_words(v.load), cargo_words(v.cargo)
    lines = [*_looks(v), *([load] if load is not None else [])]
    if by_trailer is not None:
        lines.append(f"load by trailer: {by_trailer}")
    if cargo is not None:
        lines.append(f"cargo: {cargo}")
    stops, seconds = _longest(v.stops)
    lines += [_stop_line(v, s, names) for s in stops]
    lines += _more(len(v.stops), "more stop", "more stops", seconds)
    through = passes(v)
    shown, seconds = _longest(through)
    lines += [_pass_line(v, z, names) for z in shown]
    lines += _more(len(through), "more pass", "more passes", seconds)
    lines += [_gate_line(v, g, names) for g in v.gates[:SHOWN]]
    if len(v.gates) > SHOWN:
        lines.append(f"and {count(len(v.gates) - SHOWN, 'more crossing', 'more crossings')}")
    cameras = visit_cameras(v)
    if cameras:
        lines.append(f"seen by {count(len(cameras), 'camera', 'cameras')}: {', '.join(cameras)}")
    if v.state != "merged":
        why, notes = visit_doubts(v)
        heads = ("so far in doubt" if v.state == "open" else "not complete because", "note")
        lines += [f"{head}: {'; '.join(doubt_words(d))}" for head, d in zip(heads, (why, notes), strict=True) if d]
    nominal = [c for c in cameras if c in names.unverified]
    if nominal:
        whose = "clock of" if len(nominal) == 1 else "clocks of"
        lines.append(
            f"times are nominal: the {whose} {join_and(nominal)} {'is' if len(nominal) == 1 else 'are'} not verified"
        )
    return "\n".join([visit_line(v), *(f"  {line}" for line in lines)])


# ---- events ----------------------------------------------------------------------------------------------------------
def event_sentence(e: Event, names: Names = NO_NAMES) -> str:
    """What happened, without its time."""
    who = e.visit or e.object or e.stream or e.place or "something"
    zone = names.zone(e.place, e.zone) if e.zone else ""
    after = f" after {duration(e.duration_s)}" if e.duration_s is not None else ""
    said = ""
    if e.kind == "arrived":
        said = f"{who} first seen, already inside" if e.seen is False else f"{who} arrived"
    elif e.kind == "left":
        said = f"{who} {'lost from view' if e.seen is False else 'left'}{after}"
    elif e.kind == "moving":
        said = f"{who} moved off{f' from {zone}' if zone else ''}{after}"
    elif e.kind == "stopped":
        said = f"{who} stopped{f' on {zone}' if zone else ''}"
    elif e.kind == "reversing":
        said = f"{who} is reversing"
    elif e.kind == "entered" and zone:
        said = f"{who} entered {zone}"
    elif e.kind == "exited" and zone:
        said = f"{who} left {zone}{after}"
    elif e.kind == "crossed" and (e.gate or e.stream):
        what = names.gate(e.place, e.gate) if e.gate else f"the line of {e.stream}"
        said = f"{who} crossed {what}{_notes([words(e.direction)] if e.direction else [])}"
    elif e.kind == "load" and e.load_change in ("loaded_here", "unloaded_here"):
        said = f"{who} was {CHANGE_WORDS[e.load_change]}"
    elif e.kind == "load" and (load := load_words(e.load)) is not None:
        said = f"{who}: load {load}{_notes(_sure(e.load.sure if e.load is not None else None))}"
    elif e.kind == "type" and e.type:
        said = f"{who} is {_a(noun(e.type, None))}"
    elif e.kind == "cargo" and (cargo := cargo_words(e.cargo)) is not None:
        said = f"{who} carries {cargo}"
    elif e.kind in ("stream_up", "stream_down"):
        change = "started" if e.kind == "stream_up" else "stopped"
        said = f"stream {e.stream or who} {change}{_notes([e.reason] if e.reason else [])}"
    elif e.kind in ("aligned", "alignment_weak"):
        state = e.state or ("aligned" if e.kind == "aligned" else "weak")
        said = f"{e.place or who}: cameras {ALIGNMENT_WORDS.get(state, words(state))}"
    return said or f"{who}: {e.text or words(e.kind)}"


def describe_event(e: Event, names: Names = NO_NAMES) -> str:
    """One line: the time, and what happened."""
    return f"{day_time(e.time)} {event_sentence(e, names)}"


# ---- now -------------------------------------------------------------------------------------------------------------
def now_line(n: Now) -> str:
    """The first line of what is at a place."""
    if n.time is None:
        return f"{n.place}: no data yet"
    if not n.live:
        mode = "from history"
    elif n.age_s is not None and n.age_s > OLD_S:
        mode = f"live, {duration(n.age_s)} old"
    else:
        mode = "live"
    parts = [count(n.vehicles, "vehicle", "vehicles")] if n.vehicles else []
    parts += [count(n.people, "person", "people")] if n.people else []
    return f"{n.place}, {day_time(n.time)}, {mode}: {', '.join(parts) or 'nothing there'}"


def _object_line(n: Now, o: YardObject, names: Names) -> str:
    parts = [f"{noun(o.type, o.kind)} {o.id}"]
    speed = "0.0" if o.speed_mps is None else fmt(o.speed_mps, 1)
    if o.state == "moving" and speed != "0.0":
        parts.append(f"moving at {speed} m/s")
    elif o.state == "standing" and o.since is not None and n.time is not None:
        parts.append(f"standing for {duration(seconds_between(o.since, n.time))}")
    elif o.state and o.state != "unknown":
        parts.append(words(o.state))
    if o.zones:
        parts.append(f"on {join_and([names.zone(n.place, z) for z in o.zones])}")
    load = load_words(o.load)
    if load is not None:
        parts.append(load if load[0].isdigit() or load in ("loaded", "empty") else f"load {load}")
    cargo = cargo_words(o.cargo)
    parts += [cargo] if cargo is not None else []
    if o.cameras:
        parts.append(f"seen by {join_and(o.cameras)}")
    elif o.seen is not None:
        parts.append(f"last seen {clock(o.seen, n.time or o.seen)}")
    return ", ".join(parts)


def describe_now(n: Now, names: Names = NO_NAMES) -> str:
    """A line for the place, one for everything there, and one when the cameras are not aligned."""
    lines = [now_line(n), *(f"  {_object_line(n, o, names)}" for o in n.objects)]
    if n.alignment is not None and n.alignment.state in ("learning", "weak", "failed", "off"):
        lines.append(f"  cameras {ALIGNMENT_WORDS[n.alignment.state]}")
    return "\n".join(lines)


# ---- alignment, streams, places --------------------------------------------------------------------------------------
def alignment_line(a: Alignment) -> str:
    """The first line of an alignment."""
    said = ALIGNMENT_WORDS.get(a.state, words(a.state))
    if a.state == "single":
        return f"{a.place}: {said}"
    cameras = f"{count(len(a.streams), 'camera', 'cameras')}, " if a.streams else ""
    return f"{a.place}: {cameras}{said}" + (f", measured against {a.reference}" if a.reference else "")


def _member_line(s: AlignmentStream, units: str | None) -> str:
    state = {"weak": "roughly aligned", "learning": "still learning"}.get(s.state or "", words(s.state or "unknown"))
    parts = [state + (f" ({REASON_WORDS.get(s.reason, words(s.reason))})" if s.reason else "")]
    unit = "m" if units in (None, "m") else "units"
    d = s.disagreement
    if d is not None and d.after is not None:
        before = f" ({fmt(d.before, 2)} {unit} before)" if d.before is not None else ""
        parts.append(f"typically {fmt(d.after, 2)} {unit} apart{before}")
        parts += [f"9 in 10 under {fmt(d.p90, 2)} {unit}"] if d.p90 is not None else []
    if s.clock_state == "measured" and s.clock_offset_s is not None:
        offset = fmt(s.clock_offset_s, 2)
        parts.append(f"clock {offset if offset.startswith('-') else f'+{offset}'} s")
    elif s.clock_state == "not_identifiable":
        parts.append("clock difference not measurable")
    # (a learning camera's shared objects are counted once a position fits)
    if s.shared_objects is not None and not (s.state == "learning" and s.shared_objects == 0):
        shared = count(s.shared_objects, "shared object", "shared objects")
        how_long = "0 s" if s.shared_s is None else duration(s.shared_s)
        parts.append(shared + (f" in {how_long}" if how_long != "0 s" else ""))
    return f"{s.stream}: {', '.join(parts)}"


def describe_alignment(a: Alignment) -> str:
    """A line for the place, and one for every stream tied to its reference."""
    members = [s for s in a.streams if s.role != "reference"] if a.state not in ("single", "off") else []
    return "\n".join([alignment_line(a), *(f"  {_member_line(s, a.units)}" for s in members)])


def describe_stream(s: Stream) -> str:
    """One line for a stream."""
    parts = [(words(s.kind) if s.kind else "stream") + (f" at {s.place}" if s.place else "")]
    if s.state:
        parts.append(STREAM_WORDS.get(s.state, words(s.state)))
    if s.fps is not None:
        parts.append(f"{fmt(s.fps, 1)} pictures a second")
    if s.start is not None and s.end is not None:
        parts.append(f"data {span(s.start, s.end)}")
    if s.visits is not None:
        parts.append(count(s.visits, "visit", "visits"))
    if s.clock is not None and s.clock.verified is False:
        parts.append("times are nominal")
    return f"{_named(s.id, s.name)}: {', '.join(parts)}"


def describe_place(p: Place) -> str:
    """One line for a place."""
    parts = [count(len(p.streams), "stream", "streams") + (f" ({', '.join(p.streams)})" if p.streams else "")]
    if p.alignment is not None and p.alignment.state and p.alignment.state != "single":
        parts.append(ALIGNMENT_WORDS.get(p.alignment.state, words(p.alignment.state)))
    if p.zones:
        parts.append(f"{'zone' if len(p.zones) == 1 else 'zones'} {join_and([z.name or z.id for z in p.zones])}")
    if p.gates:
        parts.append(f"{'gate' if len(p.gates) == 1 else 'gates'} {join_and([g.name or g.id for g in p.gates])}")
    return f"{_named(p.id, p.name)}: {', '.join(parts)}"


def describe_root(r: Root) -> str:
    """One line for the unit."""
    parts = [_named(r.unit_id or "unit", r.unit_name), f"{r.api or 'API'} {r.version}" if r.version else r.api or "API"]
    if r.model is not None and r.model.name:
        version = r.model.version if r.model.version != r.model.name else None
        parts.append(f"model {r.model.name}" + (f" {version}" if version else ""))
    return ", ".join(parts)


def describe_picture(source: str, time: datetime | None, size: int) -> str:
    """One line for a picture."""
    when = "" if time is None else f", {day_time(time)}"
    return f"picture of {source}{when}, {count(size, 'byte', 'bytes')}"


def describe_recording(
    unit_id: str | None,
    unit_name: str | None,
    places: int,
    streams: int,
    messages: int,
    visits: int,
    start: datetime | None,
    end: datetime | None,
) -> str:
    """One line for a recording."""
    parts = [
        count(places, "place", "places"),
        count(streams, "stream", "streams"),
        count(messages, "message", "messages"),
        count(visits, "visit", "visits"),
    ]
    parts += [span(start, end)] if start is not None and end is not None else []
    whose = f" of {_named(unit_id, unit_name)}" if unit_id else ""
    return f"recording{whose}: {', '.join(parts)}"


def describe_saved(path: str, messages: int, kinds: Mapping[str, int]) -> str:
    """One line for a recording that was written."""
    parts = [f"{words(kind)} {n}" for kind, n in ranked(kinds)]
    return f"saved {count(messages, 'message', 'messages')} to {path}{_notes(parts)}"


# ---- counts and summary ----------------------------------------------------------------------------------------------
def ranked(counts: Mapping[str, int]) -> list[tuple[str, int]]:
    """By number, the most first; equal numbers by key."""
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))


def _with_unknown(parts: list[str], counts: Mapping[str, int]) -> str:
    unknown = sum(n for key, n in counts.items() if key in NOT_KNOWN_KEYS)
    return ", ".join([*parts, *([f"{unknown} not known"] if unknown > 0 else [])])


def _type_list(counts: Mapping[str, int]) -> str:
    """`4 semi-trailers, 1 car, 2 not known`."""
    known = [(t, n) for t, n in ranked(counts) if t not in NOT_KNOWN_KEYS and n > 0]
    return _with_unknown([count(n, noun(t, None), plural(t)) for t, n in known], counts)


def _load_list(counts: Mapping[str, int]) -> str:
    """`3 loaded, 2 empty, 1 not visible, 2 not known`."""
    known = [(s, n) for s, n in ranked(counts) if s not in NOT_KNOWN_KEYS and n > 0]
    return _with_unknown([f"{n} {'not visible' if s == 'hidden' else words(s)}" for s, n in known], counts)


def _stay(b: CountBucket) -> str:
    """`, stay 6 min 3 s on average, 1 h 12 min at most`."""
    parts = [f"{duration(b.mean_s)} on average"] if b.mean_s is not None else []
    parts += [f"{duration(b.longest_s)} at most"] if b.longest_s is not None else []
    return f", stay {', '.join(parts)}" if parts else ""


def describe_counts(c: Counts) -> str:
    """A line with the totals, the types, the loads, and (of several) one for every stretch in which something came or
    left."""
    head = [c.place or "all places", kind_words(c.kind)]
    if c.start is not None and c.end is not None:
        head.append(span(c.start, c.end))
    lines = [f"{', '.join(head)}: {c.total.arrived} came, {c.total.left} left{_stay(c.total)}"]
    types, loads = _type_list(c.total.by_type), _load_list(c.total.by_load)
    lines += [f"  types: {types}"] if types else []
    lines += [f"  loads: {loads}"] if loads else []
    if len(c.buckets) > 1:
        lines += [
            f"  {span(b.start, b.end)}: {b.arrived} came, {b.left} left"
            for b in c.buckets
            if (b.arrived or b.left) and b.start is not None and b.end is not None
        ]
    return "\n".join(lines)


def describe_summary(s: Summary) -> str:
    """A few lines about many visits."""
    if not s.visits:
        return "no visits"
    kinds = [count(s.vehicles, "vehicle", "vehicles")] if s.vehicles else []
    kinds += [count(s.people, "person", "people")] if s.people else []
    when = f", {span(s.first, s.last)}" if s.first is not None and s.last is not None else ""
    lines = [f"{count(s.visits, 'visit', 'visits')} ({join_and(kinds) if kinds else 'kind not known'}){when}"]
    finished = f"{s.closed} finished ({s.complete} complete, {s.closed - s.complete} not complete)"
    lines.append(finished + (f", {s.open} still here" if s.open else ""))
    if s.types:
        lines.append(f"types: {_type_list(s.types)}")
    if s.loads:
        lines.append(f"loads: {_load_list(s.loads)}")
    if s.load_changes:
        changes = (*CHANGE_WORDS.items(), ("unknown", "not known"))
        said = [f"{s.load_changes[k]} {w}" for k, w in changes if s.load_changes.get(k)]
        lines.append(f"load changes: {', '.join(said)}")
    if s.mean_s is not None and s.longest_s is not None:
        lines.append(f"stay: {duration(s.mean_s)} on average, {duration(s.longest_s)} at most ({s.longest_id})")
    if s.stops:
        zones = [f"{n} on {z}" for z, n in ranked(s.stop_zones)]
        lines.append(f"stops: {s.stops}, {duration(s.stopped_s)} in all{_notes(zones)}")
    if s.cameras:
        lines.append(f"cameras: {', '.join(f'{c} {n}' for c, n in ranked(s.cameras))}")
    if s.places:
        lines.append(f"places: {', '.join(f'{p} {n}' for p, n in ranked(s.places))}")
    if s.doubts:
        why = [f"{n} because {DOUBT_TEXT.get(c, words(c))}" for c, n in ranked(s.doubts)]
        lines.append(f"not complete: {'; '.join(why)}")
    return "\n".join(lines)
