"""Bounded-memory sherlock scans, with an explicit outcome for every site.

Two sherlock behaviours made runs die out of memory:

* it reads each response whole, however large. A site can answer with a gzip
  bomb (dmoj.ca does: 1 MB on the wire, 1 GB unpacked);
* it stores each response in the site catalog it is given. Reusing the catalog
  kept the responses, and 20 threads per call, alive for the whole run.
"""

from __future__ import annotations

import asyncio
import gc
import time
from collections.abc import Mapping
from concurrent.futures import Future
from dataclasses import dataclass, field
from datetime import datetime, timezone

import requests
from apify import Actor
from sherlock_project.notify import QueryNotify
from sherlock_project.result import QueryStatus
from sherlock_project.sherlock import SherlockFuturesSession, sherlock
from urllib3.exceptions import HTTPError, ReadTimeoutError

# Largest body kept per response, in decompressed bytes. The largest normal page
# in the catalog is about 1 MB.
MAX_BODY_BYTES = 5 * 1024 * 1024
READ_BYTES = 64 * 1024
# Longest time spent on one body. The request timeout below only limits the gap
# between two reads, so a site that drips bytes would otherwise never end.
MAX_BODY_SECONDS = 30
# Connect and between-reads timeout, passed to sherlock. A reachable site answers
# well within this; one that does not is not worth waiting for.
SITE_REQUEST_TIMEOUT_SECONDS = 10
# Hard limit for one chunk. Sites still busy then count as timed out; the answers of
# the others are kept. Covers what the two limits above miss, such as dripped headers.
CHUNK_SECONDS = 60

# Why a site gave no answer. None of these means "no account".
TOO_LARGE = "tooLarge"
TIMEOUT = "timeout"
BLOCKED = "blocked"
ERROR = "error"
NOT_ATTEMPTED = "notAttempted"
SKIP_REASONS = (TOO_LARGE, TIMEOUT, BLOCKED, ERROR, NOT_ATTEMPTED)

_REFUSAL_CODES = (403, 429)


class ResponseTooLarge(requests.exceptions.RequestException):
    """The decompressed body passed MAX_BODY_BYTES."""


@dataclass(frozen=True)
class ChunkResult:
    hits: tuple[dict, ...] = ()
    not_found: int = 0
    not_applicable: int = 0  # the site does not allow this username, so nothing was asked
    skipped: Mapping[str, str] = field(default_factory=dict)  # site name -> skip reason


def _too_large(size: int) -> bool:
    return size > MAX_BODY_BYTES


def _read_body(response: requests.Response) -> bytes:
    """Read the body, counting decompressed bytes as they arrive."""
    deadline = time.monotonic() + MAX_BODY_SECONDS
    body = bytearray()
    try:
        # read1 returns at most READ_BYTES unpacked bytes and does not wait to fill them.
        while data := response.raw.read1(READ_BYTES, decode_content=True):
            body += data
            if _too_large(len(body)):
                raise ResponseTooLarge(f"body over {MAX_BODY_BYTES} bytes")
            if time.monotonic() > deadline:
                raise requests.exceptions.ReadTimeout(f"body not complete after {MAX_BODY_SECONDS} s")
    except ReadTimeoutError as exc:
        raise requests.exceptions.ReadTimeout(str(exc)) from exc
    except HTTPError as exc:
        raise requests.exceptions.ConnectionError(str(exc)) from exc
    return bytes(body)


def _limit_body(response: requests.Response, *_args, **_kwargs) -> None:
    """Response hook, also run for each redirect: load the body before requests does, within the limits."""
    try:
        # requests keeps every hop of a redirect chain, and nothing reads their bodies.
        response._content = b"" if response.is_redirect else _read_body(response)
    except Exception:
        response.close()  # drops the connection; the rest of the body is never read
        raise
    if response.is_redirect:
        response.close()
    response._content_consumed = True
    response.encoding = response.encoding or "utf-8"  # else every .text guesses it, slowly
    response.checked_at = datetime.now(timezone.utc).isoformat()


