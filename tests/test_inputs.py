"""The shared vectors of what is checked or cut before anything is sent (`fixtures/vectors/inputs.json`)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from pdigger_outdoors_sdk import OutdoorsClient, OutdoorsError, Yard, read_recording
from pdigger_outdoors_sdk._calls import BASE
from pdigger_outdoors_sdk._secrets import scrub, without_secrets
from pdigger_outdoors_sdk.testing import FakeUnit
from tests.support import FIXTURES, YARD, load

INPUTS = load("vectors/inputs.json")


@pytest.mark.parametrize(("given", "shown"), INPUTS["secrets"])
def test_what_a_message_shows_of_an_address(given: str, shown: str) -> None:
    assert without_secrets(given) == shown


@pytest.mark.parametrize(("words", "shown"), INPUTS["scrub"])
def test_what_a_message_repeats_of_a_library(words: str, shown: str) -> None:
    assert scrub(words) == shown


@pytest.mark.parametrize("case", INPUTS["recording_addresses"], ids=lambda case: repr(case["source"]))
def test_the_address_of_a_recording(case: dict[str, Any]) -> None:
    asked: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return httpx.Response(200, content=YARD.read_bytes())

    transport = httpx.MockTransport(answer)
    if case.get("read"):
        assert len(read_recording(case["source"], transport).messages) == 72
        assert len(asked) == 1
        return
    with pytest.raises(OutdoorsError) as e:
        read_recording(case["source"], transport)
    assert (e.value.code, e.value.field, e.value.message) == (case["code"], case["field"], case["message"])
    assert asked == []


@pytest.mark.parametrize("case", INPUTS["headers"], ids=lambda case: repr([case["token"], case["headers"]]))
async def test_what_a_request_carries(case: dict[str, Any]) -> None:
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(
            200, json=load("api/health.json" if request.url.path.endswith("/health") else "api/root.json")
        )

    transport = httpx.MockTransport(answer)
    given = {"token": case["token"], "headers": case["headers"], "transport": transport}
    if "code" in case:
        for make in (Yard, OutdoorsClient):
            with pytest.raises(OutdoorsError) as e:
                make("http://fake", **given)
            assert (e.value.code, e.value.field, e.value.message) == (case["code"], case["field"], case["message"])
        assert sent == []
        return
    async with OutdoorsClient("http://fake", **given) as unit:
        await unit.api.get_health()
    Yard("http://fake", **given).about()
    for request in sent:
        for name, value in case["sent"].items():
            assert request.headers.get_list(name) == ([] if value is None else [value])
    assert [r.url.path for r in sent] == ["/api/v3/health", "/api/v3/"]


@pytest.mark.parametrize("case", INPUTS["fake"], ids=lambda case: f"{case['recording']}{case['query']}")
def test_what_the_fake_unit_answers(case: dict[str, Any]) -> None:
    recording = case["recording"]
    fake = FakeUnit(None if recording is None else FIXTURES / "recordings" / recording)
    with httpx.Client(transport=fake) as client:
        reply = client.get(f"http://fake{BASE}{case['query']}")
    assert reply.status_code == case["status"]
    body = reply.json()
    if "code" in case:
        assert (body["error"]["code"], body["error"].get("field")) == (case["code"], case.get("field"))
    for name in ("points", "items"):
        if name in case:
            assert len(body[name]) == case[name]
    for name in ("from", "to"):
        if name in case:
            assert body[name] == case[name]
