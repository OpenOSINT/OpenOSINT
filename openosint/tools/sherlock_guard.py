"""Run sherlock with a limit on what one site can cost.

sherlock reads each response whole, however large. A site can answer with a gzip bomb: dmoj.ca sends
1 MB that unpacks to 1 GB, and the scan needed 4 GB. Here each response is unpacked while it streams
and dropped above MAX_BODY_BYTES, and every site ends in one of the outcomes below.

Used in two ways:

* as a script, by the Python that sherlock is installed in, which is often not OpenOSINT's. So this file
  imports nothing from openosint and must run on Python 3.10.
  It prints sherlock's own line format;
* imported, by run_username_osint_structured().

actors/username-recon/src/scanner.py has the same limits for the Apify Actor. They are separate because
the Actor installs openosint from PyPI, so it can only import this file once it is in a release.
"""

from __future__ import annotations

import os
import sys

if __name__ == "__main__":  # Python put this folder first on the path; its modules must not shadow others
    sys.path[:] = [p for p in sys.path if os.path.abspath(p or ".") != os.path.dirname(os.path.abspath(__file__))]

import codecs  # noqa: E402
import concurrent.futures  # noqa: E402
import gc  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import re  # noqa: E402
import time  # noqa: E402
import traceback  # noqa: E402
import types  # noqa: E402
import zlib  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Iterable, Iterator, NamedTuple  # noqa: E402

import requests  # noqa: E402
import sherlock_project.sherlock as upstream  # noqa: E402
from sherlock_project.notify import QueryNotify  # noqa: E402
from sherlock_project.result import QueryStatus  # noqa: E402
from urllib3.exceptions import HTTPError, ReadTimeoutError  # noqa: E402

logger = logging.getLogger(__name__)

# Decompressed bytes. The largest normal page in sherlock's catalog is about 1 MB.
MAX_BODY_BYTES = 5 * 1024 * 1024
READ_BYTES = 16 * 1024
# sherlock holds every response of a call until it ends, so the batch is what bounds memory.
BATCH_SIZE = 40
# The request timeout limits only the gap between two reads: a site that drips bytes never trips it.
# A batch gets this long, or MIN_BATCH_SECONDS; sites still busy then have timed out.
BATCH_TIMEOUTS = 3
MIN_BATCH_SECONDS = 15
# Same rule as openosint.tools.sherlock_exclusions.NEVER_QUERIED, for callers with their own site list.
_NEVER_QUERIED = frozenset({"DMOJ"})

FOUND = "found"
NOT_FOUND = "not_found"
NOT_APPLICABLE = "not_applicable"  # the site does not allow this name, so nothing was asked
TOO_LARGE = "too_large"
TIMEOUT = "timeout"
BLOCKED = "blocked"
ERROR = "error"
NOT_ATTEMPTED = "not_attempted"

# What the script prints after "[-] Site: ". Where sherlock has words for it, these are sherlock's.
LINES = {
    NOT_FOUND: "Not Found!",
    NOT_APPLICABLE: "Illegal Username Format For This Site!",
    TOO_LARGE: "Too Large",
    TIMEOUT: "Timeout Error",
    BLOCKED: "Blocked by bot detection",
    ERROR: "Error Connecting",
    NOT_ATTEMPTED: "Not Attempted",
}

_REFUSAL_CODES = (403, 429)

# Charsets that web pages use. Python has others that a site must not choose: punycode takes hours on a
# few MB, and idna raises where sherlock does not expect it, which loses the whole batch.
_PAGE_CHARSETS = re.compile(r"ascii|utf-(8|16).*|iso8859-\d+|cp\d+|koi8-.*|gb.*|big5.*|euc_.*|shift_jis.*|iso2022_.*|mac-.*")


class SiteResult(NamedTuple):
    site: str
    outcome: str
    url: str = ""


class ResponseTooLarge(requests.exceptions.RequestException):
    """The decompressed body passed MAX_BODY_BYTES."""


def _window_bits(encoding: str, first: bytes) -> int:
    if encoding in ("gzip", "x-gzip"):
        return 31
    if encoding == "deflate":  # with a zlib header, or without one from servers that get it wrong
        return 15 if first[0] & 0x0F == 8 else -15
    raise requests.exceptions.ContentDecodingError(f"unexpected Content-Encoding {encoding!r}")


