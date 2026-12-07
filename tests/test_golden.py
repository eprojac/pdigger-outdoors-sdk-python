"""The golden files: every recording, every reply of the API, every damaged file, and the manifest."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from pdigger_outdoors_sdk import OutdoorsError, read_recording
from pdigger_outdoors_sdk.times import iso
from tests.goldens import goldens, read
from tests.support import FIXTURES, load

RECORDINGS = sorted((FIXTURES / "recordings").iterdir())
REPLIES = load("api/INDEX.json")["replies"]
READ = load("golden/api.json")
DAMAGED = load("vectors/recordings.json")


def test_the_fixtures_are_the_ones_listed() -> None:
    listed = load("MANIFEST.json")["files"]
    there = {p.relative_to(FIXTURES).as_posix(): p.read_bytes() for p in FIXTURES.rglob("*") if p.is_file()}
    there.pop("MANIFEST.json")
    made = {n: {"bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()} for n, b in there.items()}
    assert made == listed


@pytest.mark.parametrize("recording", RECORDINGS, ids=[p.name for p in RECORDINGS])
def test_recordings(recording: Path) -> None:
    folder = FIXTURES / "golden" / recording.name.removesuffix(".gz").removesuffix(".ndjson")
    made = goldens(recording)
    assert sorted(made) == sorted(p.name for p in folder.iterdir())
    for name, text in made.items():
        assert text.encode() == (folder / name).read_bytes(), name


TEXTS = ["yard", "messages", "versions", "reports", "follow", "events", "now", "counts", "alignment", "summary"]
PARITY = Path(__file__).parents[1] / "tools" / "parity.py"


def parity(*args: object) -> tuple[int, str]:
    """What the program says that compares the languages."""
    done = subprocess.run([sys.executable, PARITY, *map(str, args)], capture_output=True)
    return done.returncode, done.stdout.decode()


@pytest.mark.parametrize("name", ["yard-synthetic.ndjson", "no-header.ndjson.gz"])
def test_the_program_that_compares_the_languages(name: str) -> None:
    folder = FIXTURES / "golden" / name.removesuffix(".gz").removesuffix(".ndjson")
    want = "".join(f"== {t}.txt\n{(folder / f'{t}.txt').read_bytes().decode()}" for t in TEXTS)
    assert parity("describe", FIXTURES / "recordings" / name) == (0, want)


def test_the_program_that_compares_the_languages_and_what_it_cannot_read() -> None:
    assert parity("describe", FIXTURES / "damaged" / "text.txt") == (1, "error decode\n")
    assert parity("describe") == (2, "")


@pytest.mark.parametrize("reply", REPLIES, ids=[r["name"] for r in REPLIES])
def test_replies(reply: dict[str, object]) -> None:
    content = (FIXTURES / "api" / str(reply["file"])).read_bytes()
    headers = reply["reply_headers"]
    assert isinstance(headers, dict)
    response = httpx.Response(int(str(reply["status"])), headers=headers, content=content)
    path = str(reply["path"]).removeprefix("/api/v3")
    got = read(str(reply["operation"]), path, response)
    assert json.loads(json.dumps(got)) == READ[str(reply["name"])]


def test_every_reply_has_its_reading() -> None:
    assert sorted(READ) == sorted(r["name"] for r in REPLIES)


@pytest.mark.parametrize("name", sorted(DAMAGED))
def test_damaged_files(name: str) -> None:
    assert what_is_read(FIXTURES / name) == DAMAGED[name]


def what_is_read(path: Path) -> dict[str, Any]:
    try:
        r = read_recording(path)
    except OutdoorsError as e:
        return {"error": e.code, "text": str(e).replace(str(path), "{path}")}
    h = r.header
    header = None
    if h is not None:
        header = {
            "unit_id": h.unit_id,
            "boot": h.boot,
            "time": None if h.time is None else iso(h.time),
            "kinds": list(h.kinds),
            "places": [p.id for p in h.places],
            "streams": [s.id for s in h.streams],
            "alignments": [a.place for a in h.alignments],
        }
    return {
        "header": header,
        "messages": len(r.messages),
        "skipped": r.skipped,
        "kinds": [m.kind for m in r.messages[:12]],
        "ids": [m.id for m in r.messages[:12]],
        "texts": [m.describe() for m in r.messages[:12]],
        **({"raw": [_compact(m.to_dict()) for m in r.messages[:2]]} if path.name == "huge-numbers.ndjson" else {}),
    }


def _compact(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))
