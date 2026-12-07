"""The one error type and its codes."""

from __future__ import annotations

import copy
import json
import pickle

import pytest

from pdigger_outdoors_sdk import ErrorCode, OutdoorsError


def test_codes_are_their_strings() -> None:
    code: str = ErrorCode.NOT_FOUND
    assert code == "not_found"
    assert str(ErrorCode.WHICH_PLACE) == "which_place"
    assert OutdoorsError(ErrorCode.NO_DATA, "x").code == "no_data"


def test_words() -> None:
    error = OutdoorsError("invalid_param", "kind is vehicle, person", status=400, field="kind")
    assert str(error) == "HTTP 400 invalid_param: kind is vehicle, person (field kind)"
    assert str(OutdoorsError("transport", "no reply")) == "transport: no reply"
    assert repr(error) == "OutdoorsError('invalid_param', 'kind is vehicle, person', status=400)"


def test_errors_can_be_copied_and_sent_to_other_processes() -> None:
    error = OutdoorsError("not_ready", "x", status=503, field="f", retry_ms=700, body={"a": 1})
    for again in (pickle.loads(pickle.dumps(error)), copy.copy(error)):
        assert (again.code, again.message, again.status, again.field, again.retry_ms, again.body) == (
            "not_ready",
            "x",
            503,
            "f",
            700,
            {"a": 1},
        )


@pytest.mark.parametrize(
    ("status", "content", "headers", "code", "retry_ms", "retryable"),
    [
        (503, b'{"error": {"code": "not_ready", "message": "m", "retry_ms": 1500}}', {}, "not_ready", 1500, True),
        (429, b'{"error": {"code": "too_many_requests"}}', {"Retry-After": "2"}, "too_many_requests", 2000, True),
        (429, b'{"error": {"code": "x", "retry_ms": true}}', {"Retry-After": "soon"}, "x", None, True),
        (429, b'{"error": {"code": "x", "retry_ms": -1}}', {}, "x", None, True),
        (404, b'{"error": {"code": 5}}', {}, "not_found", None, False),
        (404, b'{"error": "x"}', {}, "not_found", None, False),
        (400, b"[]", {}, "invalid_param", None, False),
        (401, b"", {}, "forbidden", None, False),
        (500, b"\xff", {}, "internal", None, False),
        (502, b"<html>", {"Retry-After": "1234567"}, "internal", None, True),
        (503, b"<html>", {"Retry-After": " 7 "}, "not_ready", 7000, True),
        (429, b'{"error": {"code": "x"}}', {"Retry-After": "\u00b2"}, "x", None, True),
        (429, b'{"error": {"code": "x", "retry_ms": 1e12}}', {"Retry-After": "999999"}, "x", 999_999_000, True),
        (429, b'{"error": {"code": "x", "retry_ms": 999999999999.9}}', {}, "x", 999_999_999_999, True),
        (429, b'{"error": {"code": "x", "retry_ms": 0}}', {"Retry-After": "5"}, "x", 0, True),
        (429, b'{"error": {"code": "x"}}', {"retry-after": "2"}, "x", 2000, True),
        (503, b"<html>", {"RETRY-AFTER": "3", "Retry-After-Not": "9"}, "not_ready", 3000, True),
        (410, b"gone", {}, "decode", None, False),
        (500, b"[" * 100_000, {}, "internal", None, False),
    ],
)
def test_error_replies(
    status: int, content: bytes, headers: dict[str, str], code: str, retry_ms: int | None, retryable: bool
) -> None:
    error = OutdoorsError.from_reply(status, content, headers)
    assert (error.code, error.status, error.retry_ms, error.is_retryable) == (code, status, retry_ms, retryable)
    assert error.message


def test_what_an_error_keeps_of_a_reply() -> None:
    body = {"error": {"code": "x", "message": "m", "field": "f", "more": [1]}}
    error = OutdoorsError.from_reply(400, json.dumps(body).encode())
    assert (error.body, error.field, error.args) == (body, "f", ("m",))
    error = OutdoorsError.from_reply(500, b" \n" + b"x" * 300)
    assert (error.message, error.body) == ("x" * 200, None)


def test_an_error_reply_without_words_says_its_status() -> None:
    assert OutdoorsError.from_reply(404, b"").message == "HTTP 404"
    assert OutdoorsError.from_reply(418, b'{"error": {"code": "teapot", "message": ""}}').message == "teapot"
