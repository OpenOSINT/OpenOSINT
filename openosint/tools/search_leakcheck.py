# openosint/tools/search_leakcheck.py
"""
LeakCheck integration module.

Two modes. Without a key: the public API (email and username), which names the exposed field types and
the sources, never values. With the user's own LEAKCHECK_API_KEY: the Pro API v2 (also phone and domain),
which returns records. Passwords are never shown, in any form.

Rate limits: https://docs.leakcheck.io/overview. Error codes: https://docs.leakcheck.io/errors.
Sponsored integration.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
import time
from collections.abc import Callable
from urllib.parse import quote

import requests

from openosint import __version__, validate
from openosint.proxy import ProxyConfigError, get_requests_proxies
from openosint.regexes import detect_entity_kind
from openosint.settings_catalog import key_links, missing_keys_message
from openosint.tools.exceptions import OSINTError, ToolExecutionError
from openosint.utils import network_reason

logger = logging.getLogger(__name__)

KEY_ENV = "LEAKCHECK_API_KEY"
SEARCH_TYPES = ("auto", "email", "username", "phone", "domain")
# The search_type parameter, the same in the agent, the MCP server and the web chat.
SEARCH_TYPE_SCHEMA = {
    "type": "string",
    "enum": list(SEARCH_TYPES),
    "description": (
        "What the query is. 'auto' (default) detects it; set it when that would be wrong, "
        "for example 'username' for a username that looks like a domain."
    ),
}
DEFAULT_LIMIT = 20
MAX_LIMIT = 1000

_PUBLIC_URL = "https://leakcheck.io/api/public"
_PRO_URL = "https://leakcheck.io/api/v2/query/"
_DEFAULT_TIMEOUT = 30
_MIN_QUERY_LENGTH = 3
_KEYLESS_TYPES = ("email", "username")
_MAX_VALUE_LENGTH = 200
_MAX_BODY_BYTES = 5_000_000  # after decompression; the largest reply seen was 0.42 MB, for 2,071 rows
_CHUNK_BYTES = 65_536
_PUBLIC_COUNT_CAP = 1000  # usernames only; the count for an email is exact
_PUBLIC_MODE = "public API, without a key"

_HEADER_SAFE_RE = re.compile(r"[\x21-\x7e]+")  # the key's real format is not documented
_EMAIL_HASH_RE = re.compile(r"[0-9a-fA-F]{24}|[0-9a-fA-F]{64}")
_PHONE_DIGITS_RE = re.compile(r"[0-9]{6,}")

_FLAGS = ("unverified", "passwordless", "compilation")
# The fields LeakCheck documents. Rows also carry others (seen: ssn, ip, city): named, never shown.
_SHOWN_FIELDS = (
    "email", "username", "name", "first_name", "last_name", "dob", "address", "zip", "phone", "collected",
)
_NOT_DATA = ("source", "fields")
# Never shown, even if LeakCheck documents them one day: passwords, government IDs, payment cards, bank details.
_NEVER_SHOWN_RE = re.compile(
    r"pass|pwd|hash|salt|ssn|social_?sec|tax|vat|national_?id|identity|id_?(num|no|card|doc)|licen[cs]e"
    r"|card|cvv|cvc|iban|bank|swift|routing|sort_?code|account_?n"
    r"|(^|_)(tin|nin|pan|pin|bic|cc|ccn|cpf|dni|nif|nie|inn|snils|pesel|curp|nric|aadhaar)(_|\d|$)",
    re.IGNORECASE,
)


class _Throttle:
    """Spaces the starts of requests, for every thread of this process."""

    # ponytail: one process only; several OpenOSINT processes with one key can still get a 429.
    def __init__(
        self, interval: float, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep
    ) -> None:
        self.interval = interval
        self._clock, self._sleep = clock, sleep
        self._lock = threading.Lock()
        self._next = float("-inf")

    def wait(self) -> None:
        with self._lock:
            now = self._clock()
            start = max(now, self._next)
            self._next = start + self.interval
        if start > now:
            self._sleep(start - now)


# 1 and 3 requests per second, with a margin: the network does not keep our spacing exactly.
_PUBLIC_THROTTLE = _Throttle(1.1)
_PRO_THROTTLE = _Throttle(0.35)


def _detect(value: str) -> str:
    kind = "email" if "@" in value else detect_entity_kind(value)
    if kind == "person" and re.fullmatch(r"[\d ().+-]+", value):
        return "phone"  # "+39 040 123456": the spaces made it look like a full name
    if kind not in SEARCH_TYPES:
        shown = {"person": "a full name", "ip": "an IP address", "url": "a URL", "hash": "a hash"}.get(kind, kind)
        raise validate.InvalidInput(
            f"Invalid LeakCheck query: this looks like {shown}. Enter an email address, a username, a phone number or a domain."
        )
    return kind


def _resolve(query: str, search_type: str) -> tuple[str, str]:
    """(value to send, type). Raises InvalidInput before anything is requested."""
    if search_type not in SEARCH_TYPES:
        raise validate.InvalidInput(f"Invalid search type: use one of {', '.join(SEARCH_TYPES)}.")
    value = query.strip(" ")
    if len(value) < _MIN_QUERY_LENGTH:
        raise validate.InvalidInput(f"Invalid LeakCheck query: enter at least {_MIN_QUERY_LENGTH} characters.")
    kind = _detect(value) if search_type == "auto" else search_type
    value = getattr(validate, kind)(value)
    return (re.sub(r"\D", "", value) if kind == "phone" else value), kind


def _type_line(kind: str, search_type: str) -> str:
    how = "detected from the query" if search_type == "auto" else "as requested"
    return (
        f"[LeakCheck] Searched as: {kind} ({how}). To search another type, set it: "
        "--type on the command line, search_type in the AI and MCP tools."
    )


def _error_reason(status: int, body: object, kind: str | None) -> str:
    """Our own words for a refused request; LeakCheck's text could repeat the key or the query."""
    # A key in the wrong format gets a 400, a well-formed unknown key a 401.
    told = str(body.get("error", "")).lower() if isinstance(body, dict) else ""
    if status == 401 or (status == 400 and "x-api-key" in told):
        return "LeakCheck did not accept the API key."
    if status == 403 and "limit" in told:
        return "the query quota of your LeakCheck plan is used up."
    if status == 403 and kind == "domain":
        return "domain search needs LeakCheck's Enterprise plan."
    if status == 403 and "plan" in told:
        return "this lookup needs an active paid plan."
    if status == 429:
        return "LeakCheck's rate limit was exceeded. Wait a moment, then run this again."
    return f"LeakCheck returned HTTP {status}."


