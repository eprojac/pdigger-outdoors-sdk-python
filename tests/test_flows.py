"""The flow vectors (SDK-DESIGN.md, 9.4): what is asked for and given, by the blocking and by the asyncio client."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import httpx
import pytest

from pdigger_outdoors_sdk import Replay
from pdigger_outdoors_sdk.testing import FakeUnit
from tests import scripted
from tests.support import FIXTURES, load, yard_of

FLOWS = load("vectors/flows.json")
CASES = load("vectors/replay.json")


@pytest.mark.parametrize("vector", FLOWS, ids=[f["name"] for f in FLOWS])
def test_flows(vector: dict[str, Any], caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    expected = vector["expect"]
    assert json.loads(json.dumps(scripted.run(vector))) == expected
    if vector["call"] in ("follow", "watch", "save"):
        assert json.loads(json.dumps(asyncio.run(scripted.arun(vector)))) == expected


@pytest.mark.parametrize("case", CASES, ids=[json.dumps({k: c[k] for k in c if k != "expect"}) for c in CASES])
def test_calls_on_a_recording(case: dict[str, Any]) -> None:
    recording = FIXTURES / "recordings" / case["recording"]
    expected = case["expect"]
    assert scripted.ask(Replay.open(recording), case) == expected
    if case["call"] != "follow" and case.get("unit", True):
        of_unit = {"error": expected["error"]} if isinstance(expected, dict) else expected
        assert scripted.ask(yard_of(FakeUnit(recording)), case) == of_unit


def test_a_script_notes_what_it_did_not_expect() -> None:
    exchange = {"request": {"path": "/api/v3/x", "query": {}}, "reply": {"status": 200, "json": {}}}
    got = scripted.run({"call": "about", "exchanges": [exchange]})
    assert got["wrong"] == [
        "exchange 1: expected {'path': '/api/v3/x', 'query': {}}, got {'path': '/api/v3/', 'query': {}}"
    ]


def test_requests_as_scripts_write_them() -> None:
    request = httpx.Request("GET", "http://unit/a/b?x=1&y=", headers={"Last-Event-ID": "7"})
    assert scripted.asked(request) == {"path": "/a/b", "query": {"x": "1", "y": ""}, "last_event_id": "7"}
