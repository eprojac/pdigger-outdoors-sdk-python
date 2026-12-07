"""The SDK's one error type, `OutdoorsError`, and the error codes.

Decide on `OutdoorsError.code`, never on the message: the codes stay the same between versions, the words may not.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from enum import Enum
from typing import Any

__all__ = ["ErrorCode", "OutdoorsError"]


class ErrorCode(str, Enum):
    """Every error code. Members equal their strings: `err.code == ErrorCode.NOT_FOUND` and `err.code == "not_found"`
    are the same test. A unit may send a code that is not listed here; the SDK passes it on as it is."""

    # codes of the API (UNIT.md, section 8.1)
    INVALID_PARAM = "invalid_param"
    """A parameter is missing, unknown, repeated or out of range (`field` names it)."""
    NOT_FOUND = "not_found"
    """There is no such stream, place, visit or frame."""
    NO_DATA = "no_data"
    """The unit has nothing stored for what was asked."""
    METHOD_NOT_ALLOWED = "method_not_allowed"
    TOO_MANY_REQUESTS = "too_many_requests"
    """Too many requests or open streams: wait `retry_ms`."""
    INTERNAL = "internal"
    """The unit failed."""
    NOT_READY = "not_ready"
    """The unit is starting: wait `retry_ms`."""
    FORBIDDEN = "forbidden"
    """The unit does not answer this address or token (HTTP 401 or 403)."""
    # codes of the SDK alone
    TRANSPORT = "transport"
    """No usable HTTP reply: the connection failed, broke or timed out."""
    DECODE = "decode"
    """A reply that is not what the API documents."""
    STREAM_CLOSED = "stream_closed"
    """A live stream gave up reconnecting, or a closed client was used."""
    TIMEOUT = "timeout"
    """`wait_for` waited in vain."""
    WHICH_PLACE = "which_place"
    """The unit has several places: say which one."""

    def __str__(self) -> str:
        return self.value


_STATUS_CODES = {
    400: "invalid_param",
    401: "forbidden",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    429: "too_many_requests",
    503: "not_ready",
}
"""The code of an error reply without the API's JSON error body (a proxy's page, say)."""

RETRY_STATUS = frozenset({429, 502, 503, 504})
"""The replies worth asking again."""


class OutdoorsError(Exception):
    """An error of the unit's API or of the SDK.

    Attributes:
        code: The stable error code (see `ErrorCode`).
        message: What happened, in words.
        status: The HTTP status, or `None` when there was no HTTP reply.
        field: The parameter at fault, if any.
        retry_ms: How long the unit asks to wait before trying again, if it said.
        body: The error reply's JSON object, when there was one.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status: int | None = None,
        field: str | None = None,
        retry_ms: int | None = None,
        body: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = message
        self.status = status
        self.field = field
        self.retry_ms = retry_ms
        self.body = body

    def __str__(self) -> str:
        status = f"HTTP {self.status} " if self.status is not None else ""
        where = f" (field {self.field})" if self.field else ""
        return f"{status}{self.code}: {self.message}{where}"

    def __repr__(self) -> str:
        return f"OutdoorsError({self.code!r}, {self.message!r}, status={self.status!r})"

    def __reduce__(self) -> tuple[Any, tuple[Any, ...]]:
        """Errors travel between processes (multiprocessing, task queues)."""
        return _restore, (self.code, self.message, self.status, self.field, self.retry_ms, self.body)

    @property
    def is_retryable(self) -> bool:
        """Whether the same call may work a little later: no reply at all, or HTTP 429, 502, 503 or 504."""
        return self.code == ErrorCode.TRANSPORT or self.status in RETRY_STATUS

    @classmethod
    def from_reply(cls, status: int, content: bytes, headers: Mapping[str, str] | None = None) -> OutdoorsError:
        """The error of an HTTP error reply: its JSON error body when it has one, else a code from the status.

        `retry_ms` is the body's, else the `Retry-After` header when it is a number of seconds.
        """
        retry_after = _retry_after_ms(headers)
        body: Any = None
        try:
            body = loads(content.decode("utf-8"))
        except ValueError:
            body = None
        error = body.get("error") if isinstance(body, dict) else None
        if not isinstance(error, dict) or not isinstance(error.get("code"), str):
            code = _STATUS_CODES.get(status, "internal" if 500 <= status < 600 else "decode")
            text = content.decode("utf-8", "replace").strip()[:200]
            return cls(code, text or f"HTTP {status}", status=status, retry_ms=retry_after)
        message, field, retry_ms = error.get("message"), error.get("field"), error.get("retry_ms")
        return cls(
            error["code"],
            message if isinstance(message, str) and message else error["code"],
            status=status,
            field=field if isinstance(field, str) else None,
            retry_ms=_wait_ms(retry_ms, retry_after),
            body=body,
        )


