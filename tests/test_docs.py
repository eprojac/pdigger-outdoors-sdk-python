"""Every code block of the README and the tutorials runs against a fake unit and prints what the page says.

UPDATE_DOCS=1 pytest tests/test_docs.py    writes what the blocks print into the pages
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
from pathlib import Path
from typing import Any

import pytest

from pdigger_outdoors_sdk.testing import FakeExhausted, use_fake
from tests.support import ROOT, YARD, frames, yard_unit

PAGES = [ROOT / "README.md", *sorted((ROOT / "docs" / "tutorials").glob("*.md"))]
DOCUMENTS = [
    *PAGES,
    *(ROOT / n for n in ("CHANGELOG.md", "CONTRIBUTING.md", "TESTING.md")),
    ROOT / "spec" / "SDK-DESIGN.md",
]
BLOCK = re.compile(
    r"(?:<!-- (?P<marks>[^>]*) -->\n)?```(?P<kind>\w+)\n(?P<code>.*?)```\n(?:\n```text\n(?P<said>.*?)```\n)?", re.S
)
COMMANDS = {
    'python -m pip install "pdigger-outdoors-sdk @ git+https://github.com/eprojac/pdigger-outdoors-sdk-python@v0.1.1"',
    "export PDIGGER_OUTDOORS_URL=http://outdoors-orin.local:8130",
}


@pytest.mark.parametrize("page", PAGES, ids=[p.name for p in PAGES])
def test_code_blocks(
    page: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The blocks of a page run one after the other, as if they were one program."""
    monkeypatch.chdir(tmp_path)
    shutil.copyfile(YARD, tmp_path / "yard.ndjson")
    text = page.read_text("utf-8")
    names: dict[str, Any] = {"__name__": "__main__"}
    said: list[str] = []
    for block in BLOCK.finditer(text):
        if block["kind"] != "python":
            assert block["kind"] in ("sh", "text"), block[0]
            assert block["kind"] == "text" or set(block["code"].splitlines()) <= COMMANDS
            continue
        stored = re.search(r"stored=(\d+)", block["marks"] or "")
        fake = yard_unit(
            stored=int(stored[1]) if stored else None, frames={"cam-a": frames()}, stored_frames=20 if stored else 25
        )
        with use_fake(fake), contextlib.suppress(FakeExhausted):
            exec(compile(block["code"], page.name, "exec"), names)
        printed = capsys.readouterr().out
        said.append(printed)
        if "UPDATE_DOCS" not in os.environ:
            assert printed == (block["said"] or ""), block["code"]
    if "UPDATE_DOCS" in os.environ:
        page.write_text(updated(text, said), "utf-8")


def updated(text: str, said: list[str]) -> str:
    """A page with what its blocks print."""
    prints = iter(said)

    def new(block: re.Match[str]) -> str:
        if block["kind"] != "python":
            return block[0]
        printed = next(prints)
        head = block[0] if block["said"] is None else block[0][: block[0].rindex("\n```text\n")]
        return f"{head}\n```text\n{printed}```\n" if printed else head

    return BLOCK.sub(new, text)


@pytest.mark.parametrize("page", DOCUMENTS, ids=[p.name for p in DOCUMENTS])
def test_links(page: Path) -> None:
    """Every link to a file leads to one."""
    for target in re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", page.read_text("utf-8")):
        if not target.startswith(("http://", "https://")):
            assert (page.parent / target).exists(), target


@pytest.mark.parametrize("page", DOCUMENTS, ids=[p.name for p in DOCUMENTS])
def test_lines_are_not_too_long(page: Path) -> None:
    within = False
    for number, line in enumerate(page.read_text("utf-8").splitlines(), 1):
        within ^= line.startswith("```")
        fine = within or line.startswith(("|", "```", "#")) or "http" in line
        assert fine or len(line) <= 128, f"{page.name}:{number}"
