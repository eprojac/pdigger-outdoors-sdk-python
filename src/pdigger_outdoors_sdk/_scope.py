"""What simple mode's calls mean by their arguments (SDK-DESIGN.md, 2.2): the same for a unit and for a recording."""

from __future__ import annotations

import contextlib
import math
import numbers
from collections.abc import Sequence
from decimal import Decimal

from .errors import OutdoorsError
from .times import TimeLike, time_param

KINDS = ("vehicle", "person")


def read_kind(kind: str | None) -> str | None:
    """`vehicle`, `person`, or `None` for both (also written `all`)."""
    if kind is None or kind == "all":
        return None
    if kind not in KINDS:
        raise OutdoorsError("invalid_param", f"kind is vehicle, person or all, not '{kind}'", field="kind")
    return kind


def read_kinds(kinds: Sequence[str] | None, default: Sequence[str]) -> tuple[str, ...]:
    """Several kinds: a list, or one text with commas."""
    if isinstance(kinds, str):
        kinds = [k.strip() for k in kinds.split(",")]
    return tuple(kinds or default)


def read_limit(limit: int | None) -> int | None:
    """How many at most: one or more (a boolean is no number)."""
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 1):
        raise OutdoorsError("invalid_param", f"limit is a whole number, 1 or more, not {limit!r}", field="limit")
    return limit


EVERY_MOST_S = 86400
"""The longest `every` of frames, as at the unit: a day."""


def read_every(every: object) -> float | None:
    """Seconds between frames, as a float: a number of any type (numpy's, `Decimal`, `Fraction`) from 0 (every frame)
    to a day; anything else (a boolean, NaN, infinite, a text) is `invalid_param` before anything is asked."""
    if every is None:
        return None
    seconds = math.nan
    if not isinstance(every, bool) and isinstance(every, (numbers.Real, Decimal)):
        with contextlib.suppress(ArithmeticError, ValueError):  # an int too large for a float; a signalling NaN
            seconds = float(every)
    if not 0 <= seconds <= EVERY_MOST_S:
        raise OutdoorsError("invalid_param", f"every is a number of seconds from 0 to {EVERY_MOST_S}", field="every")
    return seconds


def read_time(time: TimeLike | None, field: str) -> str | None:
    """A time as it is sent; a wrong one is an error that names the argument."""
    return None if time is None else time_param(time, field)


def check_picture(stream: str | None, at: TimeLike | None, visit: str | None, when: str | None) -> None:
    """A picture is of a stream, or of a visit: an error for arguments of both."""
    if visit is not None and stream is not None:
        raise OutdoorsError("invalid_param", "give a stream or a visit, not both", field="stream")
    if visit is not None and at is not None:
        raise OutdoorsError("invalid_param", "at is for the picture of a stream", field="at")
    if visit is None and when is not None:
        raise OutdoorsError("invalid_param", "when is for the picture of a visit", field="when")


def only_place(places: Sequence[str]) -> str:
    """The one place there is; an error that names them when there are several."""
    if len(places) == 1:
        return places[0]
    if not places:
        raise OutdoorsError("no_data", "there is no place")
    raise OutdoorsError(
        "which_place", f"there are several places, say which one: {', '.join(sorted(places))}", field="place"
    )


def only_stream(streams: Sequence[str]) -> str:
    """The one stream there is; an error that names them when there are several."""
    if len(streams) == 1:
        return streams[0]
    if not streams:
        raise OutdoorsError("no_data", "there is no stream")
    raise OutdoorsError(
        "invalid_param", f"there are several streams, say which one: {', '.join(sorted(streams))}", field="stream"
    )
