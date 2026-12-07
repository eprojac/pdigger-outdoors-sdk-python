"""A unit that answers from a script: the requests it expects, one after the other, and what it says to each.

The flow vectors (`fixtures/vectors/flows.json`) are such scripts, so every SDK can run them (SDK-DESIGN.md, 9.4). The
replay vectors (`fixtures/vectors/replay.json`) are calls on a recording, for a `Replay` and for a `Yard` alike (9.5).
"""

from __future__ import annotations

import asyncio
import json
import random
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from urllib.parse import parse_qsl

import httpx

from pdigger_outdoors_sdk import OutdoorsClient, OutdoorsError, Replay, Saved, Yard


class ScriptEnd(Exception):
    """The script is over and something more was asked for."""


class Longest(random.Random):
    """No luck: every wait is the longest it may be."""

    def uniform(self, a: float, b: float) -> float:
        return b


class _Body(httpx.SyncByteStream, httpx.AsyncByteStream):
    def __init__(self, chunks: list[str], end: str) -> None:
        self.chunks, self.end = chunks, end

    def __iter__(self) -> Iterator[bytes]:
        for chunk in self.chunks:
            yield chunk.encode("utf-8")
        if self.end == "break":
            raise httpx.ReadError("the connection broke")

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self:
            yield chunk


class Script(httpx.BaseTransport, httpx.AsyncBaseTransport):
    """An httpx transport that plays a script."""

    def __init__(self, exchanges: list[dict[str, Any]]) -> None:
        self.exchanges = exchanges
        self.at = 0
        self.wrong: list[str] = []
        """What was asked for that the script did not expect."""

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        return self._answer(request)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return self._answer(request)

    def _answer(self, request: httpx.Request) -> httpx.Response:
        got = asked(request)
        if self.at >= len(self.exchanges):
            raise ScriptEnd(json.dumps(got))
        step = self.exchanges[self.at]
        self.at += 1
        if got != step["request"]:
            self.wrong.append(f"exchange {self.at}: expected {step['request']}, got {got}")
        reply = step["reply"]
        if reply.get("error") == "connect":
            raise httpx.ConnectError("connection refused")
        headers = dict(reply.get("headers", {}))
        if "chunks" in reply:
            return httpx.Response(200, headers=headers, stream=_Body(reply["chunks"], reply.get("end", "close")))
        return httpx.Response(reply.get("status", 200), headers=headers, json=reply["json"])


def asked(request: httpx.Request) -> dict[str, Any]:
    """A request as scripts write it: the path, the parameters, and where a log is resumed."""
    out: dict[str, Any] = {
        "path": request.url.path,
        "query": dict(parse_qsl(request.url.query.decode("ascii"), keep_blank_values=True)),
    }
    if "Last-Event-ID" in request.headers:
        out["last_event_id"] = request.headers["Last-Event-ID"]
    return out


def line(item: Any) -> str:
    """An item as scripts write it: its first line, a frame's number and time, a recording's line."""
    if isinstance(item, dict):
        return json.dumps(item, ensure_ascii=False, separators=(",", ":"))
    if hasattr(item, "g"):
        return f"frame {item.g} {item.raw['time']}"
    if hasattr(item, "describe"):
        return str(item.describe()).split("\n")[0]
    return str(item)


def saved_lines(path: Path, saved: Saved) -> list[Any]:
    """A file that was written: its lines as objects, and what the SDK says about it."""
    lines = [json.loads(line) for line in path.read_text("utf-8").splitlines()]
    for line in lines:
        if "recorded_from" in line:
            line["recorded_from"] = line["recorded_from"].partition(" by ")[0]
    return [*lines, saved.describe().replace(str(path), "PATH")]


def result(items: list[Any], waits: list[float], script: Script, error: BaseException | None) -> dict[str, Any]:
    """What a run of a script gave."""
    if isinstance(error, OutdoorsError):
        end: Any = {"code": error.code}
    elif isinstance(error, ScriptEnd):
        end = "script"
    else:
        end = "done"
    return {
        "items": items,
        "waits": [round(w, 6) for w in waits],
        "requests": script.at,
        "end": end,
        "wrong": script.wrong,
    }


def run(vector: dict[str, Any]) -> dict[str, Any]:
    """Play a script with the blocking client (what only the asyncio client has: with that)."""
    call, args = vector["call"], vector.get("args", {})
    if call in ("frames", "live", "record"):
        return asyncio.run(arun(vector))
    script = Script(vector["exchanges"])
    waits: list[float] = []
    items: list[Any] = []
    error: BaseException | None = None
    yard = Yard("http://unit", transport=script, sleep=waits.append, **vector.get("client", {}))
    yard._link.policy.rng = Longest()
    try:
        if call in ("follow", "watch"):
            for item in getattr(yard, call)(**args):
                items.append(line(item))
        elif call == "save":
            with TemporaryDirectory() as folder:
                path = Path(folder) / "x.ndjson"
                items += saved_lines(path, yard.save(path, **args))
        else:
            got = getattr(yard, call)(**args)
            items += [line(i) for i in got] if isinstance(got, list) else [line(got)]
    except (OutdoorsError, ScriptEnd) as e:
        error = e
    return result(items, waits, script, error)


async def arun(vector: dict[str, Any]) -> dict[str, Any]:
    """Play a script with the asyncio client (which follows everything unless told otherwise, the blocking one only
    vehicles)."""
    call, args = vector["call"], dict(vector.get("args", {}))
    if call == "follow":
        args.setdefault("kind", "vehicle")
    script = Script(vector["exchanges"])
    waits: list[float] = []
    items: list[Any] = []
    error: BaseException | None = None

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    client = OutdoorsClient("http://unit", transport=script, sleep=sleep, **vector.get("client", {}))
    client.policy.rng = Longest()
    method: Any = client.streams.frames if call == "frames" else getattr(client, call)
    try:
        if call in ("save", "record"):
            with TemporaryDirectory() as folder:
                path = Path(folder) / "x.ndjson"
                items += saved_lines(path, await method(path, **args))
        else:
            async for item in method(**args):
                items.append(line(item))
    except (OutdoorsError, ScriptEnd) as e:
        error = e
    return result(items, waits, script, error)


# ---- calls on a recording --------------------------------------------------------------------------------------------
def ask(source: Yard | Replay, case: dict[str, Any]) -> Any:
    """What a call of a replay vector gives, in plain data (the text of an error too, but a unit has its own words)."""
    try:
        if "place" in case:
            source = source.place(case["place"])
        if "stream" in case:
            source = source.stream(case["stream"])
        got = getattr(source, case["call"])(**case["args"])
        if case["call"] in ("visits", "follow"):
            return [r.id for r in got]
        if case["call"] in ("places", "streams"):
            return [x.id for x in got]
        return got.describe().split("\n")
    except OutdoorsError as e:
        return {"error": e.code, "text": str(e)} if isinstance(source, Replay) else {"error": e.code}
