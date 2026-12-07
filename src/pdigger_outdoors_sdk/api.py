"""Every operation of the unit's API as one method (SDK-DESIGN.md, 3.3): typed results, `OutdoorsError` on failure.

The methods are named like the operations of the API document and take the API's own parameters (`from` is `from_`).
Each sends one request. Their results know ids only: the client's own methods (`client.live`, `client.visits`, ...) also
know what zones and gates are called, go through all pages, and connect again when a stream ends.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, TypeVar

from . import _calls as calls
from . import _live as flows
from ._calls import Call, Metrics, Picture
from ._flow import adrive, arun, fetch
from ._stream import AsyncStream
from .messages import Message
from .models import Alignment, Counts, Event, Frame, Health, Now, Page, Path, Place, Root, Stream, Visit
from .times import TimeLike

if TYPE_CHECKING:
    from .client import OutdoorsClient

T = TypeVar("T")

__all__ = ["Api"]


class Api:
    """The 22 operations."""

    def __init__(self, client: OutdoorsClient) -> None:
        self._client = client

    async def _do(self, call: Call[T]) -> T:
        return await arun(fetch(self._client.policy, call), self._client.io())

    # ---- the unit ----------------------------------------------------------------------------------------------------
    async def get_root(self) -> Root:
        """What the unit is."""
        return await self._do(calls.get_root())

    async def get_open_api(self) -> dict[str, Any]:
        """The API's own description (OpenAPI)."""
        return await self._do(calls.get_open_api())

    async def get_health(self) -> Health:
        """Whether the unit works."""
        return await self._do(calls.get_health())

    async def get_metrics(self) -> Metrics:
        """The unit's numbers for a monitoring system."""
        return await self._do(calls.get_metrics())

    # ---- streams -----------------------------------------------------------------------------------------------------
    async def list_streams(self, *, place: str | None = None, kind: str | None = None) -> tuple[Stream, ...]:
        """The cameras and recordings (`kind`: `camera` or `recording`)."""
        return await self._do(calls.list_streams(place, kind))

    async def get_stream(self, stream: str) -> Stream:
        """One stream."""
        return await self._do(calls.get_stream(stream))

    async def list_stream_frames(
        self,
        stream: str,
        *,
        from_: TimeLike | None = None,
        to: TimeLike | None = None,
        limit: int | None = None,
        cursor: str | None = None,
        layers: Sequence[str] | None = None,
        every: float | None = None,
    ) -> Page[Frame]:
        """A page of a stream's stored frames."""
        return await self._do(
            calls.list_stream_frames(stream, from_=from_, to=to, limit=limit, cursor=cursor, layers=layers, every=every)
        )

    async def get_frame(self, stream: str, g: int | str = "latest", *, layers: Sequence[str] | None = None) -> Frame:
        """One frame: its number, or `latest`."""
        return await self._do(calls.get_frame(stream, g, layers=layers))

    def stream_frames(
        self, stream: str, *, layers: Sequence[str] | None = None, max_s: int | None = None
    ) -> AsyncStream[Frame]:
        """A stream's frames as they are interpreted, over one connection. `client.streams.frames(...)` connects again
        and fills the holes."""
        call = calls.stream_frames(stream, layers=layers, max_s=max_s)
        return AsyncStream(adrive(flows.one_frames(self._client.policy, call), self._client.io()))

    async def get_stream_picture(self, stream: str, *, at: TimeLike | None = None) -> Picture:
        """A picture of a stream: the newest, or the one nearest to a time."""
        return await self._do(calls.get_stream_picture(stream, at=at))

    # ---- places ------------------------------------------------------------------------------------------------------
    async def list_places(self) -> tuple[Place, ...]:
        """The places."""
        return await self._do(calls.list_places())

    async def get_place(self, place: str) -> Place:
        """One place."""
        return await self._do(calls.get_place(place))

    async def get_now(self, place: str, *, at: TimeLike | None = None, kind: str | None = None) -> Now:
        """What is at a place, now or at a time."""
        return await self._do(calls.get_now(place, at=at, kind=kind))

    async def get_alignment(self, place: str) -> Alignment:
        """How a place's cameras are tied together."""
        return await self._do(calls.get_alignment(place))

    # ---- history -----------------------------------------------------------------------------------------------------
    async def list_visits(
        self,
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
    ) -> Page[Visit]:
        """A page of visits. `client.visits(...)` reads all pages."""
        return await self._do(
            calls.list_visits(
                place=place,
                stream=stream,
                kind=kind,
                type=type,
                load=load,
                state=state,
                zone=zone,
                complete=complete,
                min_s=min_s,
                from_=from_,
                to=to,
                order=order,
                limit=limit,
                cursor=cursor,
            )
        )

    async def get_visit(self, visit: str) -> Visit:
        """One visit."""
        return await self._do(calls.get_visit(visit))

    async def get_visit_path(self, visit: str, *, step: float | None = None) -> Path:
        """The way a visit's object took (`step`: at least this many seconds between points)."""
        return await self._do(calls.get_visit_path(visit, step=step))

    async def get_visit_picture(self, visit: str, *, when: str | None = None) -> Picture:
        """A picture of a visit (`when`: `best`, `arrived` or `left`)."""
        return await self._do(calls.get_visit_picture(visit, when=when))

    async def list_events(
        self,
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
    ) -> Page[Event]:
        """A page of events. `client.events(...)` reads all pages."""
        return await self._do(
            calls.list_events(
                place=place,
                stream=stream,
                visit=visit,
                kind=kind,
                from_=from_,
                to=to,
                order=order,
                limit=limit,
                cursor=cursor,
            )
        )

    async def get_counts(
        self,
        *,
        place: str | None = None,
        kind: str | None = None,
        zone: str | None = None,
        min_s: float | None = None,
        from_: TimeLike | None = None,
        to: TimeLike | None = None,
        bucket: str | None = None,
    ) -> Counts:
        """How many came and left (`bucket`: `hour` or `day`)."""
        return await self._do(
            calls.get_counts(place=place, kind=kind, zone=zone, min_s=min_s, from_=from_, to=to, bucket=bucket)
        )

    # ---- live --------------------------------------------------------------------------------------------------------
    def live(
        self,
        *,
        place: str | None = None,
        stream: str | None = None,
        kinds: Sequence[str] | None = None,
        since: TimeLike | None = None,
        max_s: int | None = None,
        last_event_id: int | None = None,
    ) -> AsyncStream[Message]:
        """The unit's messages as they come, over one connection, `hello` and `bye` too. `client.live(...)` connects
        again and gives every message once."""
        call = calls.live(
            place=place, stream=stream, kinds=kinds, since=since, max_s=max_s, last_event_id=last_event_id
        )
        return AsyncStream(adrive(flows.one_live(self._client.policy, call), self._client.io()))

    def export_log(
        self,
        *,
        place: str | None = None,
        from_: TimeLike | None = None,
        to: TimeLike | None = None,
        kinds: Sequence[str] | None = None,
    ) -> AsyncStream[str]:
        """The lines of the unit's own recording (`om3-record-1`)."""
        call = calls.export_log(place=place, from_=from_, to=to, kinds=kinds)
        return AsyncStream(adrive(flows.export_lines(self._client.policy, call), self._client.io()))
