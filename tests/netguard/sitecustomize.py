"""Test guard: no outbound network, no real key files. Localhost stays allowed.

Python imports a module named `sitecustomize` at startup, so putting this folder on a
child's PYTHONPATH guards the child too; tests/conftest.py does that for every child and
runs this file for the test process itself. A refused call is also written to a log that
conftest.py reads after each test, because the tools turn a network error into a normal
answer and the test would otherwise pass.

ponytail: sees Python's own sockets and Node's (guard.cjs). A program such as sherlock, or
a C library with its own sockets, needs an OS sandbox.
"""

import ipaddress
import os
import sys

_LOG = os.environ.get("OPENOSINT_TEST_GUARD_LOG", "")
_REAL_FILES = frozenset(p for p in os.environ.get("OPENOSINT_TEST_GUARD_FILES", "").split(os.pathsep) if p)
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) + os.sep
_LOOKUPS = {"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"}
_SENDS = {"socket.connect", "socket.sendto", "socket.sendmsg"}


class BlockedByTestGuard(OSError):
    """A test tried to leave this machine or to read a real key file."""


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _is_local(host: object) -> bool:
    name = host.decode("ascii", "replace") if isinstance(host, bytes) else host
    if name in (None, "", "localhost"):
        return True
    name = str(name).split("%")[0]
    return _is_ip(name) and (ipaddress.ip_address(name).is_loopback or ipaddress.ip_address(name).is_unspecified)


def _callers() -> str:
    """The repository's own frames: a leftover thread can fail a test that did not start it."""
    import traceback

    ours = [f for f in traceback.extract_stack() if f.filename.startswith(_ROOT) and f.filename != __file__]
    return " < ".join(f"{os.path.relpath(f.filename, _ROOT)}:{f.lineno}" for f in reversed(ours[-4:]))


def _refuse(what: str) -> None:
    callers = _callers()
    with open(_LOG, "a", encoding="utf-8") as log:
        log.write(f"{what} (pid {os.getpid()}) from {callers}\n")
    raise BlockedByTestGuard(f"blocked by the test guard: {what}")


def _hook(event: str, args: tuple) -> None:
    if event == "open":
        path = args[0]
        if isinstance(path, (str, bytes, os.PathLike)):
            full = os.path.abspath(os.fsdecode(path))
            if full in _REAL_FILES or os.path.dirname(full) in _REAL_FILES:
                _refuse(f"read of a real key file: {full}")
    elif event in _LOOKUPS:
        host = args[0]
        if not _is_local(host) and not _is_ip(str(host)):  # an IP literal needs no DNS query
            _refuse(f"DNS lookup of {host!r}")
    elif event in _SENDS:
        address = args[1]
        if isinstance(address, tuple) and not _is_local(address[0]):
            _refuse(f"outbound connection to {address[0]}:{address[1]}")


if _LOG and _REAL_FILES:
    sys.addaudithook(_hook)
