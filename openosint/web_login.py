"""OPENOSINT_REQUIRE_LOGIN: HTTP Basic login in front of the whole web server (pure ASGI middleware).

On for every instance that is not bound to loopback, unless the operator switches it off; then the instance
stays restricted. Only the process's own bind address counts.
The password is OPENOSINT_SETUP_TOKEN; any user name works.
Every request needs it: pages, static files, docs, API and streams. The one exception is a liveness
probe, GET /api/health without credentials, which gets {"status": "ok"} and nothing else.

A signed-in request is the owner's, so web_server lifts the restriction of a public bind for it. The
mark it looks for is set here only, so without this middleware nothing is lifted.

The browser adds the credentials by itself, also to requests that another site causes. So every /api/*
request must carry REQUEST_HEADER too: a page of another site cannot set it without a CORS preflight,
which fails here. The Origin and Sec-Fetch-Site checks in request_guard.py still run behind this one, but
browsers leave those headers out of some requests over plain http.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import logging
import os
import re
import secrets

from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response

from openosint.config_store import config_path, read_config, write_config
from openosint.env import value_source

logger = logging.getLogger(__name__)

ENV_REQUIRE_LOGIN = "OPENOSINT_REQUIRE_LOGIN"
ENV_TOKEN = "OPENOSINT_SETUP_TOKEN"
REQUEST_HEADER = "X-OpenOSINT-Request"  # any value; static/api-header.js adds it
MIN_TOKEN_LENGTH = 32
FAILURE_INTERVAL_SECS = 0.1
MAX_WAITING_FAILURES = 500  # each holds a connection; the last one waits 50 seconds
FAILURE_LOG_SECS = 60.0
_GENERATED_TOKEN_BYTES = 32
_OFF_VALUES = frozenset({"0", "false", "no", "off"})
_HEALTH_PATH = "/api/health"
_API_PREFIX = "/api/"
_SIGNED_IN = "openosint.signed_in"
_WEBSOCKET_POLICY_VIOLATION = 1008
_CHALLENGE = {"WWW-Authenticate": 'Basic realm="OpenOSINT", charset="UTF-8"', "Cache-Control": "no-store"}
_SIGN_IN_MESSAGE = (
    "Sign in to OpenOSINT. The user name can be anything. The password is the value of "
    "OPENOSINT_SETUP_TOKEN on the server; if you did not set one, it was printed once in the "
    "server log at the first start.\n"
)


_COMMON_WORDS = ("password", "passw0rd", "openosint", "changeme", "letmein", "welcome", "secret", "admin", "token")
_KEY_ROWS = ("abcdefghijklmnopqrstuvwxyz", "01234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm")
_RUN_LENGTH = 4
_RUNS = frozenset(
    row[i : i + _RUN_LENGTH]
    for line in _KEY_ROWS
    for row in (line, line[::-1])
    for i in range(len(row) - _RUN_LENGTH + 1)
)
_MIN_UNPREDICTABLE_CHARS = 20
_MIN_DISTINCT_CHARS = 6
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]+")  # hex or base64url


def is_required(*, loopback_bind: bool) -> bool:
    """Unset: on, except on loopback. On for every value that does not clearly mean off, so a typo keeps it on."""
    setting = os.environ.get(ENV_REQUIRE_LOGIN, "").strip().lower()
    return setting not in _OFF_VALUES if setting else not loopback_bind


def is_signed_in(request: Request) -> bool:
    return request.scope.get(_SIGNED_IN) is True


def _is_guessable(token: str) -> bool:
    """Little is left of it without repetitions, common words, and runs like "1234" and "qwer".

    ponytail: catches lazy choices, not every weak password; a strength library if people need more.
    """
    rest = re.sub(r"(.{3,}?)\1+", r"\1", token.lower())
    for word in _COMMON_WORDS:
        rest = rest.replace(word, "")
    in_run = {i + k for i in range(len(rest)) if rest[i : i + _RUN_LENGTH] in _RUNS for k in range(_RUN_LENGTH)}
    rest = "".join(ch for i, ch in enumerate(rest) if i not in in_run)
    return len(rest) < _MIN_UNPREDICTABLE_CHARS or len(set(rest)) < _MIN_DISTINCT_CHARS


def _weakness(token: str) -> str | None:
    """What is wrong with a password that somebody chose; None if nothing is."""
    if len(token) < MIN_TOKEN_LENGTH:
        return f"is too short (at least {MIN_TOKEN_LENGTH} characters)"
    if not _TOKEN_RE.fullmatch(token):
        return "has characters other than letters, digits, - and _"
    if not (re.search("[A-Za-z]", token) and re.search("[0-9]", token)):
        return "does not have both letters and digits"
    return "is too easy to guess" if _is_guessable(token) else None


def _weak_token_message(weakness: str, source: str | None) -> str:
    if source == "config":
        where, remove = f"{config_path()}, in the data directory", "delete its line from that file"
        replace = f"Or set {ENV_TOKEN} in the environment, which wins over the file,"
    elif source == "legacy":
        where, remove = "the .env file that OpenOSINT loads at the start", "delete its line from that file"
        replace = "Or set it there"
    else:
        where, remove = "the environment (with Docker Compose: in .env next to docker-compose.yml)", "remove it there"
        replace = "Or set it there"
    return (
        f"{ENV_TOKEN} {weakness}. It is the password of this instance.\nIt is set in {where}.\n"
        f"To fix it, {remove} and start again: a password is then generated and printed once. "
        f"{replace} to the output of `openssl rand -hex 32`."
    )


def resolve_token() -> str:
    """The configured token, or one generated now, saved in the data directory and printed this once."""
    from_environment = os.environ.get(ENV_TOKEN, "").strip()
    token = from_environment or read_config().get(ENV_TOKEN, "").strip()
    if token:
        if weakness := _weakness(token):
            # The files are loaded into the environment at the start; value_source tells them apart.
            source = value_source(ENV_TOKEN) if from_environment else "config"
            raise SystemExit(_weak_token_message(weakness, source))
        return token
    token = secrets.token_hex(_GENERATED_TOKEN_BYTES)  # not base64url: 1 in 1,500 of those has no digit
    try:
        write_config({ENV_TOKEN: token})
    except OSError as exc:
        raise SystemExit(
            f"Could not save a generated password to {config_path()}: {exc.strerror or 'write failed'}. "
            f"Make the data directory writable, or set {ENV_TOKEN}."
        ) from None
    print(
        f"[*] Generated the password of this instance (any user name): {token}\n"
        f"[*] It is shown only this once and saved in {config_path()}.",
        flush=True,
    )
    return token


def _password(headers: Headers) -> str | None:
    """The password of a well-formed Basic header, else None. Two such headers are malformed."""
    values = headers.getlist("authorization")
    if len(values) != 1:
        return None
    scheme, _, encoded = values[0].partition(" ")
    if scheme.lower() != "basic":
        return None
    try:
        _, colon, password = base64.b64decode(encoded.strip(), validate=True).decode("utf-8").partition(":")
    except (binascii.Error, ValueError):
        return None
    return password if colon else None


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8", "surrogatepass")).digest()


class FailureQueue:
    """One queue for the replies to all failed attempts: they leave one at a time, FAILURE_INTERVAL_SECS apart.

    ponytail: this slows down simple guessing, it is no cap. A right password never waits, so a guesser can
    give up on every answer that is not quick; and when the queue is full, replies are sent at once, because
    a stranger must not be able to use up memory. The strength of the password is the protection.
    """

    def __init__(self) -> None:
        self._turn = asyncio.Lock()
        self._waiting = 0
        self._unlogged = 0

    async def wait(self) -> None:
        self._count()
        if self._waiting >= MAX_WAITING_FAILURES:
            return
        self._waiting += 1
        try:
            async with self._turn:
                await asyncio.sleep(FAILURE_INTERVAL_SECS)
        finally:
            self._waiting -= 1

    def _count(self) -> None:
        if not self._unlogged:
            asyncio.get_running_loop().call_later(FAILURE_LOG_SECS, self._log)
        self._unlogged += 1

    def _log(self) -> None:
        logger.warning("Failed sign-in attempts in the last %d seconds: %d", FAILURE_LOG_SECS, self._unlogged)
        self._unlogged = 0


class LoginMiddleware:
    """Must be the outermost middleware: nothing may answer before it.

    The password is checked first, so no number of failed attempts by others can keep the owner out.
    """

    def __init__(self, app, *, token: str):
        self.app = app
        self._token_digest = _digest(token)
        self._failures = FailureQueue()

    async def _refusal(self, request: Request) -> Response | None:
        """The response for a request that may not pass; None when it may."""
        if "authorization" not in request.headers:  # the browser's first request: not a guess
            if request.url.path == _HEALTH_PATH and request.method == "GET":
                return JSONResponse({"status": "ok"})
            return PlainTextResponse(_SIGN_IN_MESSAGE, status_code=401, headers=_CHALLENGE)
        password = _password(request.headers)
        if password is None or not secrets.compare_digest(_digest(password), self._token_digest):
            await self._failures.wait()
            return PlainTextResponse(_SIGN_IN_MESSAGE, status_code=401, headers=_CHALLENGE)
        if request.scope["path"].startswith(_API_PREFIX) and not request.headers.get(REQUEST_HEADER):
            message = f"API requests need the header {REQUEST_HEADER}: 1. It shows that no other site sent them."
            return JSONResponse({"status": "error", "message": message}, status_code=403)
        return None

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":  # there is no WebSocket route; a future one needs its own Origin check
            await send({"type": "websocket.close", "code": _WEBSOCKET_POLICY_VIOLATION})
            return

        refusal = await self._refusal(Request(scope))
        if refusal is not None:
            await refusal(scope, receive, send)
            return

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["X-Frame-Options"] = "DENY"
            await send(message)

        await self.app({**scope, _SIGNED_IN: True}, receive, send_with_headers)
