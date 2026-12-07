"""What `testing.use_fake()` installs, so that code which makes its own `Yard`, client or `Replay` can be tested."""

from __future__ import annotations

import contextlib
from collections.abc import Awaitable, Callable, Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

__all__ = ["Defaults", "install", "installed"]


@dataclass(frozen=True, eq=False)
class Defaults:
    """What is used where nothing else is given."""

    transport: Any = None
    """An httpx transport, sync and async."""
    sleep: Callable[[float], None] | None = None
    asleep: Callable[[float], Awaitable[None]] | None = None
    seed: int | None = None
    """A seed for the jitter of the waits."""


_HERE: ContextVar[Defaults | None] = ContextVar("pdigger_outdoors_sdk_defaults", default=None)
_ALL: list[Defaults] = []


def installed() -> Defaults | None:
    """What is installed here. A thread starts without its maker's context: there it is what was installed last."""
    return _HERE.get() or (_ALL[-1] if _ALL else None)


@contextlib.contextmanager
def install(defaults: Defaults) -> Iterator[None]:
    """Install them for the block, and for the threads that run meanwhile."""
    token = _HERE.set(defaults)
    _ALL.append(defaults)
    try:
        yield
    finally:
        _ALL.remove(defaults)
        _HERE.reset(token)
