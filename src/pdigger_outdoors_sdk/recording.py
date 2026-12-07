"""Recordings (`om3-record-1`, SDK-DESIGN.md section 7): a header line, then a line for every message, as NDJSON.

The unit's `/export` writes them, and so do the SDK's recorder and `save`. A reader skips what it does not understand.
"""

from __future__ import annotations

import json
import os
import re
import zlib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import IO, Any

import httpx

from ._defaults import installed
from ._json import Reader, decode_error, loads, read_int, read_text
from ._secrets import scrub, without_secrets
from ._version import USER_AGENT
from .errors import OutdoorsError
from .messages import Message, read_message
from .models import Alignment, Model, Place, Stream
from .text import NO_NAMES, Names
from .times import parse_time

__all__ = ["SCHEMA", "RecordingHeader", "read_lines", "read_recording"]

SCHEMA = "om3-record-1"
_CHUNK = 1 << 16
_GZIP = b"\x1f\x8b"
ERROR_BODY_MOST = 1 << 20
"""Of an error reply only so many bytes of the body are read."""
_AUTHORITY = re.compile(r"(?P<host>\[[^\]]*\]|[^:]*)(?::(?P<port>.*))?")
_HOST = re.compile(r"[A-Za-z0-9._~-]+|\[[0-9A-Fa-f:.]+\]")
_PORT = re.compile(r"[0-9]{1,5}")


@dataclass(frozen=True, kw_only=True)
class RecordingHeader(Model):
    """The first line of a recording."""

    schema: str = SCHEMA
    unit_id: str | None = None
    unit_name: str | None = None
    boot: str | None = None
    time: datetime | None = None
    """When it was made."""
    place: str | None = None
    """The one place it is of; `None` for all of the unit's."""
    start: datetime | None = None
    """The stretch of time that was asked for (the header's `from`)."""
    end: datetime | None = None
    kinds: tuple[str, ...] = ()
    places: tuple[Place, ...] = ()
    streams: tuple[Stream, ...] = ()
    alignments: tuple[Alignment, ...] = ()
    """How the places' cameras fitted together when it was made."""
    recorded_from: str | None = None
    """How it was made, in words."""
    notes: str | None = None

    @classmethod
    def read(cls, data: Any) -> RecordingHeader:
        r = Reader(data, "header")
        unit = Reader(r.obj("unit") or {}, "header.unit")
        return cls(
            schema=r.need_text("schema"),
            unit_id=unit.text("id"),
            unit_name=unit.text("name"),
            boot=r.text("boot"),
            time=r.time("time"),
            place=r.text("place"),
            start=r.time("from"),
            end=r.time("to"),
            kinds=r.texts("kinds"),
            places=r.many("places", Place.read),
            streams=r.many("streams", Stream.read),
            alignments=r.many("alignments", Alignment.read),
            recorded_from=r.text("recorded_from"),
            notes=r.text("notes"),
            raw=r.o,
        )

    @property
    def names(self) -> Names:
        """What its zones and gates are called."""
        return Names.of(self.places, self.streams)


@dataclass
class Recording:
    """A recording as read."""

    header: RecordingHeader | None = None
    messages: list[Message] = field(default_factory=list)
    skipped: int = 0
    """Lines that were no message."""

    @property
    def names(self) -> Names:
        return NO_NAMES if self.header is None else self.header.names


def _file_chunks(path: str) -> Iterator[bytes]:
    with open(path, "rb") as fh:
        yield from _read_all(fh)


def _read_all(fh: IO[bytes]) -> Iterator[bytes]:
    while chunk := fh.read(_CHUNK):
        yield chunk


def _http(source: str) -> bool:
    """Whether a text begins with http:// or https://, in any case."""
    return source[:8].lower().startswith(("http://", "https://"))