def _read_json(response: requests.Response) -> object:
    """The decoded body, or None if it is not JSON. Stops reading at the maximum size."""
    raw = bytearray()
    for chunk in response.iter_content(_CHUNK_BYTES):
        raw += chunk
        if len(raw) > _MAX_BODY_BYTES:
            raise ToolExecutionError(f"LeakCheck's reply was larger than {_MAX_BODY_BYTES // 1_000_000} MB, so it was not used.")
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _get(url: str, params: dict, headers: dict, timeout: int) -> object:
    try:
        with requests.get(
            url,
            params=params,
            headers={"User-Agent": f"OpenOSINT/{__version__}", "Accept": "application/json", **headers},
            timeout=timeout,
            proxies=get_requests_proxies(),
            allow_redirects=False,  # requests would send X-API-Key on to another host
            stream=True,
        ) as response:
            status, body = response.status_code, _read_json(response)
    except requests.RequestException as exc:
        raise OSINTError(f"Network error querying LeakCheck: {network_reason(exc)}") from exc
    if status != 200:
        raise ToolExecutionError(_error_reason(status, body, params.get("type")))
    return body


def _is_public_not_found(body: object) -> bool:
    """LeakCheck's normal reply for an unknown target. Any other success: false means it did not accept the value."""
    if not isinstance(body, dict) or body.get("success") is not False:
        return False
    return str(body.get("error")).strip().casefold() == "not found"


