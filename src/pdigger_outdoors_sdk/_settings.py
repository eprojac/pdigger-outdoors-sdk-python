"""What `Yard` and `OutdoorsClient` have in common: the unit's address, headers, time limits, how often to try again."""

from __future__ import annotations

import os
import random
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from ._defaults import installed
from ._flow import Backoff, Policy, Requests
from ._secrets import without_secrets
from ._version import USER_AGENT
from .errors import OutdoorsError

DEFAULT_URL = "http://outdoors-orin.local:8130"
"""Where a unit answers when nothing else is said."""
ENV_URL = "PDIGGER_OUTDOORS_URL"
"""The environment variable with the unit's address."""
TIMEOUT_S = 10.0
STREAM_TIMEOUT_S = 15.0
"""A live stream that is silent for this long is dead: the unit sends a sign of life every 5 s."""


def base_url(url: str | None) -> str:
    """The unit's address without a path: what was given, else `PDIGGER_OUTDOORS_URL`, else `DEFAULT_URL`."""
    text = (url or os.environ.get(ENV_URL) or DEFAULT_URL).strip()
    if "://" not in text:
        text = f"http://{text}"
    text = text.rstrip("/").removesuffix("/api/v3")
    if "@" in text.partition("://")[2]:
        message = "no user or password in the address: use token or headers"
        raise OutdoorsError("invalid_param", message, field="url")
    try:
        parsed: httpx.URL | None = httpx.URL(text)
    except httpx.InvalidURL:
        parsed = None
    host = "" if parsed is None else parsed.host  # (httpx writes a blank or another sign no host has as %..)
    if (
        parsed is None
        or parsed.scheme not in ("http", "https")
        or not host
        or "%" in host
        or "?" in text
        or "#" in text
    ):
        message = f"not an address like {DEFAULT_URL}: '{without_secrets(text)}'"
        raise OutdoorsError("invalid_param", message, field="url")
    return text


_HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
"""A header's name: a token of RFC 9110."""


def _header_name(name: str) -> str:
    """A header's name as it is given, or `invalid_param` that shows it."""
    if not isinstance(name, str) or not _HEADER_NAME.fullmatch(name):
        raise OutdoorsError("invalid_param", f"headers: '{name}' is no name of a header", field="headers")
    return name


def _sendable(value: str, field: str) -> str:
    """A header's value: printable ASCII and blanks; blanks and tabs at its ends are not sent. The error does not show
    it, because it may be a secret."""
    text = value.replace("\t", " ")
    if not text.isascii() or not text.isprintable():
        raise OutdoorsError("invalid_param", f"{field}: a line end or a character no header takes", field=field)
    return value.strip(" \t")


@dataclass(frozen=True)
class Settings:
    """Everything a client needs besides its httpx client."""

    requests: Requests
    policy: Policy
    transport: Any
    sleep: Any
    asleep: Any

    @classmethod
    def make(
        cls,
        url: str | None,
        *,
        token: str | None,
        timeout: float,
        stream_timeout: float,
        retries: int,
        headers: Mapping[str, str] | None,
        transport: Any,
        seed: int | None,
    ) -> Settings:
        defaults = installed()
        if transport is None and defaults is not None:
            transport = defaults.transport
        if seed is None and defaults is not None:
            seed = defaults.seed
        sent = httpx.Headers({"User-Agent": USER_AGENT})
        for name, value in (headers or {}).items():
            key = _header_name(name)  # the name before its value
            sent[key] = _sendable(value, "headers")
        bearer = None if token is None else _sendable(token, "token")
        if bearer:  # a token of blanks is none: the caller's own Authorization stays
            sent["Authorization"] = f"Bearer {bearer}"
        requests = Requests(
            base_url(url),
            sent,
            httpx.Timeout(timeout, connect=min(5.0, timeout)),
            httpx.Timeout(stream_timeout, connect=min(5.0, stream_timeout)),
        )
        return cls(
            requests,
            Policy(max(0, retries), Backoff(), random.Random(seed)),
            transport,
            None if defaults is None else defaults.sleep,
            None if defaults is None else defaults.asleep,
        )
