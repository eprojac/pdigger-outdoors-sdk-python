"""Simple mode on a fake unit."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from typing import Any

import httpx
import pytest

from pdigger_outdoors_sdk import OutdoorsError, Replay, Visit, Yard
from pdigger_outdoors_sdk._history import count_visits
from pdigger_outdoors_sdk._save import Writer
from pdigger_outdoors_sdk.testing import FakeExhausted, FakeUnit, make_event, make_visit, use_fake
from tests.support import VISIT, YARD, yard_of, yard_unit


def test_the_address(monkeypatch: pytest.MonkeyPatch) -> None:
    assert Yard().url == "http://outdoors-orin.local:8130"
    monkeypatch.setenv("PDIGGER_OUTDOORS_URL", "unit:8131/api/v3/")
    assert Yard().url == "http://unit:8131"
    assert Yard("https://unit/behind/proxy/").url == "https://unit/behind/proxy"
    for wrong in ("ftp://unit", "http://", "http://unit?x=1", "http://unit#x", "http://uni t:port", "http://unit:abc"):
        with pytest.raises(OutdoorsError) as e:
            Yard(wrong)
        assert (e.value.code, e.value.field) == ("invalid_param", "url")
    secrets = ("http://me:hidden@unit", "me:hidden@unit:8130", "http://hidden@uni t:port/x", "ftp://me:hid@den@x")
    for secret in (*secrets, "http://me:hid/den@unit:8130", "http://unit/a@b", "http://unit/?me=hid@den"):
        with pytest.raises(OutdoorsError) as e:
            Yard(secret)
        said = "invalid_param: no user or password in the address: use token or headers (field url)"
        assert str(e.value) == said
    shown = {"http://unit:abc/x?key=hidden": "http://unit:abc/x", "ftp://unit#hidden": "ftp://unit"}
    for wrong, part in {**shown, "http://uni t": "http://uni t"}.items():
        with pytest.raises(OutdoorsError) as e:
            Yard(wrong)
        said = f"invalid_param: not an address like http://outdoors-orin.local:8130: '{part}' (field url)"
        assert str(e.value) == said


def test_what_is_sent() -> None:
    fake = yard_unit()
    with yard_of(fake, token="secret", headers={"X-Site": "north"}) as yard:
        assert yard.about().unit_name == "Yard unit"
    seen = fake.requests[0]
    assert (seen.operation, seen.path, seen.params) == ("getRoot", "/api/v3/", {})
    assert seen.headers["authorization"] == "Bearer secret"
    assert seen.headers["x-site"] == "north"
    assert seen.headers["user-agent"].startswith("pdigger-outdoors-sdk-python/")
    assert seen.headers["accept"] == "application/json"


def test_a_closed_yard_says_so() -> None:
    yard = yard_of(yard_unit())
    yard.close()
    with pytest.raises(OutdoorsError) as e:
        yard.about()
    assert e.value.code == "stream_closed"


def test_places_and_streams() -> None:
    yard = yard_of(yard_unit())
    assert [p.id for p in yard.places()] == ["weighbridge", "loading-yard", "north-gate"]
    assert [s.id for s in yard.streams()] == ["cam-a", "cam-b", "cam-c", "yard-a", "gate-a", "gate-b"]
    assert [s.id for s in yard.place("north-gate").streams()] == ["gate-a", "gate-b"]
    assert [p.id for p in yard.place("north-gate").places()] == ["north-gate"]
    assert [p.id for p in yard.stream("cam-b").places()] == ["weighbridge"]
    assert [s.id for s in yard.stream("cam-b").streams()] == ["cam-b"]
    assert yard.places().to_dict()["items"][0]["id"] == "weighbridge"
    assert yard.place("weighbridge").alignment().state == "aligned"
    assert yard.alignment("loading-yard").state == "single"
    assert yard.stream("gate-b").alignment().place == "north-gate"


def test_several_places_must_be_told_apart() -> None:
    yard = yard_of(yard_unit())
    with pytest.raises(OutdoorsError) as e:
        yard.now()
    assert e.value.code == "which_place"
    assert e.value.message == "there are several places, say which one: loading-yard, north-gate, weighbridge"
    nothing = FakeUnit(['{"schema":"om3-record-1"}'])
    with pytest.raises(OutdoorsError) as e:
        yard_of(nothing).now()
    assert e.value.code == "no_data"


def test_now_and_at() -> None:
    fake = yard_unit()
    yard = yard_of(fake).place("weighbridge")
    now = yard.now()
    assert (now.place, now.live, now.vehicles) == ("weighbridge", True, 1)
    then = yard.at("2026-12-03T05:33:00Z")
    assert then.live is False
    assert then.describe() == (
        "weighbridge, 2026-12-03 05:33:00Z, from history: 1 vehicle, 1 person\n"
        "  person weighbridge-P000003, seen by cam-a and cam-b\n"
        "  semi-trailer weighbridge-V000017, standing for 1 min 20 s, on Scale, 50-75 % full, seen by cam-a and cam-b"
    )
    assert yard.at("2026-12-03T05:33:00Z", kind="person").vehicles == 0
    assert yard_of(fake).stream("cam-c").at("2026-12-03T05:33:00Z").describe() == (
        "weighbridge, 2026-12-03 05:33:00Z, from history: nothing there"
    )
    asked = [r for r in fake.requests if r.operation == "getNow"]
    assert [r.params for r in asked] == [
        {},
        {"at": "2026-12-03T05:33:00Z"},
        {"at": "2026-12-03T05:33:00Z", "kind": "person"},
        {"at": "2026-12-03T05:33:00Z"},
    ]
    # what zones are called is read once for a yard and all that is narrowed from it
    assert sum(r.operation == "listPlaces" for r in fake.requests) == 2


def test_a_place_without_data_yet() -> None:
    yard = yard_of(FakeUnit())
    assert yard.now().describe() == "weighbridge: no data yet"


def test_a_stream_is_asked_for_together_with_the_place_it_is_narrowed_to() -> None:
    fake = yard_unit()
    yard_of(fake).place("weighbridge").visits(stream="cam-a")
    (params,) = [r.params for r in fake.requests if r.operation == "listVisits"]
    assert (params["place"], params["stream"]) == ("weighbridge", "cam-a")


def test_names_that_cannot_be_read_are_asked_for_again() -> None:
    fake = yard_unit()
    yard = yard_of(fake)
    fake.fail("listPlaces", 404, "not_found")
    assert "on scale, " in yard.at("2026-12-03T05:33:00Z", "weighbridge").describe()
    assert "on Scale, " in yard.at("2026-12-03T05:33:00Z", "weighbridge").describe()


def test_watch() -> None:
    fake = FakeUnit(YARD, stored=60)
    yard = yard_of(fake)
    seen = yard.watch("weighbridge", kind="vehicle")
    assert [next(seen).place for _ in range(3)] == ["weighbridge"] * 3
    assert fake.open_streams == 1
    seen.close()  # type: ignore[attr-defined]
    assert fake.open_streams == 0
    asked = next(r for r in fake.requests if r.operation == "live")
    assert asked.params == {"place": "weighbridge", "kinds": "now"}
    now = next(yard.stream("cam-b").watch())
    assert all("cam-b" in o.cameras or "cam-b" in o.tracks for o in now.objects)


def test_visits() -> None:
    yard = yard_of(yard_unit())
    visits = yard.visits()
    assert len(visits) == 16
    assert visits[0].id == "loading-yard-V000001"
    assert [v.id for v in yard.visits(limit=2)] == ["weighbridge-V000026", "weighbridge-V000027"]
    assert [v.id for v in yard.visits(kind="person")] == [f"weighbridge-P00000{n}" for n in (3, 4, 5)]
    assert len(yard.visits(kind="all")) == 19
    assert len(yard.visits("weighbridge")) == 10
    assert len(yard.place("weighbridge").visits()) == 10
    assert len(yard.stream("cam-c").visits()) == 3
    assert len(yard.place("weighbridge").visits(stream="cam-c")) == 3
    assert len(yard.stream("cam-c").visits("north-gate")) == 2
    assert [v.id for v in yard.visits(state="merged")] == ["weighbridge-V000024"]
    assert [v.id for v in yard.visits(state="open")] == ["weighbridge-V000027"]
    assert {v.type for v in yard.visits(type="semi_trailer")} == {"semi_trailer"}
    assert all(v.complete for v in yard.visits(complete=True))
    assert not any(v.complete for v in yard.visits(complete=False))
    assert [v.id for v in yard.visits(min_s=3600.5, load="covered")] == ["loading-yard-V000001"]
    on_it = [v.id for v in visits if any(z.zone == "scale" for z in v.visit.zones)]
    assert 0 < len(on_it) < 16
    assert [v.id for v in yard.visits(zone="scale")] == on_it
    assert [v.id for v in yard.place("weighbridge").visits(zone="scale")] == on_it
    with pytest.raises(OutdoorsError) as e:
        yard.visits(zone="nowhere")
    assert (e.value.code, e.value.field) == ("invalid_param", "zone")
    assert len(yard.visits(day="2026-10-27")) == 4
    assert len(yard.visits(last="1h")) == 9
    assert len(yard.visits(since="2026-12-03T06:00:00Z", until="2026-12-03T06:10:00Z")) == 5
    assert len(yard.visits(since="2026-12-03T06:00:00Z", until="2026-12-03T06:09:59.999Z")) == 4
    assert visits.summary().describe().startswith("16 visits (16 vehicles)")
    assert yard.visits(type="tractor", load="empty").describe() == "no visits"
    with pytest.raises(OutdoorsError) as e:
        yard.visits(last="1h", day="2026-10-27")
    assert (e.value.code, e.value.field) == ("invalid_param", "last")


def test_one_visit() -> None:
    report = yard_of(yard_unit()).visit(VISIT)
    assert report.describe() == (
        "semi-trailer weighbridge-V000017, 2026-12-03 05:31:20Z to 05:34:02Z (2 min 42 s), complete\n"
        "  looks: white cab, silver body, 2 trailers\n"
        "  load: 50-75 % full when it came, empty when it left (unloaded here, 81 % sure)\n"
        "  stopped 1 min 58 s on Scale, whole vehicle on it\n"
        "  on Queue for 7 s, no stop there\n"
        "  crossed Barrier at 05:33:50Z (left to right)\n"
        "  seen by 2 cameras: cam-a, cam-b"
    )
    row = report.to_dict()
    assert row["text"] == report.describe()
    assert (report.id, report.place, report.kind, report.type, report.noun, report.state) == (
        *(VISIT, "weighbridge", "vehicle", "semi_trailer", "semi-trailer", "closed"),
    )
    assert (row["start"], row["end"], report.duration_s) == (
        *("2026-12-03T05:31:20.250Z", "2026-12-03T05:34:02.050Z", 161.8),
    )
    assert report.end is not None
    assert (report.start.minute, report.end.minute) == (31, 34)
    assert (report.load_came, report.load_left, report.load, report.load_change, report.load_sure) == (
        *("50-75 % full", "empty", "50-75 % full", "unloaded_here", 0.81),
    )
    assert (report.complete, report.why, report.cargo, report.clock_verified) == (True, [], None, True)
    assert (report.doubts, len(report.stops), report.stopped_s, len(report.passes), len(report.gates)) == (
        *((), 1, 118.2, 1, 1),
    )
    assert report.cameras == ["cam-a", "cam-b"]
    with pytest.raises(OutdoorsError) as e:
        yard_of(yard_unit()).visit("nothing")
    assert (e.value.code, e.value.status, e.value.field) == ("not_found", 404, "visit")


def test_follow() -> None:
    fake = FakeUnit(YARD, stored=50)
    yard = yard_of(fake)
    seen: list[str] = []
    with pytest.raises(FakeExhausted):
        seen.extend(r.id for r in yard.follow(since="2026-12-03T05:00:00Z"))
    assert len(seen) == len(set(seen))
    assert seen[0] == "north-gate-V000001"
    assert fake.open_streams == 0
    live = yard_of(FakeUnit(YARD, stored=20)).place("weighbridge").follow(kind="person")
    assert next(live).id == "weighbridge-P000003"


def test_events() -> None:
    yard = yard_of(yard_unit())
    events = yard.events()
    assert len(events) == 21
    assert events.describe().splitlines()[2] == "2026-12-03 05:31:20Z weighbridge-V000017 arrived"
    assert [e.kind for e in yard.events(visit=VISIT, limit=2)] == ["load", "left"]
    assert [e.gate for e in yard.events(kind="crossed")] == ["barrier", None]
    assert yard.place("north-gate").events().describe() == "2026-12-03 06:29:00Z north-gate: cameras not aligned"
    assert yard.stream("gate-a").events(last="1h").describe() == "nothing"
    assert len(yard.events(since="2026-12-03T06:00:00Z", until="2026-12-03T06:10:00Z")) == 2


def test_counts() -> None:
    yard = yard_of(yard_unit())
    counts = yard.counts()
    assert (counts.total.arrived, counts.total.left, counts.place, counts.bucket) == (16, 15, None, "hour")
    assert yard.place("north-gate").counts(kind="all", bucket="day").total.arrived == 2
    assert len(yard.counts("weighbridge", since="2026-12-03T05:00:00Z", until="2026-12-03T07:00:00Z").buckets) == 2
    of_stream = yard.stream("cam-c").counts(kind="all")
    assert (of_stream.place, of_stream.total.arrived) == ("weighbridge", 4)
    with pytest.raises(OutdoorsError) as e:
        yard.counts(bucket="week")
    assert (e.value.code, e.value.status, e.value.field) == ("invalid_param", 400, "bucket")


def test_counts_of_a_stream_go_through_all_pages() -> None:
    fake = FakeUnit()
    for n in range(250):
        minute, second = divmod(n, 60)
        start = f"2026-12-03T05:{minute:02d}:{second:02d}.000Z"
        fake.add_visit(make_visit(f"v{n:04d}", start=start, end="2026-12-03T05:30:00.000Z"))
    counts = yard_of(fake).stream("cam-a").counts()
    assert (counts.total.arrived, counts.total.left) == (250, 250)
    assert [r.params.get("limit") for r in fake.requests if r.operation == "listVisits"] == ["200", "200"]


def test_arguments_are_checked_before_anything_is_sent(tmp_path: Path) -> None:
    fake = yard_unit()
    yard = yard_of(fake)
    for at in (yard, yard.stream("cam-a")):
        asked: list[tuple[str, Callable[[], object]]] = [
            ("kind", partial(at.now, kind="dog")),
            ("kind", partial(at.at, "-1h", kind="dog")),
            ("kind", partial(at.watch, kind="dog")),
            ("at", partial(at.at, float("nan"))),
            ("at", partial(at.picture, at=float("nan"))),
            ("last", partial(at.save, tmp_path / "a", last="soon")),
            ("since", partial(at.follow, since=float("nan"))),
        ]
        for field, ask in asked:
            with pytest.raises(OutdoorsError) as e:
                ask()
            assert (e.value.code, e.value.field) == ("invalid_param", field)
    assert fake.requests == []


def test_a_slice_of_results_is_one_too() -> None:
    yard = yard_of(yard_unit())
    visits, streams = yard.visits(kind="all"), yard.streams()
    assert visits[1:3].summary().visits == 2
    assert visits[1:3].describe() == "\n".join(v.describe() for v in visits[1:3])
    assert visits[-1].id == list(visits)[-1].id
    assert visits[:0].describe() == "no visits"
    assert streams[:1].to_dict() == {"items": [streams[0].to_dict()]}
    assert streams[9:].describe() == "nothing"


@pytest.mark.parametrize("bounds", [{}, {"from": "2026-12-03T05:00:00Z"}, {"to": "2026-12-03T05:00:00Z"}])
def test_counts_of_a_stream_need_both_ends_of_the_page(bounds: dict[str, str]) -> None:
    fake = yard_unit()
    fake.reply("listVisits", httpx.Response(200, json={"items": [], "next": None, **bounds}))
    with pytest.raises(OutdoorsError, match="stream 'cam-a' has no data yet"):
        yard_of(fake).stream("cam-a").counts()


def test_counts_of_a_stream_without_data() -> None:
    with pytest.raises(OutdoorsError) as e:
        yard_of(FakeUnit()).stream("cam-a").counts()
    assert e.value.code == "no_data"


def test_a_yard_is_closed_after_its_block() -> None:
    with yard_of(yard_unit()) as yard:
        yard.about()
    with pytest.raises(OutdoorsError, match="closed"):
        yard.about()


def test_a_picture_of_the_stream_it_is_narrowed_to() -> None:
    fake = yard_unit()
    assert yard_of(fake).stream("cam-b").picture().source == "cam-b"
    assert [r.operation for r in fake.requests] == ["getStreamPicture"]


def test_pictures(tmp_path: Path) -> None:
    yard = yard_of(yard_unit())
    picture = yard.picture("cam-a", at="2026-12-03T05:33:00Z")
    assert picture.jpeg.startswith(b"\xff\xd8")
    size = len(picture.jpeg)
    assert picture.describe() == f"picture of cam-a, 2026-12-03 05:33:00Z, {size} bytes"
    assert picture.to_dict() == {"source": "cam-a", "time": "2026-12-03T05:33:00.000Z", "bytes": size}
    picture.save(str(tmp_path / "x.jpg"))
    assert (tmp_path / "x.jpg").read_bytes() == picture.jpeg
    assert yard.stream("cam-b").picture().source == "cam-b"
    assert yard.picture(visit=VISIT).to_dict() == {"source": f"{VISIT} (best view)", "time": None, "bytes": size}
    assert yard.picture(visit=VISIT, when="left").source == f"{VISIT} (as it left)"
    with pytest.raises(OutdoorsError) as e:
        yard.picture()
    assert e.value.message.startswith("there are several streams, say which one: cam-a, cam-b, ")
    with pytest.raises(OutdoorsError) as e:
        yard.place("nothing").picture()
    assert (e.value.code, e.value.field) == ("invalid_param", "place")
    with pytest.raises(OutdoorsError) as e:
        yard_of(FakeUnit(['{"schema":"om3-record-1"}'])).picture()
    assert e.value.code == "no_data"
    with pytest.raises(OutdoorsError) as e:
        yard.picture(visit=VISIT, when="worst")
    assert e.value.field == "when"
    assert yard.stream("cam-c").picture(visit=VISIT).source == f"{VISIT} (best view)"


def test_a_picture_is_of_a_stream_or_of_a_visit() -> None:
    fake = yard_unit()
    yard = yard_of(fake)
    mixed: list[tuple[str, str, dict[str, Any]]] = [
        ("stream", "give a stream or a visit, not both", {"stream": "cam-a", "visit": VISIT}),
        ("stream", "give a stream or a visit, not both", {"stream": "x", "visit": VISIT, "at": "now", "when": "left"}),
        ("at", "at is for the picture of a stream", {"visit": VISIT, "at": float("nan")}),
        ("when", "when is for the picture of a visit", {"stream": "cam-a", "when": "best"}),
        ("when", "when is for the picture of a visit", {"at": "now", "when": "worst"}),
    ]
    for field, message, args in mixed:
        for at in (yard, yard.stream("cam-a")):
            with pytest.raises(OutdoorsError) as e:
                at.picture(**args)
            assert (e.value.code, e.value.field, e.value.message) == ("invalid_param", field, message)
    assert fake.requests == []


def test_requests_are_tried_again() -> None:
    fake = yard_unit()
    yard = yard_of(fake)
    fake.fail("getRoot", retry_ms=1500)
    fake.fail("getRoot", 502, "bad_gateway")
    fake.disconnect("getRoot")
    assert yard.about().api == "pdigger-outdoors"
    first, second, third = fake.time.slept
    assert 1.5 < first <= 1.75
    assert 0 <= second <= 0.5
    assert 0 <= third <= 1.0
    fake.fail("getRoot", 429, "too_many_requests", retry_ms=30_000)
    yard.about()
    assert 30 < fake.time.slept[-1] <= 30.25
    fake.fail("getRoot", 429, "too_many_requests", retry_ms=30_001)
    with pytest.raises(OutdoorsError) as e:
        yard.about()
    assert (e.value.code, e.value.retry_ms, len(fake.time.slept)) == ("too_many_requests", 30_001, 4)
    fake.disconnect("getRoot", times=4)
    with pytest.raises(OutdoorsError) as e:
        yard.about()
    assert str(e.value) == "transport: getRoot: ConnectError: connection refused"


def test_replies_that_break() -> None:
    def broken(status: int) -> Any:
        class Body(httpx.SyncByteStream):
            def __iter__(self) -> Any:
                yield b"{"
                raise httpx.ReadError("cut off")

        return Yard(
            "http://x", transport=httpx.MockTransport(lambda r: httpx.Response(status, stream=Body())), retries=0
        )

    with pytest.raises(OutdoorsError) as e:
        broken(200).about()
    assert (e.value.code, e.value.message) == ("transport", "getRoot: ReadError: cut off")
    with pytest.raises(OutdoorsError) as e:
        broken(404).about()
    assert (e.value.code, e.value.message) == ("not_found", "HTTP 404")


def test_replies_that_cannot_be_unpacked() -> None:
    reply = httpx.Response(200, headers={"Content-Encoding": "gzip"}, stream=httpx.ByteStream(b"no gzip"))
    yard = Yard("http://x", transport=httpx.MockTransport(lambda r: reply), retries=0)
    with pytest.raises(OutdoorsError) as e:
        yard.about()
    assert e.value.code == "decode"


def test_an_address_httpx_cannot_use() -> None:
    def unsupported(request: httpx.Request) -> httpx.Response:
        raise httpx.UnsupportedProtocol("")

    with pytest.raises(OutdoorsError) as e:
        Yard("http://x", transport=httpx.MockTransport(unsupported)).about()
    assert (e.value.code, e.value.field, e.value.message) == ("invalid_param", "url", "getRoot: UnsupportedProtocol")


def test_waits_are_real_without_a_fake() -> None:
    tries = iter((503, 200))
    body = {"error": {"code": "not_ready", "message": "m", "retry_ms": 20}}
    yard = Yard("http://x", transport=httpx.MockTransport(lambda r: httpx.Response(next(tries), json=body)))
    start = time.monotonic()
    yard.about()
    assert time.monotonic() - start >= 0.019


def test_code_that_makes_its_own_yard() -> None:
    fake = FakeUnit()
    fake.close_visit(make_visit(type="car"))
    fake.publish("event", make_event())
    fake.fail("getRoot")
    with use_fake(fake), Yard() as yard:
        assert yard.about().unit_id == "yard-unit"
        assert yard.visits()[0].type == "car"
        assert len(Replay.open("http://outdoors-orin.local:8130/api/v3/export").visits()) == 1
    assert len(fake.time.slept) == 1


def test_a_stream_without_a_place() -> None:
    fake = FakeUnit(['{"schema":"om3-record-1","streams":[{"id":"x"}],"places":[{"id":"p"}]}'])
    assert yard_of(fake).stream("x").now().place == "p"


def test_the_only_stream_need_not_be_named() -> None:
    fake = FakeUnit(['{"schema":"om3-record-1","streams":[{"id":"x"}]}'])
    fake.publish("event", make_event(stream="x"))
    assert yard_of(fake).picture().source == "x"


def test_counts_leave_merged_visits_out() -> None:
    visits = [Visit.read(make_visit("a")), Visit.read(make_visit("b", state="merged"))]
    start, end = visits[0].start, visits[0].end
    assert end is not None
    assert count_visits(visits, None, None, start, end, "hour").total.arrived == 1


SIGNED = "https://me:hidden@files.example/x?sig=SECRET"
"""An address with a password and a signature, as a library's words may name it."""


