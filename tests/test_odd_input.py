"""What is odd, broken or at the edge: replies, addresses, headers, times, files."""

from __future__ import annotations

import asyncio
import gzip
import io
import json
import os
import threading
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest

from pdigger_outdoors_sdk import (
    EventMessage,
    OutdoorsClient,
    OutdoorsError,
    Replay,
    Visit,
    VisitReport,
    Yard,
    _save,
    read_recording,
    summarize,
)
from pdigger_outdoors_sdk._calls import read_metrics
from pdigger_outdoors_sdk._save import Writer
from pdigger_outdoors_sdk._sse import SseParser
from pdigger_outdoors_sdk.recording import Lines
from pdigger_outdoors_sdk.testing import FakeUnit, make_event, make_visit, use_fake
from pdigger_outdoors_sdk.times import iso, shifted, time_param
from tests.support import VISIT, YARD, Float64, client_of, yard_of, yard_unit


def failure(ask: Any) -> tuple[str, str | None]:
    """The code and the field of the error that this gives."""
    with pytest.raises(OutdoorsError) as e:
        ask()
    return e.value.code, e.value.field


# ---- metrics ---------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("line", "read"),
    [
        (r'x{path="C:\\new"} 1', ("x", {"path": r"C:\new"}, 1.0)),
        (r'x{path="a\nb\"c\t"} 1', ("x", {"path": 'a\nb"c\\t'}, 1.0)),
        ('x{a="} 1"} 2', ("x", {"a": "} 1"}, 2.0)),
        ('x{a="\u2028", b="2",}\t1.5e3\r', ("x", {"a": "\u2028", "b": "2"}, 1500.0)),
        ("x{} .5", ("x", {}, 0.5)),
        ("x -Inf", ("x", {}, float("-inf"))),
        ("x 1 1700000000", None),
        ("not a metric 5", None),
        ("x 1_0", None),
        ("x 0x10", None),
        ("x \u0661", None),
        ('x{a="1"}1', None),
        ('x{1a="1"} 1', None),
        ("# HELP x y", None),
    ],
)
def test_metrics(line: str, read: tuple[str, dict[str, str], float] | None) -> None:
    items = [(m.name, m.labels, m.value) for m in read_metrics(line).items]
    assert items == ([] if read is None else [read])


# ---- times -----------------------------------------------------------------------------------------------------------
def test_numbers_that_are_no_time() -> None:
    for value in (10**400, 10**5000, -1e11, -7e10, 1.1e11, float("nan"), True):
        assert failure(lambda v=value: time_param(v, "since")) == ("invalid_param", "since")


def test_dates_that_are_out_of_the_calendar_in_utc() -> None:
    west, east = timezone(timedelta(hours=-5)), timezone(timedelta(hours=5))
    for t in (datetime.max.replace(tzinfo=west), datetime.min.replace(tzinfo=east)):
        assert failure(lambda t=t: time_param(t, "until")) == ("invalid_param", "until")
    assert time_param(datetime(1, 1, 1, 5, tzinfo=east), "until") == "0001-01-01T00:00:00.000Z"


def test_times_stay_within_the_calendar() -> None:
    t = datetime(2026, 12, 3, tzinfo=timezone.utc)
    assert iso(shifted(t, -1500)) == "2026-12-02T23:59:58.500Z"
    assert iso(shifted(t, 10**15)) == "9999-12-31T23:59:59.999Z"
    assert iso(shifted(t, -(10**15))) == "0001-01-01T00:00:00.000Z"


@pytest.mark.parametrize(
    "asked",
    [
        {"last": 2},
        {"last": timedelta(hours=2)},
        {"last": ""},
        {"day": 20261106},
        {"day": ""},
        {"limit": "5"},
        {"limit": 2.5},
        {"limit": -1},
        {"limit": True},
    ],
)
def test_arguments_of_another_type_are_refused_by_name(asked: dict[str, Any]) -> None:
    fake = yard_unit()
    for source in (yard_of(fake), Replay.open(YARD)):
        assert failure(lambda s=source: s.visits(**asked)) == ("invalid_param", *asked)
    assert fake.requests == []


def test_a_float_of_another_class_is_sent_as_its_number() -> None:
    """numpy's float64 writes itself `np.float64(2.5)`: the unit is sent, and a recording reads, the number."""
    fake = yard_unit()
    for source in (yard_of(fake), Replay.open(YARD)):
        assert source.visits(min_s=Float64(2.5)).to_dict() == source.visits(min_s=2.5).to_dict()
    assert {r.params["min_s"] for r in fake.requests if r.operation == "listVisits"} == {"2.5"}


