"""One stream's interpreted frames and raw packets, live and from history (SDK-DESIGN.md, 4.4)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from . import _calls as calls
from . import _live as flows
from ._flow import adrive, arun, fetch
from ._scope import read_every, read_limit, read_time
from ._stream import AsyncStream
from .models import Frame, Stream
from .times import TimeLike

if TYPE_CHECKING:
    from ._calls import Picture
    from .client import OutdoorsClient

__all__ = ["Streams"]


class Streams:
    """`client.streams`: what single cameras and recordings see."""

    def __init__(self, client: OutdoorsClient) -> None:
        self._client = client

    async def list(self, *, place: str | None = None, kind: str | None = None) -> tuple[Stream, ...]:
        """The streams (`kind`: `camera` or `recording`)."""
        return await arun(fetch(self._client.policy, calls.list_streams(place, kind)), self._client.io())

    def frames(
        self,
        stream: str,
        *,
        since: TimeLike | None = None,
        layers: Sequence[str] | None = None,
        every: float | None = None,
        resume: bool = True,
        max_reconnects: int | None = None,
    ) -> AsyncStream[Frame]:
        """A stream's frames as they are interpreted, with `since` the stored ones from then on first.

        When the connection breaks it is opened again, and the frames in between are read from the unit's history, so
        none is missing and none comes twice. `every` keeps at least that many seconds between frames (0 to 86400; 0:
        every frame).
        """
        flow = flows.frames(
            self._client.policy,
            stream,
            layers=layers,
            every=read_every(every),
            since=read_time(since, "since"),
            resume=resume,
            max_reconnects=max_reconnects,
        )
        return AsyncStream(adrive(flow, self._client.io()))

    def history(
        self,
        stream: str,
        *,
        since: TimeLike | None = None,
        until: TimeLike | None = None,
        layers: Sequence[str] | None = None,
        every: float | None = None,
        limit: int | None = None,
    ) -> AsyncStream[Frame]:
        """A stream's stored frames, oldest first, page by page."""
        call = calls.list_stream_frames(
            stream, from_=read_time(since, "since"), to=read_time(until, "until"), layers=layers, every=every
        )
        return AsyncStream(adrive(flows.pages(self._client.policy, call, read_limit(limit)), self._client.io()))

    def packets(
        self, stream: str, *, since: TimeLike | None = None, resume: bool = True, max_reconnects: int | None = None
    ) -> AsyncStream[dict[str, Any]]:
        """The model's raw packets (`om1l1`) of a stream, like `frames`."""
        since = read_time(since, "since")
        flow = flows.packets(self._client.policy, stream, since=since, resume=resume, max_reconnects=max_reconnects)
        return AsyncStream(adrive(flow, self._client.io()))

    async def picture(self, stream: str, *, at: TimeLike | None = None) -> Picture:
        """A picture of a stream: the newest, or the one nearest to a time."""
        return await arun(fetch(self._client.policy, calls.get_stream_picture(stream, at=at)), self._client.io())
