"""Saving history and recording live messages to files that Replay reads."""

from __future__ import annotations

import asyncio
import gzip
import json
import os
import zlib
from pathlib import Path
from typing import Any

import httpx
import pytest

from pdigger_outdoors_sdk import OutdoorsError, Replay, Yard
from pdigger_outdoors_sdk._save import Writer
from pdigger_outdoors_sdk.testing import FakeUnit, make_event, make_visit
from pdigger_outdoors_sdk.times import parse_time
from tests.support import VISIT, YARD, client_of, yard_of, yard_unit


def lines(path: Path) -> list[dict[str, Any]]:
    data = path.read_bytes()
    text = gzip.decompress(data) if path.suffix == ".gz" else data
    return [json.loads(line) for line in text.splitlines()]


def test_a_saved_unit_says_the_same(tmp_path: Path) -> None:
    yard = yard_of(yard_unit())
    saved = yard.save(tmp_path / "all.ndjson")
    assert saved.describe() == (
        f"saved 67 messages to {tmp_path / 'all.ndjson'} (visit 39, event 21, alignment 5, stream 2)"
    )
    assert saved.to_dict() == {"path": str(tmp_path / "all.ndjson"), "messages": saved.messages, "kinds": saved.kinds}
    replay = Replay.open(tmp_path / "all.ndjson")
    assert replay.visits(kind="all").to_dict() == yard.visits(kind="all").to_dict()
    assert replay.events().to_dict() == yard.events().to_dict()
    assert replay.places().to_dict() == yard.places().to_dict()
    assert replay.counts().describe() == yard.counts().describe()
    assert [p.name for p in tmp_path.iterdir()] == ["all.ndjson"]


def test_a_part_of_it(tmp_path: Path) -> None:
    yard = yard_of(yard_unit())
    path = tmp_path / "x.ndjson.gz"
    yard.stream("cam-a").save(path, since="2026-12-03T06:00:00Z", until="2026-12-03T07:00:00Z", kinds=["visit"])
    header, *rows = lines(path)
    assert (header["place"], header["kinds"]) == ("weighbridge", ["visit"])
    assert [p["id"] for p in header["places"]] == ["weighbridge"]
    assert [s["id"] for s in header["streams"]] == ["cam-a", "cam-b", "cam-c"]
    assert [a["place"] for a in header["alignments"]] == ["weighbridge"]
    assert {r["kind"] for r in rows} == {"visit"}
    replay = Replay.open(path)
    assert {v.place for v in replay.visits(kind="all")} == {"weighbridge"}
    again = yard.save(tmp_path / "y.ndjson", day="2026-10-27", kinds=["event"])
    assert again.messages == 0
    both = yard.save(tmp_path / "z.ndjson", day="2026-10-27", kinds="visit, event")
    assert both.kinds == {"visit": 8}


def test_what_is_not_in_the_log_is_added(tmp_path: Path) -> None:
    fake = FakeUnit()
    fake.add_visit(make_visit("weighbridge-V000001", type="car"))
    fake.add_visit(make_visit("weighbridge-V000002", end=None))
    fake.close_visit(make_visit("weighbridge-V000003"))
    fake.publish("event", make_event(id="e1"))
    fake.history.add([])
    fake.fail("getAlignment", 404, "no_data")
    path = tmp_path / "x.ndjson"
    yard_of(fake).save(path)
    header, *rows = lines(path)
    assert header["alignments"] == []
    assert [(r["id"], r["kind"], r["data"].get("change")) for r in rows] == [
        (1, "visit", "closed"),
        (2, "event", None),
        (None, "visit", "closed"),
        (None, "visit", "opened"),
    ]
    assert len(Replay.open(path).visits()) == 3


