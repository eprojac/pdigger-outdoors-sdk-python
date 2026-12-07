"""Every example runs against a fake unit."""

from __future__ import annotations

import asyncio
import contextlib
import csv
import importlib.util
import inspect
import os
import shutil
from pathlib import Path
from types import ModuleType

import pytest

from pdigger_outdoors_sdk import OutdoorsClient, OutdoorsError
from pdigger_outdoors_sdk.testing import FakeExhausted, FakeUnit, use_fake
from tests.support import ROOT, YARD, frames, yard_unit

EXAMPLES = sorted(p.name for p in (ROOT / "examples").glob("*.py"))
SAID = {
    "quickstart.py": ("weighbridge, 2026-12-03 07:00:00Z, live: 1 vehicle, 1 person", "still here"),
    "follow.py": ("person weighbridge-P000004, 2026-12-03 06:12:00Z", "forklift weighbridge-V000026"),
    "watch.py": (
        "weighbridge, 2026-12-03 06:57:06Z, live: nothing there",
        "person weighbridge-P000005, standing for 50 s",
    ),
    "history_to_csv.py": ("4 visits in x.csv", ""),
    "counts.py": ("all places, vehicles, 2026-12-01 07:00:00Z to 2026-12-03 07:00:00Z: 12 came", "stay: "),
    "pictures.py": ("picture of weighbridge-V000022 (as it came)", "weighbridge-V000026 no_data"),
    "cameras.py": ("weighbridge: 3 cameras, aligned", "weighbridge-V000025 cam-a "),
    "replay.py": ("recording of yard-unit (Yard unit)", "weighbridge, 2026-12-03 07:00:00Z, from history"),
    "save.py": ("saved ", "4 visits (4 vehicles)"),
    "live_messages.py": ("visit opened: forklift weighbridge-V000026", "visit updated: "),
    "wait_for.py": ("weighbridge, 2026-12-03 06:57:00Z, live: 2 vehicles, 1 person", "on Scale"),
    "frames.py": ("06:57:00 v12 Semi + trailer(s)", "06:57:04 v12 Semi + trailer(s), p3 Person"),
    "errors.py": ("several places: weighbridge, loading-yard, north-gate", ""),
    "scene3d_splats.py": ("8 points, 2 3-D boxes,", "live splats -> annotations_3d.json"),
}
ARGUMENTS = {
    "watch.py": ("weighbridge",),
    "history_to_csv.py": ("2026-10-27", "x.csv"),
    "replay.py": ("yard.ndjson",),
    "save.py": ("2026-10-27", "x.ndjson.gz"),
    "frames.py": ("cam-a",),
}


def example(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"example_{name[:-3]}", ROOT / "examples" / name)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("name", sorted(SAID))
def test_examples(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    shutil.copyfile(YARD, "yard.ndjson")
    live = name in ("live_messages.py", "wait_for.py", "watch.py", "frames.py")
    fake = yard_unit(stored=50 if live else None, frames={"cam-a": frames()}, stored_frames=15)
    main = example(name).main
    with use_fake(fake), contextlib.suppress(FakeExhausted):
        result = main(*ARGUMENTS.get(name, ()))
        if inspect.iscoroutine(result):
            asyncio.run(result)
    said = capsys.readouterr().out
    for words in SAID[name]:
        assert words in said, said


def test_the_table_of_an_example(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    with use_fake(yard_unit()):
        example("history_to_csv.py").main("2026-12-03", "x.csv")
    with open("x.csv", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 12
    assert rows[2]["load_came"] == "50-75 % full"
    assert rows[2]["load_left"] == "empty"


def test_the_recording_of_an_example(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    ready: list[float] = []

    async def record(self: OutdoorsClient, path: str, *, seconds: float) -> object:
        ready.append(seconds)
        return await real(self, path, messages=3, since="-1h")

    real = OutdoorsClient.record
    monkeypatch.setattr(OutdoorsClient, "record", record)
    with use_fake(yard_unit()):
        asyncio.run(example("record.py").main("x.ndjson", 60))
    assert ready == [60]
    assert os.path.getsize("x.ndjson") > 100


def test_an_example_when_the_unit_does_not_answer(capsys: pytest.CaptureFixture[str]) -> None:
    fake = FakeUnit()
    fake.disconnect("listPlaces", times=4)
    with use_fake(fake):
        example("errors.py").main()
    assert capsys.readouterr().out == "the unit does not answer; try again later\n"
    fake.fail("listPlaces", 403, "forbidden")
    with use_fake(fake), pytest.raises(OutdoorsError):
        example("errors.py").main()


def test_the_example_of_a_test() -> None:
    example("test_my_program.py").test_trucks_that_left_loaded()


def test_every_example_is_tested() -> None:
    assert sorted([*SAID, "record.py", "test_my_program.py"]) == EXAMPLES