@pytest.mark.parametrize(
    ("min_s", "ids"), [(None, "abc"), (0, "abc"), (0.001, "ac"), (59.999, "ac"), (60, "a"), (60.001, "")]
)
def test_stays_of_at_least_that_length(min_s: float | None, ids: str) -> None:
    visits = [make_visit("a", duration_s=60.0), make_visit("b", end=None), make_visit("c", duration_s=59.999)]
    fake = FakeUnit()
    for v in visits:
        fake.add_visit(v)
    for source in (Replay.of_lines(lines_of(*visits)), yard_of(fake)):
        assert "".join(r.id for r in source.visits(min_s=min_s)) == ids


def test_counts_of_a_place_without_data() -> None:
    """With both ends given the answer is nothing; with an open end there is none."""
    header = {"schema": "om3-record-1", "places": [{"id": "a"}, {"id": "b"}]}
    lines = [json.dumps(header), *lines_of(make_visit(place="a"))[1:]]
    for source in (Replay.of_lines(lines), yard_of(FakeUnit(lines))):
        counts = source.counts("b", day="2026-12-03", bucket="day")
        assert counts.describe() == "b, vehicles, 2026-12-03 00:00:00Z to 2026-12-04 00:00:00Z: 0 came, 0 left"
        for open_end in ({}, {"since": "2026-12-03"}, {"until": "2026-12-03"}):
            assert failure(lambda s=source, a=open_end: s.counts("b", **a))[0] == "no_data"


def test_an_empty_bucket_is_none() -> None:
    for source in (yard_of(yard_unit()), Replay.open(YARD)):
        assert failure(lambda s=source: s.counts(bucket="")) == ("invalid_param", "bucket")


def lines_of(*visits: dict[str, Any]) -> list[str]:
    rows = [{"id": n, "kind": "visit", "data": {"change": v["state"], "visit": v}} for n, v in enumerate(visits, 1)]
    return [json.dumps(row) for row in ({"schema": "om3-record-1"}, *rows)]


def test_a_stay_that_is_too_long_to_be_true() -> None:
    open_visit = {**make_visit(end=None), "duration_s": 1e12}
    replay = Replay.of_lines(lines_of(open_visit))
    assert replay.describe().endswith("2026-12-03 05:31:20Z to 9999-12-31 23:59:59Z")
    fake = FakeUnit()
    news = iter((open_visit, make_visit(rev=2)))
    fake.on_idle = lambda: fake.publish("visit", {"visit": next(news)})
    assert next(yard_of(fake).follow()).id == "weighbridge-V000001"


def test_a_recording_that_ends_with_the_calendar() -> None:
    replay = Replay.of_lines(lines_of(make_visit(start="9999-12-31T23:59:50Z", end="9999-12-31T23:59:59.999Z")))
    assert replay.now().vehicles == 1


# ---- addresses, headers, places --------------------------------------------------------------------------------------
@pytest.mark.parametrize("address", ["http://unit?", "http://unit#", "http://unit/x?", "http://unit/#"])
def test_addresses_with_a_question_or_a_hash(address: str) -> None:
    assert failure(lambda: Yard(address)) == ("invalid_param", "url")


def test_every_header_is_sent_once() -> None:
    sent: list[httpx.Headers] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request.headers)
        return httpx.Response(200, json={})

    headers = {"user-agent": "mine", "accept": "text/html", "authorization": "Basic x", "X-Site": "north"}
    Yard("http://x", transport=httpx.MockTransport(answer), headers=headers, token="secret").about()
    Yard("http://x", transport=httpx.MockTransport(answer), headers=headers).about()
    for seen, authorization in zip(sent, ("Bearer secret", "Basic x"), strict=True):
        assert seen.get_list("user-agent") == ["mine"]
        assert seen.get_list("accept") == ["application/json"]
        assert seen.get_list("authorization") == [authorization]
        assert seen.get_list("x-site") == ["north"]


@pytest.mark.parametrize("value", ["secret\n", "sec\r\nX-Other: 1", "\u0441ecret", "secret\x7f", "secret\0"])
def test_a_secret_that_no_header_takes_is_refused_and_not_shown(value: str) -> None:
    for given, field in (({"token": value}, "token"), ({"headers": {"X-Key": value}}, "headers")):
        with pytest.raises(OutdoorsError) as e:
            Yard("http://x", **given)
        assert (e.value.code, e.value.field) == ("invalid_param", field)
        assert "ecret" not in str(e.value)
    Yard("http://x", token="two\twords and a tab")


