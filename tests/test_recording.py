"""Reading recordings from files, addresses and lines."""

from __future__ import annotations

import gzip
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from pdigger_outdoors_sdk import OutdoorsError, RecordingHeader, Replay, read_recording
from pdigger_outdoors_sdk.recording import line_message, read_lines, shown
from pdigger_outdoors_sdk.times import parse_time
from tests.support import FIXTURES, YARD


def test_a_file_an_address_and_lines_give_the_same() -> None:
    data = YARD.read_bytes()
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        if request.url.path == "/moved":
            return httpx.Response(302, headers={"Location": "/yard.ndjson.gz"})
        return httpx.Response(200, content=gzip.compress(data))

    transport = httpx.MockTransport(answer)
    here = read_recording(YARD)
    there = read_recording("http://files/moved", transport)
    lines = read_recording(data.decode().splitlines())
    assert asked == ["http://files/moved", "http://files/yard.ndjson.gz"]
    assert here.messages == there.messages == lines.messages
    assert len(here.messages) == 72
    assert Replay.open("http://files/x", transport=transport).source == "http://files/x"


def test_an_address_that_does_not_answer() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    with pytest.raises(OutdoorsError) as e:
        read_recording("http://files/x", httpx.MockTransport(refuse))
    assert e.value.code == "transport"
    assert e.value.message == "http://files/x: ConnectError: connection refused"


def test_a_library_that_names_a_signed_address_does_not_give_it_away() -> None:
    """The library's words name the address whole: they are cut as the recording's name is, and the error does not keep
    the library's own error as its cause (a traceback would print it)."""

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {request.url}")

    def elsewhere(request: httpx.Request) -> httpx.Response:
        if request.url.host == "files":
            return httpx.Response(302, headers={"Location": "https://other/y?sig=hidden2"})
        raise httpx.ConnectError(f"cannot reach {request.url}")

    for transport, said in (
        (refuse, "https://files/x.ndjson.gz: ConnectError: cannot reach https://files/x.ndjson.gz"),
        (elsewhere, "https://files/x.ndjson.gz: ConnectError: cannot reach https://other/y"),
    ):
        with pytest.raises(OutdoorsError) as e:
            read_recording("https://files/x.ndjson.gz?key=hidden", httpx.MockTransport(transport))
        assert (e.value.code, e.value.message) == ("transport", said)
        error: BaseException | None = e.value
        while error is not None:  # what a traceback prints of the error and of what it was caused by
            assert "hidden" not in str(error)
            error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)


def test_an_address_where_nothing_listens() -> None:
    with pytest.raises(OutdoorsError) as e:
        read_recording("http://127.0.0.1:9/x")
    assert e.value.code == "transport"


@pytest.mark.parametrize(("status", "code"), [(400, "invalid_param"), (404, "not_found")])
def test_an_address_with_nothing_there(status: int, code: str) -> None:
    with pytest.raises(OutdoorsError) as e:
        read_recording("http://files/x", httpx.MockTransport(lambda r: httpx.Response(status, text="nothing")))
    assert (e.value.code, e.value.status, e.value.message) == (code, status, "nothing")


@pytest.mark.parametrize(("status", "code", "retryable"), [(503, "not_ready", True), (404, "not_found", False)])
def test_interrupted_error_reply_keeps_its_status(status: int, code: str, retryable: bool) -> None:
    class Interrupted(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            yield b'{"error":'
            raise httpx.ReadError("lost connection")

    response = httpx.Response(status, headers={"Retry-After": "7"}, stream=Interrupted())
    with pytest.raises(OutdoorsError) as e:
        read_recording("https://files/x", httpx.MockTransport(lambda r: response))
    assert (e.value.code, e.value.status, e.value.retry_ms, e.value.is_retryable) == (code, status, 7000, retryable)
    assert (e.value.message, e.value.body) == (f"HTTP {status}", None)


def test_how_an_address_is_asked() -> None:
    asked: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return httpx.Response(200, content=YARD.read_bytes())

    read_recording("http://files/x", httpx.MockTransport(answer))
    (request,) = asked
    assert request.headers["User-Agent"].startswith("pdigger-outdoors-sdk-python/")
    limits = request.extensions["timeout"]
    assert (limits["connect"], limits["read"]) == (5.0, 30.0)


def test_a_file_that_is_not_there() -> None:
    with pytest.raises(FileNotFoundError):
        read_recording(FIXTURES / "recordings" / "nothing.ndjson")


def test_lines_without_the_blank_ones(tmp_path: Path) -> None:
    path = tmp_path / "x.ndjson"
    path.write_bytes(b"\n{}\r\n  \n5")
    assert list(read_lines(path)) == ["{}", "5"]
    path.write_bytes(b"\x1f")
    assert list(read_lines(path)) == ["\x1f"]


def test_many_small_gzip_pieces() -> None:
    data = gzip.compress(YARD.read_bytes())

    class Trickle(httpx.SyncByteStream):
        def __iter__(self) -> object:  # type: ignore[override]
            return (data[i : i + 1] for i in range(len(data)))

    transport = httpx.MockTransport(lambda r: httpx.Response(200, stream=Trickle()))
    assert len(read_recording("https://files/x", transport).messages) == 72


def test_gzip_data_with_a_fault() -> None:
    data = bytearray(gzip.compress(YARD.read_bytes()))
    data[len(data) // 2 :] = b"\xff" * 2000
    with pytest.raises(OutdoorsError) as e:
        read_recording("http://files/x", httpx.MockTransport(lambda r: httpx.Response(200, content=bytes(data))))
    assert (e.value.code, e.value.message) == ("decode", "http://files/x: bad gzip data")


def test_a_message_hides_the_secrets_of_an_address() -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(200, content=b"\x1f\x8bno gzip data"))
    with pytest.raises(OutdoorsError) as e:
        read_recording("https://files/x.ndjson.gz?key=hidden#hidden", transport)
    assert e.value.message == "https://files/x.ndjson.gz: bad gzip data"
    with pytest.raises(OutdoorsError) as e:
        read_recording("https://me:hidden@files/x.ndjson.gz", transport)
    assert str(e.value) == "invalid_param: no user or password in a recording's address (field url)"
    with pytest.raises(OutdoorsError) as e:
        read_recording("https://me:hid/den@files/x.ndjson.gz", transport)
    assert str(e.value) == "invalid_param: not an address: 'https://files/x.ndjson.gz' (field url)"


def test_a_replay_names_its_address_without_secrets() -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(200, content=YARD.read_bytes()))
    for address, name in (
        ("https://files/x.ndjson?sig=hidden#frag", "https://files/x.ndjson"),
        ("HTTPS://files/x.ndjson#hidden", "HTTPS://files/x.ndjson"),
    ):
        assert Replay.open(address, transport=transport).source == name