def test_what_went_on_after_that_time_is_saved_as_it_is_now(tmp_path: Path) -> None:
    def visit(n: int, rev: int, **more: Any) -> dict[str, Any]:
        return make_visit(f"weighbridge-V{n:06d}", rev=rev, **more)

    fake = FakeUnit()
    for n in (1, 2, 3, 4, 5):
        fake.publish("visit", {"change": "opened", "visit": visit(n, 1, end=None)})
    fake.close_visit(visit(4, 2))
    fake.add_visit(visit(1, 3))  # closed since
    fake.add_visit(visit(2, 2, state="merged", merged_into="weighbridge-V000001"))  # part of another since
    fake.add_visit(visit(3, 2, end=None, type="car"))  # still here, and now known to be a car
    path = tmp_path / "x.ndjson"
    yard = yard_of(fake)
    yard.save(path)
    added = [(r["data"]["change"], r["data"]["visit"]["id"][-1]) for r in lines(path)[1:] if r["id"] is None]
    assert added == [("closed", "1"), ("updated", "3"), ("merged", "2")]
    replay = Replay.open(path)
    assert [v.state for v in replay.visits()] == ["closed", "open", "closed", "open"]
    for state in (None, "open", "closed", "merged"):
        assert replay.visits(state=state).to_dict() == yard.visits(state=state).to_dict()
    assert sorted(r.id[-1] for r in replay.follow()) == ["1", "4"]


def test_a_visit_that_turns_out_to_have_ended_before_that_time(tmp_path: Path) -> None:
    fake = FakeUnit()
    open = make_visit(start="2026-12-03T05:00:00Z", end=None, duration_s=590)
    fake.publish("visit", {"change": "updated", "visit": open}, time=parse_time("2026-12-03T05:10:02Z"))
    fake.add_visit(make_visit(start="2026-12-03T05:00:00Z", end="2026-12-03T05:09:50Z", rev=2))
    fake.close_visit(make_visit("weighbridge-V000002", start="2026-12-03T05:20:00Z", end="2026-12-03T05:30:00Z"))
    yard, path, since = yard_of(fake), tmp_path / "x.ndjson", "2026-12-03T05:10:00Z"
    yard.save(path, since=since)
    replay = Replay.open(path)
    assert [v.id for v in yard.visits(since=since)] == ["weighbridge-V000002"]
    assert replay.visits(since=since).to_dict() == yard.visits(since=since).to_dict()
    assert replay.visits(state="open") == []


def test_events_without_an_id(tmp_path: Path) -> None:
    fake = FakeUnit()
    event = make_event()
    del event["id"]
    fake.publish("event", event)
    fake.publish("stream", {"id": "cam-a", "place": "weighbridge"})
    path = tmp_path / "x.ndjson"
    yard_of(fake).save(path)
    assert [r["kind"] for r in lines(path)[1:]] == ["event", "stream"]


def export(*rows: Any) -> httpx.Response:
    text = "".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in rows)
    return httpx.Response(200, content=text.encode())


def test_an_export_without_a_header(tmp_path: Path) -> None:
    fake = FakeUnit()
    visit = make_visit()
    fake.add_visit(visit)
    fake.publish("event", make_event(id="e1"))
    fake.reply(
        "exportLog",
        export(
            {"id": 1, "kind": "visit", "data": {"change": "closed", "visit": visit}},
            {"id": 2, "kind": "odd", "data": 5},
            {"id": 3, "kind": "visit", "data": {"visit": 5}},
        ),
    )
    path = tmp_path / "x.ndjson"
    saved = yard_of(fake).save(path)
    header, *rows = lines(path)
    assert header["schema"] == "om3-record-1"
    assert [r["kind"] for r in rows] == ["visit", "odd", "visit", "event"]
    assert saved.kinds == {"visit": 2, "odd": 1, "event": 1}


@pytest.mark.parametrize("row", ["no json", "[]"])
def test_an_export_that_is_none(tmp_path: Path, row: str) -> None:
    fake = FakeUnit()
    fake.reply("exportLog", export(row))
    with pytest.raises(OutdoorsError) as e:
        yard_of(fake).save(tmp_path / "x.ndjson")
    assert e.value.code == "decode"
    assert list(tmp_path.iterdir()) == []


