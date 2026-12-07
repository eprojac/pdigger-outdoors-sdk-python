"""Advanced mode: an asyncio client for everything the unit's API gives (SDK-DESIGN.md, sections 3 and 4)."""

from __future__ import annotations

import asyncio
import contextlib
import os
from collections.abc import Awaitable, Callable, Coroutine, Mapping, Sequence
from types import TracebackType
from typing import Any, TypeVar

import httpx

from . import _calls as calls
from . import _live as flows
from ._flow import AsyncIO, adrive, arun, fetch
from ._save import Saved, Writer
from ._scope import read_kind, read_kinds, read_limit, read_time
from ._settings import STREAM_TIMEOUT_S, TIMEOUT_S, Settings
from ._stream import AsyncStream
from .api import Api
from .errors import OutdoorsError
from .messages import LOGGED, EventMessage, Message
from .models import Event, Now, Page, Path, Visit
from .report import VisitReport
from .streams import Streams
from .text import NO_NAMES, Names
from .times import TimeLike, iso

T = TypeVar("T")

__all__ = ["OutdoorsClient"]

MESSAGE_KINDS = (*LOGGED, "now")
"""What a live stream can be asked for."""


class _Over(Exception):
    """The time is over."""


async def _within(seconds: float | None, work: Coroutine[Any, Any, T]) -> T:
    """What the work gives; `_Over` when it takes longer. A `TimeoutError` of the work itself is passed on."""
    own: list[BaseException] = []

    async def noted() -> T:
        try:
            return await work
        except asyncio.TimeoutError as e:
            own.append(e)
            raise

    try:
        return await asyncio.wait_for(noted(), seconds)
    except asyncio.TimeoutError:
        if own:
            raise
        raise _Over from None
    finally:
        work.close()  # with no time at all it was not even begun


