"""What the client's live methods return: an asynchronous iterator that knows how to close its connection."""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator
from types import TracebackType
from typing import Generic, TypeVar

T = TypeVar("T")

__all__ = ["AsyncStream"]


class AsyncStream(Generic[T]):
    """Items as they come: `async for item in stream`. Leave the loop and the connection stays open until `aclose()`,
    the end of `async with stream`, or garbage collection, so prefer `async with` when you stop early."""

    def __init__(self, items: AsyncGenerator[T, None]) -> None:
        self._items = items

    def __aiter__(self) -> AsyncIterator[T]:
        return self

    async def __anext__(self) -> T:
        return await anext(self._items)

    async def take(self, n: int) -> list[T]:
        """The next `n` items (fewer when the stream ends), then close the stream."""
        out: list[T] = []
        async with self:
            while len(out) < n:
                try:
                    out.append(await anext(self._items))
                except StopAsyncIteration:
                    break
        return out

    async def aclose(self) -> None:
        """Close the connection."""
        await self._items.aclose()

    async def __aenter__(self) -> AsyncStream[T]:
        return self

    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        await self.aclose()
