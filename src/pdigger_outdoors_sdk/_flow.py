"""What the SDK does, step by step, without doing any input or output itself.

A flow is a generator that yields steps (send a request, open a stream, read its next bytes, wait) and gets their
results back; `Emit` hands an item to the caller. `drive` runs a flow with a blocking client, `adrive` with an asyncio
one, so simple and advanced mode retry, resume and join history and live data by the very same code.
"""

from __future__ import annotations

import logging
import random
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Generator, Iterator
from dataclasses import dataclass, field
from typing import Any, TypeVar

import httpx

from ._calls import BASE, Call, Reply
from ._secrets import scrub
from .errors import OutdoorsError

T = TypeVar("T")

log = logging.getLogger("pdigger_outdoors_sdk")

MAX_WAIT_S = 30.0
"""A unit that asks to wait longer than this is not waited for."""


# ---- steps -----------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Fetch:
    """Send a request; its result is the `Reply`, whatever its status."""

    call: Call[Any]


@dataclass(frozen=True)
class Connect:
    """Open a stream; its result is the `Reply`, without a body below status 400 (then `Receive` reads the stream)."""

    call: Call[Any]


@dataclass(frozen=True)
class Receive:
    """The stream's next bytes; its result is empty at the end."""


@dataclass(frozen=True)
class Disconnect:
    """Close the stream."""


@dataclass(frozen=True)
class Wait:
    """Wait."""

    seconds: float


@dataclass(frozen=True)
class Emit:
    """Give an item to the caller."""

    item: Any


Step = Fetch | Connect | Receive | Disconnect | Wait | Emit
Flow = Generator[Step, Any, T]


@dataclass(frozen=True)
class Backoff:
    """How long to wait before trying again: uniformly between 0 and `min(longest, base * factor^k)` before try `k`
    (full jitter)."""

    base: float = 0.25
    factor: float = 2.0
    longest: float = 5.0

    def ceiling(self, attempt: int) -> float:
        """The longest wait before retry number `attempt` (0 for the first)."""
        return min(self.longest, self.base * self.factor ** min(attempt, 60))


@dataclass
class Policy:
    """How often and how soon to try again."""

    retries: int = 3
    backoff: Backoff = field(default_factory=Backoff)
    rng: random.Random = field(default_factory=random.Random)

    def once(self) -> Policy:
        """The same without trying again."""
        return Policy(0, self.backoff, self.rng)

    def delay(self, attempt: int, error: OutdoorsError | None = None) -> float:
        """Seconds to wait: what the unit asks for, and the backoff on top, so that those who were sent away together
        do not all come back together."""
        return asked_wait(error) + self.rng.uniform(0.0, self.backoff.ceiling(attempt))


def asked_wait(error: OutdoorsError | None) -> float:
    """The seconds a unit asks to wait."""
    return 0.0 if error is None or error.retry_ms is None else error.retry_ms / 1000


def fetch(policy: Policy, call: Call[T]) -> Flow[T]:
    """Send a call, trying again when that may help (no reply, 429, 502, 503, 504), and read its reply."""
    reply = yield from _tried(policy, call, Fetch(call))
    return call.read(reply)


def connect(policy: Policy, call: Call[Any]) -> Flow[None]:
    """Open a stream, trying again like `fetch`."""
    yield from _tried(policy, call, Connect(call))


def _tried(policy: Policy, call: Call[Any], step: Fetch | Connect) -> Flow[Reply]:
    attempt = 0
    while True:
        try:
            reply: Reply = yield step
            if reply.status < 400:
                return _documented(call, reply)
            raise OutdoorsError.from_reply(reply.status, reply.content, reply.headers)
        except OutdoorsError as e:
            if not e.is_retryable or attempt >= policy.retries or asked_wait(e) > MAX_WAIT_S:
                raise
            wait = policy.delay(attempt, e)
            log.debug("%s: %s; try %d of %d in %.2f s", call.operation, e, attempt + 2, policy.retries + 1, wait)
        yield Wait(wait)
        attempt += 1


def _documented(call: Call[Any], reply: Reply) -> Reply:
    """The reply, when its status and its type are what the API documents. A redirect is not, nor is a web page in the
    place of a picture or a stream (JSON is what reads as JSON, whatever its type)."""
    kind = reply.headers.get("Content-Type", "").partition(";")[0].strip().lower()
    if reply.status not in (200, 203):
        raise OutdoorsError("decode", f"{call.operation}: this is no reply of the API", status=reply.status)
    if kind not in ("", call.accept) and call.accept != "application/json":
        raise OutdoorsError("decode", f"{call.operation}: {call.accept} is expected, not {kind}", status=reply.status)
    return reply