@pytest.mark.parametrize(
    ("target", "fault"),
    [
        ("https://me:hidden@other/y", "no user or password in a recording's address"),
        ("ftp://other/y?sig=hidden", "not an address: 'ftp://other/y'"),
    ],
)
def test_a_redirect_is_followed_only_to_an_address(target: str, fault: str) -> None:
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(302, headers={"Location": target})

    with pytest.raises(OutdoorsError) as e:
        read_recording("https://files/x?sig=hidden", httpx.MockTransport(answer))
    assert (e.value.code, e.value.message) == ("transport", f"https://files/x: a redirect is not followed: {fault}")
    assert asked == ["https://files/x?sig=hidden"]


def test_only_the_head_of_an_error_reply_is_read() -> None:
    read: list[int] = []

    class Long(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            for _ in range(64):
                read.append(1 << 16)
                yield b"x" * (1 << 16)

    with pytest.raises(OutdoorsError) as e:
        read_recording("http://files/x", httpx.MockTransport(lambda r: httpx.Response(500, stream=Long())))
    assert (e.value.code, e.value.message) == ("internal", "x" * 200)
    assert sum(read) == 1 << 20


def test_a_reply_that_cannot_be_unpacked() -> None:
    reply = httpx.Response(200, headers={"Content-Encoding": "gzip"}, stream=httpx.ByteStream(b"no gzip data"))
    with pytest.raises(OutdoorsError) as e:
        read_recording("https://files/x?sig=hidden", httpx.MockTransport(lambda r: reply))
    assert e.value.code == "decode"
    assert e.value.message.startswith("https://files/x: DecodingError: ")
    assert e.value.__cause__ is None


def test_an_address_the_library_cannot_read() -> None:
    with pytest.raises(OutdoorsError) as e:
        read_recording("https://[1:2:3]/x?sig=hidden", httpx.MockTransport(lambda r: httpx.Response(200)))
    assert str(e.value) == "invalid_param: not an address: 'https://[1:2:3]/x' (field url)"


def test_a_schema_in_a_few_words() -> None:
    assert [shown(v) for v in ("om3", 'ü"', None, True, False, 2, 2.5, [1], {"a": 1})] == [
        '"om3"',
        '"ü\\""',
        "null",
        "true",
        "false",
        "a number",
        "a number",
        "an array",
        "an object",
    ]


def test_every_field_of_a_header() -> None:
    times = ["2026-12-03T07:00:00.000Z", "2026-12-03T05:00:00.000Z", "2026-12-03T06:00:00.000Z"]
    sent: dict[str, Any] = {
        "schema": "om3-record-1",
        "unit": {"id": "u", "name": "Unit"},
        "boot": "b",
        **dict(zip(("time", "from", "to"), times, strict=True)),
        "place": "p",
        "kinds": ["visit", "event"],
        "places": [{"id": "p"}],
        "streams": [{"id": "s"}],
        "alignments": [{"place": "p", "state": "single"}],
        "recorded_from": "the live stream",
        "notes": "a test",
    }
    h = RecordingHeader.read(sent)
    assert h.to_dict() == sent
    assert (h.schema, h.unit_id, h.unit_name, h.boot, h.place) == ("om3-record-1", "u", "Unit", "b", "p")
    assert [h.time, h.start, h.end] == [parse_time(t) for t in times]
    assert (h.kinds, h.recorded_from, h.notes) == (("visit", "event"), "the live stream", "a test")
    assert ([p.id for p in h.places], [s.id for s in h.streams]) == (["p"], ["s"])
    assert [(a.place, a.state) for a in h.alignments] == [("p", "single")]
    assert RecordingHeader.read({"schema": "another"}).schema == "another"


def test_lines_that_are_no_message() -> None:
    assert line_message([]) is None
    assert line_message({"kind": 5}) is None
    message = line_message({"kind": "odd", "data": {}, "time": "soon", "id": "x"})
    assert message is not None
    assert (message.kind, message.id, message.time) == ("odd", None, None)


def test_a_recording_without_a_header_has_no_names() -> None:
    recording = read_recording(FIXTURES / "recordings" / "no-header.ndjson.gz")
    assert recording.header is None
    assert not recording.names.zones
    assert read_recording(YARD).names.zone("weighbridge", "scale") == "Scale"
