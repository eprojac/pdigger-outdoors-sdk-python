"""What messages leave out of addresses (SDK-DESIGN.md 3.2): a user and a password, and what follows a ? or a #."""

from __future__ import annotations

import re


def without_secrets(address: str) -> str:
    """An address as a message shows it: of what follows :// (all of it without ://) only what lies between the last @
    and the first ? or #. When that @ comes after the ? or #, nothing that follows :// is shown."""
    found = address.find("://")
    start = 0 if found < 0 else found + 3
    cut = min((i for i in (address.find("?", start), address.find("#", start)) if i >= 0), default=len(address))
    at = address.rfind("@", start)
    if at < 0:
        return address[:cut]
    return address[:start] + address[at + 1 : cut] if at < cut else address[:start]


_ADDRESS = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^ \t\r\n\f\v'\"<>]*")
"""An address in a library's words: a scheme and ://, up to the next blank, quote or angle bracket."""


def scrub(text: str) -> str:
    """A library's own words with every address in them as a message shows it (`without_secrets`)."""
    return _ADDRESS.sub(lambda m: without_secrets(m.group(0)), text)