def each(flow: Flow[T], handle: Callable[[Any], Generator[Step, Any, None]]) -> Flow[T]:
    """Run a flow within another; every item it emits goes to `handle`, which is a flow too. An error of `handle` is
    raised in the flow, where the item was emitted: an event stream then connects again."""
    sent: Any = None
    error: OutdoorsError | None = None
    while True:
        try:
            step = flow.throw(error) if error is not None else flow.send(sent)
        except StopIteration as e:
            result: T = e.value
            return result
        sent = error = None
        try:
            if isinstance(step, Emit):
                yield from handle(step.item)
            else:
                sent = yield step
        except OutdoorsError as e:
            error = e


# ---- drivers ---------------------------------------------------------------------------------------------------------
class SyncIO:
    """Does a flow's steps with a blocking httpx client."""

    def __init__(self, make: Requests, client: httpx.Client, sleep: Callable[[float], None]) -> None:
        self._make, self._client, self._sleep = make, client, sleep
        self._response: httpx.Response | None = None
        self._chunks: Iterator[bytes] = iter(())

    def do(self, step: Step) -> Any:
        if isinstance(step, Wait):
            self._sleep(step.seconds)
        elif isinstance(step, Fetch):
            return self._fetch(step.call)
        elif isinstance(step, Connect):
            return self._connect(step.call)
        elif isinstance(step, Receive):
            return self._receive()
        else:
            self.close()
        return None

    def _send(self, call: Call[Any], stream: bool) -> httpx.Response:
        _open(self._client, call)
        try:
            response = self._client.send(self._make.request(self._client, call, stream), stream=True)
            try:
                if not stream or response.status_code >= 400:
                    response.read()
            except httpx.HTTPError:
                response.close()
                if response.status_code < 400:
                    raise
            except BaseException:  # an interrupt: the connection is given back at once
                response.close()
                raise
            return response
        except (httpx.HTTPError, httpx.InvalidURL) as e:
            raise transport_error(call, e) from kept(e)

    def _fetch(self, call: Call[Any]) -> Reply:
        response = self._send(call, False)
        response.close()
        return _reply(response)

    def _connect(self, call: Call[Any]) -> Reply:
        self.close()
        response = self._send(call, True)
        if response.status_code >= 400:
            response.close()
            return _reply(response)
        self._response, self._chunks = response, response.iter_bytes()
        return Reply(response.status_code, response.headers, b"")

    def _receive(self) -> bytes:
        try:
            return next(self._chunks, b"")
        except httpx.HTTPError as e:
            raise transport_error(None, e) from kept(e)

    def close(self) -> None:
        response, self._response, self._chunks = self._response, None, iter(())
        if response is not None:
            response.close()


class AsyncIO:
    """Does a flow's steps with an asyncio httpx client."""

    def __init__(self, make: Requests, client: httpx.AsyncClient, sleep: Callable[[float], Awaitable[None]]) -> None:
        self._make, self._client, self._sleep = make, client, sleep
        self._response: httpx.Response | None = None
        self._chunks: AsyncIterator[bytes] | None = None

    async def do(self, step: Step) -> Any:
        if isinstance(step, Wait):
            await self._sleep(step.seconds)
        elif isinstance(step, Fetch):
            return await self._fetch(step.call)
        elif isinstance(step, Connect):
            return await self._connect(step.call)
        elif isinstance(step, Receive):
            return await self._receive()
        else:
            await self.close()
        return None

    async def _send(self, call: Call[Any], stream: bool) -> httpx.Response:
        _open(self._client, call)
        try:
            response = await self._client.send(self._make.request(self._client, call, stream), stream=True)
            try:
                if not stream or response.status_code >= 400:
                    await response.aread()
            except httpx.HTTPError:
                await response.aclose()
                if response.status_code < 400:
                    raise
            except BaseException:  # a cancellation: the connection is given back at once
                await response.aclose()
                raise
            return response
        except (httpx.HTTPError, httpx.InvalidURL) as e:
            raise transport_error(call, e) from kept(e)

    async def _fetch(self, call: Call[Any]) -> Reply:
        response = await self._send(call, False)
        await response.aclose()
        return _reply(response)

    async def _connect(self, call: Call[Any]) -> Reply:
        await self.close()
        response = await self._send(call, True)
        if response.status_code >= 400:
            await response.aclose()
            return _reply(response)
        self._response, self._chunks = response, response.aiter_bytes()
        return Reply(response.status_code, response.headers, b"")

    async def _receive(self) -> bytes:
        if self._chunks is None:
            return b""
        try:
            return await anext(self._chunks, b"")
        except httpx.HTTPError as e:
            raise transport_error(None, e) from kept(e)

    async def close(self) -> None:
        response, self._response, self._chunks = self._response, None, None
        if response is not None:
            await response.aclose()


