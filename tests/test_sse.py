"""The event-stream parser: the vectors every SDK has, every cut of them, and the limits."""

from __future__ import annotations

import pytest

from pdigger_outdoors_sdk import OutdoorsError
from pdigger_outdoors_sdk._sse import SseParser
from tests.support import load

CASES = load("vectors/sse.json")


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_vectors(case: dict[str, object]) -> None:
    chunks = [c.encode() for c in case["chunks"]]  # type: ignore[attr-defined]
    for size in (None, 1, 2, 3, 5):
        pieces = chunks
        if size is not None:
            whole = b"".join(chunks)
            pieces = [whole[i : i + size] for i in range(0, len(whole), size)]
        parser = SseParser()
        events = [e for piece in pieces for e in parser.feed(piece)]
        assert [[e.event, e.data, e.id] for e in events] == case["events"]
        assert parser.comments == case["comments"]


def test_bytes_that_are_no_text() -> None:
    assert SseParser().feed(b"data: \xff\n\n")[0].data == "�"


@pytest.mark.parametrize("sent", [b"data: 12345678901", b"data: 12345678901\n", b"data: 1234\ndata: 1234\ndata: 1\n"])
def test_limits(sent: bytes) -> None:
    with pytest.raises(OutdoorsError) as e:
        SseParser(limit=10).feed(sent)
    assert e.value.code == "decode"
    assert "longer than 10 characters" in e.value.message


@pytest.mark.parametrize("sent", [b"data:123456\n", b"id:1\ndata:123456", b":12345678901\n", b"event:78901\n"])
def test_a_line_may_be_as_long_as_the_limit(sent: bytes) -> None:
    """Whether it comes at once or in pieces, and whatever came before."""
    for size in (1, 2, 3, 7, 99):
        parser = SseParser(limit=10)
        fits = b"id:1\ndata:12345\n\nid:1\ndata:12345\n\n"
        pieces = [fits[i : i + size] for i in range(0, len(fits), size)]
        assert [(e.id, e.data) for piece in pieces for e in parser.feed(piece)] == [("1", "12345")] * 2
        with pytest.raises(OutdoorsError, match="a line of the stream is longer than 10 characters"):
            [parser.feed(sent[i : i + size]) for i in range(0, len(sent), size)]


def test_nothing_new() -> None:
    parser = SseParser()
    assert parser.feed(b"") == []
    assert parser.feed(b"data: x\r") == []
    assert parser.feed(b"") == []
    assert [e.data for e in parser.feed(b"\ndata: y\r\n\r\n")] == ["x\ny"]


def test_line_ends_of_several_kinds_in_pieces() -> None:
    parser = SseParser()
    pieces = [b"data: a\r", b"\n", b"\n", b"data: b\n", b"\r", b"\n", b"\n"]
    assert [[e.data for e in parser.feed(piece)] for piece in pieces] == [[], [], ["a"], [], ["b"], [], []]