def _require_answer(body: object, list_name: str) -> list[dict]:
    """The rows or sources of a usable reply. ``found`` and the list must agree."""
    if isinstance(body, dict) and body.get("success") is False:
        raise ToolExecutionError("LeakCheck did not accept this value, so nothing is known about this target.")
    found = body.get("found") if isinstance(body, dict) and body.get("success") is True else None
    if isinstance(found, int) and not isinstance(found, bool):
        items = body.get(list_name, [] if found == 0 and list_name == "sources" else None)
        if isinstance(items, list) and all(isinstance(i, dict) for i in items) and bool(items) == (found > 0) and found >= 0:
            return items
    raise ToolExecutionError("LeakCheck returned an empty or unexpected reply, so nothing is known about this target.")


def _clean(value: object) -> str:
    """One printable line: a record must not be able to add lines or terminal codes to the output."""
    if isinstance(value, list):
        return ", ".join(map(_clean, value))
    if isinstance(value, dict):
        return "[not shown]"  # its inner names are not checked against the never-shown list
    text = " ".join("".join(c if c.isprintable() else " " for c in str(value)).split())
    return text if len(text) <= _MAX_VALUE_LENGTH else f"{text[:_MAX_VALUE_LENGTH]}… (shortened)"


def _source_line(name: object, date: object) -> str:
    return f"[LeakCheck] Source: {_clean(name or 'not named')} ({_clean(date) if date else 'no date given'})"


def _is_never_shown(name: str) -> bool:
    return bool(_NEVER_SHOWN_RE.search(re.sub(r"[\W_]+", "_", re.sub(r"(?<=[a-z])(?=[A-Z])", "_", name))))


def _row_lines(row: dict) -> list[str]:
    source = row.get("source") if isinstance(row.get("source"), dict) else {}
    lines = [_source_line(source.get("name"), source.get("breach_date"))]
    flags = [f"{name}: {_clean(source[name])}" for name in _FLAGS if source.get(name) is not None]
    details = [", ".join(flags)] if flags else []
    if isinstance(row.get("fields"), list):
        details.append(f"fields: {_clean(row['fields'])}")
    hidden = sorted(name for name in row if _is_never_shown(name))
    details += [f"{name}: {_clean(row[name])}" for name in _SHOWN_FIELDS if row.get(name) and name not in hidden]
    details += [f"{_clean(name)}: [hidden]" for name in hidden]
    others = sorted(_clean(name) for name in row if name not in (*_SHOWN_FIELDS, *_NOT_DATA, *hidden))
    if others:
        details.append(f"{', '.join(others)}: [not shown]")
    return lines + [f"[LeakCheck]   {detail}" for detail in details]


def _format_public(body: dict, sources: list[dict], kind: str, limit: int) -> list[str]:
    fields, found = body.get("fields"), body["found"]
    note = " (the public endpoint may cap this count)" if kind == "username" and found == _PUBLIC_COUNT_CAP else ""
    lines = [
        f"[LeakCheck] Matches: {found}{note}",
        f"[LeakCheck] Exposed field types: {_clean(fields) if isinstance(fields, list) and fields else 'not given'}",
        *(_source_line(s.get("name"), s.get("date")) for s in sources[:limit]),
    ]
    if len(sources) > limit:
        lines.append(f"[LeakCheck] Showing {limit} of the {len(sources)} sources. Raise the limit to see more.")
    return lines


def _format_pro(rows: list[dict], kind: str, limit: int) -> list[str]:
    """Only the rows shown leave this function. The API's limit counts matched addresses, not rows, so an
    email search returns every row for that address."""
    shown = rows[:limit]
    lines = [
        f"[LeakCheck] Rows returned by the source: {len(rows)}. Rows shown: {len(shown)}.",
        *(line for row in shown for line in _row_lines(row)),
    ]
    if len(rows) > limit:
        lines.append("[LeakCheck] Raise the limit to see more.")
    elif len(rows) == limit and kind != "email":
        lines.append(f"[LeakCheck] LeakCheck was asked for at most {limit} matches. There may be more.")
    return lines