class _TimedRequest:
    """The part of Future that sherlock uses, giving up at a deadline. Remembers its first outcome."""

    def __init__(self, future: Future, deadline: float) -> None:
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
        except TimeoutError:
            self._future.cancel()  # a request still queued must not start later
            self.error = requests.exceptions.ReadTimeout(f"no answer within {CHUNK_SECONDS} s")
        except Exception as exc:
            self.error = exc


_original_request = SherlockFuturesSession.request


def _limited_request(self, method, url, hooks=None, *args, **kwargs):
    future = _original_request(self, method, url, {"response": _limit_body}, *args, **{**kwargs, "stream": True})
    # sherlock() submits a whole chunk at once, so all its requests share this deadline.
    return _TimedRequest(future, time.monotonic() + CHUNK_SECONDS)


# sherlock() builds its own session and offers no hook, so its session class is patched.
SherlockFuturesSession.request = _limited_request


def _is_refusal(site: dict, http_status: int) -> bool:
    """sherlock reads any non-2xx status as "no account", also when the site refused to answer."""
    error_types = site["errorType"] if isinstance(site["errorType"], list) else [site["errorType"]]
    error_codes = site.get("errorCode") or []
    expected = error_codes if isinstance(error_codes, list) else [error_codes]
    is_refusal_code = http_status in _REFUSAL_CODES or http_status >= 500
    return is_refusal_code and "message" not in error_types and http_status not in expected


def _failure_reason(exc: Exception | None) -> str:
    if isinstance(exc, ResponseTooLarge):
        return TOO_LARGE
    return TIMEOUT if isinstance(exc, requests.exceptions.Timeout) else ERROR


def _skip_reason(site: dict, result: dict) -> str | None:
    """Why the site gave no answer, or None if it did."""
    status = result["status"].status
    if status is QueryStatus.WAF:
        return BLOCKED
    if status is QueryStatus.UNKNOWN:
        return _failure_reason(site["request_future"].error)
    if status is QueryStatus.AVAILABLE and _is_refusal(site, result["http_status"]):
        return BLOCKED
    return None


def _query(username: str, chunk: dict) -> ChunkResult:
    # Copies: sherlock writes each request into the entry it is given.
    sites = {name: dict(info) for name, info in chunk.items()}
    results = sherlock(username, sites, QueryNotify(), timeout=SITE_REQUEST_TIMEOUT_SECONDS)
    reasons = {name: _skip_reason(sites[name], result) for name, result in results.items()}
    statuses = {name: result["status"].status for name, result in results.items()}
    return ChunkResult(
        hits=tuple(
            {
                "username": username,
                "platform": name,
                "url": results[name]["status"].site_url_user,
                "checkedAt": sites[name]["request_future"].result().checked_at,
            }
            for name, status in statuses.items()
            if status is QueryStatus.CLAIMED
        ),
        not_found=sum(
            status is QueryStatus.AVAILABLE and reasons[name] is None for name, status in statuses.items()
        ),
        not_applicable=sum(status is QueryStatus.ILLEGAL for status in statuses.values()),
        skipped={name: reason for name, reason in reasons.items() if reason},
    )


def _query_and_release(username: str, chunk: dict) -> ChunkResult:
    try:
        return _query(username, chunk)
    finally:
        # A failed request leaves a reference cycle that holds the session and its threads.
        gc.collect()


def skip_all(chunk: dict, reason: str) -> ChunkResult:
    return ChunkResult(skipped=dict.fromkeys(chunk, reason))


async def scan_chunk(username: str, chunk: dict) -> ChunkResult:
    """Check username on each site of the chunk. Never raises: a failed chunk counts as skipped sites.

    A failed chunk is not retried, which would only wait on the same sites again.
    """
    try:
        return await asyncio.to_thread(_query_and_release, username, chunk)
    except Exception as exc:
        Actor.log.warning(f"{username}: chunk of {len(chunk)} site(s) failed: {type(exc).__name__}: {exc}")
        return skip_all(chunk, ERROR)