_HALF = re.compile("[\ud800-\udfff]")


MAX_DEPTH = 100
"""JSON nested deeper than this (arrays and objects inside each other) is not read, in every language alike."""


def loads(text: str) -> Any:
    """JSON (RFC 8259), without `NaN` and `Infinity`, at most `MAX_DEPTH` deep. A number that no double holds (`1e400`)
    reads as null. Half of a surrogate pair reads as U+FFFD, written as an escape (`"\\ud800"`) and also as itself in
    the text: no UTF-8 holds it. Any failure is a `ValueError`."""
    if text.count("[") + text.count("{") > MAX_DEPTH and depth(text) > MAX_DEPTH:
        raise ValueError("JSON nested too deep")
    data = json.loads(text, parse_constant=_no_constant, parse_float=_float, parse_int=_int)
    halves = "\\ud" in text or "\\uD" in text or (not text.isascii() and _HALF.search(text) is not None)
    return _whole(data) if halves else data


def depth(text: str) -> int:
    """How deep arrays and objects lie inside each other in a JSON text (what is inside its strings does not count)."""
    deepest = level = 0
    inside = escaped = False
    for c in text:
        if inside:
            if escaped:
                escaped = False
            elif c == "\\":
                escaped = True
            elif c == '"':
                inside = False
        elif c == '"':
            inside = True
        elif c in "[{":
            level += 1
            deepest = max(deepest, level)
        elif c in "]}":
            level -= 1
    return deepest


def _float(text: str) -> float | None:
    x = float(text)
    return x if math.isfinite(x) else None


def _int(text: str) -> int | None:
    """A whole number; one that no double holds reads as null (as it does in the other languages)."""
    if len(text.lstrip("-")) > 309:
        return None
    n = int(text)
    try:
        float(n)
    except OverflowError:
        return None
    return n


def _no_constant(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")


def _whole(data: Any) -> Any:
    """The same data without halves of surrogate pairs."""
    if isinstance(data, str):
        return _HALF.sub("\ufffd", data)
    if isinstance(data, list):
        return [_whole(x) for x in data]
    if isinstance(data, dict):
        return {_whole(k): _whole(v) for k, v in data.items()}
    return data


def _restore(
    code: str, message: str, status: int | None, field: str | None, retry_ms: int | None, body: dict[str, Any] | None
) -> OutdoorsError:
    return OutdoorsError(code, message, status=status, field=field, retry_ms=retry_ms, body=body)


def _wait_ms(v: Any, otherwise: int | None) -> int | None:
    """A number of milliseconds that can be waited, else what is given."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v < 1e12:
        return otherwise
    return int(v)


def _retry_after_ms(headers: Mapping[str, str] | None) -> int | None:
    """`Retry-After: <seconds>` in milliseconds (an HTTP date there is not read); the name in any case."""
    given = (value for name, value in (headers or {}).items() if name.lower() == "retry-after")
    text = next(given, "").strip()
    return int(text) * 1000 if text.isascii() and text.isdigit() and len(text) <= 6 else None