async def test_saving_with_the_client(tmp_path: Path) -> None:
    fake = yard_unit()
    async with client_of(fake) as unit:
        saved = await unit.save(tmp_path / "x.ndjson", place="weighbridge", since="2026-12-03", until="now")
        assert saved.messages > 40
        assert len(Replay.open(saved.path).visits()) == 10
        fake.fail("exportLog", 500, "internal")
        with pytest.raises(OutdoorsError):
            await unit.save(tmp_path / "y.ndjson", kinds=["visit"])
    assert os.listdir(tmp_path) == ["x.ndjson"]


async def test_recording(tmp_path: Path) -> None:
    fake = FakeUnit(YARD, stored=5)
    async with client_of(fake) as unit:
        saved = await unit.record(tmp_path / "x.ndjson.gz", messages=40, since="2026-10-27")
        assert saved.messages == 40
        header, *rows = lines(tmp_path / "x.ndjson.gz")
        assert header["kinds"] == ["visit", "event", "alignment", "stream", "now"]
        assert header["recorded_from"].startswith("recorded from the live stream by pdigger-outdoors-sdk-python/")
        assert {r["kind"] for r in rows} == {"visit", "event", "alignment", "stream", "now"}
        assert all(r["time"] for r in rows)
        assert VISIT in {v.id for v in Replay.open(tmp_path / "x.ndjson.gz").visits()}
        saved = await unit.record(tmp_path / "y.ndjson", messages=1, place="weighbridge", stream="cam-a", kinds=["now"])
        assert saved.kinds == {"now": 1}
        assert len(list(Replay.open(tmp_path / "y.ndjson").watch("weighbridge"))) == 1
        with pytest.raises(OutdoorsError) as e:
            list(Replay.open(tmp_path / "y.ndjson").follow())
        assert (e.value.code, e.value.message) == (
            "no_data",
            "the recording holds no visits: it was saved without them",
        )
    async with client_of(FakeUnit(tmp_path / "y.ndjson")) as unit:
        assert (await unit.api.get_metrics()).items[0].value == 0


@pytest.mark.parametrize("name", ["x.ndjson", "x.ndjson.gz"])
async def test_every_line_is_handed_on_at_once(tmp_path: Path, name: str) -> None:
    """What was recorded so far can be read while the recording goes on."""
    fake = FakeUnit()
    there: list[int] = []

    def nothing_left() -> None:
        data = (tmp_path / name).read_bytes()
        text = zlib.decompressobj(31).decompress(data) if name.endswith(".gz") else data
        there.append(len(text.splitlines()))
        fake.publish("event", make_event(id=f"e{len(there)}"))

    fake.on_idle = nothing_left
    async with client_of(fake) as unit:
        saved = await unit.record(tmp_path / name, messages=3)
    assert (saved.messages, there) == (3, [1, 2, 3])


async def test_recording_messages_of_kinds_not_known(tmp_path: Path) -> None:
    fake = FakeUnit()
    fake.inject("event: odd_kind\ndata: {}\n\n")
    async with client_of(fake) as unit:
        saved = await unit.record(tmp_path / "x.ndjson", messages=1)
    assert saved.kinds == {"odd_kind": 1}
    assert lines(tmp_path / "x.ndjson")[1]["time"] is None


async def test_recording_for_some_seconds(tmp_path: Path) -> None:
    fake = FakeUnit()
    fake.close_visit(make_visit())
    waiting = asyncio.Event()

    class Quiet(httpx.AsyncByteStream):
        async def __aiter__(self) -> Any:
            yield b": hb\n\n"
            waiting.set()
            await asyncio.sleep(60)

    fake.reply("live", httpx.Response(200, stream=Quiet()))
    fake.reply("live", httpx.Response(200, stream=Quiet()))
    async with client_of(fake) as unit:
        saved = await unit.record(tmp_path / "x.ndjson", seconds=0.05)
        assert saved.messages == 0
        waiting.clear()
        task = asyncio.create_task(unit.record(tmp_path / "y.ndjson"))
        await waiting.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert len(lines(tmp_path / "y.ndjson")) == 1