def test_blanks_at_the_ends_of_a_secret_are_not_sent() -> None:
    """They would make the request fail in the HTTP library, whose words quote the header's value."""
    sent: list[httpx.Headers] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request.headers)
        return httpx.Response(200, json={"items": []})

    for token in ("secret ", "secret\t", " secret", " \t "):
        yard = Yard("http://x", token=token, headers={"X-Key": " secret\t"}, transport=httpx.MockTransport(answer))
        yard.places()
        assert sent[-1].get_list("x-key") == ["secret"]
        assert sent[-1].get_list("authorization") == (["Bearer secret"] if token.strip() else [])  # (blanks: no token)


def test_an_empty_place_is_not_all_places() -> None:
    fake = FakeUnit()
    fake.close_visit(make_visit())
    for yard in (yard_of(fake), yard_of(fake).place("weighbridge")):
        for ask in (yard.visits, yard.events, yard.counts):
            assert failure(lambda ask=ask: ask(place="")) == ("invalid_param", "place")
    replay = Replay.of_lines(lines_of(make_visit()))
    assert failure(lambda: replay.visits(place="")) == ("invalid_param", "place")  # (as the unit says)


def test_only_the_path_of_the_api_is_answered() -> None:
    fake = FakeUnit()
    for path in ("places", "api/v4/places", "api/v34/places", "api/places", "", "api/v3places"):
        assert httpx.Client(transport=fake).get(f"http://fake/{path}").status_code == 404
    for path in ("api/v3", "api/v3/", "api/v3/places"):
        assert httpx.Client(transport=fake).get(f"http://fake/{path}").status_code == 200


# ---- replies that are not what the API documents ---------------------------------------------------------------------
def page(status: int = 200, kind: str | None = "text/html", text: str = "<html>sign in</html>") -> httpx.Response:
    headers = {} if kind is None else {"Content-Type": kind}
    return httpx.Response(status, headers={**headers, "Location": "http://elsewhere/"}, content=text.encode())


@pytest.mark.parametrize("reply", [page(), page(302), page(204, None, ""), page(304, None, "")])
def test_a_sign_in_page_instead_of_the_unit(reply: httpx.Response, tmp_path: Path) -> None:
    yard = Yard("http://x", transport=httpx.MockTransport(lambda r: reply))
    asks: list[Callable[[], Any]] = [
        yard.about,
        yard.visits,
        lambda: yard.picture("cam-a"),
        lambda: yard.picture(visit=VISIT),
        lambda: next(yard.follow(since="-1h")),
        lambda: next(yard.follow()),
        lambda: yard.save(tmp_path / "x.ndjson"),
    ]
    for ask in asks:
        assert failure(ask) == ("decode", None)
    assert list(tmp_path.iterdir()) == []


async def test_a_sign_in_page_for_the_client() -> None:
    transport = httpx.MockTransport(lambda r: page())
    async with OutdoorsClient("http://x", transport=transport) as unit:
        for stream in (unit.live(), unit.follow(), unit.streams.frames("cam-a"), unit.export(), unit.api.live()):
            with pytest.raises(OutdoorsError) as e:
                await stream.take(1)
            assert (e.value.code, e.value.status) == ("decode", 200)
            assert e.value.message.endswith("is expected, not text/html")
        with pytest.raises(OutdoorsError) as e:
            await unit.api.get_metrics()
        assert e.value.code == "decode"


def test_a_sign_in_page_after_a_break_ends_a_stream() -> None:
    fake = FakeUnit()
    fake.close_visit(make_visit())
    fake.bye_after(2)
    follow = yard_of(fake).follow(since="-1h")
    assert next(follow).id == "weighbridge-V000001"
    fake.reply("live", page(302))
    assert failure(lambda: next(follow)) == ("decode", None)


def test_types_with_more_to_say() -> None:
    reply = httpx.Response(200, headers={"Content-Type": "Image/JPEG; q=1"}, content=b"x")
    assert Yard("http://x", transport=httpx.MockTransport(lambda r: reply)).picture("cam-a").jpeg == b"x"
    odd = httpx.Response(203, headers={"Content-Type": "text/plain"}, content=b'{"items": []}')
    assert Yard("http://x", transport=httpx.MockTransport(lambda r: odd)).places() == []


