"""What a log of messages says, kept in memory: what `Replay` and `testing.FakeUnit` answer from (SDK-DESIGN.md, 7.3).

It answers as the unit does (UNIT.md, section 8), so a saved recording and the unit it came from give the same results.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, TypeVar

from ._calls import short
from .errors import OutdoorsError
from .messages import AlignmentMessage, EventMessage, Message, NowMessage, StreamMessage, VisitMessage
from .models import Alignment, Counts, Event, Now, Place, Stream, Visit
from .recording import RecordingHeader
from .text import NO_NAMES, Names, has_load, load_state
from .times import from_ms, iso, resolve, shifted, to_ms

T = TypeVar("T")

__all__ = ["EventAsk", "History", "VisitAsk", "count_visits"]

NOW_S = 5.0
"""A `now` message says what was there for this long; the history of a place with a camera reaches this far past
its newest data."""
TICK_MS = 200
"""The unit's step: at a place that only has recordings, now is the newest data rounded down to a whole step."""
BUCKET_MS = {"hour": 3_600_000, "day": 86_400_000}
BUCKETS = 1000
"""The most buckets of one answer."""
STATE_RANK = {"closed": 1, "merged": 2}
UNKNOWN = "none"
"""The type or the load of a visit whose type or load is not known, as a filter and in counts."""


@dataclass(frozen=True)
class VisitAsk:
    """Which visits are asked for."""

    place: str | None = None
    stream: str | None = None
    kind: str | None = None
    type: str | None = None
    load: str | None = None
    state: str | None = None
    zone: str | None = None
    complete: bool | None = None
    min_s: float | None = None
    start: datetime | None = None
    end: datetime | None = None

    def wants(self, v: Visit) -> bool:
        return (
            (self.place is None or v.place == self.place)
            and (self.stream is None or any(c.stream == self.stream for c in v.cameras))
            and (self.kind is None or v.kind == self.kind)
            and (self.type is None or (v.type or UNKNOWN) == self.type)
            and (self.load is None or (has_load(v) and load_state(v, UNKNOWN) == self.load))
            and (v.state == self.state if self.state is not None else v.state != "merged")
            and (self.zone is None or any(z.zone == self.zone for z in v.zones))
            and (self.complete is None or v.complete == self.complete)
            and (self.min_s is None or (v.duration_s or 0.0) >= self.min_s)
            and (self.start is None or v.end is None or v.end >= self.start)
            and (self.end is None or to_ms(v.start) <= last_ms(self.end))
        )


@dataclass(frozen=True)
class EventAsk:
    """Which events are asked for."""

    place: str | None = None
    stream: str | None = None
    visit: str | None = None
    kind: str | None = None
    start: datetime | None = None
    end: datetime | None = None

    def wants(self, e: Event) -> bool:
        return (
            (self.place is None or e.place == self.place)
            and (self.stream is None or e.stream == self.stream)
            and (self.visit is None or e.visit == self.visit)
            and (self.kind is None or e.kind == self.kind)
            and (self.start is None or e.time >= self.start)
            and (self.end is None or to_ms(e.time) <= last_ms(self.end))
        )