def address_fault(address: str) -> str | None:
    """What is wrong with an http(s) address of a recording, in the words of its error (SDK-DESIGN.md 7.2); `None`
    when nothing is: a host (or an IPv6 address in brackets), maybe a port, and no blank, control character or \\."""
    rest = address[address.find("://") + 3 :]
    authority = rest[: min((i for i in (rest.find("/"), rest.find("?"), rest.find("#")) if i >= 0), default=len(rest))]
    if "@" in authority:
        return "no user or password in a recording's address"
    parts = _AUTHORITY.fullmatch(authority)
    host, port = ("", None) if parts is None else parts.group("host", "port")
    if (
        any(c in " \\" or ord(c) < 0x20 or ord(c) == 0x7F for c in address)
        or not _HOST.fullmatch(host)
        or (port and not (_PORT.fullmatch(port) and int(port) <= 65535))
    ):
        return f"not an address: '{without_secrets(address)}'"
    return None


def is_address(source: str) -> bool:
    """Whether a recording is read from an address rather than a path; an address that is none is `invalid_param`
    (field `url`), before anything is asked."""
    if not _http(source):
        return False
    fault = address_fault(source)
    if fault is not None:
        raise OutdoorsError("invalid_param", fault, field="url")
    return True


def _head(chunks: Iterable[bytes], most: int) -> bytes:
    """At most the first `most` bytes; what follows is not read."""
    kept: list[bytes] = []
    size = 0
    for chunk in chunks:
        kept.append(chunk)
        size += len(chunk)
        if size >= most:
            break
    return b"".join(kept)[:most]


def _url_chunks(url: str, transport: httpx.BaseTransport | None) -> Iterator[bytes]:
    """The bytes at an address that `is_address` took, and a redirect only to another such one. An error names it
    without its secrets."""
    defaults = installed()
    if transport is None and defaults is not None:
        transport = defaults.transport

    def followed(request: httpx.Request) -> None:
        target = str(request.url)
        fault = address_fault(target) if _http(target) else f"not an address: '{without_secrets(target)}'"
        if fault is not None:
            raise OutdoorsError("transport", f"{source_name(url)}: a redirect is not followed: {fault}")

    headers = {"User-Agent": USER_AGENT}
    try:
        with (
            httpx.Client(
                transport=transport, headers=headers, follow_redirects=True, event_hooks={"request": [followed]}
            ) as client,
            client.stream("GET", url, timeout=httpx.Timeout(30.0, connect=5.0)) as response,
        ):
            if response.status_code >= 400:
                try:
                    body = _head(response.iter_bytes(), ERROR_BODY_MOST)
                except httpx.RequestError:
                    body = b""  # The status and retry header are usable even when the body is incomplete.
                raise OutdoorsError.from_reply(response.status_code, body, response.headers)
            yield from response.iter_bytes()
    except httpx.InvalidURL:  # (its words may hold parts of a password)
        raise OutdoorsError("invalid_param", f"not an address: '{source_name(url)}'", field="url") from None
    except httpx.DecodingError as e:
        raise decode_error(f"{source_name(url)}: {type(e).__name__}: {scrub(str(e))}") from None
    except httpx.HTTPError as e:  # (the library's words name addresses whole: they are cut, and the cause is not kept)
        raise OutdoorsError("transport", f"{source_name(url)}: {type(e).__name__}: {scrub(str(e))}") from None


def _gunzip(chunks: Iterable[bytes], what: str) -> Iterator[bytes]:
    """The bytes of a gzip stream (several members too); any other bytes as they are. Data that ends inside a member
    (also inside its head), or that is not gzip where a member should begin, is a `decode` error that names `what`."""
    head = b""
    rest = iter(chunks)
    for chunk in rest:
        head += chunk
        if len(head) >= len(_GZIP):
            break
    if not head.startswith(_GZIP):
        yield head
        yield from rest
        return
    z = zlib.decompressobj(wbits=31)
    within = True
    try:
        for chunk in _chain(head, rest):
            data = chunk
            while data:
                if z.eof:
                    z = zlib.decompressobj(wbits=31)
                within = True
                yield z.decompress(data)
                if not z.eof:
                    break
                within = False
                data = z.unused_data
    except zlib.error:
        raise decode_error(f"{what}: bad gzip data") from None
    if within:
        raise decode_error(f"{what}: the gzip data ends early (the file is cut off)")