def _lookup(value: str, kind: str, key: str, limit: int, timeout: int) -> tuple[str, list[str]]:
    """(mode, result lines); no lines when nothing was found."""
    if not key:
        _PUBLIC_THROTTLE.wait()
        body = _get(_PUBLIC_URL, {"check": value}, {}, timeout)
        sources = [] if _is_public_not_found(body) else _require_answer(body, "sources")
        mode = f"{_PUBLIC_MODE} (names sources and field types, never values)"
        return mode, _format_public(body, sources, kind, limit) if sources else []
    _PRO_THROTTLE.wait()
    body = _get(_PRO_URL + quote(value, safe=""), {"type": kind, "limit": limit}, {"X-API-Key": key}, timeout)
    rows = _require_answer(body, "result")
    quota = body.get("quota")
    mode = "Pro API v2, with your API key" + (f". Quota left: {quota}" if isinstance(quota, int) else "")
    return mode, _format_pro(rows, kind, limit) if rows else []


def _check_settings(key: str, limit: int) -> None:
    if key and not _HEADER_SAFE_RE.fullmatch(key):
        raise OSINTError(f"{KEY_ENV} contains a space, a line break or a non-ASCII character. Copy the key again.")
    if not 1 <= limit <= MAX_LIMIT:
        raise validate.InvalidInput(f"Invalid limit: use a number from 1 to {MAX_LIMIT}.")


def with_key_offer(result: str) -> str:
    """For the text a person reads in the CLI or an MCP client: after keyless matches, where to get full records.

    Not part of the result itself, so it never reaches the graph, the list of checks, the AI agent or the web page.
    """
    if not result.startswith(f"[LeakCheck] Mode: {_PUBLIC_MODE}"):
        return result
    return f"{result}\nFull records with your own key: {key_links([KEY_ENV])[0]['url']}"


async def run_leakcheck_osint(
    query: str,
    search_type: str = "auto",
    timeout_seconds: int = _DEFAULT_TIMEOUT,
    *,
    api_key: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> str:
    """
    Look up an email, username, phone number or domain in LeakCheck's breach data.

    ``api_key``: None reads ``LEAKCHECK_API_KEY``; an empty string forces the keyless public API, which
    takes emails and usernames only. ``limit`` caps the rows (or keyless sources) that are shown.

    Returns
    -------
    str
        Formatted result string or descriptive error message.
    """
    key = os.environ.get(KEY_ENV, "") if api_key is None else api_key
    try:
        _check_settings(key, limit)
        value, kind = _resolve(query, search_type)
        type_line = _type_line(kind, search_type)
        if not key and kind not in _KEYLESS_TYPES:
            note = "Email and username lookups work without a key."
            return "\n".join([missing_keys_message("search_leakcheck", [KEY_ENV]), note, type_line])
        if not key and _EMAIL_HASH_RE.fullmatch(value):
            raise validate.InvalidInput(
                "Invalid LeakCheck query: without a key, LeakCheck reads 24 or 64 hexadecimal characters as an "
                "email hash, not as a username. Hash lookups are not supported."
            )
        if not key and kind == "username" and _PHONE_DIGITS_RE.fullmatch(value):
            raise validate.InvalidInput(
                "Invalid LeakCheck query: without a key, LeakCheck reads 6 or more digits as a phone number, "
                "not as a username. This username can be searched with your own key."
            )
        logger.info("Starting LeakCheck lookup for: %s", value)
        mode, found = await asyncio.to_thread(_lookup, value, kind, key, limit, timeout_seconds)
        logger.info("LeakCheck lookup complete for: %s", value)
        head = [f"[LeakCheck] Mode: {mode}", type_line]
        return "\n".join([*head, *found] if found else [f"No matches in LeakCheck for '{value}'.", *head])
    except (OSINTError, ProxyConfigError) as exc:
        logger.info("LeakCheck lookup failed: %s", exc)
        return f"Scan error: {exc}"
    except Exception as exc:
        # The type only: the text of an unexpected error could quote a record.
        logger.error("Unexpected error during LeakCheck lookup: %s", type(exc).__name__)
        return f"Internal error: {type(exc).__name__} during the LeakCheck lookup."