class History:
    """What is known after some messages. `stretch`: of a saved stretch of time only what its header's times hold."""

    def __init__(self, header: RecordingHeader | None = None, *, stretch: bool = False) -> None:
        self.names: Names = NO_NAMES if header is None else header.names
        self._kinds = () if header is None else tuple(header.kinds)
        self._stretch = header if stretch and header is not None and (header.start or header.end) else None
        self._places = {p.id: p for p in (header.places if header is not None else ())}
        self._streams = {s.id: s for s in (header.streams if header is not None else ())}
        self._visits: dict[str, Visit] = {}
        self._closings: dict[str, Visit] = {}
        self._events: list[Event] = []
        self._alignments: dict[str, list[tuple[datetime | None, Alignment]]] = {}
        self._nows: dict[str, list[Now]] = {}
        for a in header.alignments if header is not None else ():
            self._alignments[a.place] = [(a.updated, a)]

    def add(self, messages: Iterable[Message]) -> None:
        """Take more messages, in the order of the log."""
        for m in messages:
            if isinstance(m, VisitMessage):
                self.add_visit(m.visit)
            elif isinstance(m, EventMessage):
                self._events.append(m.event)
            elif isinstance(m, AlignmentMessage):
                at = m.alignment.updated or m.time
                self._alignments.setdefault(m.alignment.place, []).append((at, m.alignment))
            elif isinstance(m, StreamMessage):
                self._streams[m.stream.id] = m.stream
            elif isinstance(m, NowMessage) and m.now.time is not None:
                self._nows.setdefault(m.now.place, []).append(m.now)

    def add_visit(self, v: Visit) -> None:
        """Take a version of a visit: the highest `rev` counts, then the last state, then the later message."""
        known = self._visits.get(v.id)
        if known is None or version(v) >= version(known):
            self._visits[v.id] = v
        if v.state == "closed" and v.id not in self._closings:
            self._closings[v.id] = v

    # ---- what there is -----------------------------------------------------------------------------------------------
    def places(self) -> list[Place]:
        """The places of the header, then those only the messages name."""
        known = dict(self._places)
        for id in (*(v.place for v in self._visits.values()), *self._alignments, *self._nows):
            if id is not None and id not in known:
                streams = [s.id for s in self.streams() if s.place == id]
                known[id] = Place.read({"id": id, "name": id, "streams": streams, "live": False})
        return list(known.values())

    def streams(self) -> list[Stream]:
        """The streams of the header and of the messages, then those only the visits name."""
        known = dict(self._streams)
        for v in self._visits.values():
            for c in v.cameras:
                if c.stream not in known:
                    known[c.stream] = Stream.read(
                        {"id": c.stream, "name": c.stream, "place": v.place, "kind": "recording", "state": "stored"}
                    )
        return list(known.values())

    def place(self, id: str) -> Place:
        return _found({p.id: p for p in self.places()}, id, "place")

    def stream(self, id: str) -> Stream:
        return _found({s.id: s for s in self.streams()}, id, "stream")

    def check(self, place: str | None, stream: str | None) -> None:
        """The place and the stream that filter a list: the unit's, and the stream at the place (a wrong one is an
        `invalid_param`, as the unit says; where an id is part of what is asked for, it is `not_found`)."""
        if place is not None:
            _one_of([p.id for p in self.places()], place, "place")
        if stream is not None:
            _one_of([s.id for s in self.streams()], stream, "stream")
            found = self.stream(stream).place
            if place is not None and found not in (None, place):
                raise OutdoorsError("invalid_param", f"stream '{stream}' is not at place '{place}'", field="stream")

    def holds(self, kind: str) -> None:
        """A `no_data` error when the recording was saved without this kind of message: its header's `kinds` leave it
        out, and it holds none."""
        held = bool(self._visits) if kind == "visit" else bool(self._events)
        if self._kinds and kind not in self._kinds and not held:
            raise OutdoorsError("no_data", f"the recording holds no {kind}s: it was saved without them", status=404)

    def recorded(self, place: str) -> bool:
        """Whether a place only has recordings: the recording names its streams, and none is a camera. Then its history
        ends with its data, as the unit's does once they are over."""
        named = [s for s in self._streams.values() if s.place == place]
        return bool(named) and not any(s.kind == "camera" for s in named)

    def bounds(self, place: str | None = None, stream: str | None = None) -> tuple[datetime, datetime]:
        """The first and the newest data of a place or a stream; a `no_data` error when there is none."""
        times: list[datetime] = []
        visits, events = VisitAsk(place=place, stream=stream), EventAsk(place=place, stream=stream)
        for v in self._visits.values():
            if visits.wants(v):
                times += [v.start, last_seen(v)]
        times += [e.time for e in self._events if events.wants(e)]
        if stream is None:
            nows = (n.time for id, items in self._nows.items() if place in (None, id) for n in items)
            times += [t for t in nows if t is not None]
        saved = self._stretch
        if saved is not None:
            listed = saved.places if stream is None else saved.streams
            of = [x for x in listed if x.id == stream or (stream is None and place in (None, x.id))]
            times += [t for x in of for t in (x.start, x.end) if t is not None]
        first, newest = min(times, default=None), max(times, default=None)
        if saved is not None and first is not None and newest is not None:
            first, newest = max(first, saved.start or first), min(newest, saved.end or newest)
        if first is None or newest is None or first > newest:
            raise OutdoorsError("no_data", f"{_what(place, stream)} no data", status=404)
        return first, newest

    def time(self, text: str, role: Any, place: str | None = None, stream: str | None = None) -> datetime:
        """What a time parameter means here: the newest data stands for now."""
        try:
            start, newest = self.bounds(place, stream)
        except OutdoorsError:
            return resolve(text, role, newest=None)
        return resolve(text, role, newest=newest, start=None if stream is None else start)

    # ---- visits and events -------------------------------------------------------------------------------------------
    def visits(self, ask: VisitAsk) -> list[Visit]:
        """The visits as they are known now, by start, then id. Nobody is still there at a time nothing is known of."""
        self.holds("visit")
        found = [v for v in self._visits.values() if ask.wants(v)]
        if ask.start is not None:
            known = {id: self._known(id, ask.start) for id in {v.place for v in found if v.state == "open"}}
            found = [v for v in found if v.state != "open" or known[v.place]]
        return sorted(found, key=lambda v: (to_ms(v.start), v.id))

    def _known(self, place: str | None, t: datetime) -> bool:
        """Whether anything is known of a place at a time or later. A camera goes on when nothing is there."""
        camera = any(s.kind == "camera" and s.place == place for s in self.streams())
        try:
            return t <= self.bounds(None if camera else place)[1]
        except OutdoorsError:
            return False

    def visit(self, id: str) -> Visit:
        return _found(self._visits, id, "visit")

    def all_visits(self) -> list[Visit]:
        """Every visit, also of a recording saved without them (there are none then)."""
        return list(self._visits.values())

    def closings(self) -> list[Visit]:
        """Every visit as it was when it closed, in the order they ended."""
        self.holds("visit")
        return sorted(self._closings.values(), key=lambda v: (to_ms(v.end or v.start), v.id))

    def events(self, ask: EventAsk) -> list[Event]:
        """The events by time, then id."""
        self.holds("event")
        return sorted((e for e in self._events if ask.wants(e)), key=lambda e: (to_ms(e.time), e.id or ""))

    # ---- one moment --------------------------------------------------------------------------------------------------
    def at(self, place: str, t: datetime, kind: str | None = None, stream: str | None = None) -> Now:
        """What was at a place: as its last `now` message of the `NOW_S` seconds before says, else from the visits. At a
        place that only has recordings, a time after the newest data's step is told as of that step, and there is
        nothing after the newest data."""
        self.place(place)
        self.holds("visit")
        first, newest = self.bounds(place)
        over = self.recorded(place)
        latest = newest if over else shifted(newest, round(NOW_S * 1000))
        if self._stretch is not None and self._stretch.end is not None:
            latest = min(latest, self._stretch.end)
        if not first <= t <= latest:
            raise OutdoorsError("no_data", f"place '{place}' has data from {iso(first)} to {iso(newest)}", status=404)
        return self._picture(place, t, min(t, last_tick(newest)) if over else t, kind, stream)

    def _picture(self, place: str, t: datetime, seen: datetime, kind: str | None, stream: str | None) -> Now:
        """What was at a place at `seen`, told as of `t`."""
        since = [(to_ms(seen) - to_ms(n.time), n) for n in self._nows.get(place, []) if n.time is not None]
        last = min((s for s in since if s[0] >= 0), key=lambda s: s[0], default=None)
        if last is not None and last[0] <= NOW_S * 1000:
            now = last[1]
            raw: dict[str, Any] = {**now.raw, "objects": [o.raw for o in now.objects]}
        else:
            here = sorted((v for v in self.visits(VisitAsk(place=place)) if _there(v, seen)), key=lambda v: v.id)
            a = self.alignment_at(place, seen)
            kinds = [v.kind for v in here]
            raw = {"place": place, "vehicles": kinds.count("vehicle"), "people": kinds.count("person")}
            raw["objects"] = [_object(v, seen) for v in here]
            raw["alignment"] = None if a is None else {"state": a.state, "text": a.text}
        raw.update(time=iso(t), live=False, age_s=None)
        return narrowed(Now.read(raw, self.names), kind, stream)

    def now(self, place: str, kind: str | None = None, stream: str | None = None) -> Now:
        """What was at a place at the end of the data; of a place that only has recordings, at its newest step."""
        self.place(place)
        self.holds("visit")
        newest = self.bounds(place)[1]
        if not self.recorded(place):
            return self.at(place, newest, kind, stream)
        tick = last_tick(newest)
        return self._picture(place, tick, tick, kind, stream)

    def alignment_at(self, place: str, t: datetime) -> Alignment | None:
        """The alignment a place had at a time (one without a time counts for all times)."""
        known = [a for at, a in self._alignments.get(place, []) if at is None or at <= t]
        return known[-1] if known else None

    def alignment(self, place: str) -> Alignment:
        """The last alignment of a place."""
        known = self._alignments.get(place)
        if known:
            return known[-1][1]
        p = self.place(place)
        if p.alignment is None or p.alignment.state is None:
            raise OutdoorsError("no_data", f"place '{place}' has no alignment", status=404)
        brief = {"place": place, "state": p.alignment.state, "reference": None, "units": p.units, "updated": None}
        return Alignment.read({**brief, "text": p.alignment.text, "streams": [], "pairs": []})

    # ---- counts ------------------------------------------------------------------------------------------------------
    def counts(
        self,
        place: str | None,
        kind: str | None,
        start: datetime | None,
        end: datetime | None,
        bucket: str | None,
        stream: str | None = None,
        zone: str | None = None,
        min_s: float | None = None,
    ) -> Counts:
        """How many came and left, in all and by the hour or day of UTC."""
        if place is not None:
            self.place(place)
        self.holds("visit")
        if start is None or end is None:
            # what is not given is the data's, or the other end where all the data is beyond that
            first, newest = self.bounds(place, stream)
            start, end = start or min(first, end or first), end or max(newest, start or newest)
        count_visits((), place, kind, start, end, bucket)  # the buckets are checked first, as the unit does
        least = check_min_s(min_s)  # the unit looks at it last, after the times and the buckets
        visits = self.visits(VisitAsk(place=place, kind=kind, stream=stream, zone=zone, min_s=least))
        return count_visits(visits, place, kind, start, end, bucket)


