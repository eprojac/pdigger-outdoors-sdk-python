"""Simple mode: one object for a unit, plain blocking calls, results that describe themselves (SDK-DESIGN.md, 2)."""

from __future__ import annotations

import contextlib
import os
import time as _time
from collections.abc import Callable, Generator, Iterator, Mapping, Sequence
from datetime import date
from types import TracebackType
from typing import Any, TypeVar

import httpx

from . import _calls as calls
from . import _live as flows
from ._calls import Call, Picture
from ._flow import Flow, SyncIO, drive, fetch, run
from ._history import count_visits, narrowed
from ._save import Saved, Writer
from ._scope import check_picture, only_place, only_stream, read_kind, read_kinds, read_limit, read_time
from ._settings import STREAM_TIMEOUT_S, TIMEOUT_S, Settings
from .errors import OutdoorsError
from .messages import LOGGED
from .models import Alignment, Counts, Event, Now, Place, Root, Stream, Visit
from .report import Results, VisitReport, Visits
from .text import NO_NAMES, Names
from .times import TimeLike, window

T = TypeVar("T")

__all__ = ["Yard"]


class _Link:
    """The connection that a yard and its narrowed yards share."""

    def __init__(self, settings: Settings, sleep: Callable[[float], None] | None) -> None:
        self.settings = settings
        self.policy = settings.policy
        self.client = httpx.Client(transport=settings.transport)
        self.sleep = sleep or settings.sleep or _time.sleep
        self.names: Names | None = None

    def io(self) -> SyncIO:
        return SyncIO(self.settings.requests, self.client, self.sleep)

    def run(self, flow: Flow[T]) -> T:
        return run(flow, self.io())

    def get(self, call: Call[T]) -> T:
        return self.run(fetch(self.policy, call))

    def emit(self, flow: Flow[None]) -> Generator[Any, None, None]:
        return drive(flow, self.io())


