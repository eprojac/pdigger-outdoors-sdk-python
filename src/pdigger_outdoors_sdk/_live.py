"""The flows of live data: streams that resume, history that joins live data without a hole, whole recordings
(SDK-DESIGN.md, sections 4 and 7)."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Generator, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, TypeVar

from . import _calls as calls
from ._calls import PAGE, Call
from ._flow import (
    MAX_WAIT_S,
    Disconnect,
    Emit,
    Flow,
    Policy,
    Receive,
    Step,
    Wait,
    asked_wait,
    connect,
    each,
    fetch,
    log,
)
from ._history import last_seen, narrowed, version
from ._json import decode_error, loads
from ._sse import SseEvent, SseParser
from .errors import OutdoorsError
from .messages import (
    LOGGED,
    AlignmentMessage,
    ByeMessage,
    EventMessage,
    GapMessage,
    HelloMessage,
    Message,
    NowMessage,
    StreamMessage,
    VisitMessage,
    read_message,
)
from .models import Event, Frame, Page, Visit
from .recording import SCHEMA, Lines, line_message, not_blank, shown
from .report import VisitReport
from .text import NO_NAMES, Names
from .times import TimeLike, iso, parse_time, shifted, to_ms

T = TypeVar("T")

REFILL_S = 600.0
"""After a gap, the history is read from this long before the newest data seen."""
CLOSES_S = 60.0
"""A visit closes at most this long after it was last seen."""
REMEMBERED = 100_000
"""How many visits are remembered, so that none comes twice."""
NO_VERSION = (-1, -1)
"""Older than every version of a visit."""
BACK_IN_TIME_S = 60.0
"""A live frame this much older than the last one starts a new timeline (the camera's clock was set back)."""
LINE_MOST = 64 << 20
"""An export's line of more bytes is a `decode` error."""


# ---- lists -----------------------------------------------------------------------------------------------------------
def pages(policy: Policy, call: Call[Page[T]], limit: int | None = None, known: set[str] | None = None) -> Flow[None]:
    """Every item of a list, page by page (at most `limit`); `known`: the cursors already used for it."""
    left = limit
    known = set(known or ())
    while True:
        page = yield from fetch(policy, call.with_param("limit", str(PAGE if left is None else min(PAGE, left))))
        for item in page.items[:left]:
            yield Emit(item)
        if left is not None:
            left -= len(page.items)
        if page.next is None or (left is not None and left <= 0):
            return
        if page.next in known:
            raise decode_error(f"{call.operation}: the unit gives the same page again")
        known.add(page.next)
        call = call.with_param("cursor", page.next)


def named_pages(policy: Policy, make_call: Callable[[Names], Call[Page[T]]], limit: int | None = None) -> Flow[None]:
    """`pages` of a call that needs to know what zones and gates are called."""
    names = yield from read_names(policy)
    yield from pages(policy, make_call(names), limit)


def collect(flow: Flow[Any]) -> Flow[list[Any]]:
    """Everything a flow emits, as a list."""
    out: list[Any] = []

    def keep(item: Any) -> Generator[Step, Any, None]:
        out.append(item)
        yield from ()

    yield from each(flow, keep)
    return out


def whole_list(policy: Policy, call: Call[Page[T]]) -> Flow[tuple[list[T], datetime | None, datetime | None]]:
    """Every item of a list, and the stretch of time it is of."""
    first = yield from fetch(policy, call.with_param("limit", str(PAGE)))
    items = list(first.items)
    if first.next is not None:
        items += yield from collect(pages(policy, call.with_param("cursor", first.next), known={first.next}))
    return items, first.start, first.end


def read_names(policy: Policy) -> Flow[Names]:
    """What zones and gates are called. Reports only look nicer with it, so a unit that cannot tell is no error."""
    try:
        places = yield from fetch(policy, calls.list_places())
        streams = yield from fetch(policy, calls.list_streams())
    except OutdoorsError as e:
        log.debug("no names: %s", e)
        return NO_NAMES
    return Names.of(places, streams)


# ---- event streams ---------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Connected:
    """A stream was opened."""


def event_stream(
    policy: Policy,
    make_call: Callable[[], Call[Any]],
    *,
    quiet: Sequence[str] = ("hello", "bye"),
    resume: bool = True,
    max_reconnects: int | None = None,
) -> Flow[None]:
    """The events of a stream, with a `Connected` before those of every connection. The first connection must work;
    after that the stream is opened again whenever it ends. The waits grow with every connection in a row that brought
    neither a sign of life (a comment line) nor an event other than the `quiet` ones, which every connection has."""
    first, failed = True, 0
    while True:
        error: OutdoorsError | None = None
        try:
            yield from connect(policy if first else policy.once(), make_call())
            first = False
            yield Emit(Connected())
            parser = SseParser()
            done = False
            while not done:
                chunk: bytes = yield Receive()
                done = not chunk
                for event in parser.feed(chunk):
                    if event.event not in quiet:
                        failed = 0
                    yield Emit(event)
                    done = done or event.event == "bye"
                if parser.comments:
                    failed = 0
            yield Disconnect()
        except OutdoorsError as e:
            yield Disconnect()  # whatever ended it: no connection is open while the SDK waits
            if first or not resume or not e.is_retryable or asked_wait(e) > MAX_WAIT_S:
                raise
            error = e
        if not resume:
            return
        if max_reconnects is not None and failed >= max_reconnects:
            why = error or "the unit ends every connection at once"
            raise OutdoorsError("stream_closed", f"gave up after {failed} reconnects: {why}") from error
        wait = policy.delay(failed, error)
        failed += 1
        if error is not None:
            log.warning("the stream broke (%s); connecting again in %.2f s", error, wait)
        yield Wait(wait)


def one_live(policy: Policy, call: Call[Any]) -> Flow[None]:
    """The messages of one connection."""

    def handle(event: SseEvent | Connected) -> Generator[Step, Any, None]:
        message = read_event(event, NO_NAMES) if isinstance(event, SseEvent) else None
        if message is not None:
            yield Emit(message)

    yield from each(event_stream(policy, lambda: call, resume=False), handle)


def one_frames(policy: Policy, call: Call[Any]) -> Flow[None]:
    """The frames of one connection."""

    def handle(event: SseEvent | Connected) -> Generator[Step, Any, None]:
        frame = read_frame(event) if isinstance(event, SseEvent) else None
        if frame is not None:
            yield Emit(frame)

    yield from each(event_stream(policy, lambda: call, resume=False), handle)


def read_frame(event: SseEvent) -> Frame | None:
    """The frame of an event; `None` when it is of another kind or (with a line in the log) does not decode."""
    if event.event != "frame":
        return None
    try:
        return Frame.read(loads(event.data))
    except (OutdoorsError, ValueError) as e:
        log.warning("a frame was skipped: %s", e)
        return None


def read_event(event: SseEvent, names: Names) -> Message | None:
    """The message of an event; `None` (and a line in the log) when it does not decode."""
    number = event.id if event.event in LOGGED and event.id is not None else ""
    try:
        id = int(number) if number.isascii() and number.isdigit() and len(number) <= 18 else None
        return read_message(event.event, loads(event.data), id=id, names=names)
    except (OutdoorsError, ValueError) as e:
        log.warning("a %r message was skipped: %s", event.event, e)
        return None


class Cursor:
    """Where a reader of the log is, and what it has seen: nothing is handed on twice. `last_id` is the newest message
    handed on, `top` the highest number the unit told."""

    def __init__(self, last_id: int | None = None) -> None:
        self.last_id = last_id
        self.top = last_id
        self.replay_scope: str | None = None
        self._revs: OrderedDict[str, tuple[int, int]] = OrderedDict()

    def hello(self, message: HelloMessage, replaying: bool) -> None:
        """A connection was made: without stored messages to replay, what comes is newer than the newest then. A log
        below the highest number told is another log, whose numbers start over."""
        scope = message.data.get("replay_scope")
        self.replay_scope = scope if replaying and isinstance(scope, str) and scope else None
        newest = message.newest_id
        if newest is None:
            return
        if self.top is not None and newest < self.top:
            self._revs.clear()
            if self.last_id is not None and newest < self.last_id:
                self.last_id = newest
        if self.last_id is None and not replaying:
            self.last_id = newest
        self.top = newest

    def is_new(self, message: Message) -> bool:
        """Whether a message was not handed on before."""
        if message.id is not None:
            if self.last_id is not None and message.id <= self.last_id:
                return False
            self.last_id = message.id
            self.top = message.id if self.top is None else max(self.top, message.id)
        return not isinstance(message, VisitMessage) or self.is_newer(message.visit)

    def is_newer(self, visit: Visit) -> bool:
        """Whether this is another, later version of a visit than the last one (a unit that sends no `rev` always
        sends later ones)."""
        if visit.rev is None:
            return True
        if version(visit) <= self._revs.get(visit.id, NO_VERSION):
            return False
        self._revs[visit.id] = version(visit)
        self._revs.move_to_end(visit.id)
        if len(self._revs) > REMEMBERED:
            self._revs.popitem(last=False)
        return True


@dataclass(frozen=True)
class LiveAsk:
    """What a live stream is asked for."""

    place: str | None = None
    stream: str | None = None
    kinds: Sequence[str] | None = None
    since: TimeLike | None = None
    last_id: int | None = None
    resume: bool = True
    max_reconnects: int | None = None


def all_messages(policy: Policy, ask: LiveAsk, names: Names) -> Flow[None]:
    """Every message, `hello` and `bye` of every connection too, each once."""
    cursor = Cursor(ask.last_id)

    def call() -> Call[None]:
        last = cursor.last_id
        scope = cursor.replay_scope
        since = ask.since if last is None and scope is None else None
        request = calls.live(place=ask.place, stream=ask.stream, kinds=ask.kinds, since=since, last_event_id=last)
        return request if scope is None else request.with_param("replay_scope", scope)

    def handle(event: SseEvent | Connected) -> Generator[Step, Any, None]:
        message = read_event(event, names) if isinstance(event, SseEvent) else None
        if isinstance(message, HelloMessage):
            cursor.hello(message, ask.since is not None)
            yield Emit(message)
        elif message is not None and cursor.is_new(message):
            yield Emit(message)

    yield from each(event_stream(policy, call, resume=ask.resume, max_reconnects=ask.max_reconnects), handle)


def live(policy: Policy, ask: LiveAsk) -> Flow[None]:
    """The messages of the live stream: `visit`, `event`, `alignment`, `stream`, `now`, `gap`, and kinds not known."""
    names = yield from read_names(policy)

    def handle(message: Message) -> Generator[Step, Any, None]:
        if not isinstance(message, (HelloMessage, ByeMessage)):
            yield Emit(message)

    yield from each(all_messages(policy, ask, names), handle)


def watch(policy: Policy, place: str | None, kind: str | None, stream: str | None = None) -> Flow[None]:
    """The newest picture of a place, again and again."""
    names = yield from read_names(policy)

    def handle(message: Message) -> Generator[Step, Any, None]:
        if isinstance(message, NowMessage):
            yield Emit(narrowed(message.now, kind, stream))

    yield from each(all_messages(policy, LiveAsk(place=place, kinds=("now",)), names), handle)


# ---- history, then live ----------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class FollowAsk:
    """Which visits are followed."""

    place: str | None = None
    stream: str | None = None
    kind: str | None = None
    zone: str | None = None
    since: TimeLike | None = None
    max_reconnects: int | None = None

    def wants(self, visit: Visit) -> bool:
        """Whether a closed visit is one of them."""
        cameras = {c.stream for c in visit.cameras}
        return (
            visit.state == "closed"
            and (self.kind is None or visit.kind == self.kind)
            and (self.place is None or visit.place in (None, self.place))
            and (self.stream is None or not cameras or self.stream in cameras)
            and (self.zone is None or any(z.zone == self.zone for z in visit.zones))
        )


@dataclass
class _Follower:
    """Reports every closed visit once."""

    policy: Policy
    ask: FollowAsk
    names: Names = NO_NAMES
    boot: str | None = None
    log_id: int = 0
    newest: datetime | None = None
    begin: datetime | None = None
    """What ended before this is not followed."""
    seen: OrderedDict[str, None] = field(default_factory=OrderedDict)

    def report(self, visit: Visit) -> Generator[Step, Any, None]:
        self.note(last_seen(visit))
        if not self.ask.wants(visit) or visit.id in self.seen:
            return
        self.seen[visit.id] = None
        if len(self.seen) > REMEMBERED:
            self.seen.popitem(last=False)
        yield Emit(VisitReport(visit, self.names))

    def note(self, t: datetime) -> None:
        """The newest data seen."""
        if self.newest is None or t > self.newest:
            self.newest = t

    def history(self, since: TimeLike) -> Flow[None]:
        """The stored visits that closed since then, in the order they ended."""
        a = self.ask
        call = calls.list_visits(
            place=a.place, stream=a.stream, kind=a.kind, state="closed", zone=a.zone, from_=since, order="asc"
        )
        visits, start, _ = yield from whole_list(self.policy, call)
        if self.begin is None:
            self.begin = start
        for visit in sorted(visits, key=ended):
            yield from self.report(visit)

    def refill(self, newest: datetime) -> Flow[None]:
        """The log no longer holds what came: the history does."""
        since = shifted(newest, -round(REFILL_S * 1000))
        yield from self.history(since if self.begin is None else max(since, self.begin))

    def hello(self, message: HelloMessage) -> Flow[None]:
        """A connection: the names are read again when the unit has started anew; a log that starts over tells of other
        visits under the same ids."""
        if message.newest_id is not None:
            if message.newest_id < self.log_id:
                self.seen.clear()
            self.log_id = message.newest_id
        if self.names is NO_NAMES or self.boot is None or self.boot != message.boot:
            self.boot = message.boot
            self.names = yield from read_names(self.policy)
        if self.newest is None:
            self.newest = message.unit_time
        if self.begin is None and self.ask.since is None and message.unit_time is not None:
            self.begin = shifted(message.unit_time, -round(CLOSES_S * 1000))

    def message(self, message: Message) -> Generator[Step, Any, None]:
        if message.id is not None:
            self.log_id = max(self.log_id, message.id)
        if isinstance(message, HelloMessage):
            yield from self.hello(message)
        elif isinstance(message, VisitMessage):
            yield from self.report(message.visit)
        elif isinstance(message, GapMessage) and self.newest is not None:
            yield from self.refill(self.newest)


def ended(visit: Visit) -> tuple[int, str]:
    """What orders visits by their end."""
    return to_ms(visit.end or visit.start), visit.id


def follow(policy: Policy, ask: FollowAsk) -> Flow[None]:
    """A report of every visit as it closes; with `since` the stored ones first, none missing and none twice.

    The log's newest number is noted before the history is read, and the live stream goes on from that number: what
    closes while the history is read comes in both, and is reported once.
    """
    follower = _Follower(policy, ask)
    place, stream = ask.place, ask.stream
    last_id: int | None = None
    if ask.since is not None:
        hello = yield from first_hello(policy, calls.live(place=place, stream=stream, kinds=("visit",)))
        if hello is None:
            follower.names = yield from read_names(policy)
        else:
            yield from follower.hello(hello)
            last_id = hello.newest_id
            follower.newest = None
        yield from follower.history(ask.since)
    live_ask = LiveAsk(
        place=place,
        stream=stream,
        kinds=("visit",),
        since=ask.since,
        last_id=last_id,
        max_reconnects=ask.max_reconnects,
    )
    yield from each(all_messages(policy, live_ask, NO_NAMES), follower.message)


def first_hello(policy: Policy, call: Call[Any]) -> Flow[HelloMessage | None]:
    """The first message of a connection, which is closed again; `None` when it is another one or none comes."""
    yield from connect(policy, call)
    parser = SseParser()
    events: list[SseEvent] = []
    try:
        while not events and (chunk := (yield Receive())):
            events = parser.feed(chunk)
    except OutdoorsError as e:
        log.debug("no hello: %s", e)
    yield Disconnect()
    message = read_event(events[0], NO_NAMES) if events else None
    return message if isinstance(message, HelloMessage) else None


# ---- frames ----------------------------------------------------------------------------------------------------------
@dataclass
class _Frames:
    """Hands on every frame of a stream once, in the order of their times."""

    policy: Policy
    stream: str
    layers: Sequence[str] | None
    every: float | None
    since: TimeLike | None
    newest: datetime | None = None
    given: datetime | None = None

    def history(self, since: TimeLike) -> Flow[None]:
        call = calls.list_stream_frames(self.stream, from_=since, layers=self.layers, every=self.every)
        yield from each(pages(self.policy, call), self.stored)

    def stored(self, frame: Frame) -> Generator[Step, Any, None]:
        if self.newest is None or frame.time > self.newest:
            yield from self.take(frame)

    def take(self, frame: Frame) -> Generator[Step, Any, None]:
        self.newest = frame.time
        due = self.given is None or self.every is None or to_ms(frame.time) >= to_ms(self.given) + self.every * 1000 - 1
        if due:
            self.given = frame.time
            yield Emit(frame)

    def event(self, event: SseEvent | Connected) -> Generator[Step, Any, None]:
        if isinstance(event, Connected):
            since = self.newest or self.since
            if since is not None:
                yield from self.history(since)
            return
        frame = read_frame(event)
        if frame is not None:
            if self.newest is not None and to_ms(frame.time) < to_ms(self.newest) - BACK_IN_TIME_S * 1000:
                self.newest = self.given = None
            yield from self.stored(frame)


def frames(
    policy: Policy,
    stream: str,
    *,
    layers: Sequence[str] | None = None,
    every: float | None = None,
    since: TimeLike | None = None,
    resume: bool = True,
    max_reconnects: int | None = None,
) -> Flow[None]:
    """A stream's frames: the stored ones from `since` on, then the live ones; after a break, those in between are read
    from the history."""
    state = _Frames(policy, stream, layers, every, since)
    if since is not None:
        yield from state.history(since)
    events = event_stream(
        policy,
        lambda: calls.stream_frames(stream, layers=layers),
        quiet=("stream", "bye"),
        resume=resume,
        max_reconnects=max_reconnects,
    )
    yield from each(events, state.event)


def packets(
    policy: Policy,
    stream: str,
    *,
    since: TimeLike | None = None,
    resume: bool = True,
    max_reconnects: int | None = None,
) -> Flow[None]:
    """The raw packets of a stream's frames."""

    def handle(frame: Frame) -> Generator[Step, Any, None]:
        if frame.packet is not None:
            yield Emit(frame.packet)

    flow = frames(policy, stream, layers=("clean", "raw"), since=since, resume=resume, max_reconnects=max_reconnects)
    yield from each(flow, handle)


# ---- recordings ------------------------------------------------------------------------------------------------------
def export_lines(policy: Policy, call: Call[Any]) -> Flow[None]:
    """The lines of an export, read as a file's: blanks, line ends and byte order marks at both ends go, blank lines do
    not count."""
    yield from connect(policy, call)
    lines = Lines(LINE_MOST, call.operation)
    while chunk := (yield Receive()):
        for line in not_blank(lines.feed(chunk)):
            yield Emit(line)
    for last in not_blank([lines.end()]):
        yield Emit(last)
    yield Disconnect()


@dataclass(frozen=True)
class SaveAsk:
    """What is saved."""

    place: str | None = None
    from_: TimeLike | None = None
    to: TimeLike | None = None
    kinds: Sequence[str] = LOGGED


def save(policy: Policy, ask: SaveAsk) -> Flow[None]:
    """The lines of a recording, as objects: the unit's export, its header with the places and streams added; then the
    visits and events of that time as the unit has them now, where the export lacks them (days imported from earlier
    analysis are not in the unit's log) or has only an older version (a visit that went on after that time)."""
    logged: dict[str, tuple[int, int]] = {}
    listed: set[str] = set()
    events: set[tuple[str | None, ...]] = set()
    first = True
    bounds: list[TimeLike | None] = [ask.from_, ask.to]  # the times as the unit worked them out, once its header came

    def line(text: str) -> Generator[Step, Any, None]:
        nonlocal first
        obj = _object(text)
        if first:
            first = False
            if "schema" in obj and obj["schema"] != SCHEMA:
                raise decode_error(f"exportLog: not an {SCHEMA} recording (its schema is {shown(obj['schema'])})")
            header = obj if "schema" in obj else {"schema": SCHEMA}
            for i, key in enumerate(("from", "to")):
                if isinstance(header.get(key), str) and parse_time(header[key]) is not None:
                    bounds[i] = header[key]
            kept = yield from what_there_is(policy, ask.place)
            yield Emit({**header, **kept})
            if header is obj:
                return
        message = line_message(obj)
        if isinstance(message, VisitMessage):
            logged[message.visit.id] = max(version(message.visit), logged.get(message.visit.id, NO_VERSION))
        elif isinstance(message, EventMessage):
            events.add(_event_key(message.event))
        yield Emit(obj)

    def as_it_is_now(v: Visit) -> Generator[Step, Any, None]:
        if version(v) > logged.get(v.id, NO_VERSION):
            change = v.state if v.state != "open" else "updated" if v.id in logged else "opened"
            yield Emit(_line("visit", last_seen(v), {"change": change, "visit": v.raw}))

    call = calls.export_log(place=ask.place, from_=ask.from_, to=ask.to, kinds=ask.kinds)
    yield from each(export_lines(policy, call), line)
    if first:  # not one line came
        yield Emit({"schema": SCHEMA, **(yield from what_there_is(policy, ask.place))})

    def listed_now(v: Visit) -> Generator[Step, Any, None]:
        listed.add(v.id)
        yield from as_it_is_now(v)

    def event_now(e: Event) -> Generator[Step, Any, None]:
        if _event_key(e) not in events:
            yield Emit(_line("event", e.time, e.raw))

    if "visit" in ask.kinds:
        for state in (None, "merged"):
            call_visits = calls.list_visits(place=ask.place, state=state, from_=bounds[0], to=bounds[1], order="asc")
            yield from each(pages(policy, call_visits), listed_now)
        for id, (_, rank) in logged.items():
            if rank == 0 and id not in listed:  # open in the log, and now it turns out that it ended before that time
                try:
                    v = yield from fetch(policy, calls.get_visit(id))
                except OutdoorsError as error:
                    if error.code != "not_found":
                        raise
                else:
                    yield from as_it_is_now(v)
    if "event" in ask.kinds:
        call_events = calls.list_events(place=ask.place, from_=bounds[0], to=bounds[1], order="asc")
        yield from each(pages(policy, call_events), event_now)


def record_header(policy: Policy, place: str | None, kinds: Sequence[str], made: str) -> Flow[dict[str, Any]]:
    """The header of a recording that the SDK makes itself."""
    root = yield from fetch(policy, calls.get_root())
    kept = yield from what_there_is(policy, place)
    return {
        "schema": SCHEMA,
        "unit": {"id": root.unit_id, "name": root.unit_name},
        "boot": root.boot,
        "time": None if root.time is None else iso(root.time),
        "place": place,
        "from": None,
        "to": None,
        "kinds": list(kinds),
        **kept,
        "recorded_from": made,
    }


def message_time(message: Message) -> datetime | None:
    """The time a message tells of (the live stream does not say when it was logged)."""
    if isinstance(message, VisitMessage):
        return last_seen(message.visit)
    if isinstance(message, EventMessage):
        return message.event.time
    if isinstance(message, AlignmentMessage):
        return message.alignment.updated
    if isinstance(message, StreamMessage):
        return message.stream.state_since
    return message.now.time if isinstance(message, NowMessage) else None


def what_there_is(policy: Policy, place: str | None) -> Flow[dict[str, Any]]:
    """The places, streams and alignments that a recording's header keeps."""
    places = [p for p in (yield from fetch(policy, calls.list_places())) if place in (None, p.id)]
    streams = [s for s in (yield from fetch(policy, calls.list_streams())) if place in (None, s.place)]
    alignments = []
    for p in places:
        try:
            alignments.append((yield from fetch(policy, calls.get_alignment(p.id))).raw)
        except OutdoorsError as e:
            log.debug("no alignment of %s: %s", p.id, e)
    return {"places": [p.raw for p in places], "streams": [s.raw for s in streams], "alignments": alignments}


def _object(text: str) -> dict[str, Any]:
    """The JSON object of a line."""
    try:
        obj = loads(text)
    except ValueError as e:
        raise decode_error(f"exportLog: a line is not JSON ({e})") from None
    if not isinstance(obj, dict):
        raise decode_error("exportLog: a line is not a JSON object")
    return obj


def _line(kind: str, time: datetime, data: dict[str, Any]) -> dict[str, Any]:
    return {"id": None, "time": iso(time), "kind": kind, "data": data}


def _event_key(e: Event) -> tuple[str | None, ...]:
    """What tells an event from the others: its id, else (none, or an empty one) its time to the millisecond, kind,
    place, stream and visit."""
    return ("id", e.id) if e.id else ("no id", iso(e.time), e.kind, e.place, e.stream, e.visit)