def test_a_writer_that_is_stopped_leaves_nothing_behind(tmp_path: Path) -> None:
    writer = Writer(tmp_path / "x.ndjson.gz")
    writer.write({"kind": "visit"})
    writer.flush()
    writer.abort()
    assert list(tmp_path.iterdir()) == []
    writer = Writer(tmp_path / "x.ndjson", direct=True)
    writer.abort()
    assert [p.name for p in tmp_path.iterdir()] == ["x.ndjson"]


def test_a_window_of_words_keeps_the_times_the_unit_worked_out(tmp_path: Path) -> None:
    """The lists after the export ask for the export's own times: "-1h" and "now" sent again would mean later ones."""
    fake = FakeUnit()
    fake.publish("event", make_event(id="e0", time="2026-12-03T11:01:00.000Z"))
    fake.forget(1)  # only in the history now
    fake.publish("event", make_event(id="e1", time="2026-12-03T12:00:00.000Z"))
    moved: list[int | None] = []

    def later(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/visits") and not moved:  # the unit's clock goes on while it is saved
            moved.append(fake.publish("event", make_event(id="e2", time="2026-12-03T12:02:00.000Z")))
        return fake.handle_request(request)

    yard = Yard("http://unit", transport=httpx.MockTransport(later), sleep=lambda s: None)
    path = tmp_path / "x.ndjson"
    yard.save(path, since="-1h", until="now")
    lists = [r.params for r in fake.requests if r.operation in ("listVisits", "listEvents")]
    assert len(lists) == 3
    assert {(p["from"], p["to"]) for p in lists} == {("2026-12-03T11:00:00.000Z", "2026-12-03T12:00:00.000Z")}
    assert [r["data"]["id"] for r in lines(path)[1:]] == ["e1", "e0"]


def test_history_is_written_page_by_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A page is written before the next one is asked for; when a later page fails, nothing is left."""
    fake = FakeUnit()
    for n in range(201):
        fake.publish("event", make_event(id=f"e{n:03d}", time=f"2026-12-03T05:{n // 60:02d}:{n % 60:02d}.000Z"))
    fake.forget(201)
    written: list[dict[str, Any]] = []
    write = Writer.write

    def spy(self: Writer, line: dict[str, Any]) -> None:
        written.append(line)
        write(self, line)

    def second_page_fails(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/events") and "cursor" in request.url.params:
            return httpx.Response(400, json={"error": {"code": "invalid_param", "message": "no", "field": "cursor"}})
        return fake.handle_request(request)

    monkeypatch.setattr(Writer, "write", spy)
    yard = Yard("http://unit", transport=httpx.MockTransport(second_page_fails), sleep=lambda s: None)
    with pytest.raises(OutdoorsError):
        yard.save(tmp_path / "x.ndjson", kinds=["event"])
    assert len(written) == 1 + 200
    assert list(tmp_path.iterdir()) == []


def test_two_saves_to_one_file_do_not_share_its_part(tmp_path: Path) -> None:
    """The second fails at once and leaves the first's working file alone; the first ends whole."""
    path = tmp_path / "x.ndjson"
    first = Writer(path)
    first.write({"schema": "om3-record-1"})
    with pytest.raises(FileExistsError):
        Writer(path)
    assert (tmp_path / "x.ndjson.part").exists()
    first.write({"kind": "visit"})
    first.finish()
    assert lines(path) == [{"schema": "om3-record-1"}, {"kind": "visit"}]
    (tmp_path / "y.ndjson.part").write_text("left by a save that was killed")
    with pytest.raises(FileExistsError):
        yard_of(yard_unit()).save(tmp_path / "y.ndjson")
    assert (tmp_path / "y.ndjson.part").read_text() == "left by a save that was killed"
    assert not (tmp_path / "y.ndjson").exists()
