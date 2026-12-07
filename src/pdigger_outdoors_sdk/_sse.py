"""An incremental server-sent events parser that follows the HTML standard's event-stream rules (SDK-DESIGN.md, 4.1).

Fields `event`, `data` (several lines joined with `\\n`), `id` and `retry`; lines starting with `:` are comments; lines
end with CRLF, LF or CR (also when a CRLF is split between two chunks); the input is UTF-8; a byte order mark at the
very start is ignored; an event that is not ended by a blank line before the stream closes is discarded.
"""

from __future__ import annotations

import codecs
import re
from dataclasses import dataclass

from ._json import decode_error

__all__ = ["MAX_LINE", "SseEvent", "SseParser"]

_LINE_END = re.compile(r"\r\n|\r|\n")

MAX_LINE = 64 << 20
"""The longest line, and the most data of one event, a stream may send, in characters. More is a `decode` error that
ends the connection."""


@dataclass(frozen=True)
class SseEvent:
    """One event."""

    event: str
    """Its type (`message` when it named none)."""
    data: str
    """Its data lines joined with `\\n`."""
    id: str | None = None
    """The `id` this very event carried, `None` when it carried none (the standard would keep the last one)."""


class SseParser:
    """Feed it bytes as they arrive; it returns the events each chunk completes."""

    def __init__(self, limit: int = MAX_LINE) -> None:
        self.comments = 0
        """How many comment lines came (the unit's sign of life)."""
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._limit = limit
        self._rest: list[str] = []
        self._rest_size = 0
        self._skip_lf = False
        self._start = True
        self._event = ""
        self._id: str | None = None
        self._data: list[str] = []
        self._data_size = 0

    def feed(self, chunk: bytes) -> list[SseEvent]:
        """Parse a chunk; the events it completes."""
        text = self._decoder.decode(chunk)
        if self._start and text:
            self._start = False
            text = text.removeprefix("﻿")
        out: list[SseEvent] = []
        for line in self._lines(text):
            self._line(line, out)
        return out

    def _lines(self, text: str) -> list[str]:
        """The lines that `text` completes; only the new text is searched for line ends."""
        if self._skip_lf and text:
            self._skip_lf = False
            text = text.removeprefix("\n")
        lines: list[str] = []
        at = 0
        for m in _LINE_END.finditer(text):
            lines.append("".join([*self._rest, text[at : m.start()]]))
            self._rest, self._rest_size = [], 0
            self._check(len(lines[-1]), "a line")
            at = m.end()
        if text:
            self._skip_lf = text.endswith("\r")  # the CR may be the first half of a CRLF the next chunk completes
        if at < len(text):
            self._rest.append(text[at:])
            self._rest_size += len(text) - at
            self._check(self._rest_size, "a line")
        return lines

    def _check(self, size: int, what: str) -> None:
        if size > self._limit:
            raise decode_error(f"{what} of the stream is longer than {self._limit} characters")

    def _line(self, line: str, out: list[SseEvent]) -> None:
        if not line:
            if self._data:
                out.append(SseEvent(self._event or "message", "\n".join(self._data), self._id))
            self._event, self._id = "", None
            self._data, self._data_size = [], 0
            return
        name, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if not name:
            self.comments += 1
        elif name == "event":
            self._event = value
        elif name == "data":
            self._data_size += len(value) + bool(self._data)
            self._check(self._data_size, "an event")
            self._data.append(value)
        elif name == "id" and "\0" not in value:
            self._id = value
