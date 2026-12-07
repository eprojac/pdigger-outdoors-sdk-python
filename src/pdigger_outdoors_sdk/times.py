"""Times: whole milliseconds of UTC, the same in every pDigger Outdoors SDK (SDK-DESIGN.md, section 5.1).

In Python a time is an aware `datetime` in UTC. The API writes it as `2026-12-03T05:31:20.250Z`.
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime, timedelta, timezone
from typing import Literal

from .errors import OutdoorsError

__all__ = ["TimeLike", "from_ms", "iso", "parse_time", "resolve", "seconds_between", "time_param", "to_ms", "window"]

TimeLike = str | datetime | date | int | float
"""What the SDK takes as a time: the API's own words (`"2026-12-03T05:31:20Z"`, `"2026-12-03"`, `"now"`, `"-2h"`,
`"+00:10:00"`), a `datetime` (without a zone it is UTC), a `date`, or UTC epoch seconds."""

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
EARLIEST, LATEST = datetime(1, 1, 2, tzinfo=timezone.utc), datetime(9999, 12, 30, tzinfo=timezone.utc)
"""The first and the last time that can be asked for."""
_MS = timedelta(milliseconds=1)
FIRST_MS = (datetime(1, 1, 1, tzinfo=timezone.utc) - EPOCH) // _MS
LAST_MS = (datetime(9999, 12, 31, 23, 59, 59, 999_000, tzinfo=timezone.utc) - EPOCH) // _MS
"""The first and the last time there is."""
_ISO = re.compile(
    r"(\d{4})-(\d\d)-(\d\d)[Tt ](\d\d):(\d\d)(?::(\d\d)(?:\.(\d{1,9}))?)? ?([Zz]|[+-]\d\d:?\d\d)?", re.ASCII
)
_DATE = re.compile(r"(\d{4})-(\d\d)-(\d\d)", re.ASCII)
_BACK = re.compile(r"-(\d{1,9}(?:\.\d{1,3})?)([smhd])", re.ASCII)
_OFFSET = re.compile(r"\+(\d{1,4}):([0-5]\d):([0-5]\d(?:\.\d{1,9})?)", re.ASCII)
_LAST = re.compile(r"-?(\d{1,9}(?:\.\d{1,3})?[smhd])", re.ASCII)
_UNIT_MS = {"s": 1000, "m": 60_000, "h": 3_600_000, "d": 86_400_000}


def to_ms(t: datetime) -> int:
    """Milliseconds since 1970-01-01T00:00:00Z (a `datetime` without a zone is UTC)."""
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return (t - EPOCH) // _MS


def from_ms(ms: int) -> datetime:
    """The time `ms` milliseconds after 1970-01-01T00:00:00Z."""
    return EPOCH + timedelta(milliseconds=ms)


def iso(t: datetime) -> str:
    """`2026-12-03T05:31:20.250Z`."""
    ms = to_ms(t)
    u = from_ms(ms)
    return f"{u.year:04d}-{u.month:02d}-{u.day:02d}T{u.hour:02d}:{u.minute:02d}:{u.second:02d}.{ms % 1000:03d}Z"


def shifted(t: datetime, ms: int) -> datetime:
    """The time `ms` milliseconds after `t`; the first or the last time there is when that would be beyond it."""
    try:
        return t + timedelta(milliseconds=ms)
    except OverflowError:
        return from_ms(LAST_MS) if ms > 0 else from_ms(FIRST_MS)


def seconds_between(start: datetime, end: datetime) -> float:
    """Seconds from `start` to `end`."""
    return (to_ms(end) - to_ms(start)) / 1000


def _parse_date(text: str) -> datetime | None:
    m = _DATE.fullmatch(text)
    if m is None:
        return None
    try:
        return datetime(int(m[1]), int(m[2]), int(m[3]), tzinfo=timezone.utc)
    except ValueError:
        return None


def parse_time(text: str) -> datetime | None:
    """An ISO 8601 date and time (`Z`, an offset, or none, which is UTC), rounded to the millisecond; `None` when it
    is not one."""
    m = _ISO.fullmatch(text.strip(" \t\r\n"))
    if m is None:
        return None
    year, month, day, hour, minute, second, fraction, zone = m.groups()
    try:
        t = datetime(int(year), int(month), int(day), int(hour), int(minute), int(second or 0), tzinfo=timezone.utc)
        if fraction is not None:
            digits = fraction.ljust(4, "0")
            t += timedelta(milliseconds=int(digits[:3]) + (digits[3] >= "5"))
        if zone is not None and zone not in ("Z", "z"):
            hours, minutes = int(zone[1:3]), int(zone[-2:])
            if hours > 23 or minutes > 59:
                return None
            shift = timedelta(hours=hours, minutes=minutes)
            t = t - shift if zone[0] == "+" else t + shift
    except (ValueError, OverflowError):
        return None
    return t


def _bad(field: str, message: str) -> OutdoorsError:
    return OutdoorsError("invalid_param", message, field=field)


def time_param(value: TimeLike, field: str) -> str:
    """A time as the API takes it. Words are passed on as they are: the unit knows its streams and checks them."""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, date) and not isinstance(value, datetime):
        return value.isoformat()
    if not isinstance(value, datetime) and (isinstance(value, bool) or not abs(value) <= 1e11):
        raise _bad(field, "not a time: epoch seconds are a number of at most 1e11 in size")
    try:
        return iso(value if isinstance(value, datetime) else from_ms(math.floor(value * 1000 + 0.5)))
    except OverflowError:
        raise _bad(field, f"not a time (before year 1 or after year 9999): {value!r}") from None


def window(
    since: TimeLike | None, until: TimeLike | None, last: str | None, day: str | date | None
) -> tuple[str | None, str | None]:
    """The `from` and `to` of a stretch of time given in one of three ways: `since` and/or `until`, `last="2h"`, or
    `day="2026-11-06"` (a whole UTC day)."""
    if sum((since is not None or until is not None, last is not None, day is not None)) > 1:
        raise _bad("last", "give since and until, or last, or day, not several of them")
    if last is not None:
        m = _LAST.fullmatch(str(last).strip())
        if m is None:
            raise _bad("last", f"last is a number and s, m, h or d, as in '2h', not '{last}'")
        return f"-{m[1]}", None
    if day is not None:
        text = day.isoformat()[:10] if isinstance(day, date) else str(day).strip()
        if _parse_date(text) is None:
            raise _bad("day", f"day is a date, as in '2026-11-06', not '{text}'")
        return text, text
    return (
        None if since is None else time_param(since, "since"),
        None if until is None else time_param(until, "until"),
    )


def _ms(ms: float) -> timedelta:
    """Milliseconds, halves up."""
    return timedelta(milliseconds=math.floor(ms + 0.5))


def resolve(
    text: str,
    role: Literal["from", "to", "at", "since"],
    *,
    newest: datetime | None,
    start: datetime | None = None,
) -> datetime:
    """The instant a time parameter means, as the unit reads it (UNIT.md, section 8.1): an ISO time; a date (its first
    instant, for `to` the next day's); `now` and `-90s`, `-15m`, `-2h`, `-3d` from `newest`, the newest data of what
    is asked; `+HH:MM:SS` from `start`, the stream's first data."""
    text = text.strip()
    try:
        t = parse_time(text) or _meant(text, role, newest, start)
    except OverflowError:
        t = None
    if t is None or not EARLIEST <= t <= LATEST:
        raise _bad(role, f"not a time: '{text}'")
    return t


def _meant(text: str, role: str, newest: datetime | None, start: datetime | None) -> datetime | None:
    """What a date, `now`, `-15m` or `+00:10:00` means."""
    t = _parse_date(text)
    if t is not None:
        return t + timedelta(days=1) if role == "to" else t
    back = _BACK.fullmatch(text)
    if text == "now" or back is not None:
        if newest is None:
            raise OutdoorsError("no_data", "there is no data yet", field=role)
        return newest if back is None else newest - _ms(float(back[1]) * _UNIT_MS[back[2]])
    offset = _OFFSET.fullmatch(text)
    if offset is not None and start is not None:
        return start + timedelta(hours=int(offset[1]), minutes=int(offset[2])) + _ms(float(offset[3]) * 1000)
    return None