def _open(client: httpx.Client | httpx.AsyncClient, call: Call[Any]) -> None:
    """Nothing can be sent with a closed client."""
    if client.is_closed:
        raise OutdoorsError("stream_closed", f"{call.operation}: the client is closed")


def _reply(response: httpx.Response) -> Reply:
    """A reply that was read; an error reply whose body broke has none."""
    try:
        content = response.content
    except httpx.ResponseNotRead:
        content = b""
    return Reply(response.status_code, response.headers, content)


@dataclass(frozen=True)
class Requests:
    """The client's base URL, headers and timeouts."""

    base_url: str
    headers: httpx.Headers
    timeout: httpx.Timeout
    stream_timeout: httpx.Timeout

    def request(self, client: httpx.Client | httpx.AsyncClient, call: Call[Any], stream: bool) -> httpx.Request:
        headers = self.headers.copy()
        headers.update({"Accept": call.accept, **dict(call.headers)})
        return client.build_request(
            "GET",
            self.base_url + BASE + call.path,
            params=dict(call.params),
            headers=headers,
            timeout=self.stream_timeout if stream else self.timeout,
        )


def kept(e: BaseException) -> BaseException | None:
    """A library's error as the cause of the SDK's, when cutting changes nothing in its words nor in those of all it
    wraps, as a traceback shows them (SDK-DESIGN.md 3.2); else none."""
    seen: set[int] = set()
    shown: BaseException | None = e
    while shown is not None and id(shown) not in seen:
        seen.add(id(shown))
        if scrub(str(shown)) != str(shown):
            return None
        shown = shown.__cause__ or (None if shown.__suppress_context__ else shown.__context__)
    return e


def transport_error(call: Call[Any] | None, e: Exception) -> OutdoorsError:
    """The error of a request that got no usable reply."""
    what = "" if call is None else f"{call.operation}: "
    text = f"{type(e).__name__}: {scrub(str(e))}" if str(e) else type(e).__name__
    if isinstance(e, (httpx.InvalidURL, httpx.UnsupportedProtocol)):
        return OutdoorsError("invalid_param", f"{what}{text}", field="url")
    if isinstance(e, httpx.DecodingError):
        return OutdoorsError("decode", f"{what}{text}")
    return OutdoorsError("transport", f"{what}{text}")


def drive(flow: Flow[Any], io: SyncIO) -> Generator[Any, None, None]:
    """Run a flow with a blocking client; what it emits, as it comes."""
    sent: Any = None
    error: OutdoorsError | None = None
    try:
        while True:
            try:
                step = flow.throw(error) if error is not None else flow.send(sent)
            except StopIteration:
                return
            sent = error = None
            if isinstance(step, Emit):
                yield step.item
                continue
            try:
                sent = io.do(step)
            except OutdoorsError as e:
                error = e
    finally:
        flow.close()
        io.close()


def run(flow: Flow[T], io: SyncIO) -> T:
    """Run a flow that emits nothing; its result."""
    box: list[T] = []
    emitted = list(drive(_boxed(flow, box), io))
    assert not emitted
    return box[0]


async def adrive(flow: Flow[Any], io: AsyncIO) -> AsyncGenerator[Any, None]:
    """Run a flow with an asyncio client; what it emits, as it comes."""
    sent: Any = None
    error: OutdoorsError | None = None
    try:
        while True:
            try:
                step = flow.throw(error) if error is not None else flow.send(sent)
            except StopIteration:
                return
            sent = error = None
            if isinstance(step, Emit):
                yield step.item
                continue
            try:
                sent = await io.do(step)
            except OutdoorsError as e:
                error = e
    finally:
        flow.close()
        await io.close()


async def arun(flow: Flow[T], io: AsyncIO) -> T:
    """Run a flow that emits nothing; its result."""
    box: list[T] = []
    emitted = [item async for item in adrive(_boxed(flow, box), io)]
    assert not emitted
    return box[0]


def _boxed(flow: Flow[T], box: list[T]) -> Flow[None]:
    box.append((yield from flow))
