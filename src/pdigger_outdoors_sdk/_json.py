"""Reading JSON leniently: what the SDK does not need may be missing, null or of another type (SDK-DESIGN.md, 3.1).

A field of the wrong type reads as if it were not there. Only the few fields a model cannot do without are required
(`Reader.need_*`): without one of them the whole object does not decode, which is a `decode` error. Every model keeps
the object it was read from, so unknown fields are never lost.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import datetime
from typing import Any, TypeVar

from .errors import OutdoorsError, loads
from .times import parse_time

T = TypeVar("T")

__all__ = ["Reader", "decode_error", "loads", "read_int", "read_num", "read_text"]

MAX_INT = 2**53 - 1
"""The largest whole number every language reads exactly."""
MAX_NUM = 1e12
"""Larger numbers are no quantity of a yard: they read as missing."""


def decode_error(message: str) -> OutdoorsError:
    """A `decode` error."""
    return OutdoorsError("decode", message)


def read_num(v: Any) -> float | None:
    """A finite JSON number of at most 1e12 in size, else `None` (a boolean is no number)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if isinstance(v, int) and abs(v) > MAX_INT:
        return None
    x = float(v)
    return x if math.isfinite(x) and abs(x) <= MAX_NUM else None


def read_int(v: Any) -> int | None:
    """A whole JSON number (`5` or `5.0`) of at most 2^53 - 1 in size, else `None`."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if isinstance(v, float) and not v.is_integer():
        return None
    return int(v) if abs(v) <= MAX_INT else None


def read_text(v: Any) -> str | None:
    """A JSON string, else `None`."""
    return v if isinstance(v, str) else None


class Reader:
    """Reads the fields of one JSON object."""

    __slots__ = ("o", "what")

    def __init__(self, data: Any, what: str) -> None:
        if not isinstance(data, dict):
            raise decode_error(f"{what}: not a JSON object")
        self.o: dict[str, Any] = data
        self.what = what

    def text(self, key: str) -> str | None:
        return read_text(self.o.get(key))

    def num(self, key: str) -> float | None:
        return read_num(self.o.get(key))

    def whole(self, key: str) -> int | None:
        return read_int(self.o.get(key))

    def flag(self, key: str) -> bool | None:
        v = self.o.get(key)
        return v if isinstance(v, bool) else None

    def time(self, key: str) -> datetime | None:
        v = self.o.get(key)
        return parse_time(v) if isinstance(v, str) else None

    def items(self, key: str) -> list[Any]:
        """The array, or an empty one."""
        v = self.o.get(key)
        return v if isinstance(v, list) else []

    def texts(self, key: str) -> tuple[str, ...]:
        """The strings of an array (anything else in it is left out)."""
        return tuple(x for x in self.items(key) if isinstance(x, str))

    def nums(self, key: str, n: int) -> tuple[float, ...] | None:
        """An array of exactly `n` numbers, else `None`."""
        out = [read_num(x) for x in self.items(key)]
        good = tuple(x for x in out if x is not None)
        return good if len(good) == len(out) == n else None

    def obj(self, key: str) -> dict[str, Any] | None:
        v = self.o.get(key)
        return v if isinstance(v, dict) else None

    def need_text(self, key: str) -> str:
        v = self.text(key)
        if v is None:
            raise decode_error(f"{self.what}: no {key!r}")
        return v

    def need_time(self, key: str) -> datetime:
        v = self.time(key)
        if v is None:
            raise decode_error(f"{self.what}: no time {key!r}")
        return v

    def need_whole(self, key: str) -> int:
        v = self.whole(key)
        if v is None:
            raise decode_error(f"{self.what}: no whole number {key!r}")
        return v

    def one(self, key: str, read: Callable[[Any], T]) -> T | None:
        """A nested object read with `read`; `None` when it is missing."""
        v = self.o.get(key)
        return read(v) if isinstance(v, dict) else None

    def many(self, key: str, read: Callable[[Any], T]) -> tuple[T, ...]:
        """The objects of an array, read with `read`; those that do not decode are left out."""
        out = []
        for v in self.items(key):
            try:
                out.append(read(v))
            except OutdoorsError:
                continue
        return tuple(out)