class OutdoorsClient:
    """A connection to a unit: `async with OutdoorsClient() as unit`.

    Args:
        url: The unit's address. Without it: the environment variable `PDIGGER_OUTDOORS_URL`, else
            `http://outdoors-orin.local:8130`.
        token: A bearer token, when a proxy in front of the unit asks for one.
        timeout: The longest a request may take without any news, in seconds.
        stream_timeout: The longest a live stream may be silent before it counts as broken, in seconds.
        retries: How often a failed request is sent again.
        headers: More headers to send.
        transport: An `httpx.AsyncBaseTransport` (a proxy, or `testing.FakeUnit`).
        sleep: What waits, instead of `asyncio.sleep`.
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
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        seed: int | None = None,
    ) -> None:
        self._settings = Settings.make(
            url,
            token=token,
            timeout=timeout,
            stream_timeout=stream_timeout,
            retries=retries,
            headers=headers,
            transport=transport,
            seed=seed,
        )
        self._sleep = sleep or self._settings.asleep or asyncio.sleep
        self._client = httpx.AsyncClient(transport=self._settings.transport)
        self._names: Names | None = None
        self.policy = self._settings.policy
        self.url = self._settings.requests.base_url
        """The unit's address."""
        self.api = Api(self)
        """One method per operation of the API."""
        self.streams = Streams(self)
        """What single cameras and recordings see."""

    def io(self) -> AsyncIO:
        """What sends this client's requests."""
        return AsyncIO(self._settings.requests, self._client, self._sleep)

    async def aclose(self) -> None:
        """Close all connections."""
        await self._client.aclose()

    async def __aenter__(self) -> OutdoorsClient:
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        await self.aclose()

    async def names(self) -> Names:
        """What zones and gates are called (read once; empty while the unit does not say)."""
        if self._names is None:
            names = await arun(flows.read_names(self.policy), self.io())
            if names is NO_NAMES:
                return names
            self._names = names
        return self._names

    # ---- live --------------------------------------------------------------------------------------------------------
    def live(
        self,
        *,
        place: str | None = None,
        stream: str | None = None,
        kinds: Sequence[str] | None = None,
        since: TimeLike | None = None,
        last_id: int | None = None,
        resume: bool = True,
        max_reconnects: int | None = None,
    ) -> AsyncStream[Message]:
        """The unit's messages as they come: visits, events, alignments, stream states, and `now` pictures.

        With `since` (or `last_id`, the number of the last message you have) the stored ones come first. When the
        connection ends it is opened again where it was: none is missing and none comes twice. A `GapMessage` says that
        the unit's log no longer holds what was asked for.
        """
        ask = flows.LiveAsk(
            place=place,
            stream=stream,
            kinds=kinds,
            since=read_time(since, "since"),
            last_id=last_id,
            resume=resume,
            max_reconnects=max_reconnects,
        )
        return AsyncStream(adrive(flows.live(self.policy, ask), self.io()))

    def follow(
        self,
        *,
        place: str | None = None,
        stream: str | None = None,
        kind: str | None = None,
        zone: str | None = None,
        since: TimeLike | None = None,
        max_reconnects: int | None = None,
    ) -> AsyncStream[VisitReport]:
        """A report of every visit as it closes (with `zone` only of those that were in it); with `since` the stored
        ones first, none missing and none twice."""
        ask = flows.FollowAsk(place, stream, read_kind(kind), zone, read_time(since, "since"), max_reconnects)
        return AsyncStream(adrive(flows.follow(self.policy, ask), self.io()))

    def watch(self, place: str, *, kind: str | None = None, stream: str | None = None) -> AsyncStream[Now]:
        """What is at a place, about once a second."""
        return AsyncStream(adrive(flows.watch(self.policy, place, read_kind(kind), stream), self.io()))

    async def wait_for(
        self,
        what: str | Callable[[Message], bool],
        *,
        place: str | None = None,
        stream: str | None = None,
        kinds: Sequence[str] | None = None,
        since: TimeLike | None = None,
        timeout: float | None = None,
    ) -> Message:
        """The first message that fits: a function that says so, a kind of message (`"visit"`), or a kind of event
        (`"stopped"`). A `timeout` error after that many seconds without one."""
        if callable(what):
            fits, label = what, "a message that fits"
        elif what in MESSAGE_KINDS:
            fits, label = (lambda m: m.kind == what), f"a {what} message"
            kinds = kinds or (what,)
        else:
            fits, label = (lambda m: isinstance(m, EventMessage) and m.event.kind == what), f"a {what!r} event"
            kinds = kinds or ("event",)

        async def first() -> Message:
            async with self.live(place=place, stream=stream, kinds=kinds, since=since) as messages:
                return await anext(m async for m in messages if fits(m))

        try:
            return await _within(timeout, first())
        except _Over:
            raise OutdoorsError("timeout", f"waited {calls.short(timeout)} s for {label}") from None

    # ---- history -----------------------------------------------------------------------------------------------------
    def visits(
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
        since: TimeLike | None = None,
        until: TimeLike | None = None,
        order: str | None = None,
        limit: int | None = None,
    ) -> AsyncStream[Visit]:
        """The visits of the unit's history, page by page."""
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
            from_=read_time(since, "since"),
            to=read_time(until, "until"),
            order=order,
        )
        return AsyncStream(adrive(flows.pages(self.policy, call, read_limit(limit)), self.io()))

    def events(
        self,
        *,
        place: str | None = None,
        stream: str | None = None,
        visit: str | None = None,
        kind: str | None = None,
        since: TimeLike | None = None,
        until: TimeLike | None = None,
        order: str | None = None,
        limit: int | None = None,
    ) -> AsyncStream[Event]:
        """The events of the unit's history, page by page."""
        from_, to = read_time(since, "since"), read_time(until, "until")

        def call(names: Names) -> calls.Call[Page[Event]]:
            return calls.list_events(
                place=place,
                stream=stream,
                visit=visit,
                kind=kind,
                from_=from_,
                to=to,
                order=order,
                names=names,
            )

        return AsyncStream(adrive(flows.named_pages(self.policy, call, read_limit(limit)), self.io()))

    async def path(self, visit: str, *, step: float | None = None) -> Path:
        """The way a visit's object took (`step`: at least this many seconds between points)."""
        return await arun(fetch(self.policy, calls.get_visit_path(visit, step=step)), self.io())

    def export(
        self,
        *,
        place: str | None = None,
        since: TimeLike | None = None,
        until: TimeLike | None = None,
        kinds: Sequence[str] | None = None,
    ) -> AsyncStream[str]:
        """The lines of the unit's own recording (`om3-record-1`). `save` writes one that is complete by itself."""
        call = calls.export_log(place=place, from_=read_time(since, "since"), to=read_time(until, "until"), kinds=kinds)
        return AsyncStream(adrive(flows.export_lines(self.policy, call), self.io()))

    # ---- recordings --------------------------------------------------------------------------------------------------
    async def save(
        self,
        path: str | os.PathLike[str],
        *,
        place: str | None = None,
        since: TimeLike | None = None,
        until: TimeLike | None = None,
        kinds: Sequence[str] | None = None,
    ) -> Saved:
        """Write the history of a stretch of time to a file that `Replay.open` reads (gzip when it ends in `.gz`)."""
        ask = flows.SaveAsk(place, read_time(since, "since"), read_time(until, "until"), read_kinds(kinds, LOGGED))
        writer = Writer(path)
        try:
            async with contextlib.aclosing(adrive(flows.save(self.policy, ask), self.io())) as lines:
                async for line in lines:  # (when a line cannot be written, the export is closed at once)
                    writer.write(line)
        except BaseException:
            writer.abort()
            raise
        return writer.finish()

    async def record(
        self,
        path: str | os.PathLike[str],
        *,
        seconds: float | None = None,
        messages: int | None = None,
        place: str | None = None,
        stream: str | None = None,
        kinds: Sequence[str] | None = None,
        since: TimeLike | None = None,
    ) -> Saved:
        """Write the live messages to a file as they come, `now` pictures too: for some `seconds`, until there are that
        many `messages`, or until the task is cancelled. What is written stays readable; but a `.gz` file that is not
        ended (the process was killed, the power failed) can only be rescued with `gzip -dc`."""
        wanted, since = read_kinds(kinds, MESSAGE_KINDS), read_time(since, "since")
        made = "recorded from the live stream by " + self._settings.requests.headers["User-Agent"]
        header = await arun(flows.record_header(self.policy, place, wanted, made), self.io())
        writer = Writer(path, direct=True)
        count = 0

        async def run() -> None:
            nonlocal count
            if messages is not None and messages < 1:
                return
            async with self.live(place=place, stream=stream, kinds=wanted, since=since) as live:
                async for message in live:
                    at = flows.message_time(message)
                    time = None if at is None else iso(at)
                    writer.write({"id": message.id, "time": time, "kind": message.kind, "data": message.data})
                    writer.flush()
                    count += 1
                    if messages is not None and count >= messages:
                        return

        try:
            writer.write(header)
            writer.flush()
            await _within(seconds, run())
        except _Over:
            pass
        finally:
            saved = writer.finish()
        return saved
