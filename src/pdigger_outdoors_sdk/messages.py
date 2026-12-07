"""The messages of the unit's live stream and of recordings (UNIT.md, section 8.3), typed.

A message has a `kind`: `visit`, `event`, `alignment` and `stream` are kept in the unit's log and have its `id`; `now`
(the newest picture of a place), `hello`, `gap` and `bye` are not and have none. A kind this SDK does not know is an
`OtherMessage`: nothing is lost.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import text
from ._json import Reader, decode_error, read_int
from .models import Alignment, Event, Now, Stream, Visit
from .text import NO_NAMES, Names
from .times import iso

__all__ = [
    "LOGGED",
    "AlignmentMessage",
    "ByeMessage",
    "EventMessage",
    "GapMessage",
    "HelloMessage",
    "Message",
    "NowMessage",
    "OtherMessage",
    "StreamMessage",
    "VisitMessage",
    "read_message",
]

LOGGED = ("visit", "event", "alignment", "stream")
"""The kinds the unit's log keeps."""


@dataclass(frozen=True, kw_only=True)
class Message:
    """What every message has."""

    kind: str
    id: int | None = None
    """The log's number of the message; it only goes up."""
    time: datetime | None = None
    """When the unit logged it, in a recording; `None` on the live stream."""
    data: dict[str, Any] = field(default_factory=dict, repr=False)
    """The JSON object as the unit sent it."""

    def describe(self) -> str:
        """One line of plain English."""
        return text.words(self.kind)

    def to_dict(self) -> dict[str, Any]:
        """The message as a line of a recording holds it."""
        time = None if self.time is None else iso(self.time)
        return {"id": self.id, "time": time, "kind": self.kind, "data": copy.deepcopy(self.data)}


@dataclass(frozen=True, kw_only=True)
class HelloMessage(Message):
    """The first message of a connection."""

    boot: str | None = None
    newest_id: int | None = None
    """The newest number of the log then; later messages are newer."""
    unit_time: datetime | None = None

    def describe(self) -> str:
        at = "" if self.unit_time is None else f" at {text.day_time(self.unit_time)}"
        return f"connected{at}"


@dataclass(frozen=True, kw_only=True)
class VisitMessage(Message):
    """A visit opened, changed, closed, or turned out to be part of another."""

    change: str | None = None
    """`opened`, `updated`, `closed` or `merged`."""
    visit: Visit
    names: Names = field(default=NO_NAMES, repr=False, compare=False)

    def describe(self) -> str:
        return f"visit {text.words(self.change or self.visit.state)}: {text.visit_line(self.visit)}"


@dataclass(frozen=True, kw_only=True)
class EventMessage(Message):
    """Something happened."""

    event: Event

    def describe(self) -> str:
        return self.event.describe()


@dataclass(frozen=True, kw_only=True)
class AlignmentMessage(Message):
    """How a place's cameras fit together has changed."""

    alignment: Alignment

    def describe(self) -> str:
        return f"alignment: {text.alignment_line(self.alignment)}"


@dataclass(frozen=True, kw_only=True)
class StreamMessage(Message):
    """A stream came up, went down or changed."""

    stream: Stream

    def describe(self) -> str:
        return f"stream: {text.describe_stream(self.stream)}"


@dataclass(frozen=True, kw_only=True)
class NowMessage(Message):
    """The newest picture of a place."""

    now: Now

    def describe(self) -> str:
        return f"now: {text.now_line(self.now)}"


@dataclass(frozen=True, kw_only=True)
class GapMessage(Message):
    """The unit's log no longer holds messages that were asked for."""

    missed: int | None = None
    """How many; `None` when the unit does not know."""

    def describe(self) -> str:
        return "messages missed" if self.missed is None else f"{text.count(self.missed, 'message', 'messages')} missed"


@dataclass(frozen=True, kw_only=True)
class ByeMessage(Message):
    """The unit ends this connection; the SDK connects again and goes on where it was."""

    reason: str | None = None

    def describe(self) -> str:
        return "connection ended by the unit" + (f" ({text.words(self.reason)})" if self.reason else "")


@dataclass(frozen=True, kw_only=True)
class OtherMessage(Message):
    """A message of a kind this SDK does not know."""


def read_message(
    kind: str, data: Any, *, id: int | None = None, time: datetime | None = None, names: Names = NO_NAMES
) -> Message:
    """The typed message; a `decode` error when the data is not what its kind needs."""
    if not isinstance(data, dict):
        raise decode_error(f"{kind}: not a JSON object")
    r = Reader(data, kind)
    if kind == "visit":
        visit = Visit.read(r.obj("visit"))
        return VisitMessage(kind=kind, id=id, time=time, data=data, change=r.text("change"), visit=visit, names=names)
    if kind == "event":
        return EventMessage(kind=kind, id=id, time=time, data=data, event=Event.read(data, names))
    if kind == "alignment":
        return AlignmentMessage(kind=kind, id=id, time=time, data=data, alignment=Alignment.read(data))
    if kind == "stream":
        return StreamMessage(kind=kind, id=id, time=time, data=data, stream=Stream.read(data))
    if kind == "now":
        return NowMessage(kind=kind, time=time, data=data, now=Now.read(data, names))
    if kind == "hello":
        return HelloMessage(
            kind=kind, data=data, boot=r.text("boot"), newest_id=read_int(data.get("id")), unit_time=r.time("time")
        )
    if kind == "gap":
        return GapMessage(kind=kind, time=time, data=data, missed=r.whole("missed"))
    if kind == "bye":
        return ByeMessage(kind=kind, data=data, reason=r.text("reason"))
    return OtherMessage(kind=kind, id=id, time=time, data=data)