def shown(error: BaseException | None) -> list[str]:
    """The words of an error and of all that a traceback prints with it."""
    words = []
    while error is not None:
        words.append(f"{type(error).__name__}: {error}")
        error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    return words


def test_a_library_error_that_names_a_secret_is_not_kept(tmp_path: Path) -> None:
    def named(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {SIGNED}")

    def named_below(request: httpx.Request) -> httpx.Response:
        try:
            raise OSError(f"the proxy {SIGNED} said no")
        except OSError as e:
            raise httpx.ConnectError("connection refused") from e

    def plain(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    for answer, kept in ((named, False), (named_below, False), (plain, True)):
        with pytest.raises(OutdoorsError) as e:
            Yard("http://x", transport=httpx.MockTransport(answer), retries=0).about()
        assert not [w for w in shown(e.value) if "hidden" in w or "SECRET" in w]
        assert isinstance(e.value.__cause__, httpx.ConnectError) is kept
    assert shown(e.value) == [
        "OutdoorsError: transport: getRoot: ConnectError: connection refused",
        "ConnectError: connection refused",
    ]

    class Cut(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            yield YARD.read_bytes().partition(b"\n")[0] + b"\n"
            raise httpx.ReadError(f"lost {SIGNED}")

    fake = yard_unit()
    fake.reply("exportLog", httpx.Response(200, headers={"Content-Type": "application/x-ndjson"}, stream=Cut()))
    with pytest.raises(OutdoorsError) as e:
        yard_of(fake, retries=0).save(tmp_path / "x.ndjson")
    assert e.value.message == "ReadError: lost https://files.example/x"
    assert not [w for w in shown(e.value) if "hidden" in w or "SECRET" in w]
    assert e.value.__cause__ is None


def test_no_stream_is_open_while_the_sdk_waits() -> None:
    """A gap's history read is refused: the live stream is closed before the wait, not after it."""
    fake = FakeUnit(YARD, stored=50)
    fake.inject('event: gap\ndata: {"missed": null}\n\n', after=2)
    fake.fail("listVisits", 503, retry_ms=1000)
    open_while_waiting: list[int] = []

    def sleep(seconds: float) -> None:
        open_while_waiting.append(fake.open_streams)
        fake.time.sleep(seconds)

    with pytest.raises(FakeExhausted):
        list(Yard("http://fake", transport=fake, sleep=sleep, seed=1, retries=0).follow())
    assert open_while_waiting == [0]
    assert [r.operation for r in fake.requests].count("live") == 2


def test_an_interrupted_reply_gives_its_connection_back() -> None:
    closed: list[bool] = []

    class Interrupt(BaseException):
        """As a ^C does."""

    class Body(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            yield b"{"
            raise Interrupt

        def close(self) -> None:
            closed.append(True)

    with pytest.raises(Interrupt):
        Yard("http://x", transport=httpx.MockTransport(lambda r: httpx.Response(200, stream=Body()))).about()
    assert closed == [True]


class Export(httpx.SyncByteStream):
    """An export that notes when it is closed."""

    def __init__(self, data: bytes) -> None:
        self.data, self.closed = data, False

    def __iter__(self) -> Iterator[bytes]:
        yield from self.data.splitlines(keepends=True)

    def close(self) -> None:
        self.closed = True


def test_an_export_is_closed_when_a_line_cannot_be_written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    written = Writer.write

    def write(writer: Writer, line: dict[str, Any]) -> None:
        if "schema" not in line:
            raise OSError(28, "No space left on device")
        written(writer, line)

    monkeypatch.setattr(Writer, "write", write)
    for data in (YARD.read_bytes(), b'{"schema":"om3-record-2"}\n{}\n'):
        export = Export(data)
        fake = yard_unit()
        fake.reply("exportLog", httpx.Response(200, headers={"Content-Type": "application/x-ndjson"}, stream=export))
        with pytest.raises((OSError, OutdoorsError)):
            yard_of(fake).save(tmp_path / "x.ndjson")
        assert export.closed
        assert list(tmp_path.iterdir()) == []
