"""Hides the user name and password of URLs (``http://user:password@host``) and keys in their query (``?key=...``).

All of it works on the raw text. A parsed URL ends the login at the first "/", "#" or "?", so a password with
one of these, not encoded, would be taken for a path and shown.
"""

from __future__ import annotations

import logging
import os
import re

# The settings that hold an address, and their command-line flags.
SETTINGS = {"OPENAI_BASE_URL": "--openai-base-url", "OLLAMA_HOST": "--ollama-host", "OPENOSINT_PROXY_URL": "--proxy"}
_from_flags: tuple[str, ...] = ()

# For addresses that are not ours: the last "@" before the path ends the login.
_LOGIN_RE = re.compile(r"""(?<=://)[^/?#\s"<>]+@""")
# IP2Location, ipinfo.io and Shodan take the key in the address.
_KEY_RE = re.compile(r"""(?i)([?&](?:key|token|api[_-]?key|access[_-]?token)=)[^&\s"'<>]+""")


def split(url: str) -> tuple[str, str, str]:
    """*url* as (scheme with "://", login, the rest). The last "@" ends the login."""
    scheme, separator, rest = url.partition("://")
    if not separator:
        scheme, rest = "", url
    login, _, address = rest.rpartition("@")
    return scheme + separator, login, address


def refusal(name: str, url: str | None) -> str:
    """Why the address in the setting *name* is not used, or "". Never repeats any part of the address.

    Libraries quote a piece of the password when they cannot read such an address, so none of them may see it.
    """
    if not re.search(r"[/#?]", split(url or "")[1]):
        return ""
    return (
        f"{name} (or {SETTINGS[name]}) was not used: it has a /, # or ? before an @. In a user name or password, "
        "write / as %2F, # as %23 and ? as %3F. In a path, write @ as %40. Nothing was sent."
    )


def remember(*urls: str | None) -> None:
    """Addresses given as flags; those in the environment are known."""
    global _from_flags
    _from_flags = tuple(url for url in urls if url)


def hide(text: str) -> str:
    """*text* without the logins of our own settings, and without the logins and keys of other URLs as far as a pattern can tell."""
    for url in (*_from_flags, *(os.environ.get(name, "") for name in SETTINGS)):
        scheme, login, _ = split(url.strip())
        if login:
            text = text.replace(f"{scheme}{login}@", f"{scheme}***@")
    return _KEY_RE.sub(r"\1***", _LOGIN_RE.sub("***@", text))


class _Formatter(logging.Formatter):
    def __init__(self, inner: logging.Formatter) -> None:
        super().__init__()
        self._inner = inner

    def format(self, record: logging.LogRecord) -> str:
        return hide(self._inner.format(record))


def hide_in_logs(*names: str) -> None:
    """For the handlers of the root logger and of the loggers *names*. Call it after they are set up."""
    logging.getLogger("urllib3").setLevel(logging.INFO)  # at DEBUG it writes the address of every request
    for logger in (logging.getLogger(), *map(logging.getLogger, names)):
        for handler in logger.handlers:
            if not isinstance(handler.formatter, _Formatter):
                handler.setFormatter(_Formatter(handler.formatter or logging.Formatter()))