@pytest.mark.parametrize(
    ("status", "content", "code", "message"),
    [
        (404, b'{"error": {"code": "x", "a": NaN}}', "not_found", '{"error": {"code": "x", "a": NaN}}'),
        (600, b"", "decode", "HTTP 600"),
        (599, b"", "internal", "HTTP 599"),
    ],
)
def test_error_replies(status: int, content: bytes, code: str, message: str) -> None:
    error = OutdoorsError.from_reply(status, content)
    assert (error.code, error.message) == (code, message)


# ---- time limits and waits -------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("given", "ask", "stream"),
    [
        ({}, (5.0, 10.0), (5.0, 15.0)),
        ({"timeout": 4, "stream_timeout": 3.5}, (4, 4), (3.5, 3.5)),
        ({"timeout": 60, "stream_timeout": 5.5}, (5.0, 60), (5.0, 5.5)),
    ],
)
def test_time_limits(given: dict[str, Any], ask: tuple[float, float], stream: tuple[float, float]) -> None:
    """To connect, and to read: of a request, of a live stream."""
    got = {}
    fake = yard_unit()

    def note(sent: httpx.Request) -> httpx.Response:
        got[sent.url.path.rpartition("/")[2]] = sent.extensions["timeout"]
        return fake.handle_request(sent)

    yard = Yard("http://fake", transport=httpx.MockTransport(note), **given)
    yard.about()
    next(iter(yard.watch("weighbridge")))
    assert [(got[p]["connect"], got[p]["read"]) for p in ("", "live")] == [ask, stream]


def test_the_waits_are_the_same_every_time() -> None:
    def waits(**given: int) -> list[float]:
        fake = FakeUnit()
        fake.fail("getRoot", 503, times=3)
        with use_fake(fake, **given):
            Yard().about()
        return fake.time.slept

    assert waits() == waits(seed=0)
    assert len({tuple(waits(seed=n)) for n in (0, 0, 1, 1, 2)}) == 3


# ---- event streams and long lines ------------------------------------------------------------------------------------
def test_the_data_of_an_event_may_be_as_long_as_the_limit() -> None:
    assert [e.data for e in SseParser(limit=10).feed(b"data:1234\ndata:56789\n\n")] == ["1234\n56789"]
    assert [e.data for e in SseParser(limit=10).feed(b"data:1234\ndata\ndata:5678\n\n")] == ["1234\n\n5678"]
    with pytest.raises(OutdoorsError):
        SseParser(limit=10).feed(b"data:1234\ndata:567890\n")
    parser = SseParser(limit=10)
    assert len(parser.feed(b"data:1234\ndata:56789\n\ndata:1234\ndata:56789\n\n")) == 2


def test_lines_in_pieces() -> None:
    lines = Lines()
    assert [lines.feed(p) for p in (b"", b"a", b"b", b"c\nd\n\ne", b"f\xd0", b"\xb6\n", b"g")] == [
        *([], [], [], ["abc", "d", ""], []),
        *(["ef\u0436"], []),
    ]
    assert lines.end() == "g"
    assert Lines().end() == ""


def test_lines_of_at_most_so_many_bytes() -> None:
    lines = Lines(4, "exportLog")
    assert lines.feed(b"abcd\nab") == ["abcd"]
    assert lines.feed(b"cd\nab") == ["abcd"]
    for more, fed in ((b"cde", lines), (b"abcde\n", Lines(4, "exportLog"))):
        with pytest.raises(OutdoorsError) as e:
            fed.feed(more)
        assert (e.value.code, e.value.message) == ("decode", "exportLog: a line is longer than 4 bytes")


def test_a_long_line_is_put_together_once(tmp_path: Path) -> None:
    """The work grows with the line, not with its square: every piece is copied once, when the line is whole."""
    path = tmp_path / "x.ndjson"
    size = 24 << 20
    path.write_bytes(b'{"schema":"om3-record-1","notes":"' + b"x" * size + b'"}\n')
    header = read_recording(path).header
    assert header is not None
    assert len(header.notes or "") == size


# ---- recordings ------------------------------------------------------------------------------------------------------
def test_lines_in_memory_read_like_a_file(tmp_path: Path) -> None:
    text = "\n\ufeff" + "\n \n".join(lines_of(make_visit())) + "\r\n\n"
    path = tmp_path / "x.ndjson"
    path.write_text(text, "utf-8", newline="")
    there, here = read_recording(path), read_recording(text.split("\n"))
    assert there.header is not None
    assert here.header == there.header
    assert (here.messages, here.skipped) == (there.messages, 0)