VISIT_STATES = ("open", "closed", "merged")
MIN_S_MOST = 1e8


def check_state(state: str | None) -> None:
    """A visit state that the unit knows, or `invalid_param` in its words."""
    if state is not None and state not in VISIT_STATES:
        raise OutdoorsError("invalid_param", f"state is {', '.join(VISIT_STATES)}, not {state!r}", field="state")


def check_min_s(min_s: float | None) -> float | None:
    """A shortest stay as the unit reads what the yard sends (a number from 0 to 1e8), or `invalid_param` in its
    words (also for what is no number)."""
    if min_s is None:
        return None
    text = short(min_s)
    if not re.fullmatch(r"[0-9]{1,9}(\.[0-9]{1,20})?", text) or float(text) > MIN_S_MOST:
        raise OutdoorsError(
            "invalid_param", f"min_s is a number of seconds from 0 to {MIN_S_MOST:g}, not {text[:40]!r}", field="min_s"
        )
    return float(text)


def narrowed(now: Now, kind: str | None, stream: str | None) -> Now:
    """A picture of a place with only its vehicles or people, and only what one stream sees; as it is without both."""
    if kind is None and stream is None:
        return now
    kept = [
        o
        for o in now.objects
        if kind in (None, o.kind) and (stream is None or stream in o.cameras or stream in o.tracks)
    ]
    kinds = [o.kind for o in kept]
    raw = {**now.raw, "vehicles": kinds.count("vehicle"), "people": kinds.count("person")}
    return Now.read({**raw, "objects": [o.raw for o in kept]}, now.names)