def _unpack(chunks: Iterable[bytes], encoding: str) -> bytes:
    """The decompressed body. Never holds more than MAX_BODY_BYTES + 1 bytes of it.

    Done here because older urllib3 releases unpack a whole bomb even when asked for a small piece.
    """
    is_packed = encoding not in ("", "identity")
    body = bytearray()
    unpacker = None
    window_bits = 0
    for data in chunks:
        while data:
            if not is_packed:
                body += data[: MAX_BODY_BYTES + 1 - len(body)]
                data = b""
            else:
                if unpacker is None:
                    window_bits = window_bits or _window_bits(encoding, data)
                    unpacker = zlib.decompressobj(window_bits)
                try:
                    body += unpacker.decompress(data, MAX_BODY_BYTES + 1 - len(body))
                except zlib.error as exc:
                    if body:
                        return bytes(body)  # bytes after the end, which browsers ignore too
                    raise requests.exceptions.ContentDecodingError(str(exc)) from exc
                data = unpacker.unused_data  # a gzip file can have several members
                unpacker = None if unpacker.eof else unpacker
            if len(body) > MAX_BODY_BYTES:
                raise ResponseTooLarge(f"body over {MAX_BODY_BYTES} bytes")
    return bytes(body)


def _charset(declared: str | None) -> str:
    try:
        name = codecs.lookup(declared or "utf-8").name
    except (LookupError, ValueError):
        return "utf-8"
    return name if _PAGE_CHARSETS.fullmatch(name) else "utf-8"


def _read_body(response: requests.Response, deadline: float) -> bytes:
    def chunks() -> Iterator[bytes]:
        # read1 returns what has arrived, so the deadline is also checked for a site that drips bytes.
        # Older urllib3 lacks it. There the batch still ends on time, but the request thread lives on.
        read = getattr(response.raw, "read1", response.raw.read)
        while True:
            data = read(READ_BYTES, decode_content=False)
            if not data:
                return
            yield data
            if time.monotonic() > deadline:
                raise requests.exceptions.ReadTimeout("body not complete in time")

    try:
        return _unpack(chunks(), response.headers.get("Content-Encoding", "").strip().lower())
    except ReadTimeoutError as exc:
        raise requests.exceptions.ReadTimeout(str(exc)) from exc
    except HTTPError as exc:
        raise requests.exceptions.ConnectionError(str(exc)) from exc


class _TimedRequest:
    """The part of Future that sherlock uses, giving up at a deadline. Remembers its first outcome."""

    def __init__(self, future: concurrent.futures.Future, deadline: float) -> None:
        self._future = future
        self._deadline = deadline
        self._response: requests.Response | None = None
        self.error: Exception | None = None

    def result(self) -> requests.Response:
        if self._response is None and self.error is None:
            self._wait()
        if self.error is not None:
            raise self.error
        return self._response

    def _wait(self) -> None:
        try:
            self._response = self._future.result(timeout=max(0.0, self._deadline - time.monotonic()))
        except concurrent.futures.TimeoutError:
            self._future.cancel()  # a request still queued must not start later
            self.error = requests.exceptions.ReadTimeout("no answer in time")
        except requests.exceptions.RequestException as exc:
            self.error = exc
        except Exception as exc:
            # A redirect to a malformed URL ends in a ValueError or a urllib3 error. sherlock does not
            # catch those, so one site would lose its whole batch.
            self.error = requests.exceptions.RequestException(f"{type(exc).__name__}: {exc}")


def _limited_session(deadline: float) -> type:
    """sherlock's session class, with every response read within the limits."""

    def limit_body(response: requests.Response, *_args, **_kwargs) -> None:
        # Runs for each redirect too, before requests reads the body itself.
        try:
            response._content = b"" if response.is_redirect else _read_body(response, deadline)
        except Exception:
            response.close()  # drops the connection; the rest is never read
            raise
        if response.is_redirect:
            response.close()
        response._content_consumed = True
        # sherlock reads .text about seven times, after every time limit. Undecodable bytes make that slow
        # in some charsets, so decode once here. Never None: every .text would guess the charset.
        response._content = response._content.decode(_charset(response.encoding), "replace").encode("utf-8")
        response.encoding = "utf-8"
        if len(response._content) > MAX_BODY_BYTES:  # each undecodable byte becomes three
            raise ResponseTooLarge(f"text over {MAX_BODY_BYTES} bytes")

    class LimitedSession(upstream.SherlockFuturesSession):
        def request(self, method, url, hooks=None, *args, **kwargs):
            # Only encodings _unpack can read.
            headers = {**(kwargs.pop("headers", None) or {}), "Accept-Encoding": "gzip, deflate"}
            future = super().request(
                method, url, {"response": limit_body}, *args, **{**kwargs, "headers": headers, "stream": True}
            )
            return _TimedRequest(future, deadline)

    return LimitedSession