class Yard:
    """A unit: what is in the yard now, and what was there before.

    ```python
    from pdigger_outdoors_sdk import Yard

    with Yard() as yard:
        print(yard.visits(last="2h").describe())
    ```

    Args:
        url: The unit's address. Without it: the environment variable `PDIGGER_OUTDOORS_URL`, else
            `http://outdoors-orin.local:8130`.
        token: A bearer token, when a proxy in front of the unit asks for one.
        timeout: The longest a request may take without any news, in seconds.
        stream_timeout: The longest a live stream may be silent before it counts as broken, in seconds.
        retries: How often a failed request is sent again.
        headers: More headers to send.
        transport: An `httpx.BaseTransport` (a proxy, or `testing.FakeUnit`).
        sleep: What waits, instead of `time.sleep`.
        seed: A seed for the random part of the waits.
    """

    def __init__(
        self,
        url: str | None = None,
        *,
        token: str | None = None,
        timeout: float = TIMEOUT_S,
        stream_timeout: float = STREAM_TIMEOUT_S,
        retries: int = 3,
        headers: Mapping[str, str] | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] | None = None,
        seed: int | None = None,
    ) -> None:
        settings = Settings.make(
            url,
            token=token,
            timeout=timeout,
            stream_timeout=stream_timeout,
            retries=retries,
            headers=headers,
            transport=transport,
            seed=seed,
        )
        self._link = _Link(settings, sleep)
        self._place: str | None = None
        self._stream: str | None = None
        self.url = settings.requests.base_url
        """The unit's address."""

    def close(self) -> None:
        """Close all connections."""
        self._link.client.close()

    def __enter__(self) -> Yard:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()

    # ---- narrowing ---------------------------------------------------------------------------------------------------
    def _narrow(self, place: str | None, stream: str | None) -> Yard:
        other = object.__new__(type(self))
        other._link, other.url = self._link, self.url
        other._place, other._stream = place, stream
        return other

    def place(self, place: str) -> Yard:
        """The same yard, narrowed to one place: every call is about it."""
        return self._narrow(place, None)

    def stream(self, stream: str) -> Yard:
        """The same yard, narrowed to one camera or recording: every call is about what it saw."""
        return self._narrow(None, stream)

    def _where(self, place: str | None, stream: str | None) -> tuple[str | None, str | None]:
        """What a call is about: its own arguments, else what this yard is narrowed to."""
        if place is not None or stream is not None:
            return self._place if place is None else place, stream
        return self._place, self._stream

    def _one_place(self, place: str | None, stream: str | None) -> str:
        """The one place a call is about."""
        if place is not None:
            return place
        if stream is not None:
            found = self._link.get(calls.get_stream(stream)).place
            if found is not None:
                return found
        return only_place([p.id for p in self._link.get(calls.list_places())])

    def _names(self) -> Names:
        """What zones and gates are called (read once; empty while the unit does not say)."""
        link = self._link
        if link.names is None:
            names = link.run(flows.read_names(link.policy))
            if names is NO_NAMES:
                return names
            link.names = names
        return link.names

    # ---- what there is -----------------------------------------------------------------------------------------------
    def about(self) -> Root:
        """What the unit is."""
        return self._link.get(calls.get_root())

    def streams(self) -> Results[Stream]:
        """The cameras and recordings."""
        streams = self._link.get(calls.list_streams(self._place))
        return Results(s for s in streams if self._stream in (None, s.id))

    def places(self) -> Results[Place]:
        """The places."""
        places = self._link.get(calls.list_places())
        return Results(
            p for p in places if self._place in (None, p.id) and (self._stream is None or self._stream in p.streams)
        )

    def alignment(self, place: str | None = None) -> Alignment:
        """How a place's cameras are tied together."""
        place, stream = self._where(place, None)
        return self._link.get(calls.get_alignment(self._one_place(place, stream)))

    # ---- one moment --------------------------------------------------------------------------------------------------
    def now(self, place: str | None = None, *, kind: str | None = None) -> Now:
        """What is at a place now."""
        return self._now(place, kind, None)

    def at(self, time: TimeLike, place: str | None = None, *, kind: str | None = None) -> Now:
        """What was at a place at a time, such as `"2026-11-06T09:30:00Z"`, `"-15m"` or a `datetime`."""
        return self._now(place, kind, time)

    def _now(self, place: str | None, kind: str | None, at: TimeLike | None) -> Now:
        place, stream = self._where(place, None)
        kind, at = read_kind(kind), read_time(at, "at")
        call = calls.get_now(self._one_place(place, stream), at=at, kind=kind, names=self._names())
        return narrowed(self._link.get(call), None, stream)

    def watch(self, place: str | None = None, *, kind: str | None = None) -> Iterator[Now]:
        """What is at a place, about once a second, for as long as you read on."""
        place, stream = self._where(place, None)
        kind = read_kind(kind)
        flow = flows.watch(self._link.policy, self._one_place(place, stream), kind, stream)
        return self._link.emit(flow)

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
        """The visits of a stretch of time, oldest first: `since` and `until`, or `last="2h"`, or
        `day="2026-11-06"`; without any of them, all there are.

        Args:
            place: Only of this place.
            stream: Only those this camera saw.
            kind: `vehicle`, `person` or `all`.
            since: From this time on.
            until: Up to this time (it counts in, unless it is midnight UTC).
            last: The last so many `s`, `m`, `h` or `d`.
            day: One whole day (UTC).
            type: Only this type, such as `semi_trailer` (`none`: not known).
            load: Only with this load: `loaded`, `empty`, `covered`, `hidden`, or `none` (not known).
            zone: Only those that were in this zone of the place (its id, such as `scale`).
            state: Only `open`, `closed` or `merged` ones; without it, all but the merged ones.
            complete: Only complete ones, or only the others.
            min_s: Only those at least that many seconds long.
            limit: Only the newest so many.
        """
        place, stream = self._where(place, stream)
        from_, to = window(since, until, last, day)
        limit = read_limit(limit)
        call = calls.list_visits(
            place=place,
            stream=stream,
            kind=read_kind(kind),
            type=type,
            load=load,
            state=state,
            zone=zone,
            complete=complete,
            min_s=min_s,
            from_=from_,
            to=to,
            order="asc" if limit is None else "desc",
        )
        found: list[Visit] = self._link.run(flows.collect(flows.pages(self._link.policy, call, limit)))
        if limit is not None:
            found.reverse()
        names = self._names()
        return Visits(VisitReport(v, names) for v in found if state is not None or v.state != "merged")

    def visit(self, id: str) -> VisitReport:
        """One visit."""
        return VisitReport(self._link.get(calls.get_visit(id)), self._names())

    def follow(
        self,
        place: str | None = None,
        *,
        stream: str | None = None,
        kind: str | None = "vehicle",
        zone: str | None = None,
        since: TimeLike | None = None,
    ) -> Iterator[VisitReport]:
        """A report of every visit as it closes, for as long as you read on (with `zone` only of those that were in it).
        With `since` (a time, or `"-2h"`) the stored ones come first, then live ones: none missing, none twice."""
        place, stream = self._where(place, stream)
        since = read_time(since, "since")
        ask = flows.FollowAsk(place=place, stream=stream, kind=read_kind(kind), zone=zone, since=since)
        return self._link.emit(flows.follow(self._link.policy, ask))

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
        """What happened in a stretch of time, oldest first (`kind`: `arrived`, `stopped`, `crossed`, ...; `limit`: only
        the newest so many)."""
        place, stream = self._where(place, stream)
        from_, to = window(since, until, last, day)
        limit = read_limit(limit)
        call = calls.list_events(
            place=place,
            stream=stream,
            visit=visit,
            kind=kind,
            from_=from_,
            to=to,
            order="asc" if limit is None else "desc",
            names=self._names(),
        )
        found: list[Event] = self._link.run(flows.collect(flows.pages(self._link.policy, call, limit)))
        if limit is not None:
            found.reverse()
        return Results(found)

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
        1000 hours). `zone` and `min_s` as for `visits`. Of a
        yard narrowed to a stream, the visits that stream saw."""
        place, stream = self._where(place, None)
        from_, to = window(since, until, last, day)
        wanted = read_kind(kind)
        if stream is None:
            return self._link.get(
                calls.get_counts(place=place, kind=wanted, zone=zone, min_s=min_s, from_=from_, to=to, bucket=bucket)
            )
        call = calls.list_visits(stream=stream, kind=wanted, zone=zone, min_s=min_s, from_=from_, to=to)
        visits, start, end = self._link.run(flows.whole_list(self._link.policy, call))
        if start is None or end is None:
            raise OutdoorsError("no_data", f"stream '{stream}' has no data yet")
        return count_visits(visits, self._one_place(None, stream), wanted, start, end, bucket)

    # ---- pictures and recordings -------------------------------------------------------------------------------------
    def picture(
        self,
        stream: str | None = None,
        *,
        at: TimeLike | None = None,
        visit: str | None = None,
        when: str | None = None,
    ) -> Picture:
        """A picture: of a stream, the newest or the one nearest to `at`; or of a visit (`when`: `best`, `arrived` or
        `left`)."""
        check_picture(stream, at, visit, when)
        if visit is not None:
            return self._link.get(calls.get_visit_picture(visit, when=when))
        at = read_time(at, "at")
        if stream is None:
            stream = self._stream or only_stream([s.id for s in self.streams()])
        return self._link.get(calls.get_stream_picture(stream, at=at))

    def save(
        self,
        path: str | os.PathLike[str],
        *,
        place: str | None = None,
        since: TimeLike | None = None,
        until: TimeLike | None = None,
        last: str | None = None,
        day: str | date | None = None,
        kinds: Sequence[str] | None = None,
    ) -> Saved:
        """Write the history of a stretch of time to a file that `Replay.open` reads (gzip when it ends in `.gz`)."""
        place, stream = self._where(place, None)
        from_, to = window(since, until, last, day)
        if place is None and stream is not None:
            place = self._one_place(None, stream)
        writer = Writer(path)
        try:
            ask = flows.SaveAsk(place, from_, to, read_kinds(kinds, LOGGED))
            with contextlib.closing(self._link.emit(flows.save(self._link.policy, ask))) as lines:
                for line in lines:  # (when a line cannot be written, the export is closed at once)
                    writer.write(line)
        except BaseException:
            writer.abort()
            raise
        return writer.finish()