def test_half_of_a_surrogate_pair_in_lines_in_memory() -> None:
    replay = Replay.of_lines(['{"schema":"om3-record-1","notes":"a\ud800b"}'])
    assert replay.header is not None
    assert replay.header.notes == "a\ufffdb"


def test_names_are_made_once_for_a_recording() -> None:
    header = json.loads(YARD.read_text("utf-8").partition("\n")[0])
    event = {"kind": "event", "data": {"time": "2026-12-03T05:00:00Z", "kind": "stopped"}}
    recording = read_recording([json.dumps(row) for row in (header, event, event, event)])
    names = [m.event.names for m in recording.messages if isinstance(m, EventMessage)]
    assert len(names) == 3
    assert names[0].zone("weighbridge", "scale") == "Scale"
    assert all(n is names[0] for n in names)


def test_a_replay_checks_what_it_is_asked_at_once() -> None:
    replay = Replay.open(YARD)
    assert failure(lambda: replay.follow(kind="boat")) == ("invalid_param", "kind")
    assert failure(lambda: replay.watch("weighbridge", kind="boat")) == ("invalid_param", "kind")
    assert failure(lambda: replay.watch()) == ("which_place", "place")


def test_messages_give_copies() -> None:
    replay = Replay.open(YARD)
    row = replay.messages[0].to_dict()
    row["data"].clear()
    assert replay.messages[0].data


# ---- files -----------------------------------------------------------------------------------------------------------
def test_an_export_without_any_line_is_still_a_recording(tmp_path: Path) -> None:
    fake = FakeUnit()
    for name, kinds in (("x.ndjson", None), ("y.ndjson", "stream")):
        fake.reply("exportLog", httpx.Response(200, headers={"Content-Type": "application/x-ndjson"}, content=b""))
        saved = yard_of(fake).save(tmp_path / name, kinds=kinds)
        assert saved.messages == 0
        replay = Replay.open(tmp_path / name)
        assert [p.id for p in replay.places()] == ["weighbridge"]
        assert len((tmp_path / name).read_text().splitlines()) == 1


class OnFullDisk(io.FileIO):
    """A file on a disk that takes so many bytes."""

    room = 0

    def write(self, data: Any, /) -> int:
        self.room -= len(data)
        if self.room < 0:
            raise OSError(28, "No space left on device")
        return super().write(data)


