"""Writing recordings to files."""

from __future__ import annotations

import contextlib
import gzip
import json
import os
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import text
from .recording import SCHEMA

__all__ = ["Saved", "Writer"]


@dataclass(frozen=True)
class Saved:
    """A recording that was written."""

    path: str
    messages: int = 0
    kinds: dict[str, int] = field(default_factory=dict)
    """How many messages of each kind."""

    def describe(self) -> str:
        """One line of plain English."""
        return text.describe_saved(self.path, self.messages, self.kinds)

    def to_dict(self) -> dict[str, Any]:
        """The same as data."""
        return {"path": self.path, "messages": self.messages, "kinds": dict(self.kinds)}


class Writer:
    """Writes the lines of a recording (gzip when the name ends in `.gz`). The file has its name only once it is whole:
    until then it is `<name>.part`, unless `direct`. Only one writer at a time has that `.part` file: when it is there
    already (another save to the same name is running, or one was killed), this fails with FileExistsError and leaves it
    alone."""

    def __init__(self, path: str | os.PathLike[str], *, direct: bool = False) -> None:
        self.path = os.fspath(path)
        self._part = self.path if direct else f"{self.path}.part"
        self._kinds: Counter[str] = Counter()
        self._raw = open(self._part, "wb" if direct else "xb")  # noqa: SIM115 (closed in finish and abort)
        self._zip: gzip.GzipFile | None = None
        try:
            if self.path.endswith(".gz"):
                self._zip = gzip.GzipFile("", "wb", fileobj=self._raw, mtime=0)  # (it writes its head at once)
        except BaseException:
            self.abort()
            raise

    def write(self, line: dict[str, Any]) -> None:
        """One line: the header, or a message (counted by its kind; a kind that is no text as `None`)."""
        data = json.dumps(line, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "replace") + b"\n"
        (self._raw if self._zip is None else self._zip).write(data)
        if line.get("schema") != SCHEMA:
            kind = line.get("kind")
            self._kinds[kind if isinstance(kind, str) else "None"] += 1

    def flush(self) -> None:
        """Hand what was written to the system."""
        if self._zip is not None:
            self._zip.flush()
        self._raw.flush()

    def _close(self) -> None:
        try:
            if self._zip is not None:
                self._zip.close()
        finally:
            self._raw.close()

    def finish(self) -> Saved:
        """The file is whole; when its end cannot be written, or it cannot be renamed, it is removed."""
        try:
            self._close()
            if self._part != self.path:
                os.replace(self._part, self.path)
        except BaseException:
            self.abort()
            raise
        return Saved(self.path, sum(self._kinds.values()), dict(sorted(self._kinds.items())))

    def abort(self) -> None:
        """Something went wrong: the file that is not whole is removed."""
        with contextlib.suppress(OSError):  # what is left to write may not fit on the disk either
            self._close()
        if self._part != self.path:
            Path(self._part).unlink(missing_ok=True)
