"""The golden files of a recording, and what an SDK reads in a reply, as plain data (SDK-DESIGN.md, section 9).

The hub's fixture tools make the golden files with these functions; the tests compare them with what is there.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from pdigger_outdoors_sdk import OutdoorsError, Replay, VisitMessage, VisitReport
from pdigger_outdoors_sdk import _calls as calls
from pdigger_outdoors_sdk._calls import Call, Metrics, Picture, Reply
from pdigger_outdoors_sdk._live import read_event, read_frame
from pdigger_outdoors_sdk._sse import SseParser
from pdigger_outdoors_sdk.messages import AlignmentMessage, NowMessage
from pdigger_outdoors_sdk.models import Frame, Health, Page
from pdigger_outdoors_sdk.models import Path as VisitPath
from pdigger_outdoors_sdk.text import NO_NAMES
from pdigger_outdoors_sdk.times import from_ms, iso, to_ms

MOMENTS = 11
"""At how many moments, evenly spread over the recording, `now.txt` looks."""


# ---- recordings ------------------------------------------------------------------------------------------------------
def dump(data: Any) -> str:
    """JSON as the fixtures have it: one space of indent, UTF-8 as it is, a line end at the end."""
    return json.dumps(data, ensure_ascii=False, indent=1) + "\n"


def goldens(recording: Path) -> dict[str, str]:
    """The golden files of a recording, by name."""
    replay = Replay.open(recording)
    return {
        "yard.txt": _yard(replay),
        "messages.txt": "".join(f"{m.describe()}\n" for m in replay.messages),
        "versions.txt": _versions(replay),
        "reports.txt": replay.visits(kind="all").describe() + "\n",
        "reports.json": dump(replay.visits(kind="all").to_dict()),
        "follow.txt": "".join(f"{r.describe()}\n" for r in replay.follow(kind="all")) or "no visits\n",
        "events.txt": replay.events().describe() + "\n",
        "now.txt": _now(replay),
        "counts.txt": _counts(replay, text=True),
        "counts.json": _counts(replay, text=False),
        "alignment.txt": _alignment(replay),
        "summary.txt": _summary(replay, text=True),
        "summary.json": _summary(replay, text=False),
    }


def page(recording: Path) -> str:
    """The golden texts of a recording, one after the other, each below a line with its name."""
    return "".join(f"== {name}\n{text}" for name, text in goldens(recording).items() if name.endswith(".txt"))


def _yard(replay: Replay) -> str:
    lines = [replay.describe(), replay.places().describe(), replay.streams().describe()]
    return "\n".join(lines) + f"\nskipped lines: {replay.skipped}\n"


def _versions(replay: Replay) -> str:
    """The report of every version of every visit: open and merged ones too."""
    names = replay.header.names if replay.header is not None else None
    out = []
    for m in replay.messages:
        if isinstance(m, VisitMessage):
            report = VisitReport(m.visit) if names is None else VisitReport(m.visit, names)
            out.append(f"{report.describe()}\n")
    return "".join(out)


def _now(replay: Replay) -> str:
    """What was at every place at moments spread over the recording, and every recorded `now` message."""
    facts = replay._history
    out = []
    for place in replay.places():
        try:
            first, newest = facts.bounds(place.id)
        except OutdoorsError as e:
            out.append(f"{place.id}: {e.code}\n")
            continue
        lo, hi = to_ms(first), to_ms(newest)
        for i in range(MOMENTS):
            t = lo + (hi - lo) * i // (MOMENTS - 1)
            out.append(replay.at(from_ms(t), place.id).describe() + "\n")
    out += [f"{m.now.describe()}\n" for m in replay.messages if isinstance(m, NowMessage)]
    return "".join(out) or "no places\n"


def _counts(replay: Replay, *, text: bool) -> str:
    rows: list[Any] = []
    for place in (None, *(p.id for p in replay.places())):
        for kind in ("vehicle", "person", "all"):
            for bucket in ("hour", "day"):
                try:
                    counts = replay.counts(place, kind=kind, bucket=bucket)
                    rows.append(counts.describe() if text else _without_empty(counts.to_dict()))
                except OutdoorsError as e:
                    rows.append(f"{place or 'all places'}, {kind}, {bucket}: {e.code}" if text else {"error": e.code})
    return "".join(f"{r}\n" for r in rows) if text else dump(rows)


def _without_empty(counts: dict[str, Any]) -> dict[str, Any]:
    """Counts with only the buckets in which something came or left, and how many buckets there are in all."""
    busy = [b for b in counts["buckets"] if b["arrived"] or b["left"]]
    return {**counts, "bucket_count": len(counts["buckets"]), "buckets": busy}


def _alignment(replay: Replay) -> str:
    out = []
    for place in replay.places():
        try:
            out.append(replay.alignment(place.id).describe())
        except OutdoorsError as e:
            out.append(f"{place.id}: {e.code}")
    out += [m.alignment.describe() for m in replay.messages if isinstance(m, AlignmentMessage)]
    return "".join(f"{line}\n" for line in out) or "no places\n"


def _summary(replay: Replay, *, text: bool) -> str:
    rows = [(kind, replay.visits(kind=kind).summary()) for kind in ("vehicle", "person", "all")]
    if text:
        return "".join(f"{kind}\n{s.describe()}\n" for kind, s in rows)
    return dump({kind: s.to_dict() for kind, s in rows})


# ---- replies --------------------------------------------------------------------------------------------------------
CALLS: dict[str, Any] = {
    "getRoot": lambda p: calls.get_root(),
    "getOpenApi": lambda p: calls.get_open_api(),
    "getHealth": lambda p: calls.get_health(),
    "getMetrics": lambda p: calls.get_metrics(),
    "listStreams": lambda p: calls.list_streams(),
    "getStream": lambda p: calls.get_stream(p[1]),
    "listStreamFrames": lambda p: calls.list_stream_frames(p[1]),
    "getFrame": lambda p: calls.get_frame(p[1], p[3]),
    "getStreamPicture": lambda p: calls.get_stream_picture(p[1]),
    "listPlaces": lambda p: calls.list_places(),
    "getPlace": lambda p: calls.get_place(p[1]),
    "getNow": lambda p: calls.get_now(p[1]),
    "getAlignment": lambda p: calls.get_alignment(p[1]),
    "listVisits": lambda p: calls.list_visits(),
    "getVisit": lambda p: calls.get_visit(p[1]),
    "getVisitPath": lambda p: calls.get_visit_path(p[1]),
    "getVisitPicture": lambda p: calls.get_visit_picture(p[1]),
    "listEvents": lambda p: calls.list_events(),
    "getCounts": lambda p: calls.get_counts(),
}


def read(operation: str, path: str, response: httpx.Response) -> Any:
    """What an SDK reads in a reply, in plain data."""
    reply = Reply(response.status_code, response.headers, response.content)
    try:
        if reply.status >= 400:
            raise OutdoorsError.from_reply(reply.status, reply.content, reply.headers)
        if operation == "exportLog":
            return {"lines": response.text.splitlines()}
        if operation in ("live", "streamFrames"):
            return events(operation, response.content)
        call: Call[Any] = CALLS[operation](path.strip("/").split("/"))
        return plain(call.read(reply))
    except OutdoorsError as e:
        error = {
            "code": e.code,
            "status": e.status,
            "field": e.field,
            "retry_ms": e.retry_ms,
            "retryable": e.is_retryable,
        }
        return {"error": error}


def events(operation: str, body: bytes) -> dict[str, Any]:
    said: list[Any] = []
    parser = SseParser()
    for event in parser.feed(body):
        if operation == "live":
            message = read_event(event, NO_NAMES)
            said.append(None if message is None else {"id": message.id, "describe": message.describe()})
        else:
            frame = read_frame(event)
            said.append(event.event if frame is None else plain(frame))
    return {"events": said, "comments": parser.comments}


def plain(value: Any) -> Any:
    """A result as plain data."""
    if isinstance(value, dict):
        return {"operations": len(value.get("paths", {}))}
    if isinstance(value, Health):
        return {"status": value.status, "boot": value.boot, "uptime_s": value.uptime_s}
    if isinstance(value, Metrics):
        return {
            "metrics": [
                [m.name, m.labels, None if m.value != m.value or abs(m.value) == float("inf") else m.value]
                for m in value.items
            ]
        }
    if isinstance(value, VisitPath):
        points = value.points
        return {
            "visit": value.visit,
            "units": value.units,
            "points": [[iso(p.time), p.x, p.y, list(p.cameras), p.mode] for p in points],
        }
    if isinstance(value, Frame):
        return {
            "frame": value.g,
            "run": value.run,
            "time": iso(value.time),
            "objects": [o.id for o in value.objects],
            "packet": value.packet is not None,
        }
    if isinstance(value, Page):
        times = [None if t is None else iso(t) for t in (value.start, value.end)]
        return {"items": [plain(i) for i in value.items], "next": value.next, "from": times[0], "to": times[1]}
    if isinstance(value, tuple):
        return {"items": [plain(i) for i in value]}
    if isinstance(value, Picture):
        return {"describe": value.describe(), "to_dict": value.to_dict()}
    return {"describe": value.describe()}
