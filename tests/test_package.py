"""The package as a whole: its files, its names, and the contract they follow."""

from __future__ import annotations

import inspect
import re

import pytest

import pdigger_outdoors_sdk
from pdigger_outdoors_sdk import (
    ErrorCode,
    OutdoorsClient,
    Replay,
    VisitReport,
    Yard,
    __version__,
    messages,
    models,
    recording,
    report,
    scene3d,
    testing,
    text,
)
from pdigger_outdoors_sdk._settings import DEFAULT_URL, ENV_URL
from pdigger_outdoors_sdk._version import USER_AGENT
from pdigger_outdoors_sdk.api import Api
from pdigger_outdoors_sdk.testing import make_visit
from tests.support import ROOT, load

SPEC = (ROOT / "spec" / "SDK-DESIGN.md").read_text("utf-8")
FLAT = re.sub(r"\s+", " ", SPEC)
PROJECT = (ROOT / "pyproject.toml").read_text("utf-8")


def test_the_version() -> None:
    assert f"`{USER_AGENT}`" in SPEC
    assert f"pdigger-outdoors-sdk-python/{__version__}" == USER_AGENT
    assert f"## {__version__} " in (ROOT / "CHANGELOG.md").read_text("utf-8")


def test_the_files() -> None:
    listed = re.search(r"\[tool\.hatch\.build\.targets\.sdist\]\ninclude = \[(.*?)\]", PROJECT, re.S)
    assert listed is not None
    for name in re.findall(r'"/([^"]+)"', listed[1]):
        assert (ROOT / name).exists(), name
    for name in ("LICENSE", "NOTICE"):
        assert f'"{name}"' in PROJECT
        assert "Apache License" in (ROOT / name).read_text("utf-8")
    assert (ROOT / "src" / "pdigger_outdoors_sdk" / "py.typed").exists()


def test_httpx_is_the_only_dependency() -> None:
    assert re.findall(r"^dependencies = (.*)$", PROJECT, re.M) == ['["httpx>=0.27,<1"]']
    assert 'requires-python = ">=3.10"' in PROJECT


def test_every_public_name_is_there() -> None:
    for module in (pdigger_outdoors_sdk, messages, models, recording, report, scene3d, testing, text):
        assert len(set(module.__all__)) == len(module.__all__), module.__name__
        assert [n for n in module.__all__ if not hasattr(module, n)] == []
    for module in (messages, models):
        classes = {n for n in module.__all__ if inspect.isclass(getattr(module, n)) and n not in ("Model",)}
        assert classes <= set(pdigger_outdoors_sdk.__all__), module.__name__


def test_every_operation_is_there() -> None:
    table = re.findall(r"^\| (\w+) \| `(/[^`]*)`", SPEC[SPEC.index("### 3.3 ") : SPEC.index("### 3.4 ")], re.M)
    assert len(table) == 22
    methods = {n for n in vars(Api) if not n.startswith("_")}
    assert methods == {re.sub(r"(?<=[a-z])([A-Z])", r"_\1", name).lower() for name, _ in table}
    replies = load("api/INDEX.json")["replies"]
    assert {r["operation"] for r in replies} >= {name for name, _ in table}


def test_simple_mode_is_the_same_for_a_unit_and_a_recording() -> None:
    calls = re.findall(
        r"^\| ((?:`\w+\([^`]*\)`(?:, | or )?)+)", SPEC[SPEC.index("### 2.1 ") : SPEC.index("### 2.2 ")], re.M
    )
    names = {n for call in calls for n in re.findall(r"`(\w+)\(", call)}
    both = names - {"about", "save", "summary"}
    for owner, more in (
        (Yard, {"about", "save", "close"}),
        (Replay, {"summary", "open", "of_lines", "describe", "to_dict"}),
    ):
        public = {n for n, f in inspect.getmembers(owner, callable) if not n.startswith("_")}
        assert public == both | more, owner.__name__
    for name in sorted(both):
        mine, theirs = (inspect.signature(getattr(o, name)).parameters for o in (Yard, Replay))
        assert list(mine) == list(theirs), name
        assert [p.default for p in mine.values()] == [p.default for p in theirs.values()], name


def test_the_contract_names_every_word() -> None:
    for code, (one, many) in text.NOUNS.items():
        assert f"`{code}` | {one} | {many} |" in SPEC, code
    for what in (text.DOUBT_TEXT, text.ALIGNMENT_WORDS):
        for code, said in what.items():
            assert re.search(rf"`{code}` {re.escape(said)}(?:;|\.| )", FLAT), code
    for what in (text.CARGO_WORDS, text.CHANGE_WORDS, text.REASON_WORDS):
        for code, said in what.items():
            assert re.search(rf"`{code}` {re.escape(said)}(?:;|,|\.| )", FLAT), code
    for code in text.NOTES:
        assert code in text.DOUBT_TEXT
    for error in ErrorCode:
        assert f"`{error.value}`" in SPEC, error


def test_the_contract_names_every_column() -> None:
    table = SPEC[SPEC.index("**The row**") : SPEC.index("### 6.3 ")]
    columns = [n for line in re.findall(r"^\| (`[^|]*) \|", table, re.M) for n in re.findall(r"`(\w+)`", line)]
    row = VisitReport(models.Visit.read(make_visit())).to_dict()
    assert sorted(columns) == sorted(row)


@pytest.mark.parametrize(
    "name", ["url", "token", "timeout", "stream_timeout", "retries", "headers", "transport", "sleep", "seed"]
)
def test_both_clients_take_the_same_options(name: str) -> None:
    yard, client = (inspect.signature(c).parameters[name] for c in (Yard, OutdoorsClient))
    assert (yard.default, yard.kind) == (client.default, client.kind)


def test_the_address() -> None:
    assert (DEFAULT_URL, ENV_URL) == ("http://outdoors-orin.local:8130", "PDIGGER_OUTDOORS_URL")
    assert f"`{DEFAULT_URL}`" in SPEC
    assert f"`{ENV_URL}`" in SPEC