def _chain(first: bytes, rest: Iterator[bytes]) -> Iterator[bytes]:
    yield first
    yield from rest


class Lines:
    """Puts the lines of UTF-8 text together from its pieces (bytes that are not UTF-8 read as U+FFFD). With `limit`, a
    line of more bytes is a `decode` error that names `what`."""

    def __init__(self, limit: int | None = None, what: str = "recording") -> None:
        self._rest: list[bytes] = []
        self._size = 0
        self._limit, self._what = limit, what

    def feed(self, chunk: bytes) -> list[str]:
        """The lines that a piece completes, without their ends (LF)."""
        *done, rest = chunk.split(b"\n")
        if done:
            done[0] = b"".join([*self._rest, done[0]])
            self._rest, self._size = [], 0
        self._rest.append(rest)
        self._size += len(rest)
        if self._limit is not None and max([self._size, *map(len, done)]) > self._limit:
            raise decode_error(f"{self._what}: a line is longer than {self._limit} bytes")
        return [line.decode("utf-8", "replace") for line in done]

    def end(self) -> str:
        """What came after the last line end."""
        return b"".join(self._rest).decode("utf-8", "replace")


def _split(chunks: Iterable[bytes]) -> Iterator[str]:
    lines = Lines()
    for chunk in chunks:
        yield from lines.feed(chunk)
    yield lines.end()


def not_blank(lines: Iterable[str]) -> Iterator[str]:
    """The lines without blanks, line ends and byte order marks at both ends; blank lines do not count."""
    stripped = (line.strip(" \t\r\n\ufeff") for line in lines)
    return (line for line in stripped if line)


def read_lines(source: str | os.PathLike[str], transport: httpx.BaseTransport | None = None) -> Iterator[str]:
    """The lines of a recording that are not blank: a path or an `http(s)://` URL, plain or gzip."""
    where = os.fspath(source)
    chunks = _url_chunks(where, transport) if is_address(where) else _file_chunks(where)
    return not_blank(_split(_gunzip(chunks, source_name(where))))


def source_name(where: str) -> str:
    """What messages call a file: its path, or its address without a user, a password, and what follows ? or #."""
    return without_secrets(where) if _http(where) else where


def read_recording(
    source: str | os.PathLike[str] | Iterable[str], transport: httpx.BaseTransport | None = None
) -> Recording:
    """A whole recording: a path, a URL, or its lines. A file that is something else is a `decode` error."""
    if isinstance(source, (str, os.PathLike)):
        what: Any = source_name(os.fspath(source))
        lines: Iterable[str] = read_lines(source, transport)
    else:
        what, lines = "recording", not_blank(source)
    out = Recording()
    names = NO_NAMES
    for n, line in enumerate(lines):
        try:
            obj = loads(line)
        except ValueError:
            obj = None
        if n == 0 and isinstance(obj, dict) and "schema" in obj:
            if obj["schema"] != SCHEMA:
                raise decode_error(f"{what}: not an {SCHEMA} recording (its schema is {shown(obj['schema'])})")
            out.header = RecordingHeader.read(obj)
            names = out.header.names
            continue
        message = line_message(obj, names)
        if message is None:
            out.skipped += 1
        else:
            out.messages.append(message)
    if out.header is None and not out.messages:
        raise decode_error(f"{what}: not an {SCHEMA} recording (nothing in it is a message)")
    return out


def shown(value: Any) -> str:
    """A JSON value in a few words: a text as JSON, null, true and false as they are, anything else by what it is."""
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if value is None or isinstance(value, bool):
        return json.dumps(value)
    return "an array" if isinstance(value, list) else "an object" if isinstance(value, dict) else "a number"


def line_message(obj: Any, names: Names = NO_NAMES) -> Message | None:
    """The message of a decoded line; `None` when the line is none."""
    if not isinstance(obj, dict):
        return None
    kind, data, time = read_text(obj.get("kind")), obj.get("data"), read_text(obj.get("time"))
    if kind is None:
        return None
    try:
        return read_message(
            kind, data, id=read_int(obj.get("id")), time=None if time is None else parse_time(time), names=names
        )
    except OutdoorsError:
        return None