@pytest.mark.parametrize("name", ["x.ndjson", "x.ndjson.gz"])
@pytest.mark.parametrize("room", [0, 1000])
def test_a_full_disk_leaves_nothing_behind(
    name: str, room: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(OnFullDisk, "room", room)
    monkeypatch.setattr(_save, "open", lambda path, mode: io.BufferedWriter(OnFullDisk(path, mode)), raising=False)
    with pytest.raises(OSError, match="No space left"):
        yard_of(yard_unit()).save(tmp_path / name)
    assert list(tmp_path.iterdir()) == []


def test_a_gzip_file_that_cannot_be_begun(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A gzip file writes its head when it is made: when that fails, the file is closed and nothing is left behind."""
    opened: list[Any] = []

    def kept(path: str, mode: str) -> Any:
        opened.append(io.BufferedWriter(io.FileIO(path, mode)))
        return opened[-1]

    def no_room(*args: Any, **kwargs: Any) -> gzip.GzipFile:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(_save, "open", kept, raising=False)
    monkeypatch.setattr(gzip, "GzipFile", no_room)
    with pytest.raises(OSError, match="No space left"):
        yard_of(yard_unit()).save(tmp_path / "x.ndjson.gz")
    assert list(tmp_path.iterdir()) == []
    assert [f.closed for f in opened] == [True]


@pytest.mark.parametrize("name", ["folder", "folder.gz"])
async def test_a_folder_cannot_be_written_to(name: str, tmp_path: Path) -> None:
    (tmp_path / name).mkdir()
    with pytest.raises(OSError, match=name):
        yard_of(yard_unit()).save(tmp_path / name)
    async with client_of(yard_unit()) as unit:
        with pytest.raises(OSError, match=name):
            await unit.save(tmp_path / name)
    assert os.listdir(tmp_path) == [name]


def test_the_end_of_a_file_that_cannot_be_written(tmp_path: Path) -> None:
    writer = Writer(tmp_path / "x.ndjson.gz")
    writer.write({"kind": "visit"})
    raw: Any = writer._raw
    os.close(raw.fileno())
    with pytest.raises(OSError, match="Bad file descriptor"):
        writer.finish()
    assert list(tmp_path.iterdir()) == []


async def test_no_message_is_wanted(tmp_path: Path) -> None:
    async with client_of(yard_unit()) as unit:
        saved = await unit.record(tmp_path / "x.ndjson", messages=0)
    assert saved.messages == 0
    assert Replay.open(tmp_path / "x.ndjson").header is not None


# ---- waiting ---------------------------------------------------------------------------------------------------------
def out_of_time(message: Any) -> bool:
    raise TimeoutError("the caller's own")


@pytest.mark.parametrize("timeout", [None, 5.0])
async def test_an_error_of_the_caller_is_passed_on(timeout: float | None) -> None:
    async with client_of(yard_unit()) as unit:
        with pytest.raises(TimeoutError, match="the caller's own"):
            await unit.wait_for(out_of_time, since="2026-12-01", timeout=timeout)


async def test_a_disk_that_does_not_answer_is_no_end_of_a_recording(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def flush(writer: Writer) -> None:
        if writer._kinds:
            raise TimeoutError(110, "Connection timed out")

    monkeypatch.setattr(Writer, "flush", flush)
    async with client_of(yard_unit()) as unit:
        with pytest.raises(TimeoutError, match="Connection timed out"):
            await unit.record(tmp_path / "x.ndjson", seconds=5, since="2026-12-01")


@pytest.mark.parametrize(("seconds", "words"), [(0, "0"), (0.01, "0.01"), (-1.0, "-1"), (Float64(0.01), "0.01")])
async def test_waits_are_written_as_short_as_possible(seconds: float, words: str) -> None:
    fake = FakeUnit()
    fake.on_idle = lambda: fake.publish("event", make_event("stopped"))
    async with client_of(fake) as unit:
        with pytest.raises(OutdoorsError) as e:
            await unit.wait_for("left", timeout=seconds)
    assert e.value.message == f"waited {words} s for a 'left' event"


def test_long_waits_are_written_in_full(monkeypatch: pytest.MonkeyPatch) -> None:
    async def over(work: Any, seconds: float) -> None:
        work.close()
        raise asyncio.TimeoutError

    async def wait(seconds: float) -> str:
        async with client_of(FakeUnit()) as unit:
            with pytest.raises(OutdoorsError) as e:
                await unit.wait_for("left", timeout=seconds)
            return e.value.message

    monkeypatch.setattr(asyncio, "wait_for", over)
    assert asyncio.run(wait(2_592_000)) == "waited 2592000 s for a 'left' event"
    assert asyncio.run(wait(1234567.0)) == "waited 1234567 s for a 'left' event"
    assert asyncio.run(wait(0.1234567)) == "waited 0.1234567 s for a 'left' event"


# ---- sums ------------------------------------------------------------------------------------------------------------
def test_sums_are_made_in_one_way() -> None:
    """Python's own `sum` gives 61.05 here since 3.12; adding one after the other gives 61.049 in every language."""
    stops = [{"start": "2026-12-03T05:32:00Z", "duration_s": s} for s in (7.781, 28.4343, 10.5093, 14.3249)]
    report = VisitReport(Visit.read(make_visit(stops=stops)))
    assert report.stopped_s == summarize([report]).stopped_s == 61.049
    stays = [Visit.read(make_visit(f"v{n}", duration_s=s)) for n, s in enumerate((7.781, 28.4343, 10.5093, 14.3249))]
    assert summarize(VisitReport(v) for v in stays).mean_s == round(61.0495 / 4, 3)


# ---- tests of programs -----------------------------------------------------------------------------------------------
def test_threads_use_the_fake_too() -> None:
    fake, other, seen = FakeUnit(), FakeUnit(), []
    fake.close_visit(make_visit())

    def work() -> None:
        seen.append(len(Yard().visits()))

    def in_a_thread() -> None:
        thread = threading.Thread(target=work)
        thread.start()
        thread.join()

    with use_fake(other):
        with use_fake(fake):
            work()
            in_a_thread()
        in_a_thread()
    assert seen == [1, 1, 0]
    assert Yard()._link.settings.transport is None
