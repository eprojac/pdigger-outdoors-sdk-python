"""Simple mode without a unit: the same questions, answered from a recording (SDK-DESIGN.md, 7.3)."""

from __future__ import annotations

import os
from collections.abc import Iterable, Iterator
from datetime import date, datetime
from typing import Any

import httpx

from . import text
from ._calls import Picture
from ._history import EventAsk, History, VisitAsk, check_min_s, check_state, last_seen, narrowed
from ._scope import only_place, read_kind, read_limit, read_time
from .errors import OutdoorsError
from .messages import Message, NowMessage
from .models import Alignment, Counts, Event, Now, Place, Stream
from .recording import Recording, RecordingHeader, read_recording, source_name
from .report import Results, Summary, VisitReport, Visits
from .times import TimeLike, iso, time_param, window

__all__ = ["Replay"]


class Replay:
    """A recording, with the calls of a `Yard`.

    ```python
    from pdigger_outdoors_sdk import Replay

    replay = Replay.open("yard.ndjson")
    print(replay.visits().describe())
    ```
    """

    def __init__(self, recording: Recording, source: str = "recording") -> None:
        self._history = History(recording.header, stretch=True)
        self._history.add(recording.messages)
        self._recording = recording
        self._place: str | None = None
        self._stream: str | None = None
        self.source = source
        """Where it was read from: a path, or an address without a user, a password, and what follows ? or #."""

    @classmethod
    def open(cls, source: str | os.PathLike[str], *, transport: httpx.BaseTransport | None = None) -> Replay:
        """A recording in a file or at an `http(s)` address, plain or gzip."""
        return cls(read_recording(source, transport), source_name(os.fspath(source)))

    @classmethod
    def of_lines(cls, lines: Iterable[str]) -> Replay:
        """A recording that is in memory already."""
        return cls(read_recording(lines))

    @property
    def header(self) -> RecordingHeader | None:
        """The recording's first line."""
        return self._recording.header

    @property
    def messages(self) -> list[Message]:
        """All its messages, in the order of the log."""
        return list(self._recording.messages)

    @property
    def skipped(self) -> int:
        """How many lines were no message."""
        return self._recording.skipped

    def describe(self) -> str:
        """One line of plain English."""
        return text.describe_recording(**self._facts())

    def to_dict(self) -> dict[str, Any]:
        """The same as data."""
        facts = self._facts()
        start, end = facts["start"], facts["end"]
        return {**facts, "start": None if start is None else iso(start), "end": None if end is None else iso(end)}

    def _facts(self) -> dict[str, Any]:
        h = self.header
        start, end = self._bounds()
        return {
            "unit_id": None if h is None else h.unit_id,
            "unit_name": None if h is None else h.unit_name,
            "places": len(self._history.places()),
            "streams": len(self._history.streams()),
            "messages": len(self._recording.messages),
            "visits": sum(v.state != "merged" for v in self._history.all_visits()),
            "start": start,
            "end": end,
        }

    def _bounds(self) -> tuple[datetime | None, datetime | None]:
        try:
            return self._history.bounds()
        except OutdoorsError:
            return None, None

    # ---- narrowing ---------------------------------------------------------------------------------------------------
    def _narrow(self, place: str | None, stream: str | None) -> Replay:
        other = object.__new__(type(self))
        other._history, other._recording, other.source = self._history, self._recording, self.source
        other._place, other._stream = place, stream
        return other

    def place(self, place: str) -> Replay:
        """The same recording, narrowed to one place."""
        return self._narrow(self._history.place(place).id, None)

    def stream(self, stream: str) -> Replay:
        """The same recording, narrowed to one camera."""
        return self._narrow(None, self._history.stream(stream).id)

    def _where(self, place: str | None, stream: str | None) -> tuple[str | None, str | None]:
        """What a call is about: its own arguments, else what this replay is narrowed to (as `Yard`; nothing is looked
        up yet: the arguments are checked first, in the order a `Yard` checks them)."""
        if place is not None or stream is not None:
            return self._place if place is None else place, stream
        return self._place, self._stream

    def _one_place(self, place: str | None, stream: str | None) -> str:
        if place is not None:
            return place
        if stream is not None:
            found = self._history.stream(stream).place
            if found is not None:
                return found
        return only_place([p.id for p in self._history.places()])

    def _time(self, text: str | None, role: Any, place: str | None, stream: str | None) -> datetime | None:
        return None if text is None else self._history.time(text, role, place, stream)

    def _interval(
        self, from_: str | None, to: str | None, place: str | None, stream: str | None
    ) -> tuple[datetime | None, datetime | None]:
        """The times of a window (`window()` checked them already), as the unit works them out."""
        start, end = self._time(from_, "from", place, stream), self._time(to, "to", place, stream)
        if start is not None and end is not None and start > end:
            raise OutdoorsError("invalid_param", f"from ({iso(start)}) is after to ({iso(end)})", field="from")
        return start, end

    # ---- what there is -----------------------------------------------------------------------------------------------
    def streams(self) -> Results[Stream]:
        """The cameras and recordings."""
        return Results(
            s for s in self._history.streams() if self._place in (None, s.place) and self._stream in (None, s.id)
        )

    def places(self) -> Results[Place]:
        """The places."""
        return Results(
            p
            for p in self._history.places()
            if self._place in (None, p.id) and (self._stream is None or self._stream in p.streams)
        )

    def alignment(self, place: str | None = None) -> Alignment:
        """How a place's cameras were tied together at the end."""
        place, stream = self._where(place, None)
        return self._history.alignment(self._one_place(place, stream))

    # ---- one moment --------------------------------------------------------------------------------------------------
    def now(self, place: str | None = None, *, kind: str | None = None) -> Now:
        """What was at a place at the end of the recording."""
        place, stream = self._where(place, None)
        wanted = read_kind(kind)
        return self._history.now(self._one_place(place, stream), wanted, stream)

    def at(self, time: TimeLike, place: str | None = None, *, kind: str | None = None) -> Now:
        """What was at a place at a time (`"-15m"` counts from the end of the recording)."""
        place, stream = self._where(place, None)
        wanted, text = read_kind(kind), time_param(time, "at")
        where = self._one_place(place, stream)
        self._history.place(where)
        return self._history.at(where, self._history.time(text, "at", where), wanted, stream)

    def watch(self, place: str | None = None, *, kind: str | None = None) -> Iterator[Now]:
        """The recorded `now` pictures of a place, in their order (only a recording of live messages has them)."""
        place, stream = self._where(place, None)
        wanted = read_kind(kind)
        where = self._one_place(place, stream)
        self._history.place(where)
        nows = (m.now for m in self._recording.messages if isinstance(m, NowMessage))
        return (narrowed(now, wanted, stream) for now in nows if now.place == where)

    # ---- visits ------------------------------------------------------------------------------------------------------
    def visits(
        self,
        place: str | None = None,
        *,
        stream: str | None = None,
        kind: str | None = "vehicle",
        since: TimeLike | None = None,
        until: TimeLike | None = None,
        last: str | None = None,
        day: str | date | None = None,
        type: str | None = None,
        load: str | None = None,
        zone: str | None = None,
        state: str | None = None,
        complete: bool | None = None,
        min_s: float | None = None,
        limit: int | None = None,
    ) -> Visits:
        """The visits of a stretch of time, oldest first (see `Yard.visits`)."""
        place, stream = self._where(place, stream)
        from_, to = window(since, until, last, day)
        limit, wanted = read_limit(limit), read_kind(kind)
        self._history.check(place, stream)
        check_state(state)  # as the unit: after the place and the stream, before the times
        least = check_min_s(min_s)
        start, end = self._interval(from_, to, place, stream)
        ask = VisitAsk(
            place=place,
            stream=stream,
            kind=wanted,
            type=type,
            load=load,
            state=state,
            zone=zone,
            complete=complete,
            min_s=least,
            start=start,
            end=end,
        )
        found = self._history.visits(ask)
        names = self._history.names
        return Visits(VisitReport(v, names) for v in (found if limit is None else found[-limit:]))

    def visit(self, id: str) -> VisitReport:
        """One visit."""
        return VisitReport(self._history.visit(id), self._history.names)

    def follow(
        self,
        place: str | None = None,
        *,
        stream: str | None = None,
        kind: str | None = "vehicle",
        zone: str | None = None,
        since: TimeLike | None = None,
    ) -> Iterator[VisitReport]:
        """A report of every visit that closed, in the order they ended; with `since` only those that ended later."""
        place, stream = self._where(place, stream)
        text, wanted = read_time(since, "since"), read_kind(kind)
        self._history.check(place, stream)
        start = self._time(text, "since", place, stream)
        ask = VisitAsk(place=place, stream=stream, kind=wanted, zone=zone)
        closings = [v for v in self._history.closings() if ask.wants(v) and (start is None or last_seen(v) >= start)]
        return (VisitReport(v, self._history.names) for v in closings)

    def summary(self) -> Summary:
        """All visits in a few lines."""
        return self.visits(kind="all").summary()

    # ---- events and counts -------------------------------------------------------------------------------------------
    def events(
        self,
        place: str | None = None,
        *,
        stream: str | None = None,
        visit: str | None = None,
        kind: str | None = None,
        since: TimeLike | None = None,
        until: TimeLike | None = None,
        last: str | None = None,
        day: str | date | None = None,
        limit: int | None = None,
    ) -> Results[Event]:
        """What happened in a stretch of time, oldest first (see `Yard.events`)."""
        place, stream = self._where(place, stream)
        from_, to = window(since, until, last, day)
        limit = read_limit(limit)
        self._history.check(place, stream)
        start, end = self._interval(from_, to, place, stream)
        ask = EventAsk(place=place, stream=stream, visit=visit, kind=kind, start=start, end=end)
        found = self._history.events(ask)
        return Results(found if limit is None else found[-limit:])

    def counts(
        self,
        place: str | None = None,
        *,
        kind: str | None = "vehicle",
        zone: str | None = None,
        min_s: float | None = None,
        since: TimeLike | None = None,
        until: TimeLike | None = None,
        last: str | None = None,
        day: str | date | None = None,
        bucket: str | None = None,
    ) -> Counts:
        """How many came and left, in all and by the hour (`bucket="day"`: by the day; also when there would be over
        1000 hours)."""
        place, stream = self._where(place, None)
        from_, to = window(since, until, last, day)
        wanted = read_kind(kind)
        self._history.check(place, stream)
        start, end = self._interval(from_, to, place, stream)
        if place is None and stream is not None:
            counts = self._history.counts(None, wanted, start, end, bucket, stream, zone, min_s)
            return Counts.read({**counts.raw, "place": self._one_place(None, stream)})
        return self._history.counts(place, wanted, start, end, bucket, None, zone, min_s)

    def picture(
        self,
        stream: str | None = None,
        *,
        at: TimeLike | None = None,
        visit: str | None = None,
        when: str | None = None,
    ) -> Picture:
        """A recording holds no pictures: always a `no_data` error."""
        raise OutdoorsError("no_data", "a recording holds no pictures")