def count_visits(
    visits: Sequence[Visit],
    place: str | None,
    kind: str | None,
    start: datetime,
    end: datetime,
    bucket: str | None,
) -> Counts:
    """Counts as the unit makes them (SDK-DESIGN.md, 7.4): a visit came at its start and left at its end; types and
    loads are of those that came, the stays of those that left. The last moment counts in, unless a bucket starts
    there."""
    lo, hi = to_ms(start), max(to_ms(start), to_ms(end))

    def last_of(step: int) -> int:
        """The last moment that counts."""
        return hi - 1 if hi % step == 0 and hi > lo else hi

    name = bucket
    if name is None:  # days when there would be too many hours
        step = BUCKET_MS["hour"]
        name = "hour" if last_of(step) // step - lo // step < BUCKETS else "day"
    if name not in BUCKET_MS:
        raise OutdoorsError("invalid_param", f"bucket is hour or day, not '{name}'", field="bucket")
    step = BUCKET_MS[name]
    last = last_of(step)
    first_bucket, last_bucket = lo // step, last // step
    if last_bucket - first_bucket >= BUCKETS:
        more = "" if name == "day" else " or bucket=day"
        raise OutdoorsError(
            "invalid_param", f"more than {BUCKETS} buckets: ask for a shorter time{more}", field="bucket"
        )
    buckets = [_Tally() for _ in range(last_bucket - first_bucket + 1)]
    total = _Tally()
    for v in visits:
        if v.state == "merged":
            continue
        came, left = to_ms(v.start), None if v.state != "closed" or v.end is None else to_ms(v.end)
        if lo <= came <= last:
            for tally in (buckets[came // step - first_bucket], total):
                tally.came(v)
        if left is not None and lo <= left <= last:
            for tally in (buckets[left // step - first_bucket], total):
                tally.gone(v)
    rows = [
        {
            "start": iso(from_ms(max(lo, (first_bucket + i) * step))),
            "end": iso(from_ms(min(hi, (first_bucket + i + 1) * step))),
            **tally.data(),
        }
        for i, tally in enumerate(buckets)
    ]
    head = {"place": place, "kind": kind, "from": iso(from_ms(lo)), "to": iso(from_ms(hi)), "bucket": name}
    return Counts.read({**head, "buckets": rows, "total": total.data()})


class _Tally:
    """What came and left in one stretch of time."""

    def __init__(self) -> None:
        self.arrived = 0
        self.types: dict[str, int] = {}
        self.loads: dict[str, int] = {}
        self.left = 0
        self.stays: list[int] = []

    def came(self, v: Visit) -> None:
        self.arrived += 1
        self.types[v.type or UNKNOWN] = self.types.get(v.type or UNKNOWN, 0) + 1
        if has_load(v):
            state = load_state(v, UNKNOWN)
            self.loads[state] = self.loads.get(state, 0) + 1

    def gone(self, v: Visit) -> None:
        self.left += 1
        self.stays.append(round_half_up((v.duration_s or 0.0) * 1000))

    def data(self) -> dict[str, Any]:
        mean = round_half_up(sum(self.stays) / len(self.stays)) / 1000 if self.stays else None
        return {
            "arrived": self.arrived,
            "left": self.left,
            "by_type": dict(sorted(self.types.items())),
            "by_load": dict(sorted(self.loads.items())),
            "longest_s": max(self.stays) / 1000 if self.stays else None,
            "mean_s": mean,
        }


def last_ms(end: datetime) -> int:
    """The last millisecond of a stretch of time: its end counts in, unless it is midnight (UTC), so that days share
    nothing."""
    ms = to_ms(end)
    return ms - 1 if ms % BUCKET_MS["day"] == 0 else ms


def last_tick(t: datetime) -> datetime:
    """The last whole step of the unit (`TICK_MS`) at or before a time."""
    ms = to_ms(t)
    return from_ms(ms - ms % TICK_MS)


def round_half_up(x: float) -> int:
    """The whole number next to `x`, halves up."""
    return int((x + 0.5) // 1)


def version(v: Visit) -> tuple[int, int]:
    """What orders a visit's versions."""
    return v.rev or 0, STATE_RANK.get(v.state, 0)


def last_seen(v: Visit) -> datetime:
    """The newest time a visit tells of."""
    return v.end or shifted(v.start, round_half_up((v.duration_s or 0.0) * 1000))


def _found(items: Mapping[str, T], id: str, what: str) -> T:
    if id in items:
        return items[id]
    raise OutdoorsError("not_found", f"no {what} '{id}'", status=404, field=what)


def _one_of(ids: Sequence[str], id: str, what: str) -> None:
    if id not in ids:
        raise OutdoorsError("invalid_param", f"{what} is {', '.join(ids)}, not '{id}'", field=what)


def _what(place: str | None, stream: str | None) -> str:
    if stream is not None:
        return f"stream '{stream}' has"
    return "there is" if place is None else f"place '{place}' has"


def _there(v: Visit, t: datetime) -> bool:
    return v.start <= t and (v.end is None or t <= v.end)


def _within(part: Any, t: datetime) -> bool:
    return part.start is not None and part.start <= t and (part.end is None or t <= part.end)


def _object(v: Visit, t: datetime) -> dict[str, Any]:
    """What a visit says about its object at a time: no position, but the rest."""
    stop = next((s for s in v.stops if _within(s, t)), None)
    seen = [c for c in v.cameras if _within(c, t)]
    return {
        "id": v.id,
        "visit": v.id,
        "kind": v.kind,
        "type": v.type,
        "label": v.label,
        "type_sure": v.type_sure,
        "description": v.description,
        "position": None,
        "heading_deg": None,
        "size_m": None,
        "speed_mps": None,
        "state": "unknown" if stop is None else "standing",
        "since": None if stop is None else iso(stop.start),
        "seen": iso(
            t if seen else max((c.end for c in v.cameras if c.end is not None and c.end <= t), default=v.start)
        ),
        "cameras": [c.stream for c in seen],
        "tracks": {c.stream: c.tracks[-1] for c in seen if c.tracks},
        "boxes": {},
        "zones": list(dict.fromkeys(z.zone for z in v.zones if _within(z, t))),
        "load": None if v.load is None else v.load.raw,
        "cargo": None if v.cargo is None else v.cargo.raw,
    }