def _limited_sherlock(deadline: float):
    """upstream.sherlock with our session class.

    It builds its own session and offers no hook. This is a copy of the function that sees another class
    under that name, so nothing changes for other users of the module or for a scan in another thread.
    """
    original = upstream.sherlock
    names = {**original.__globals__, "SherlockFuturesSession": _limited_session(deadline)}
    return types.FunctionType(
        original.__code__, names, original.__name__, original.__defaults__, original.__closure__
    )


def _is_refusal_code(http_status: int) -> bool:
    return http_status in _REFUSAL_CODES or http_status >= 500


def _is_refusal(site: dict, http_status: int) -> bool:
    """sherlock reads any status but 2xx as "no account", also when the site refused to answer."""
    error_types = site["errorType"] if isinstance(site["errorType"], list) else [site["errorType"]]
    codes = site.get("errorCode") or []
    expected = codes if isinstance(codes, list) else [codes]
    return _is_refusal_code(http_status) and "message" not in error_types and http_status not in expected


def _outcome(site: dict, result: dict) -> str:
    status = result["status"].status
    if status is QueryStatus.CLAIMED:
        # An error page lacks a "message" site's "no such user" text, which sherlock takes for an account.
        return BLOCKED if _is_refusal_code(result["http_status"]) else FOUND
    if status is QueryStatus.ILLEGAL:
        return NOT_APPLICABLE
    if status is QueryStatus.WAF:
        return BLOCKED
    if status is QueryStatus.AVAILABLE:
        return BLOCKED if _is_refusal(site, result["http_status"]) else NOT_FOUND
    error = site["request_future"].error
    if isinstance(error, ResponseTooLarge):
        return TOO_LARGE
    return TIMEOUT if isinstance(error, requests.exceptions.Timeout) else ERROR


def _scan_batch(username: str, batch: dict, proxy: str | None, timeout: float, seconds: float) -> list[SiteResult]:
    # Copies: sherlock stores each response in the entry it is given.
    sites = {name: dict(info) for name, info in batch.items()}
    run = _limited_sherlock(time.monotonic() + seconds)
    results = run(username, sites, QueryNotify(), proxy=proxy, timeout=timeout)
    return [
        SiteResult(name, _outcome(sites[name], result), result["status"].site_url_user)
        for name, result in results.items()
    ]


def scan(
    username: str,
    site_data: dict,
    *,
    proxy: str | None = None,
    timeout: float,
    deadline: float = float("inf"),
) -> Iterator[SiteResult]:
    """Check username on every site, yielding results batch by batch.

    timeout is sherlock's, per request. After deadline (a time.time() value) no request starts or is
    waited for, and the sites left are NOT_ATTEMPTED or TIMEOUT. A batch that fails is reported as ERROR;
    if every batch fails, the last failure is raised, because then the fault is not a site's.
    """
    items = [(name, info) for name, info in site_data.items() if name not in _NEVER_QUERIED]
    batches = [dict(items[i : i + BATCH_SIZE]) for i in range(0, len(items), BATCH_SIZE)]
    failures = []
    for batch in batches:
        left = deadline - time.time()
        if left <= 0:
            yield from (SiteResult(name, NOT_ATTEMPTED) for name in batch)
            continue
        try:
            seconds = min(left, max(MIN_BATCH_SECONDS, BATCH_TIMEOUTS * timeout))
            results = _scan_batch(username, batch, proxy, timeout, seconds)
        except Exception as exc:
            logger.warning("%s of sherlock's sites failed together: %s: %s", len(batch), type(exc).__name__, exc)
            failures = [*failures, exc]
            results = [SiteResult(name, ERROR) for name in batch]
        finally:
            # A failed request leaves a reference cycle that holds the session and its threads.
            gc.collect()
        yield from results
    if failures and len(failures) == len(batches):
        raise failures[-1]


def _installed_sites(excluded: list[str]) -> dict:
    """The site list installed with sherlock, without adult sites and the excluded ones."""
    path = Path(upstream.__file__).parent / "resources" / "data.json"
    sites = json.loads(path.read_text(encoding="utf-8"))
    skip = {"$schema", *excluded}
    return {name: info for name, info in sites.items() if name not in skip and not info.get("isNSFW")}


def main() -> None:
    options = json.loads(sys.argv[1])
    sites = _installed_sites(options.pop("excluded"))
    for result in scan(options.pop("username"), sites, **options):
        line = f"[+] {result.site}: {result.url}" if result.outcome == FOUND else f"[-] {result.site}: {LINES[result.outcome]}"
        print(line, flush=True)


if __name__ == "__main__":
    exit_code = 0
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        main()
    except BaseException:
        traceback.print_exc()
        exit_code = 1
    sys.stderr.flush()
    # Not sys.exit(): Python would first wait for request threads that a dripping site can hold.
    os._exit(exit_code)
