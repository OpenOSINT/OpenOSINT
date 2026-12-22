"""Input checks that run before a tool starts a program or sends a request.

A leading "-" is refused everywhere: the wrapped programs would read it as an option.
"""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import quote

from openosint.tools.exceptions import OSINTError

_USERNAME_RE = re.compile(r"\w[\w.\-]{0,63}")
_DOMAIN_RE = re.compile(r"(?=.{1,253}\Z)(?:\w(?:[\w-]{0,61}\w)?\.)+\w(?:[\w-]{0,61}\w)?")
_EMAIL_LOCAL_RE = re.compile(r"\w[\w.+%&'*=^`{|}~!#$-]{0,63}")
_PHONE_RE = re.compile(r"\+?\d[\d ().-]{4,24}")


class InvalidInput(OSINTError):
    """The target is malformed; nothing was started."""


def path_segment(value: str) -> str:
    """*value* encoded as exactly one segment of a URL path. quote() leaves "." and ".." alone, so they are refused."""
    if value in ("", ".", ".."):
        raise InvalidInput(f"Invalid value {value!r}: it cannot be looked up.")
    return quote(value, safe="")


def username(value: str) -> str:
    name = value.strip(" ")
    if not _USERNAME_RE.fullmatch(name):
        raise InvalidInput(
            f"Invalid username {value!r}: use letters, digits, '.', '_' and '-' (1 to 64, not starting with '-' or '.')."
        )
    return name


def domain(value: str) -> str:
    """The bare domain; a pasted URL is reduced to its host."""
    host = re.sub(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", "", value.strip(" ")).split("/")[0].rstrip(".").lower()
    if not _DOMAIN_RE.fullmatch(host):
        raise InvalidInput(f"Invalid domain {value!r}: enter a domain such as example.com.")
    return host


def is_subdomain(name: str, parent: str) -> bool:
    return name.endswith(f".{parent}") and bool(_DOMAIN_RE.fullmatch(name))


def email(value: str) -> str:
    address = value.strip(" ")
    local, at, host = address.partition("@")
    if not at or not _EMAIL_LOCAL_RE.fullmatch(local) or not _DOMAIN_RE.fullmatch(host):
        raise InvalidInput(f"Invalid email address {value!r}: enter an address such as name@example.com.")
    return address


def ip(value: str) -> str:
    try:
        return str(ipaddress.ip_address(value.strip(" ")))
    except ValueError:
        raise InvalidInput(f"Invalid IP address {value!r}: enter an address such as 8.8.8.8.") from None


def phone(value: str) -> str:
    number = value.strip(" ")
    if not _PHONE_RE.fullmatch(number):
        raise InvalidInput(f"Invalid phone number {value!r}: use the international format, such as +390401234567.")
    return number
