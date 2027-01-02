# openosint/web_server.py
"""
OpenOSINT Web Server — FastAPI REST + SSE backend.

Routes:
  GET  /                       serve web/index.html
  GET  /api/health             version + setup status
  GET  /api/tools              tool catalog with availability
  POST /api/run/{tool_name}    run tool, return full result
  GET  /api/stream/{tool_name} stream output via Server-Sent Events
  POST /api/chat               AI chat with tool_use (SSE)
  POST /api/setup              save API keys to .env (localhost only)
  GET  /docs/*                 docs/ static files (mounted)
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import ipaddress
import json
import logging
import os
import re
import secrets
import socket
import sys
import time
from collections import OrderedDict
from collections import deque as _deque
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Literal
from urllib.parse import urlparse as _urlparse

import requests as _requests

try:
    import httpx as _httpx
except ImportError:
    _httpx = None  # type: ignore

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from openosint.agent import default_anthropic_model
from openosint import board_invite, investigation_only, providers
from openosint.brightdata import LINK_PLACEHOLDER, resolve, set_surface
from openosint.checks_report import (
    ALL_REMOVED,
    NO_TEXT,
    Check,
    ClaimFilter,
    checks_from_text,
    failure_line,
    filtered,
    lost,
    narrative_of,
    preamble,
    target_of,
)
from openosint.model_errors import CUT_OFF, is_cut_off, reason, safe_url, status_reason
from openosint.env import load_env_or_exit
from openosint import web_login
from openosint.local_docs import LocalDocs
from openosint.local_docs import not_included as docs_not_included
from openosint.tools.generate_dorks import run_dork_osint
from openosint.tool_policy import (
    ENV_ALLOW_ACTIVE,
    TOOL_POLICY,
    ToolBudget,
    describe,
    disabled_result,
    env_allows_active,
    filter_definitions,
    is_tool_enabled,
    label,
    max_tool_calls,
    forced_passive,
    is_forced_passive,
)
from openosint.tools.scrape_url import run_scrape_url_osint
from openosint.tools.search_abuseipdb import run_abuseipdb_osint
from openosint.tools.search_breach import run_breach_osint
from openosint.tools.search_censys import run_censys_osint
from openosint.tools.search_dns import run_dns_osint
from openosint.tools.search_domain import run_domain_osint
from openosint.tools.search_dorks_live import run_dorks_live_osint
from openosint.tools.search_email import run_email_osint
from openosint.tools.search_footprint import run_footprint_osint
from openosint.tools.search_gdelt_geo import run_gdelt_geo_osint, split_geojson_fence
from openosint.tools.search_github import run_github_osint
from openosint.tools.search_ip import run_ip_osint
from openosint.tools.search_ip2location import run_ip2location_osint
from openosint.tools.search_leakcheck import KEY_ENV as LEAKCHECK_KEY_ENV
from openosint.tools.search_leakcheck import SEARCH_TYPE_SCHEMA, run_leakcheck_osint
from openosint.tools.search_paste import run_paste_osint
from openosint.tools.search_phone import run_phone_osint
from openosint.tools.search_rdap import run_rdap_osint
from openosint.tools.search_shodan import run_shodan_osint
from openosint.tools.search_username import run_username_osint
from openosint.tools.search_virustotal import run_virustotal_osint
from openosint.tools.search_whois import run_whois_osint
from openosint import __version__ as _VERSION
from openosint.config_store import config_path, read_config, validate_pair, write_config
from openosint.env import mark_saved, value_source
from openosint.paths import home_dir
from openosint.regexes import EMAIL_FIND_RE
from openosint.request_guard import RequestGuardMiddleware
from openosint.settings_catalog import (
    SAVEABLE_NAMES,
    SETTING_NAMES,
    key_links,
    parse_key_required,
    public_catalog,
)
from openosint.outcome import Outcome, classify
from openosint.url_credentials import hide_in_logs, refusal
from openosint.utils import find_binary
logger = logging.getLogger(__name__)

_ROOT = Path(__file__).parent.parent

# Web assets: prefer the package-relative path (pip install) with project-root fallback (dev/editable)
_PACKAGE_WEB = Path(__file__).parent / "web"
_WEB_DIR = _PACKAGE_WEB if _PACKAGE_WEB.exists() else _ROOT / "web"

load_env_or_exit()

# ---------------------------------------------------------------------------
# Demo mode / proxy / CORS config
# ---------------------------------------------------------------------------

# When True: no DB writes, no analytics.  api_keys are never logged regardless.
#
# DEMO_MODE is a network-exposure invariant, not an opt-in flag: whether a
# locally-held provider key (an operator's, or a self-hoster's own) may be
# used to serve a request depends on whether this process is reachable from
# anywhere but the machine it's running on — not on whether anyone remembered
# to set an env var. A self-hosted install bound to loopback with keys in its
# own .env is normal operation and gets no restriction, env var or not. A
# process bound to any other interface — including one we can't identify as
# loopback — never uses a locally-held key to serve a request; callers supply
# their own, or the tool is unavailable. See .claude/LEGAL_CONTEXT.md §8 and
# legal/INCIDENT-NOTES.md for why this replaced an env-var-only gate.
_SAFE_BIND_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})


def _is_loopback_host(host: str | None) -> bool:
    """True only for an exact, known loopback address.

    None (bind address undeterminable — e.g. `create_app()` invoked directly
    as a uvicorn --factory target, bypassing serve_async()/run_server()) or
    anything else, including "0.0.0.0" or a real interface IP, is NOT
    loopback. Ambiguity fails closed to "not loopback" — see module note above.
    """
    return host is not None and host.strip() in _SAFE_BIND_HOSTS


def _env_forces_demo_mode() -> bool:
    """OPENOSINT_DEMO_MODE can only ADD restriction, never remove it.

    A non-loopback bind is always restricted regardless of this var — that
    safety no longer depends on anyone setting it. A recognized true-ish
    value forces restriction even on loopback (e.g. to rehearse demo
    behavior locally). Anything else — unset, malformed, or an explicit
    false-ish value — adds no restriction of its own.
    """
    return os.getenv("OPENOSINT_DEMO_MODE", "").strip().lower() in ("1", "true", "yes", "on")


def _compute_web_surface(host: str | None) -> str:
    """The Bright Data link surface: loopback -> webui; any other network-exposed server (or an
    undeterminable bind) -> webui-remote."""
    return "webui" if _is_loopback_host(host) else "webui-remote"


def _compute_demo_mode(host: str | None) -> bool:
    """The network-exposure invariant described above, as a pure function of
    the bind address (plus the tighten-only env override)."""
    return not _is_loopback_host(host) or _env_forces_demo_mode()


def _compute_demo_reason(host: str | None) -> str:
    """Why DEMO_MODE is on: the bind address if that is what restricts, else the env override."""
    if not _is_loopback_host(host):
        return "this instance is not bound to loopback"
    if _env_forces_demo_mode():
        return "demo mode is forced by OPENOSINT_DEMO_MODE"
    return ""


# Set for real by create_app(host=...) before routes are built; None here
# means "undetermined" until then, which _compute_demo_mode treats as
# not-loopback (restricted) — see _is_loopback_host.
DEMO_MODE: bool = _compute_demo_mode(None)
DEMO_REASON: str = _compute_demo_reason(None)
# Set by create_app(host=...) too: whether LoginMiddleware is in front of every route.
LOGIN_REQUIRED: bool = False

# Trust CF-Connecting-IP / X-Forwarded-For for rate limiting only when
# explicitly enabled — prevents IP spoofing in local dev.
TRUSTED_PROXY: bool = os.getenv("TRUSTED_PROXY", "").lower() in ("1", "true", "yes")

# Deliberately NOT the same flag as TRUSTED_PROXY above. TRUSTED_PROXY only
# changes which IP string gets attributed to a request for rate-limit
# bucketing — a wrong value there means someone's rate limit resets a bit
# early or late. This flag gates whether a locally-held provider key may be
# used at all, the same invariant DEMO_MODE enforces for bind address. Those
# are different stakes: an operator who set TRUSTED_PROXY=true purely to get
# correct rate-limit IPs never consented to that also unlocking credentialed
# access for anyone the proxy relays, so it gets its own explicit opt-in.
# See the README's deployment-guidance section.
OPENOSINT_TRUSTED_PROXY: bool = os.getenv("OPENOSINT_TRUSTED_PROXY", "").strip().lower() in (
    "1", "true", "yes", "on",
)

# Headers whose mere presence means "a proxy sits in front of this
# connection" — GHSA-cqr4-hcfp-m6m4's exact concern, extended from
# /api/setup (_is_loopback_request above) to every credentialed-tool and
# chat gate. Content is never trusted for identity (see
# _get_client_ip's TRUSTED_PROXY-gated use for that); only presence is used
# here, to decide whether a loopback bind can still be assumed private.
_FORWARDING_HEADER_NAMES: tuple[str, ...] = (
    "x-forwarded-for", "x-forwarded-proto", "x-forwarded-host", "forwarded", "cf-connecting-ip", "x-real-ip",
)

_FORWARDED_PARAM_RE = re.compile(r'(proto|host)="?([^;,"\s]+)"?', re.IGNORECASE)


def _request_carries_forwarding_signals(request: "Request") -> bool:
    """True if this request looks like it was relayed by a reverse proxy.

    A loopback bind means the OS only accepted this TCP connection from the
    same machine — but an on-host or sidecar proxy relaying a public request
    looks identical at that layer. Any of these headers is the signal that
    distinguishes "actually private" from "looks private because nothing
    terminates in front of it but a proxy that does." X-Forwarded-Host is
    the "proxy-set host that differs from the bind" case specifically — a
    proxy typically rewrites the raw Host header to its own upstream target
    and preserves the original request's host in this header instead, so
    the raw Host header itself is not a reliable signal (a test harness or
    a client's own choice of hostname varies it for reasons having nothing
    to do with proxying) and is deliberately not checked here.
    """
    headers = request.headers
    return any(name in headers for name in _FORWARDING_HEADER_NAMES)


def _forwarding_headers_look_inconsistent(request: "Request") -> bool:
    """True if a forwarding header disagrees with itself — more than one
    distinct scheme/host value where a single trusted hop would add exactly
    one. This is checked regardless of OPENOSINT_TRUSTED_PROXY: declaring
    trust in a proxy is not the same as trusting headers that contradict
    each other, and a forwarding header may only ever add restriction,
    never remove it.
    """
    for header_name in ("x-forwarded-proto", "x-forwarded-host"):
        values = {v.strip().lower() for v in request.headers.get(header_name, "").split(",") if v.strip()}
        if len(values) > 1:
            return True
    forwarded = request.headers.get("forwarded", "")
    if forwarded:
        by_param: dict[str, set[str]] = {}
        for param, value in _FORWARDED_PARAM_RE.findall(forwarded):
            by_param.setdefault(param.lower(), set()).add(value.lower())
        if any(len(values) > 1 for values in by_param.values()):
            return True
    return False


_proxy_warning_emitted = False


def _request_restriction(request: "Request") -> tuple[bool, str]:
    """Whether THIS request must be treated as demo-restricted, and why.

    DEMO_MODE (bind address, computed once at startup) is the static floor —
    never loosened here. On top of it: a loopback bind can still be reached
    through an on-host reverse proxy, so a request carrying forwarding
    signals is treated as public unless OPENOSINT_TRUSTED_PROXY is declared,
    and internally inconsistent forwarding headers are treated as public
    even then. The reason is returned so the caller sees why, rather than a
    silent, unexplained restriction.

    A request that passed the login (OPENOSINT_REQUIRE_LOGIN) is the owner's, whatever the bind address
    or proxy, so only OPENOSINT_DEMO_MODE still restricts it.
    """
    if web_login.is_signed_in(request) and not _env_forces_demo_mode():
        return False, ""
    if DEMO_MODE:
        return True, DEMO_REASON or "demo mode"
    if _forwarding_headers_look_inconsistent(request):
        return True, "forwarding headers on this request are internally inconsistent"
    if _request_carries_forwarding_signals(request):
        global _proxy_warning_emitted
        if not OPENOSINT_TRUSTED_PROXY:
            if not _proxy_warning_emitted:
                _proxy_warning_emitted = True
                logging.getLogger(__name__).warning(
                    "Bound to loopback but received a request carrying proxy-forwarding "
                    "headers, with no OPENOSINT_TRUSTED_PROXY declared. If this instance is "
                    "served through a reverse proxy, it is reachable by others even though "
                    "it looks private from here — see the README's deployment-guidance "
                    "section before setting OPENOSINT_TRUSTED_PROXY=true."
                )
            return True, (
                "this request arrived carrying proxy-forwarding headers, but no trusted-proxy "
                "configuration is declared (set OPENOSINT_TRUSTED_PROXY=true only if this "
                "instance is deliberately served through a reverse proxy — see the README)"
            )
    return False, ""


_RAW_ORIGINS: str = os.getenv(
    "DEMO_ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:8000"
)
_ALLOWED_ORIGINS: list[str] = [o.strip() for o in _RAW_ORIGINS.split(",") if o.strip()]

# ---------------------------------------------------------------------------
# In-process sliding-window rate limiter (keyless tools only)
# ---------------------------------------------------------------------------

_RATE_STORE: dict[str, "_deque[float]"] = {}
_MAX_IP_BUCKETS: int = int(os.getenv("RATE_LIMIT_MAX_IPS", "10000"))
_RL_WINDOW_SECS: float = float(os.getenv("RATE_LIMIT_WINDOW", "60"))
_RL_MAX_REQS: int = int(os.getenv("RATE_LIMIT_MAX", "30"))

# Tools that need no API key and are therefore cheaply spammable. The binary-backed
# ones (holehe/sherlock/sublist3r) are the most expensive: each call fans out to
# dozens of third-party sites or a subprocess.
_KEYLESS_TOOLS: frozenset[str] = frozenset(
    {
        "search_whois",
        "search_dns",
        "generate_dorks",
        "search_ip",
        "search_paste",
        "search_rdap",
        "search_gdelt_geo",
        "search_github",
        "search_email",
        "search_username",
        "search_domain",
        "search_leakcheck",
    }
)

# Never run for a restricted request, with or without a key.
_BREACH_TOOLS: frozenset[str] = frozenset({"search_breach", "search_leakcheck"})

# ---------------------------------------------------------------------------
# Globe basemap tile proxy — GET /api/tiles/{z}/{x}/{y}.
#
# The browser never talks to EOX (or any CDN) directly: this app fetches the
# tile server-side and streams it back, same "zero third-party requests"
# invariant as the vendored Alpine/Tailwind/Cytoscape/MapLibre assets. Tiles
# are a fixed, historical (2020) imagery composite — they never change — so
# an in-process cache with no TTL is correct, just size-bounded.
# ponytail: single-process LRU dict; move to a real cache if this ever runs
# behind multiple worker processes.
_EOX_TILE_URL = "https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2020_3857/default/g/{z}/{y}/{x}.jpg"
_TILE_CACHE_MAX = 2000
_TILE_CACHE_CONTROL = "public, max-age=31536000, immutable"
# 4^z tiles per zoom level — hard cost ceiling, matches maxzoom on the
# client's raster source (see globe-renderer.js _style()). z7 is plenty for
# situational awareness; the client over-zooms z7 tiles past that.
_TILE_MAX_ZOOM = 7
_TILE_RATE_STORE: dict[str, "_deque[float]"] = {}
_TILE_RL_MAX_REQS: int = int(os.getenv("RATE_LIMIT_MAX_TILES", "300"))
_tile_cache: "OrderedDict[tuple[int, int, int], bytes]" = OrderedDict()
# 1x1 transparent GIF — served on any upstream failure so MapLibre shows a
# blank tile instead of a broken-image icon, and never retries in a loop.
_BLANK_TILE = bytes.fromhex(
    "47494638396101000100800000000000ffffff21f90401000000002c00000000010001000002024401003b"
)


_TILE_FETCH_ATTEMPTS = 2  # one retry: EOX drops the odd connection under a burst of ~20 tiles
_TILE_RETRY_DELAY_SECONDS = 0.3


def _fetch_tile(url: str):
    """GET an upstream tile, retrying once on a connection error or HTTP 5xx.

    Returns the response, or raises the last exception if every attempt raised.
    """
    for attempt in range(_TILE_FETCH_ATTEMPTS):
        last = attempt == _TILE_FETCH_ATTEMPTS - 1
        try:
            resp = _requests.get(url, timeout=10)
        except Exception:
            if last:
                raise
        else:
            if resp.status_code < 500 or last:
                return resp
        time.sleep(_TILE_RETRY_DELAY_SECONDS)


def _tile_cache_get(key: tuple[int, int, int]) -> bytes | None:
    value = _tile_cache.get(key)
    if value is not None:
        _tile_cache.move_to_end(key)
    return value


def _tile_cache_set(key: tuple[int, int, int], value: bytes) -> None:
    _tile_cache[key] = value
    _tile_cache.move_to_end(key)
    if len(_tile_cache) > _TILE_CACHE_MAX:
        _tile_cache.popitem(last=False)


_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1"})


def _is_loopback_request(request: "Request") -> bool:
    """True only for connections that actually terminate on this host.

    Deliberately ignores X-Forwarded-For / CF-Connecting-IP — those are
    attacker-controlled headers. GHSA-cqr4-hcfp-m6m4: /api/setup writes to
    live process env vars, so it must not trust proxy headers the way the
    keyless-tool rate limiter does.
    """
    return bool(request.client) and request.client.host in _LOOPBACK_HOSTS


def _is_direct_local_request(request: "Request") -> bool:
    """True only for a client on this computer that talks to a private instance without a proxy in between.

    A loopback peer alone does not show that: an on-host proxy is one too. OPENOSINT_TRUSTED_PROXY lifts
    the restriction for relayed requests, but it does not make them local.
    """
    return (
        _is_loopback_request(request)
        and not _request_carries_forwarding_signals(request)
        and not _request_restriction(request)[0]
    )


def _setup_token() -> str:
    return os.environ.get("OPENOSINT_SETUP_TOKEN", "").strip()


def _setup_token_is_waived(request: "Request") -> bool:
    """First-run local setup: no token is configured and the request is a direct local one.

    A configured token is never waived: a proxy that sends no forwarding headers looks like a local browser.
    A signed-in request (OPENOSINT_REQUIRE_LOGIN) has already presented it, as its password.
    """
    if web_login.is_signed_in(request):
        return True
    return not _setup_token() and _is_direct_local_request(request)


def _setup_request_is_authorized(request: "Request") -> bool:
    """Gate for every route that changes settings or stored data, and for graph reads once a token is set.

    Once OPENOSINT_SETUP_TOKEN is set, every request must present it. It is unset by default; then only a
    direct local request (see above) may make changes, and changes from elsewhere are off
    (GHSA-cqr4-hcfp-m6m4).
    """
    if _setup_token_is_waived(request):
        return True
    expected = _setup_token()
    if not expected:
        return False
    supplied = request.headers.get("X-Setup-Token", "")
    return secrets.compare_digest(supplied.encode(), expected.encode())


_SETUP_FORBIDDEN_MESSAGE = (
    "Saving keys, settings or graph decisions needs the setup token if OPENOSINT_SETUP_TOKEN is set on the "
    "server: enter it here. If it is not set, this is only allowed from localhost. In Docker the browser "
    "does not reach the server over loopback: set the keys in your compose environment or "
    ".env file, or set OPENOSINT_SETUP_TOKEN."
)
_SETUP_RL_MAX = 10
_SETUP_RL_WINDOW_SECS = 60.0
_SETUP_ATTEMPTS: dict[str, "_deque[float]"] = {}


def _check_setup_attempt_limit(ip: str) -> bool:
    """Throttle callers that need the setup token, so it cannot be brute-forced."""
    return _sliding_window_allow(_SETUP_ATTEMPTS, ip, _SETUP_RL_MAX, _SETUP_RL_WINDOW_SECS, _MAX_IP_BUCKETS)


_GRAPH_READ_FORBIDDEN_MESSAGE = (
    "Reading the stored graph needs the setup token, because OPENOSINT_SETUP_TOKEN is set on the server."
)


def _setup_denial(request: "Request", message: str = _SETUP_FORBIDDEN_MESSAGE) -> JSONResponse | None:
    """The refusal (429 or 403) for a request that needs the setup token and lacks it; None when it may proceed."""
    if _setup_token_is_waived(request):
        return None
    refusal = JSONResponse({"status": "error", "message": message, "needs_setup_token": True}, status_code=403)
    if not request.headers.get("X-Setup-Token"):
        return refusal  # not a guess: opening the graph page without the token must not use up the attempts
    ip = request.client.host if request.client else "unknown"
    if not _check_setup_attempt_limit(ip):
        return JSONResponse(
            {"status": "error", "message": "Too many setup attempts. Wait a minute and retry."}, status_code=429
        )
    if not _setup_request_is_authorized(request):
        return refusal
    _SETUP_ATTEMPTS[ip].pop()  # only wrong tokens count: reviewing pairs takes many right ones
    return None


def _graph_denial(request: "Request") -> JSONResponse | None:
    """The refusal for a restricted request to the stored graph, which is the operator's own data."""
    restricted, reason = _request_restriction(request)
    if not restricted:
        return None
    return JSONResponse(
        {"status": "error", "message": f"The stored graph is not available here: {reason}."}, status_code=403
    )


def _graph_read_denial(request: "Request") -> JSONResponse | None:
    """The refusal for reading the stored graph. A configured setup token is needed here as for decisions,
    also from this computer: a proxy that sends no forwarding headers looks like a local browser.
    Without one, reads stay open to every unrestricted request, unlike decisions.
    """
    if denied := _graph_denial(request):
        return denied
    return _setup_denial(request, _GRAPH_READ_FORBIDDEN_MESSAGE) if _setup_token() else None


def _get_client_ip(request: "Request") -> str:
    """Return the real client IP, honouring proxy headers only when TRUSTED_PROXY is set."""
    if TRUSTED_PROXY:
        cf = request.headers.get("CF-Connecting-IP", "").strip()
        if cf:
            return cf
        xff = request.headers.get("X-Forwarded-For", "").strip()
        if xff:
            return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _sliding_window_allow(
    store: dict[str, "_deque[float]"], ip: str, max_reqs: int, window_secs: float, max_ip_buckets: int
) -> bool:
    """Sliding-window rate limiter over an arbitrary per-caller bucket store.
    Returns True when the request is allowed."""
    now = time.monotonic()

    # Slide the window and evict empty bucket
    if ip in store:
        q = store[ip]
        while q and now - q[0] > window_secs:
            q.popleft()
        if not q:
            del store[ip]

    # Enforce total bucket cap before inserting a new IP
    if ip not in store and len(store) >= max_ip_buckets:
        # Prefer evicting an already-expired bucket; fall back to oldest-inserted
        evicted = False
        for k, q in list(store.items()):
            if not q or now - q[0] > window_secs:
                del store[k]
                evicted = True
                break
        if not evicted:
            del store[next(iter(store))]

    q = store.setdefault(ip, _deque())
    if len(q) >= max_reqs:
        return False
    q.append(now)
    return True


def _check_rate_limit(ip: str) -> bool:
    """Sliding-window rate limiter for keyless OSINT tools."""
    return _sliding_window_allow(_RATE_STORE, ip, _RL_MAX_REQS, _RL_WINDOW_SECS, _MAX_IP_BUCKETS)


def _check_tile_rate_limit(ip: str) -> bool:
    """Sliding-window rate limiter for the globe tile proxy.

    A SEPARATE bucket from _check_rate_limit's _RATE_STORE — panning the
    globe burns through many tile requests per session, and must never be
    able to 429 an unrelated keyless tool call (e.g. search_ip) sharing the
    same client IP, or vice versa.
    """
    return _sliding_window_allow(_TILE_RATE_STORE, ip, _TILE_RL_MAX_REQS, _RL_WINDOW_SECS, _MAX_IP_BUCKETS)


# ---------------------------------------------------------------------------
# Tool catalog — drives both the REST API and the frontend sidebar
# ---------------------------------------------------------------------------

_TOOL_CATALOG: list[dict] = [
    # ---- Identity ----
    {
        "name": "search_email",
        "description": "Enumerate accounts linked to an email via holehe.",
        "input_label": "Email address",
        "input_placeholder": "target@example.com",
        "category": "Identity",
        "icon": "📧",
        "tool_type": "B",
        "requires_binary": ["holehe"],
        "requires_env": [],
        "binary_hints": {"holehe": "uv tool install holehe (or: pip install holehe)"},
    },
    {
        "name": "search_username",
        "description": "Enumerate platforms where a username is registered via sherlock.",
        "input_label": "Username",
        "input_placeholder": "johndoe99",
        "category": "Identity",
        "icon": "👤",
        "tool_type": "B",
        "requires_binary": ["sherlock"],
        "requires_env": [],
        "binary_hints": {"sherlock": "uv tool install sherlock-project (or: pip install sherlock-project)"},
    },
    {
        "name": "search_leakcheck",
        "description": (
            "Look up an email address or a username in LeakCheck's breach data (sponsored). Works without a key; "
            "with your own LEAKCHECK_API_KEY it also returns records and takes phone numbers and domains. "
            "Passwords are never shown."
        ),
        "input_label": "Email address or username",
        "input_placeholder": "target@example.com",
        "category": "Identity",
        "icon": "🧾",
        "tool_type": "A",
        "requires_binary": [],
        "requires_env": [],
        "extra_inputs": {"search_type": SEARCH_TYPE_SCHEMA},
    },
    {
        "name": "search_breach",
        "description": "Check if an email appears in data breaches via HaveIBeenPwned.",
        "input_label": "Email address",
        "input_placeholder": "target@example.com",
        "category": "Identity",
        "icon": "🔓",
        "tool_type": "A",
        "requires_binary": [],
        "requires_env": ["HIBP_API_KEY"],
        "env_hints": {"HIBP_API_KEY": "haveibeenpwned.com/API/Key"},
    },
    # ---- Network ----
    {
        "name": "search_ip",
        "description": "Retrieve geolocation and ASN data for an IP address via ipinfo.io.",
        "input_label": "IP address",
        "input_placeholder": "8.8.8.8",
        "category": "Network",
        "icon": "🌐",
        "tool_type": "A",
        "requires_binary": [],
        "requires_env": [],
    },
    {
        "name": "search_whois",
        "description": "Retrieve WHOIS registration data for a domain.",
        "input_label": "Domain",
        "input_placeholder": "example.com",
        "category": "Network",
        "icon": "🔍",
        "tool_type": "A",
        "requires_binary": [],
        "requires_env": [],
    },
    {
        "name": "search_domain",
        "description": "Enumerate subdomains of a target domain via sublist3r.",
        "input_label": "Domain",
        "input_placeholder": "example.com",
        "category": "Network",
        "icon": "🗺️",
        "tool_type": "B",
        "requires_binary": ["sublist3r"],
        "requires_env": [],
        "binary_hints": {"sublist3r": "uv tool install sublist3r (or: pip install sublist3r)"},
    },
    {
        "name": "search_ip2location",
        "description": "Enhanced IP intelligence: geolocation, ISP, VPN/Proxy/Tor detection.",
        "input_label": "IP address",
        "input_placeholder": "8.8.8.8",
        "category": "Network",
        "icon": "📍",
        "tool_type": "A",
        "requires_binary": [],
        "requires_env": ["IP2LOCATION_API_KEY"],
        "env_hints": {"IP2LOCATION_API_KEY": "ip2location.io/pricing"},
    },
    {
        "name": "search_dns",
        "description": "Enumerate DNS records (A/MX/NS/TXT/DMARC/DKIM) and flag email security misconfigurations.",
        "input_label": "Domain",
        "input_placeholder": "example.com",
        "category": "Network",
        "icon": "🗄️",
        "tool_type": "A",
        "requires_binary": [],
        "requires_env": [],
    },
    {
        "name": "search_abuseipdb",
        "description": "Check an IP against AbuseIPDB for abuse confidence score and report history.",
        "input_label": "IP address",
        "input_placeholder": "8.8.8.8",
        "category": "Network",
        "icon": "🚨",
        "tool_type": "A",
        "requires_binary": [],
        "requires_env": ["ABUSEIPDB_API_KEY"],
        "env_hints": {"ABUSEIPDB_API_KEY": "abuseipdb.com/account/api"},
    },
    {
        "name": "search_rdap",
        "description": "Structured domain registration data (registrar, dates, name servers) via RDAP.",
        "input_label": "Domain",
        "input_placeholder": "example.com",
        "category": "Network",
        "icon": "🗂️",
        "tool_type": "A",
        "requires_binary": [],
        "requires_env": [],
    },
    {
        "name": "search_gdelt_geo",
        "description": "Search recent geolocated worldwide news from GDELT's 15-minute article feed.",
        "input_label": "Keywords",
        "input_placeholder": "ukraine war",
        "category": "Network",
        "icon": "🌍",
        "tool_type": "A",
        "requires_binary": [],
        "requires_env": [],
    },
    # ---- Recon ----
    {
        "name": "generate_dorks",
        "description": "Generate targeted Google dork URLs for any target.",
        "input_label": "Target (name, email, username, domain)",
        "input_placeholder": "john doe",
        "category": "Recon",
        "icon": "🔎",
        "tool_type": "A",
        "requires_binary": [],
        "requires_env": [],
    },
    {
        "name": "search_paste",
        "description": "Search Pastebin dumps for an email or username via psbdmp.ws.",
        "input_label": "Email or username",
        "input_placeholder": "target@example.com",
        "category": "Recon",
        "icon": "📋",
        "tool_type": "A",
        "requires_binary": [],
        "requires_env": [],
    },
    {
        "name": "search_phone",
        "description": "Gather carrier and geolocation data for a phone number.",
        "input_label": "Phone number (E.164 format)",
        "input_placeholder": "+14155552671",
        "category": "Recon",
        "icon": "📱",
        "tool_type": "B",
        "requires_binary": ["phoneinfoga"],
        "requires_env": [],
        "binary_hints": {"phoneinfoga": "github.com/sundowndev/phoneinfoga/releases"},
    },
    {
        "name": "search_github",
        "description": "Search GitHub for a username, email, or keyword. Discovers profile, repos, and commit emails.",
        "input_label": "Username, email, or keyword",
        "input_placeholder": "johndoe99",
        "category": "Recon",
        "icon": "🐙",
        "tool_type": "A",
        "requires_binary": [],
        "requires_env": [],
        "env_hints": {"GITHUB_TOKEN": "github.com/settings/tokens (optional — raises rate limit)"},
    },
    {
        "name": "search_censys",
        "description": "Search Censys for internet-facing infrastructure data.",
        "input_label": "IP address or domain",
        "input_placeholder": "example.com",
        "category": "Recon",
        "icon": "🔭",
        "tool_type": "A",
        "requires_binary": [],
        "requires_env": ["CENSYS_API_ID", "CENSYS_SECRET"],
        "env_hints": {
            "CENSYS_API_ID": "search.censys.io/account",
            "CENSYS_SECRET": "search.censys.io/account",
        },
    },
    {
        "name": "search_shodan",
        "description": "Query Shodan for host intelligence or banner search.",
        "input_label": "IP address or search query",
        "input_placeholder": "8.8.8.8",
        "category": "Recon",
        "icon": "🛡️",
        "tool_type": "A",
        "requires_binary": [],
        "requires_env": ["SHODAN_API_KEY"],
        "env_hints": {"SHODAN_API_KEY": "account.shodan.io"},
    },
    {
        "name": "search_virustotal",
        "description": "Check IP, domain, URL, or file hash against VirusTotal.",
        "input_label": "IP, domain, URL, or file hash",
        "input_placeholder": "8.8.8.8",
        "category": "Recon",
        "icon": "🦠",
        "tool_type": "A",
        "requires_binary": [],
        "requires_env": ["VIRUSTOTAL_API_KEY"],
        "env_hints": {"VIRUSTOTAL_API_KEY": "virustotal.com/gui/my-apikey"},
    },
    {
        "name": "search_dorks_live",
        "description": (
            "Execute live Google dork searches via Bright Data SERP API. "
            "Returns structured results (title, URL, snippet) for each dork query."
        ),
        "input_label": "Target (name, email, username, domain)",
        "input_placeholder": "john doe",
        "category": "Recon",
        "icon": "🔎",
        "tool_type": "A",
        "requires_binary": [],
        "requires_env": ["BRIGHTDATA_API_KEY", "BRIGHTDATA_SERP_ZONE"],
        "env_hints": {
            "BRIGHTDATA_API_KEY": LINK_PLACEHOLDER,
            "BRIGHTDATA_SERP_ZONE": "Your Bright Data SERP zone name",
        },
    },
    {
        "name": "scrape_url",
        "description": (
            "Fetch any public URL via Bright Data Web Unlocker, bypassing Cloudflare/CAPTCHA. "
            "Returns clean Markdown."
        ),
        "input_label": "URL to fetch",
        "input_placeholder": "https://example.com",
        "category": "Recon",
        "icon": "🌍",
        "tool_type": "A",
        "requires_binary": [],
        "requires_env": ["BRIGHTDATA_API_KEY", "BRIGHTDATA_UNLOCKER_ZONE"],
        "env_hints": {
            "BRIGHTDATA_API_KEY": LINK_PLACEHOLDER,
            "BRIGHTDATA_UNLOCKER_ZONE": "Your Bright Data Web Unlocker zone name",
        },
    },
    {
        "name": "search_footprint",
        "description": (
            "Collect a target's public search-engine footprint via Bright Data SERP API. "
            "Detects entity type (email, username, domain, phone, or full name) and runs "
            "entity-type-aware Google queries, returning ECG nodes/edges for discovered profiles."
        ),
        "input_label": "Target (email, username, domain, phone, or full name)",
        "input_placeholder": "john doe",
        "category": "Recon",
        "icon": "👣",
        "tool_type": "A",
        "requires_binary": [],
        "requires_env": ["BRIGHTDATA_API_KEY", "BRIGHTDATA_SERP_ZONE"],
        "env_hints": {
            "BRIGHTDATA_API_KEY": LINK_PLACEHOLDER,
            "BRIGHTDATA_SERP_ZONE": "Your Bright Data SERP zone name",
        },
    },
]

_LEAKCHECK_PROXY_REFUSAL = (
    "Scan error: the server's LeakCheck key is not used for web requests on this instance, "
    "and phone and domain searches need a key.\n"
    f"Send your own key with the request ({LEAKCHECK_KEY_ENV} in the api_keys field of "
    "POST /api/run/search_leakcheck), turn on the login (OPENOSINT_REQUIRE_LOGIN=1), "
    "or use the command line: openosint leakcheck.\n"
    "Email and username searches work here without a key."
)


def _is_leakcheck_key_unused() -> bool:
    return OPENOSINT_TRUSTED_PROXY and not LOGIN_REQUIRED


async def _run_leakcheck(value: str, timeout: int, keys: dict | None, search_type: str) -> str:
    """Behind a trusted proxy the server's own key is not used, whether or not the proxy marks the request,
    unless the login is on. LeakCheck's terms: "Accounts and Plans are provided for your own use" and may not
    be shared (5.1); no redistributing "access to the Service or its data" (5.3). https://leakcheck.io/tos
    With the login on, every request that gets here is the owner's."""
    is_shared = _is_leakcheck_key_unused()
    # An empty key means keyless; None lets the tool read the environment.
    key = (keys or {}).get(LEAKCHECK_KEY_ENV, "" if is_shared else None)
    result = await run_leakcheck_osint(value, search_type, timeout_seconds=timeout, api_key=key)
    if not (is_shared and parse_key_required(result)):
        return result
    type_line = result.splitlines()[-1]
    return f"{_LEAKCHECK_PROXY_REFUSAL}\n{type_line}"


# Map tool name → async callable(input_value: str, timeout: int, keys: dict) -> str
# keys is always passed (may be {}); each lambda extracts only the key(s) it needs.
_RUNNERS: dict[str, object] = {
    "search_email": lambda v, t, keys=None: run_email_osint(v, timeout_seconds=t),
    "search_username": lambda v, t, keys=None: run_username_osint(v, timeout_seconds=t),
    "search_breach": lambda v, t, keys=None: run_breach_osint(
        v, timeout_seconds=t, api_key=(keys or {}).get("HIBP_API_KEY")
    ),
    "search_leakcheck": lambda v, t, keys=None, search_type="auto": _run_leakcheck(v, t, keys, search_type),
    "search_whois": lambda v, t, keys=None: run_whois_osint(v, timeout_seconds=t),
    "search_ip": lambda v, t, keys=None: run_ip_osint(
        v, timeout_seconds=t, api_key=(keys or {}).get("IPINFO_TOKEN")
    ),
    "search_domain": lambda v, t, keys=None: run_domain_osint(v, timeout_seconds=t),
    "search_ip2location": lambda v, t, keys=None: run_ip2location_osint(
        v, timeout_seconds=t, api_key=(keys or {}).get("IP2LOCATION_API_KEY")
    ),
    "search_dns": lambda v, t, keys=None: run_dns_osint(v, timeout_seconds=t),
    "search_rdap": lambda v, t, keys=None: run_rdap_osint(v, timeout_seconds=t),
    "search_gdelt_geo": lambda v, t, keys=None, bbox=None: run_gdelt_geo_osint(
        v, timeout_seconds=t, bbox=tuple(bbox) if bbox else None
    ),
    "search_abuseipdb": lambda v, t, keys=None: run_abuseipdb_osint(
        v, timeout_seconds=t, api_key=(keys or {}).get("ABUSEIPDB_API_KEY")
    ),
    "generate_dorks": lambda v, _t, keys=None: run_dork_osint(v),
    "search_paste": lambda v, t, keys=None: run_paste_osint(v, timeout_seconds=t),
    "search_phone": lambda v, t, keys=None: run_phone_osint(v, timeout_seconds=t),
    "search_github": lambda v, t, keys=None: run_github_osint(
        v, timeout_seconds=t, api_key=(keys or {}).get("GITHUB_TOKEN")
    ),
    "search_shodan": lambda v, t, keys=None: run_shodan_osint(
        v, timeout_seconds=t, api_key=(keys or {}).get("SHODAN_API_KEY")
    ),
    "search_virustotal": lambda v, t, keys=None: run_virustotal_osint(
        v, timeout_seconds=t, api_key=(keys or {}).get("VIRUSTOTAL_API_KEY")
    ),
    "search_censys": lambda v, t, keys=None: run_censys_osint(
        v, timeout_seconds=t, api_keys=keys
    ),
    "search_dorks_live": lambda v, t, keys=None: run_dorks_live_osint(
        v, timeout_seconds=t, api_keys=keys
    ),
    "scrape_url": lambda v, t, keys=None: run_scrape_url_osint(
        v, timeout_seconds=t, api_keys=keys
    ),
    "search_footprint": lambda v, t, keys=None: run_footprint_osint(
        v, timeout_seconds=t, api_keys=keys
    ),
}

# Tools that run keyless (requires_env is empty — the catalog correctly says
# no key is required) but whose implementation still does
# `api_key or os.environ.get(ENV_VAR)` internally as an optional rate-limit
# boost. In demo mode this can't be gated by requires_env alone, or an
# operator key set on the server (now or in the future) would silently reach
# an anonymous caller's request. See run_tool()/stream_tool() demo-mode checks.
_OPTIONAL_OPERATOR_KEY_ENV: dict[str, str] = {
    "search_ip": "IPINFO_TOKEN",
    "search_github": "GITHUB_TOKEN",
    "search_leakcheck": "LEAKCHECK_API_KEY",
}

# Claude tool schemas (one string "input" param per tool, plus the tool's extra_inputs)
_CLAUDE_TOOLS: list[dict] = [
    {
        "name": meta["name"],
        "description": meta["description"],
        "input_schema": {
            "type": "object",
            "properties": {
                "input": {
                    "type": "string",
                    "description": f"{meta['input_label']} — e.g. {meta['input_placeholder']}",
                },
                **meta.get("extra_inputs", {}),
            },
            "required": ["input"],
        },
    }
    for meta in _TOOL_CATALOG
]


def _check_available(meta: dict) -> tuple[bool, str | None]:
    """Return (is_available, reason_if_not) for a tool."""
    for binary in meta.get("requires_binary", []):
        if not find_binary(binary):
            hint = meta.get("binary_hints", {}).get(binary, f"install {binary}")
            return False, f"{binary} is not installed — {hint}"
    for key in meta.get("requires_env", []):
        if not os.environ.get(key, "").strip():
            hint = resolve(meta.get("env_hints", {}).get(key, ""))
            suffix = f" — {hint}" if hint else ""
            return False, f"{key} not set{suffix}"
    return True, None


_KNOWN_ENV_KEYS = sorted(SETTING_NAMES)

# Keys /api/setup is allowed to write (the catalog's settings plus the OpenAI-
# compatible trio). Anything else in the request body is dropped —
# GHSA-cqr4-hcfp-m6m4 let a caller set arbitrary env vars (e.g. OPENAI_BASE_URL)
# this way, redirecting outbound chat traffic and its auth header to attacker infra.
_SETUP_ALLOWED_KEYS: frozenset[str] = SAVEABLE_NAMES

# Keys whose value must be a well-formed http(s) URL — prevents javascript:/
# file:/gopher: schemes or bare hostnames sneaking into a *_BASE_URL var that
# later gets used to build outbound requests.
_SETUP_URL_KEYS: frozenset[str] = frozenset({"OPENAI_BASE_URL"})


def _is_valid_base_url(value: str) -> bool:
    try:
        parsed = _urlparse(value)
        _ = parsed.port  # raises when it is not a number
    except ValueError:  # its text can quote the password
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _is_setup_complete() -> bool:
    if config_path().exists() or (_ROOT / ".env").exists():
        return True
    return any(os.environ.get(k, "").strip() for k in _KNOWN_ENV_KEYS)


# ---------------------------------------------------------------------------
# Client-supplied AI backend guards (GHSA-q6cw-g86h-m2cq)
#
# GHSA-cqr4-hcfp-m6m4 made /api/setup loopback-only, but /api/chat and
# /api/openai/test still accept openai_base_url + openai_api_key in the
# request body. If a caller supplies a base_url they control and leaves
# api_key blank, the old code filled api_key from os.environ — shipping the
# *server's* credential to the *attacker's* host. The fix is structural: a
# request-supplied destination and an environment-sourced credential must
# never be used together (see chat() / openai_test() below, which apply
# this to both endpoints identically). Everything here is gated behind
# OPENOSINT_ALLOW_CLIENT_BACKEND (off by default) — with it unset, a
# request-supplied base_url/host is rejected outright and the coupling
# never has a chance to happen.
# ---------------------------------------------------------------------------


def _byo_backend_enabled() -> bool:
    """OPENOSINT_ALLOW_CLIENT_BACKEND — off by default. Gates every request-
    supplied chat backend destination (openai_base_url, ollama_host)."""
    return os.environ.get("OPENOSINT_ALLOW_CLIENT_BACKEND", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )


def _parse_csv_env(name: str) -> list[str]:
    return [v.strip() for v in os.environ.get(name, "").split(",") if v.strip()]


# Every rejection reachable from a client-supplied backend attempt — the
# flag being off, a malformed URL, a disallowed destination IP class, an
# unresolvable host, an OPENOSINT_ALLOWED_BASE_URLS mismatch, or a rejected
# browser origin — must produce this exact status + body. If any of these
# carried a distinct message, a prober could tell "the flag is off" apart
# from "the flag is on but this particular request was rejected", which is
# itself a leak of server configuration state (an oracle inside the oracle
# fix). The cost is a less specific error for legitimate self-hosters
# debugging their own setup — check server logs, not the HTTP response, to
# see which of these actually fired.
def _reject_client_backend() -> None:
    raise HTTPException(403, "client-supplied backend rejected")


async def _validate_outbound_base_url(url: str) -> str:
    """Validate a client-supplied backend base URL before it is used for an
    outbound request. Only ever called for request-supplied URLs — env-
    configured defaults (OPENAI_BASE_URL, the localhost:4000/11434 fallbacks)
    skip this entirely so they keep working unconditionally.

    Policy:
      * scheme must be http/https; no userinfo (user:pass@) in the URL.
      * OPENOSINT_ALLOWED_BASE_URLS, if set, is a strict per-host allowlist
        that overrides the IP checks below — an operator who has pinned
        trusted hosts has already accepted the DNS-rebinding risk knowingly.
      * Otherwise: link-local (169.254.0.0/16, fe80::/10 — cloud metadata,
        no legitimate use), multicast, IANA-reserved, and unspecified
        addresses are always rejected.
      * Loopback and RFC1918 are otherwise permitted — this function is only
        reached once OPENOSINT_ALLOW_CLIENT_BACKEND is set, and LAN Ollama /
        local llama.cpp users enabling that flag are exactly who needs them.

    Every failure path raises via _reject_client_backend() — see its
    docstring for why the message must not vary by reason.

    NOTE (TOCTOU): this resolves the hostname now, but the outbound HTTP
    client resolves it again when it actually connects — a DNS-rebinding
    attacker can swap the answer between the two lookups. Set
    OPENOSINT_ALLOWED_BASE_URLS to close this window; it pins a hostname,
    not a point-in-time IP.
    """
    try:
        return await _checked_outbound_base_url(url)
    except ValueError:  # its text, and a traceback, can quote the password
        logger.warning("An address sent by the page was refused: it is not a valid address.")
    _reject_client_backend()


async def _checked_outbound_base_url(url: str) -> str:
    """The policy of _validate_outbound_base_url(). Raises ValueError for an address that cannot be read."""
    parsed = _urlparse(url.strip())
    port = parsed.port  # raises when it is not a number
    if parsed.scheme not in ("http", "https"):
        _reject_client_backend()
    if not parsed.hostname:
        _reject_client_backend()
    if parsed.username or parsed.password:
        _reject_client_backend()

    allowlist = _parse_csv_env("OPENOSINT_ALLOWED_BASE_URLS")
    if allowlist:
        host = parsed.hostname.lower()
        host_port = f"{host}:{port}" if port else host
        allowed = {a.lower() for a in allowlist}
        if host not in allowed and host_port not in allowed:
            _reject_client_backend()
        return url

    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, parsed.hostname, None)
    except socket.gaierror:
        _reject_client_backend()

    for _family, _type, _proto, _canon, sockaddr in infos:
        ip = ipaddress.ip_address(sockaddr[0])
        if ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            _reject_client_backend()

    return url


async def _client_address(name: str, url: str) -> tuple[str, str]:
    """(address to use, "") for an address from the request, or ("", why it is refused).

    The refusal is the one of the setting *name*. It comes before anything parses the address, and before the
    flag is read: it depends on the typed text only, so it tells a prober nothing about the server.
    """
    refused = refusal(name, url)
    if refused:
        logger.warning("An address sent by the page was refused: it has a /, # or ? before an @.")
        return "", refused
    if not _byo_backend_enabled():
        _reject_client_backend()
    return await _validate_outbound_base_url(url), ""


def _check_browser_origin(request: "Request") -> None:
    """CSRF / DNS-rebinding guard for client-supplied-backend requests.

    Only called when OPENOSINT_ALLOW_CLIENT_BACKEND is set — see callers.
    This is NOT an authentication boundary: it only blocks a browser from
    being tricked into calling this endpoint cross-origin. A direct network
    attacker (no browser involved) is stopped by the credential/destination
    decoupling in _validate_outbound_base_url(), not by this check.

    curl, SDKs, and scripts send neither Sec-Fetch-Site nor Origin and are
    waved through deliberately — they are not a CSRF vector, and turning
    this into a general request allowlist would only break legitimate API
    consumers without adding real protection.

    Failures go through _reject_client_backend() too — this check only ever
    runs when the flag is on, so a distinct message here would itself
    confirm the flag is on to a cross-origin prober that never even sent a
    valid base_url.
    """
    sec_fetch_site = request.headers.get("sec-fetch-site", "").strip().lower()
    if sec_fetch_site:
        if sec_fetch_site not in ("same-origin", "none"):
            _reject_client_backend()
        return

    origin = request.headers.get("origin", "").strip()
    if origin:
        request_origin = f"{request.url.scheme}://{request.headers.get('host', '')}"
        allowed = {request_origin, *_parse_csv_env("OPENOSINT_ALLOWED_ORIGINS")}
        if origin not in allowed:
            _reject_client_backend()
        return

    # Neither header present: not a browser request (curl/SDK/script) — allow.


_BACKENDS = {providers.ANTHROPIC: "claude", providers.OPENAI: "openai", providers.OLLAMA: "ollama"}


def _configured_backend() -> str:
    """The backend the settings name, by the rule of the CLI and MCP. Raises ProviderError when they name several.

    With nothing configured the web interface looks for a local Ollama, which the command line does not do.
    """
    configured = providers.configured_names() or [providers.OLLAMA]
    return _BACKENDS[providers.resolve(None, configured)]


def _get_ai_backend() -> tuple[str, str | None, bool | None]:
    """Return (backend_name, ollama_host, ollama_reachable)."""
    try:
        backend = _configured_backend()
    except providers.ProviderError:
        return "none", None, None
    if backend != "ollama":
        return backend, None, None
    ollama_host = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
    if refusal("OLLAMA_HOST", ollama_host):
        return "none", ollama_host, False
    try:
        resp = _requests.get(f"{ollama_host}/api/tags", timeout=2)
        reachable = resp.status_code == 200
    except Exception:
        reachable = False
    return ("ollama" if reachable else "none"), ollama_host, reachable


async def _probe_openai_endpoint(base_url: str, api_key: str) -> dict:
    """Probe an OpenAI-compatible endpoint server-side (no browser CORS / mixed-content).

    Distinguishes three states so the UI can give an accurate message:
      * unreachable      — connection failed / refused / timed out
      * reachable + auth_ok=False — server answered but rejected the key (401/403)
      * reachable + auth_ok=True  — server answered and accepted the key

    A 401/403 still means the endpoint is *up* and usable once a valid key is
    supplied, so we must not report it as "not configured / unreachable" — that
    was the old bug where a healthy LiteLLM/vLLM proxy showed as backend "none".
    """
    base = base_url.strip().rstrip("/")
    if not base:
        return {"reachable": False, "auth_ok": False, "status_code": None}
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        if _httpx is not None:
            async with _httpx.AsyncClient(timeout=2.5, follow_redirects=False) as client:
                r = await client.get(f"{base}/models", headers=headers)
                status = r.status_code
        else:
            raw = await asyncio.to_thread(
                lambda: _requests.get(
                    f"{base}/models", headers=headers, timeout=2.5, allow_redirects=False
                )
            )
            status = raw.status_code
    except Exception:
        return {"reachable": False, "auth_ok": False, "status_code": None}
    return {
        "reachable": True,
        "auth_ok": status == 200,
        "status_code": status,
    }


class RunRequest(BaseModel):
    input: str
    timeout: int = 120
    api_keys: dict[str, str] | None = None  # per-request BYOK; never logged
    # search_gdelt_geo only: (min_lon, min_lat, max_lon, max_lat). Other tools ignore it.
    bbox: list[float] | None = Field(default=None, min_length=4, max_length=4)
    # search_leakcheck only. The tool checks the value, after the restricted-mode block. Other tools ignore it.
    search_type: str = "auto"


class ChatRequest(BaseModel):
    message: str
    history: list[dict] = []
    model: str = ""  # "claude", "ollama" or "openai"; empty: what the server is set to
    ollama_model: str = "llama3.2"
    ollama_host: str = "http://localhost:11434"
    openai_base_url: str = ""
    openai_model: str = ""
    openai_api_key: str = ""


class RanTool(BaseModel):
    tool: str = Field(max_length=100)
    input: str = Field(default="", max_length=10_000)
    output: str = Field(default="", max_length=5_000_000)
    outcome: Outcome = Outcome.NOT_CHECKED  # as /api/run gave it; without one there was no answer


class ChecksRequest(BaseModel):
    """Body for POST /api/checks: the tools the browser loop ran, earlier answers, and the model's text."""

    calls: list[RanTool] = Field(default=[], max_length=500)
    history: list[dict] = Field(default=[], max_length=1000)
    text: str = Field(default="", max_length=1_000_000)
    # running: a tool runs, or the turn goes on; waiting: for the model's next reply; answered: the model
    # finished (without any text, the reply says so); stopped: the turn ended without its answer.
    state: Literal["running", "waiting", "answered", "stopped"] = "answered"
    has_text: bool = False  # the page already shows text of this answer
    lost_text: bool = False  # the filter removed text of this answer
    started: RanTool | None = None  # the tool about to run; the reply then has "if_lost"


class OpenAITestRequest(BaseModel):
    """Body for POST /api/openai/test — all fields optional; blanks fall back
    to the server's OPENAI_BASE_URL / OPENAI_API_KEY env vars."""

    openai_base_url: str = ""
    openai_api_key: str = ""


class GraphDecideRequest(BaseModel):
    """Body for POST /api/graph/review/decide — a human verdict on one same_as pair."""

    entity_id: str
    canonical_id: str
    decision: str  # "accept" | "reject"
    reviewer_id: str | None = None


# The graph routes read only the local SQLite graph store. This is the single
# response every graph route returns when the optional `graph` extra
# (followthemoney) isn't installed, so the rest of the web UI keeps working.
def _graph_unavailable() -> JSONResponse:
    return JSONResponse(
        {
            "status": "error",
            "graph_available": False,
            "message": (
                "Graph features require the 'graph' extra. Install it with: "
                "pip install 'openosint[graph]'"
            ),
        },
        status_code=503,
    )


def _select_chat_backend(req: "ChatRequest") -> str:
    """Resolve which AI backend to use for a chat request: openai | ollama | claude."""
    if providers.from_env():  # wins over the page's selection, so that nothing leaves for another provider
        return _configured_backend()
    configured = providers.configured_names()
    if req.model in ("openai", "ollama") or (req.model == "claude" and providers.ANTHROPIC in configured):
        return req.model
    if req.openai_base_url.strip() and providers.OPENAI not in configured:
        configured = [*configured, providers.OPENAI]
    if not configured:  # a local Ollama; "claude" answers that no key is set
        return "ollama" if req.ollama_host else "claude"
    return _BACKENDS[providers.resolve(None, configured)]


# ---------------------------------------------------------------------------
# AI chat streaming helpers
# ---------------------------------------------------------------------------


def _offered_tools() -> list[dict]:
    """Tool schemas the current mode offers to a model, each with its noise label."""
    return filter_definitions(_CLAUDE_TOOLS)


def _tool_call_args(args: dict) -> tuple[str, str]:
    """(target, search_type) of a model's tool call. A model may name the target something else than "input"."""
    others = {k: v for k, v in args.items() if k != "search_type"}
    target = others.get("input", "")
    if not target and others:
        target = next((v for v in others.values() if isinstance(v, str)), str(others))
    return str(target), str(args.get("search_type", "auto"))


async def _run_tool(
    tool_name: str,
    tool_input: str,
    timeout: int = 120,
    budget: ToolBudget | None = None,
    search_type: str = "auto",
) -> str:
    # Refused and unknown requests count too, so a model can't loop on them forever.
    if budget is not None and not budget.try_consume():
        return budget.message()
    if tool_name not in _RUNNERS:
        return f"Unknown tool: {tool_name}"
    if not is_tool_enabled(tool_name):
        return disabled_result(tool_name)
    if not str(tool_input).strip():
        return (
            f"Tool call error: 'input' is required for {tool_name} but was not provided. "
            "Retry with the target value as the 'input' parameter."
        )
    try:
        extra = {"search_type": search_type} if tool_name == "search_leakcheck" else {}
        return await _RUNNERS[tool_name](tool_input, timeout, **extra)
    except Exception as exc:
        return f"Error: {exc}"


async def _with_key_prompts(events: AsyncIterator[dict]) -> AsyncIterator[dict]:
    """Pass chat events through; after a tool result that lacks a key, add a ``key_required`` event.

    The tool card shows the result to the model's reader as text; this event lets the UI show the
    link (and its disclosure note) as a real link. The UI shows it once per tool per page session.
    """
    async for event in events:
        yield event
        if event.get("type") != "tool_result":
            continue
        missing = parse_key_required(event.get("output") or "")
        if missing:
            yield {
                "type": "key_required",
                "tool": event.get("tool", ""),
                "missing_keys": missing,
                "links": key_links(missing),
            }


def _given_check(call: RanTool) -> Check:
    """A check of the browser's loop, with the status /api/run gave it, whatever its text looks like."""
    is_same = call.outcome is classify(call.output)
    return Check(call.tool, target_of(call.input, call.tool), call.output, known_outcome=None if is_same else call.outcome)


def _earlier_checks(history: list[dict]) -> list[Check]:
    """Earlier answers come back from the browser as text; the checks they list still count."""
    return [c for m in history if m.get("role") == "assistant" for c in checks_from_text(str(m.get("content", "")))]


def _model_history(history: list[dict]) -> list[dict]:
    """The conversation without the lists code wrote: a model that sees them starts to imitate them."""
    return [
        {**m, "content": narrative_of(str(m.get("content", ""))) or "(no answer)"} if m.get("role") == "assistant" else m
        for m in history
    ]


def _model_failed(why: str) -> dict:
    return {"type": "error", "message": failure_line(why).replace("**", "")}


async def _refused_address(why: str) -> AsyncIterator[dict]:
    yield _model_failed(why)


def _if_lost(started: Check, ran: list[Check], earlier: list[Check], has_text: bool) -> str:
    """The list to show when nothing more arrives. Sent before a tool runs: once the server is gone, nobody can write it."""
    return preamble([*ran, started], earlier, has_text=has_text)


async def _until_end(events: AsyncIterator[dict]) -> AsyncIterator[dict]:
    """Pass events on; an exception, or a stream that just stops, becomes the error event that ends the turn."""
    kind = ""
    try:
        async for event in events:
            kind = event.get("type", "")
            yield event
        if kind not in ("done", "error"):
            yield _model_failed("the answer stopped early")
    except Exception as exc:
        logger.debug("The chat stream broke.", exc_info=True)
        yield _model_failed(reason(exc))


async def _with_checks(events: AsyncIterator[dict], history: list[dict]) -> AsyncIterator[dict]:
    """Put the code-written list of checks before the streamed text, and filter the text.

    A ``checks`` event precedes the first text, marks a running tool ("Checks in progress") and follows
    every tool result. Each one replaces the one before it. "No checks were run" is only said at the end
    of the turn. Before a tool runs, the event also has ``if_lost``: the list for a page that gets nothing
    more, with that tool as not completed. Text passes on sentence by sentence, so a sentence is complete when it is judged.
    """
    earlier = _earlier_checks(history)
    ran: list[Check] = []
    known = list(earlier)  # shared with the filter
    claims = ClaimFilter(known)
    pending = ""  # what the running tool was asked
    started: Check | None = None  # the running tool
    shown = ""  # the list as the reader sees it now
    wrote = has_text = False  # the model sent text; some of it passed the filter
    async for event in _until_end(events):
        kind = event.get("type")
        if kind == "text":
            wrote = wrote or bool((event.get("content") or "").strip())
            if not shown:
                shown = preamble(ran, earlier, in_progress=True)
                yield {"type": "checks", "content": shown}
            text = claims.feed(event.get("content") or "")
            if text:
                has_text = has_text or bool(text.strip())
                yield {**event, "content": text}
            continue
        if kind == "tool_start":
            pending = str(event.get("input", ""))
            text = claims.flush()
            if text:
                has_text = has_text or bool(text.strip())
                yield {"type": "text", "content": text}
            shown = preamble(ran, earlier, in_progress=True)
            started = lost(event.get("tool", ""), pending)
            yield {"type": "checks", "content": shown, "if_lost": _if_lost(started, ran, earlier, has_text)}
        elif kind == "tool_result":
            check = Check(event.get("tool", ""), target_of(pending, event.get("tool", "")), event.get("output") or "")
            event = {**event, "outcome": check.outcome.value}
            started = None
            ran.append(check)
            known.append(check)
            shown = preamble(ran, earlier)
            yield event
            yield {"type": "checks", "content": shown}
            continue
        elif kind in ("done", "error"):
            if started:  # the stream broke while it ran
                ran.append(started)
                known.append(started)
            text = claims.finish()
            has_text = has_text or bool(text.strip())
            final = preamble(ran, earlier, has_text=has_text)
            if shown != final:
                shown = final
                yield {"type": "checks", "content": shown}
            if text:
                yield {"type": "text", "content": text}
            if kind == "done" and not has_text:
                yield {"type": "text", "content": ALL_REMOVED if wrote else NO_TEXT}
        yield event


async def _stream_claude(messages: list[dict]) -> AsyncIterator[dict]:
    """Yield SSE event dicts while running an agentic Claude loop with tool_use."""
    try:
        import anthropic as _anthropic
    except ImportError:
        yield {
            "type": "error",
            "message": "anthropic package not installed. Run: pip install anthropic",
        }
        return

    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        yield {"type": "error", "message": "ANTHROPIC_API_KEY not set."}
        return

    client = _anthropic.AsyncAnthropic(api_key=api_key)
    msgs = list(messages)
    budget = ToolBudget()  # one per user request; bounds the loop below

    system_prompt = (
        "You are OpenOSINT, an AI-powered OSINT investigation assistant. "
        "When the user asks you to investigate a target, use the available tools to gather intelligence. "
        "Summarize findings clearly and highlight anything suspicious or notable. "
        "Always clarify what tools you used and what each result means. "
        "Use only the tools you are given; if a tool result says it is disabled, do not retry it."
    )

    while True:
        full_content: list[dict] = []
        pending_tool_results: list[dict] = []
        current_block: dict | None = None
        current_tool_json = ""
        stop_reason = "end_turn"

        try:
            async with client.messages.stream(
                model=default_anthropic_model(),
                max_tokens=4096,
                system=system_prompt,
                tools=_offered_tools(),
                messages=msgs,
            ) as stream:
                async for event in stream:
                    etype = event.type

                    if etype == "content_block_start":
                        cb = event.content_block
                        if cb.type == "text":
                            current_block = {"type": "text", "text": ""}
                            full_content.append(current_block)
                        elif cb.type == "tool_use":
                            current_block = {
                                "type": "tool_use",
                                "id": cb.id,
                                "name": cb.name,
                                "input": {},
                            }
                            current_tool_json = ""
                            full_content.append(current_block)

                    elif etype == "content_block_delta":
                        d = event.delta
                        if (
                            d.type == "text_delta"
                            and current_block
                            and current_block["type"] == "text"
                        ):
                            current_block["text"] += d.text
                            yield {"type": "text", "content": d.text}
                        elif d.type == "input_json_delta":
                            current_tool_json += d.partial_json

                    elif etype == "content_block_stop":
                        if current_block and current_block["type"] == "tool_use":
                            try:
                                input_data = (
                                    json.loads(current_tool_json) if current_tool_json else {}
                                )
                            except Exception:
                                input_data = {"input": current_tool_json}
                            current_block["input"] = input_data

                            tool_name = current_block["name"]
                            tool_input, search_type = _tool_call_args(input_data)

                            yield {
                                "type": "tool_start",
                                "tool": tool_name,
                                "input": str(tool_input),
                            }

                            t0 = time.monotonic()
                            result = await _run_tool(tool_name, tool_input, budget=budget, search_type=search_type)
                            elapsed = round(time.monotonic() - t0, 2)

                            yield {
                                "type": "tool_result",
                                "tool": tool_name,
                                "output": result,
                                "elapsed": elapsed,
                            }
                            # Provider gets the stripped text; every subsequent
                            # round resends the whole message list.
                            model_text, _ = split_geojson_fence(result)
                            pending_tool_results.append(
                                {
                                    "type": "tool_result",
                                    "tool_use_id": current_block["id"],
                                    "content": model_text,
                                }
                            )

                        current_block = None
                        current_tool_json = ""

                final_msg = await stream.get_final_message()
                stop_reason = final_msg.stop_reason  # None: the stream closed before its end

        except Exception as exc:
            logger.debug("Provider error.", exc_info=True)
            yield _model_failed(reason(exc))
            return

        if budget.denied:
            yield {"type": "error", "message": budget.message()}
            return

        if stop_reason is None or is_cut_off(stop_reason):
            yield {"type": "text", "content": f"\n\n{CUT_OFF}"}
        if stop_reason != "tool_use" or not pending_tool_results:
            break

        msgs = msgs + [
            {"role": "assistant", "content": full_content},
            {"role": "user", "content": pending_tool_results},
        ]

    yield {"type": "done"}


async def _stream_ollama(
    messages: list[dict], ollama_host: str, ollama_model: str
) -> AsyncIterator[dict]:
    """Yield SSE event dicts using Ollama chat API with tool_use."""
    host = ollama_host.rstrip("/")
    msgs = list(messages)

    budget = ToolBudget()

    while True:
        ollama_tools = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": t["input_schema"],
                },
            }
            for t in _offered_tools()
        ]
        try:
            payload = {
                "model": ollama_model,
                "messages": msgs,
                "tools": ollama_tools,
                "stream": False,
            }
            if _httpx is not None:
                async with _httpx.AsyncClient(timeout=120, follow_redirects=False) as client:
                    r = await client.post(f"{host}/api/chat", json=payload)
                if r.status_code != 200:
                    yield _model_failed(status_reason(r.status_code, r.text))
                    return
                data = r.json()
            else:
                # fallback: run blocking requests in a thread
                _payload = payload  # capture for lambda
                raw = await asyncio.to_thread(
                    lambda: _requests.post(
                        f"{host}/api/chat", json=_payload, timeout=120, allow_redirects=False
                    )
                )
                if raw.status_code != 200:
                    yield _model_failed(status_reason(raw.status_code, raw.text))
                    return
                data = raw.json()
        except Exception as exc:
            logger.debug("Provider error.", exc_info=True)
            yield _model_failed(reason(exc))
            return

        msg = data.get("message", {})
        content = msg.get("content") or ""
        tool_calls = msg.get("tool_calls") or []

        if content:
            yield {"type": "text", "content": content}

        if not tool_calls:
            if is_cut_off(data.get("done_reason")):
                yield {"type": "text", "content": f"\n\n{CUT_OFF}"}
            break

        tool_results_for_next = []
        for tc in tool_calls:
            fn = tc.get("function", {})
            tool_name = fn.get("name", "")
            raw_args = fn.get("arguments", {})
            if isinstance(raw_args, str):
                try:
                    raw_args = json.loads(raw_args)
                except Exception:
                    raw_args = {"input": raw_args}
            tool_input, search_type = _tool_call_args(raw_args)

            yield {"type": "tool_start", "tool": tool_name, "input": str(tool_input)}

            t0 = time.monotonic()
            result = await _run_tool(tool_name, tool_input, budget=budget, search_type=search_type)
            elapsed = round(time.monotonic() - t0, 2)

            yield {"type": "tool_result", "tool": tool_name, "output": result, "elapsed": elapsed}
            model_text, _ = split_geojson_fence(result)
            tool_results_for_next.append({"role": "tool", "content": model_text})

        if budget.denied:
            yield {"type": "error", "message": budget.message()}
            return

        msgs = (
            msgs
            + [{"role": "assistant", "content": content, "tool_calls": tool_calls}]
            + tool_results_for_next
        )

    yield {"type": "done"}


async def _stream_openai(
    messages: list[dict],
    base_url: str,
    api_key: str,
    model: str,
) -> AsyncIterator[dict]:
    """Yield SSE event dicts using any OpenAI-compatible chat-completions API."""
    base = base_url.rstrip("/")
    url = f"{base}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    msgs = list(messages)

    budget = ToolBudget()

    while True:
        openai_tools = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": t["input_schema"],
                },
            }
            for t in _offered_tools()
        ]
        payload = {
            "model": model,
            "messages": msgs,
            "tools": openai_tools,
            "tool_choice": "auto",
            "stream": False,
        }
        try:
            if _httpx is not None:
                async with _httpx.AsyncClient(timeout=180, follow_redirects=False) as client:
                    r = await client.post(url, json=payload, headers=headers)
                if r.status_code != 200:
                    yield _model_failed(status_reason(r.status_code, r.text))
                    return
                data = r.json()
            else:
                _payload = payload  # capture for lambda
                raw = await asyncio.to_thread(
                    lambda: _requests.post(
                        url, json=_payload, headers=headers, timeout=180, allow_redirects=False
                    )
                )
                if raw.status_code != 200:
                    yield _model_failed(status_reason(raw.status_code, raw.text))
                    return
                data = raw.json()
        except Exception as exc:
            logger.debug("Provider error.", exc_info=True)
            yield _model_failed(reason(exc))
            return

        choices = data.get("choices") or []
        if not choices:
            yield _model_failed("the endpoint returned no choices; check that the model supports tool calling")
            return
        msg = choices[0].get("message", {})
        content = msg.get("content") or ""
        tool_calls = msg.get("tool_calls") or []

        if content:
            yield {"type": "text", "content": content}

        if not tool_calls:
            if is_cut_off(choices[0].get("finish_reason")):
                yield {"type": "text", "content": f"\n\n{CUT_OFF}"}
            break

        tool_results_for_next = []
        for tc in tool_calls:
            fn = tc.get("function", {})
            tool_name = fn.get("name", "")
            raw_args = fn.get("arguments", {})
            if isinstance(raw_args, str):
                try:
                    raw_args = json.loads(raw_args)
                except Exception:
                    raw_args = {"input": raw_args}
            tool_input, search_type = _tool_call_args(raw_args)

            yield {"type": "tool_start", "tool": tool_name, "input": str(tool_input)}

            t0 = time.monotonic()
            result = await _run_tool(tool_name, tool_input, budget=budget, search_type=search_type)
            elapsed = round(time.monotonic() - t0, 2)

            yield {"type": "tool_result", "tool": tool_name, "output": result, "elapsed": elapsed}
            model_text, _ = split_geojson_fence(result)
            tool_results_for_next.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.get("id", ""),
                    "content": model_text,
                }
            )

        if budget.denied:
            yield {"type": "error", "message": budget.message()}
            return

        msgs = (
            msgs
            + [{"role": "assistant", "content": content, "tool_calls": tool_calls}]
            + tool_results_for_next
        )

    yield {"type": "done"}


# ---------------------------------------------------------------------------
# Demo chat — pre-scripted SSE stream, no API key required
# ---------------------------------------------------------------------------


async def _demo_chat_stream(message: str) -> AsyncIterator[dict]:
    """Yield scripted SSE events that look like a real investigation."""

    async def stream_text(text: str) -> AsyncIterator[dict]:
        words = text.split(" ")
        for i, word in enumerate(words):
            chunk = word if i == len(words) - 1 else word + " "
            yield {"type": "text", "content": chunk}
            await asyncio.sleep(0.03)

    msg_lower = message.lower()

    # --- tools / availability query ---
    if any(kw in msg_lower for kw in ("tool", "available", "what can")):
        lines = [
            "I have **17 OSINT tools** available for investigations:\n\n",
            "**Identity:** `search_email`, `search_username`, `search_leakcheck`, `search_breach`\n\n",
            "**Network:** `search_ip`, `search_whois`, `search_domain`, `search_ip2location`, `search_abuseipdb`\n\n",
            "**Recon:** `generate_dorks`, `search_paste`, `search_phone`, `search_shodan`, `search_virustotal`, `search_censys`, `search_dns`, `search_github`\n\n",
            "Just give me a target — email address, username, domain, or IP.",
        ]
        for line in lines:
            async for event in stream_text(line):
                yield event
        yield {"type": "done"}
        return

    # --- email investigation ---
    email_match = EMAIL_FIND_RE.search(message)
    if email_match or any(kw in msg_lower for kw in ("email", "investigate", "@")):
        email = email_match.group(0) if email_match else "demo@example.com"
        async for event in stream_text(f"Investigating **{email}**...\n\n"):
            yield event

        yield {"type": "tool_start", "tool": "search_email", "input": email}
        await asyncio.sleep(1.5)
        yield {
            "type": "tool_result",
            "tool": "search_email",
            "output": (
                "[+] Spotify       https://open.spotify.com/user/demo\n"
                "[+] GitHub        https://github.com/demo\n"
                "[+] Gravatar      https://gravatar.com/demo\n"
                "[+] WordPress     https://wordpress.com/demo\n"
                "[*] Holehe scan complete — 4 accounts found"
            ),
            "elapsed": 1.4,
        }

        yield {"type": "tool_start", "tool": "search_breach", "input": email}
        await asyncio.sleep(1.2)
        yield {
            "type": "tool_result",
            "tool": "search_breach",
            "output": (
                "[!] LinkedIn (2016-05-17) — Passwords, Email addresses\n"
                "[!] Adobe (2013-10-04) — Passwords, Email addresses, Usernames\n"
                "[*] 2 breach(es) found via HaveIBeenPwned"
            ),
            "elapsed": 1.1,
        }

        summary = (
            f"## Summary\n\nTarget **{email}** has accounts on **4 platforms** "
            "and appears in **2 known data breaches** (LinkedIn 2016, Adobe 2013). "
            "Credential rotation strongly advised."
        )
        async for event in stream_text(summary):
            yield event
        yield {"type": "done"}
        return

    # --- IP investigation ---
    ip_match = re.search(r"\b(\d{1,3}\.){3}\d{1,3}\b", message)
    if ip_match or "ip" in msg_lower:
        ip = ip_match.group(0) if ip_match else "8.8.8.8"

        yield {"type": "tool_start", "tool": "search_ip", "input": ip}
        await asyncio.sleep(1.0)
        yield {
            "type": "tool_result",
            "tool": "search_ip",
            "output": (
                f"[+] IP: {ip}\n"
                "[+] Hostname: dns.google\n"
                "[+] Country: US — Mountain View, California\n"
                "[+] Org: AS15169 Google LLC\n"
                "[+] Timezone: America/Los_Angeles"
            ),
            "elapsed": 0.9,
        }

        yield {"type": "tool_start", "tool": "search_whois", "input": ip}
        await asyncio.sleep(0.8)
        yield {
            "type": "tool_result",
            "tool": "search_whois",
            "output": (
                "[+] IP Range: 8.8.8.0/24\n"
                "[+] Owner: Google LLC\n"
                "[+] Abuse: network-abuse@google.com\n"
                "[+] Country: US\n"
                "[+] Registered: 2014-03-14"
            ),
            "elapsed": 0.7,
        }

        summary = (
            f"**{ip}** is a Google public DNS server located in Mountain View, "
            "California. Owned by Google LLC (AS15169). No threat indicators found."
        )
        async for event in stream_text(summary):
            yield event
        yield {"type": "done"}
        return

    # --- default ---
    default_msg = (
        "I can help you investigate **emails**, **usernames**, **domains**, "
        "and **IP addresses** using 16 specialized OSINT tools. "
        "What would you like to look into?"
    )
    async for event in stream_text(default_msg):
        yield event
    yield {"type": "done"}


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------


class PassiveModeMiddleware:
    """Pure ASGI. Marks every request that must be demo-restricted as forced-passive, so
    no setting, env var or header can enable active tools for a public instance. Only
    restricts; nothing here can turn active tools on."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        restricted, _ = _request_restriction(Request(scope))
        with forced_passive(restricted):
            await self.app(scope, receive, send)


def create_app(host: str | None = None, port: int | None = None) -> FastAPI:
    """Build the FastAPI app. `host` is the address this process will be
    bound to, if known — it decides the DEMO_MODE network-exposure invariant
    (see the module note near DEMO_MODE's definition). Leave it unset only
    when the bind address genuinely isn't known yet; that fails closed to
    restricted, not open."""
    global DEMO_MODE, DEMO_REASON, LOGIN_REQUIRED
    DEMO_MODE = _compute_demo_mode(host)
    DEMO_REASON = _compute_demo_reason(host)
    LOGIN_REQUIRED = web_login.is_required(loopback_bind=_is_loopback_host(host))
    set_surface(_compute_web_surface(host))

    app = FastAPI(
        title="OpenOSINT",
        version=_VERSION,
        docs_url=None,
        redoc_url=None,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=_ALLOWED_ORIGINS,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(RequestGuardMiddleware, loopback_bind=_is_loopback_host(host), port=port)
    app.add_middleware(PassiveModeMiddleware)
    if LOGIN_REQUIRED:  # last added = outermost: it answers before everything above
        app.add_middleware(web_login.LoginMiddleware, token=web_login.resolve_token())

    # ------------------------------------------------------------------
    # GET /api/health
    # ------------------------------------------------------------------

    @app.get("/api/health")
    async def health(request: Request):
        restricted, restriction_reason = _request_restriction(request)
        # Restricted: the server's own backend is not used, so it is not contacted or named either.
        ai_backend, ollama_host, ollama_reachable = ("none", None, None) if restricted else _get_ai_backend()
        return {
            "status": "ok",
            "version": _VERSION,
            "demo_mode": DEMO_MODE and restricted,  # a signed-in owner is not in demo mode
            "restricted": restricted,
            "restriction_reason": restriction_reason or None,
            "setup_complete": _is_setup_complete(),
            "ai_backend": ai_backend,
            # Several names and no OPENOSINT_PROVIDER: the chat stops until one is chosen.
            "configured_providers": providers.configured_names(),
            "provider": os.environ.get(providers.ENV, "").strip().lower() or None,
            "ollama_host": ollama_host and safe_url(ollama_host),
            "ollama_reachable": ollama_reachable,
            # The Board invite card (null when OPENOSINT_NO_BOARD_INVITE is set); the page shows it.
            "board_invite": board_invite.web_config(),
            # The page hides its "Star on GitHub" prompt when OPENOSINT_INVESTIGATION_ONLY is on.
            "investigation_only": investigation_only.is_on(),
        }

    # ------------------------------------------------------------------
    # GET /api/tools
    # ------------------------------------------------------------------

    @app.get("/api/tools")
    async def list_tools():
        result = []
        for meta in _TOOL_CATALOG:
            available, reason = _check_available(meta)
            policy = TOOL_POLICY[meta["name"]]
            is_enabled = is_tool_enabled(meta["name"])
            if not is_enabled:
                available = False
                reason = (
                    f"Disabled in passive mode ({policy.noise.value}). "
                    + ("Not available on this public instance." if is_forced_passive() else "Turn on active tools in Settings.")
                )
            result.append(
                {
                    "name": meta["name"],
                    "description": describe(meta["name"], meta["description"]),
                    "noise": policy.noise.value,
                    "noise_label": label(meta["name"]),
                    "noise_note": policy.note,
                    "active_part": policy.active_part,
                    "enabled": is_enabled,
                    "input_label": meta["input_label"],
                    "input_placeholder": meta["input_placeholder"],
                    "category": meta["category"],
                    "icon": meta.get("icon", ""),
                    "tool_type": meta.get("tool_type", "A"),
                    "required_keys": meta.get("requires_env", []),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "input": {
                                "type": "string",
                                "description": meta["input_label"],
                                "example": meta["input_placeholder"],
                            },
                            **meta.get("extra_inputs", {}),
                        },
                        "required": ["input"],
                    },
                    "available": available,
                    "unavailable_reason": reason,
                }
            )
        return result

    # ------------------------------------------------------------------
    # GET/POST /api/policy  — passive/active mode and the per-request call cap
    # ------------------------------------------------------------------

    @app.get("/api/policy")
    async def get_policy(request: Request):
        restricted, restriction_reason = _request_restriction(request)
        return {
            "allow_active": is_tool_enabled("search_username"),
            "restricted": restricted,
            "can_change": _setup_token_is_waived(request),
            "max_tool_calls": max_tool_calls(),
            # The browser loop refuses to send to another provider than this one.
            "provider": os.environ.get(providers.ENV, "").strip().lower() or None,
            "restriction_reason": restriction_reason if restricted else None,
            "active_tools": [
                {"name": n, "noise": p.noise.value, "note": p.note}
                for n, p in TOOL_POLICY.items()
                if not p.is_passive
            ],
        }

    @app.post("/api/policy")
    async def set_policy(request: Request):
        restricted, reason = _request_restriction(request)
        if restricted:
            return JSONResponse(
                {"status": "error", "message": f"Active tools cannot be enabled here: {reason}."},
                status_code=403,
            )
        if denied := _setup_denial(request):
            return denied
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return JSONResponse(
                {"status": "error", "message": "Content-Type must be application/json."}, status_code=415
            )
        body = await request.json()
        if not isinstance(body, dict) or not isinstance(body.get("allow_active"), bool):
            return JSONResponse(
                {"status": "error", "message": 'Body must be {"allow_active": true|false}.'}, status_code=400
            )
        if value_source(ENV_ALLOW_ACTIVE) == "environment":
            return JSONResponse(
                {
                    "status": "error",
                    "message": f"{ENV_ALLOW_ACTIVE} is set as a real environment variable; change it there.",
                },
                status_code=409,
            )
        value = "1" if body["allow_active"] else "0"
        try:
            write_config({ENV_ALLOW_ACTIVE: value})
        except OSError as exc:
            return JSONResponse(
                {"status": "error", "message": f"Could not save to {config_path()}: {exc.strerror or 'write failed'}."},
                status_code=500,
            )
        os.environ[ENV_ALLOW_ACTIVE] = value
        return {"status": "ok", "allow_active": env_allows_active()}

    # ------------------------------------------------------------------
    # GET /api/sponsors
    # ------------------------------------------------------------------

    @app.get("/api/sponsors")
    async def list_sponsors():
        from openosint.sponsors import SponsorsFileMissing, SponsorsValidationError, load_sponsors

        try:
            sponsors = load_sponsors()
        except SponsorsFileMissing:
            # Fallback only: sponsors.json ships inside the package.
            sponsors = []
        except SponsorsValidationError as exc:
            return JSONResponse({"status": "error", "message": str(exc)}, status_code=500)
        # The contact is for us, not for the page.
        public = [{k: v for k, v in sponsor.items() if k != "contact"} for sponsor in sponsors]
        return {"status": "ok", "sponsors": public}

    # ------------------------------------------------------------------
    # GET /api/tiles/{z}/{x}/{y} — globe basemap tile proxy (see the
    # module-level comment near _tile_cache for why this exists).
    # ------------------------------------------------------------------

    @app.get("/api/tiles/{z}/{x}/{y}")
    async def get_tile(z: int, x: int, y: int, request: Request):
        if z < 0 or z > _TILE_MAX_ZOOM or x < 0 or x >= 2**z or y < 0 or y >= 2**z:
            return Response(status_code=404)
        if investigation_only.is_on():  # no request to EOX: the globe draws without imagery
            return Response(content=_BLANK_TILE, media_type="image/gif")

        cache_key = (z, x, y)
        cached = _tile_cache_get(cache_key)

        if cached is None:
            client_ip = _get_client_ip(request)
            if not _check_tile_rate_limit(client_ip):
                return Response(status_code=429)

            url = _EOX_TILE_URL.format(z=z, y=y, x=x)
            try:
                resp = await asyncio.to_thread(_fetch_tile, url)
            except Exception as exc:
                logging.getLogger(__name__).warning(
                    "Tile fetch failed for z=%d x=%d y=%d: %s", z, x, y, type(exc).__name__
                )
                return Response(content=_BLANK_TILE, media_type="image/gif")

            if resp.status_code != 200:
                logging.getLogger(__name__).warning(
                    "Tile server returned HTTP %d for z=%d x=%d y=%d", resp.status_code, z, x, y
                )
                return Response(content=_BLANK_TILE, media_type="image/gif")

            cached = resp.content
            _tile_cache_set(cache_key, cached)

        # Imagery is a static 2020 composite — content-addressed ETag lets the
        # browser cache absorb repeat views instead of the in-process LRU.
        etag = f'"{hashlib.sha256(cached).hexdigest()[:16]}"'
        headers = {"Cache-Control": _TILE_CACHE_CONTROL, "ETag": etag}
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)

        return Response(content=cached, media_type="image/jpeg", headers=headers)

    # ------------------------------------------------------------------
    # POST /api/run/{tool_name}
    # ------------------------------------------------------------------

    @app.post("/api/run/{tool_name}")
    async def run_tool(tool_name: str, req: RunRequest, request: Request):
        if tool_name not in _RUNNERS:
            return JSONResponse(
                {
                    "status": "error",
                    "output": f"Unknown tool: {tool_name}",
                    "outcome": Outcome.NOT_CHECKED.value,
                    "tool": tool_name,
                    "elapsed": 0,
                },
                status_code=404,
            )

        if not is_tool_enabled(tool_name):
            return JSONResponse(
                {
                    "status": "disabled_in_passive_mode",
                    "output": disabled_result(tool_name),
                    "outcome": Outcome.NOT_CHECKED.value,
                    "tool": tool_name,
                    "elapsed": 0,
                },
                status_code=403,
            )

        # Rate-limit keyless tools per real client IP
        if tool_name in _KEYLESS_TOOLS:
            client_ip = _get_client_ip(request)
            if not _check_rate_limit(client_ip):
                return JSONResponse(
                    {
                        "status": "error",
                        "output": "Rate limit exceeded. Please wait before retrying.",
                        "outcome": Outcome.NOT_CHECKED.value,
                        "tool": tool_name,
                        "elapsed": 0,
                    },
                    status_code=429,
                )

        restricted, restriction_reason = _request_restriction(request)

        # Breach data is never served from the operator's own key, BYOK or not —
        # this is a hard block with no flag, since the public-demo concern is
        # not just HIBP's ToS but the operator acting as controller for a
        # breach lookup on a non-consenting third party. See .claude/LEGAL_CONTEXT.md.
        if restricted and tool_name in _BREACH_TOOLS:
            return JSONResponse(
                {
                    "status": "error",
                    "output": "Breach-data lookups are disabled: " + restriction_reason,
                    "outcome": Outcome.NOT_CHECKED.value,
                    "tool": tool_name,
                    "elapsed": 0,
                },
                status_code=403,
            )

        # Check that ALL required keys are present.
        # When restricted, the operator's own env var never counts — only a
        # caller-supplied key (BYOK) can satisfy a credentialed tool, so a
        # publicly-reachable instance can never run a lookup on a locally-held key.
        meta = next((m for m in _TOOL_CATALOG if m["name"] == tool_name), None)
        if meta:
            supplied: dict[str, str] = req.api_keys or {}
            if restricted:
                # search_ip/search_github work keyless (requires_env is empty
                # for both — the token only raises rate limits), but their
                # tool modules do `api_key or os.environ.get(...)` internally,
                # so a locally-held key would still leak through if we only
                # checked requires_env here. Gate them the same as a hard
                # requirement when restricted.
                demo_required_keys = set(meta.get("requires_env", []))
                optional_key = _OPTIONAL_OPERATOR_KEY_ENV.get(tool_name)
                if optional_key:
                    demo_required_keys.add(optional_key)
                missing = [k for k in sorted(demo_required_keys) if not supplied.get(k)]
            else:
                required_keys: list[str] = meta.get("requires_env", [])
                missing = [
                    k for k in required_keys
                    if not supplied.get(k) and not os.environ.get(k, "").strip()
                ]
            if missing:
                how_to_get = {k: resolve(meta.get("env_hints", {}).get(k, "")) for k in missing}
                error_message = (
                    f"API key required — {restriction_reason}, so a locally-held key "
                    "cannot be used for this lookup. Pass your own key in the api_keys "
                    "field, or self-host with your own .env."
                    if restricted
                    else (
                        "API key required — pass it in the api_keys field "
                        "or set the corresponding environment variable"
                    )
                )
                return JSONResponse(
                    {
                        "status": "error",
                        "key_required": True,
                        "missing_keys": missing,
                        "how_to_get": how_to_get,
                        "links": key_links(missing),
                        "tool": tool_name,
                        "error": error_message,
                        "outcome": Outcome.NOT_CHECKED.value,
                        "elapsed": 0,
                    }
                )

        # api_keys values are intentionally not logged anywhere in this handler
        start = time.monotonic()
        try:
            extra = {"bbox": req.bbox} if tool_name == "search_gdelt_geo" and req.bbox else {}
            if tool_name == "search_leakcheck":
                extra = {"search_type": req.search_type}
            result = await _RUNNERS[tool_name](req.input, req.timeout, req.api_keys or {}, **extra)
            elapsed = round(time.monotonic() - start, 2)
            outcome = classify(result).value
            return {"status": "ok", "output": result, "outcome": outcome, "tool": tool_name, "elapsed": elapsed}
        except Exception as exc:
            elapsed = round(time.monotonic() - start, 2)
            return JSONResponse(
                {
                    "status": "error",
                    "output": f"Internal error: {exc}",
                    "outcome": Outcome.NOT_CHECKED.value,
                    "tool": tool_name,
                    "elapsed": elapsed,
                },
                status_code=500,
            )

    # ------------------------------------------------------------------
    # GET /api/stream/{tool_name}  — Server-Sent Events
    # ------------------------------------------------------------------

    @app.get("/api/stream/{tool_name}")
    async def stream_tool(request: Request, tool_name: str, input: str, timeout: int = 120):
        if tool_name not in _RUNNERS:

            async def _err() -> AsyncIterator[dict]:
                yield {"data": json.dumps({"line": f"Unknown tool: {tool_name}", "done": False})}
                yield {"data": json.dumps({"line": "", "done": True, "elapsed": 0})}

            return EventSourceResponse(_err(), ping=15)

        if not is_tool_enabled(tool_name):

            async def _disabled() -> AsyncIterator[dict]:
                yield {"data": json.dumps({"line": disabled_result(tool_name), "done": False})}
                yield {"data": json.dumps({"line": "", "done": True, "elapsed": 0})}

            return EventSourceResponse(_disabled(), ping=15)

        # This endpoint has no BYOK parameter — it always falls back to a
        # locally-held env-var key. When restricted that must never happen,
        # so every credentialed tool (and breach unconditionally) is blocked
        # here outright rather than gated. Use POST /api/tools/{tool}/run with
        # a caller-supplied key instead.
        if tool_name in _KEYLESS_TOOLS and not _check_rate_limit(_get_client_ip(request)):

            async def _limited() -> AsyncIterator[dict]:
                yield {"data": json.dumps({"line": "Rate limit exceeded. Please wait before retrying.", "done": False})}
                yield {"data": json.dumps({"line": "", "done": True, "elapsed": 0})}

            return EventSourceResponse(_limited(), ping=15)

        restricted, restriction_reason = _request_restriction(request)
        _meta = next((m for m in _TOOL_CATALOG if m["name"] == tool_name), None)
        _needs_operator_key = bool(
            (_meta and _meta.get("requires_env")) or tool_name in _OPTIONAL_OPERATOR_KEY_ENV
        )
        if restricted and (tool_name in _BREACH_TOOLS or _needs_operator_key):

            async def _blocked() -> AsyncIterator[dict]:
                msg = (
                    f"Breach-data lookups are disabled: {restriction_reason}."
                    if tool_name in _BREACH_TOOLS
                    else (
                        f"This tool requires an API key ({restriction_reason}, so a "
                        "locally-held key cannot be used). Use POST /api/tools/{tool}/run "
                        "with your own key, or self-host with your own .env."
                    )
                )
                yield {"data": json.dumps({"line": msg, "done": False})}
                yield {"data": json.dumps({"line": "", "done": True, "elapsed": 0})}

            return EventSourceResponse(_blocked(), ping=15)

        async def event_gen() -> AsyncIterator[dict]:
            yield {
                "data": json.dumps({"line": f"[*] Running {tool_name} on: {input}", "done": False})
            }
            yield {"data": json.dumps({"line": "", "done": False})}
            start = time.monotonic()
            try:
                result = await _RUNNERS[tool_name](input, timeout)
                elapsed = round(time.monotonic() - start, 2)
                for line in result.splitlines():
                    if await request.is_disconnected():
                        return
                    yield {"data": json.dumps({"line": line, "done": False})}
                    await asyncio.sleep(0.012)
                yield {"data": json.dumps({"line": "", "done": True, "elapsed": elapsed})}
            except Exception as exc:
                elapsed = round(time.monotonic() - start, 2)
                yield {"data": json.dumps({"line": f"Error: {exc}", "done": False})}
                yield {"data": json.dumps({"line": "", "done": True, "elapsed": elapsed})}

        return EventSourceResponse(event_gen(), ping=15)

    # ------------------------------------------------------------------
    # GET /api/chat/test — lightweight backend connectivity check
    # ------------------------------------------------------------------

    @app.get("/api/chat/test")
    async def chat_test(request: Request):
        restricted, restriction_reason = _request_restriction(request)
        if restricted:  # /api/chat refuses it too; do not probe, or name, the operator's endpoint
            message = f"Server-side LLM is disabled ({restriction_reason}) — add your own API key in Settings."
            return {"status": "ok", "backend": "none", "ollama_reachable": None, "message": message}
        try:
            configured = _configured_backend()
        except providers.ProviderError as exc:
            return {"status": "ok", "backend": "none", "ollama_reachable": None, "message": str(exc)}
        address = {"openai": "OPENAI_BASE_URL", "ollama": "OLLAMA_HOST"}.get(configured, "")
        refused = refusal(address, os.environ.get(address)) if address else ""
        if refused:
            return {"status": "ok", "backend": "none", "ollama_reachable": None, "message": refused}
        if configured == "claude":
            has_key = bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())
            return {"status": "ok", "backend": "claude" if has_key else "none", "ollama_reachable": None}

        # OpenAI-compatible endpoint (LiteLLM, llama-swap, vLLM, …).
        openai_base = os.environ.get("OPENAI_BASE_URL", "").strip().rstrip("/")
        if configured == "openai":
            api_key = os.environ.get("OPENAI_API_KEY", "").strip()
            probe = await _probe_openai_endpoint(openai_base, api_key)
            # Reachable means the backend is configured & answering, even if the
            # key is rejected (401/403) — the chat path will surface the auth
            # error clearly rather than being silently blocked as "none".
            return {
                "status": "ok",
                "backend": "openai" if probe["reachable"] else "none",
                "openai_reachable": probe["reachable"],
                "openai_auth_ok": probe["auth_ok"],
                "openai_status_code": probe["status_code"],
                "openai_base_url": safe_url(openai_base),
            }

        ollama_host = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
        try:
            if _httpx is not None:
                async with _httpx.AsyncClient(timeout=1.5, follow_redirects=False) as client:
                    r = await client.get(f"{ollama_host}/api/tags")
                    reachable = r.status_code == 200
            else:
                raw = await asyncio.to_thread(
                    lambda: _requests.get(f"{ollama_host}/api/tags", timeout=1.5)
                )
                reachable = raw.status_code == 200
        except Exception:
            reachable = False

        return {
            "status": "ok",
            "backend": "ollama" if reachable else "none",
            "ollama_reachable": reachable,
        }

    # ------------------------------------------------------------------
    # POST /api/openai/test — probe an OpenAI-compatible endpoint from the
    # server (the browser cannot: an http:// endpoint is blocked as
    # mixed-content from the https:// UI, and cross-origin requests fail CORS).
    # Accepts the values typed in Settings so the user can test before saving.
    # ------------------------------------------------------------------

    @app.post("/api/openai/test")
    async def openai_test(req: OpenAITestRequest, request: Request):
        # Same coupling bug as /api/chat (GHSA-q6cw-g86h-m2cq), and arguably
        # worse here: this endpoint echoes the probe result back to the
        # caller, making it a non-blind SSRF oracle for internal port
        # scanning if the destination/credential split isn't enforced.
        if _byo_backend_enabled():
            _check_browser_origin(request)

        if req.openai_base_url:
            base_url, refused = await _client_address("OPENAI_BASE_URL", req.openai_base_url)
            api_key = (req.openai_api_key or "").strip()  # no os.environ fallback, ever
        else:
            restricted, restriction_reason = _request_restriction(request)
            base_url = os.environ.get("OPENAI_BASE_URL", "").strip()
            api_key = os.environ.get("OPENAI_API_KEY", "").strip()
            refused = (
                f"The server's own endpoint cannot be tested here: {restriction_reason}."
                if restricted
                else refusal("OPENAI_BASE_URL", base_url)
            )

        if refused:
            return {"status": "ok", "reachable": False, "auth_ok": False, "status_code": None, "message": refused}
        if not base_url:
            return {"status": "ok", "reachable": False, "auth_ok": False, "status_code": None}
        probe = await _probe_openai_endpoint(base_url, api_key)
        return {"status": "ok", **probe, "openai_base_url": safe_url(base_url.rstrip("/"))}

    # ------------------------------------------------------------------
    # POST /api/chat  — AI chat with tool_use, SSE streaming
    # ------------------------------------------------------------------

    @app.post("/api/chat")
    async def chat(req: ChatRequest, request: Request):
        restricted, restriction_reason = _request_restriction(request)
        if restricted:
            async def _demo_block():
                message = f"Server-side LLM is disabled ({restriction_reason}) — add your own API key in Settings."
                yield f'data: {json.dumps({"type": "error", "message": message})}\n\n'
                yield f'data: {json.dumps({"type": "done"})}\n\n'
            return StreamingResponse(
                _demo_block(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        if _byo_backend_enabled():
            _check_browser_origin(request)

        messages: list[dict] = []
        for h in req.history:
            role = h.get("role", "user")
            content = h.get("content", "")
            if role in ("user", "assistant") and content:
                messages.append({"role": role, "content": content})
        messages.append({"role": "user", "content": req.message})

        try:
            backend = _select_chat_backend(req)
        except providers.ProviderError as exc:
            message = str(exc)

            async def _no_provider():
                yield f'data: {json.dumps({"type": "error", "message": message})}\n\n'
                yield f'data: {json.dumps({"type": "done"})}\n\n'
            return StreamingResponse(_no_provider(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

        # Resolve backend-specific connection params up front (not inside the
        # generator) so a validation failure returns a proper HTTP error
        # instead of being swallowed as an SSE event after streaming started.
        openai_base_url = ""
        openai_api_key = ""
        openai_model = ""
        ollama_host = ""
        refused = ""

        if backend == "openai":
            if req.openai_base_url:
                openai_base_url, refused = await _client_address("OPENAI_BASE_URL", req.openai_base_url)
                openai_api_key = (req.openai_api_key or "").strip()  # no os.environ fallback, ever
            else:
                openai_base_url = os.environ.get("OPENAI_BASE_URL", "http://localhost:4000/v1")
                openai_api_key = os.environ.get("OPENAI_API_KEY", "")
            openai_model = (req.openai_model or os.environ.get("OPENAI_MODEL", "gpt-4o-mini")).strip()
        elif backend == "ollama":
            default_ollama = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
            is_named = "ollama_host" in req.model_fields_set and req.ollama_host  # not the field's default
            # The page sends back the address it got from /api/health, which has no login.
            own = {default_ollama.rstrip("/"), safe_url(default_ollama).rstrip("/")}
            if is_named and req.ollama_host.rstrip("/") not in own:
                ollama_host, refused = await _client_address("OLLAMA_HOST", req.ollama_host)
            else:
                ollama_host = default_ollama
        is_model_named = "ollama_model" in req.model_fields_set and req.ollama_model
        ollama_model = req.ollama_model if is_model_named else os.environ.get("OLLAMA_MODEL", "").strip() or "llama3.2"

        refused = refused or refusal("OPENAI_BASE_URL", openai_base_url) or refusal("OLLAMA_HOST", ollama_host)

        async def generate():
            sent = _model_history(messages)
            if refused:
                gen = _refused_address(refused)
            elif backend == "openai":
                gen = _stream_openai(sent, openai_base_url, openai_api_key, openai_model)
            elif backend == "ollama":
                gen = _stream_ollama(sent, ollama_host, ollama_model)
            else:
                gen = _stream_claude(sent)

            async for event in _with_key_prompts(_with_checks(gen, messages)):
                yield f"data: {json.dumps(event)}\n\n"

        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    # ------------------------------------------------------------------
    # POST /api/checks  — the list and the filter for the browser's own chat loop. No state, no network.
    # ------------------------------------------------------------------

    @app.post("/api/checks")
    async def checks_for_browser_loop(req: ChecksRequest):
        ran = [_given_check(c) for c in req.calls]
        earlier = _earlier_checks(req.history)
        text = filtered(req.text, [*earlier, *ran])
        has_text = req.has_text or bool(text)
        if req.state == "answered" and not has_text:
            text = ALL_REMOVED if req.text.strip() or req.lost_text else NO_TEXT
        return {
            "checks": preamble(
                ran, earlier, in_progress=req.state == "running", has_text=has_text or req.state == "waiting"
            ),
            "if_lost": _if_lost(lost(req.started.tool, req.started.input), ran, earlier, has_text) if req.started else "",
            "text": text,
            "has_text": has_text,
        }

    # ------------------------------------------------------------------
    # POST /api/setup  — save API keys to .env
    # ------------------------------------------------------------------

    @app.post("/api/setup")
    async def setup(request: Request):
        # GHSA-cqr4-hcfp-m6m4: this endpoint writes to live process env vars
        # and the config file, so it must never be reachable from the network.
        # Without OPENOSINT_SETUP_TOKEN only a direct local browser is allowed; with it, only its holder.
        if denied := _setup_denial(request):
            return denied

        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return JSONResponse(
                {"status": "error", "message": "Content-Type must be application/json."},
                status_code=415,
            )

        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse(
                {"status": "error", "message": "Body must be a JSON object of KEY: value pairs."},
                status_code=400,
            )

        accepted: dict[str, str] = {}
        rejected: list[str] = []
        refused = ""
        for k, v in body.items():
            key = str(k).strip()
            v_str = str(v).strip()
            if not v_str:
                continue
            if key not in _SETUP_ALLOWED_KEYS:
                rejected.append(key)
                continue
            if key in _SETUP_URL_KEYS:
                refused = refusal(key, v_str)
                if refused or not _is_valid_base_url(v_str):
                    logger.warning("%s was not saved: the address is refused.", key)
                    rejected.append(key)
                    continue
            try:
                validate_pair(key, v_str)
            except ValueError:
                rejected.append(key)
                continue
            accepted[key] = v_str

        # A real environment variable outranks the config file on every future start,
        # so saving over one would only look like it worked until the next restart.
        shadowed = sorted(k for k in accepted if value_source(k) == "environment")
        try:
            if accepted:
                write_config(accepted)
        except OSError as exc:
            logging.getLogger(__name__).error("Could not write %s: %s", config_path(), exc)
            return JSONResponse(
                {
                    "status": "error",
                    "message": f"Could not save to {config_path()}: {exc.strerror or 'write failed'}.",
                },
                status_code=500,
            )
        for key, value in accepted.items():
            if key not in shadowed:
                os.environ[key] = value
                mark_saved(key)
        applied = [k for k in accepted if k not in shadowed]
        return {
            "status": "ok",
            "applied": applied,
            "rejected": rejected,
            "shadowed_by_environment": shadowed,
            "saved_to": str(config_path()),
            "message": refused,
        }

    # ------------------------------------------------------------------
    # GET /api/setup/status  — the key form's field list + what is configured
    # ------------------------------------------------------------------

    @app.get("/api/setup/status")
    async def setup_status(request: Request):
        restricted, _ = _request_restriction(request)
        can_save = _setup_token_is_waived(request)  # without entering the token
        fields = public_catalog()
        if not restricted:
            saved = set(read_config())  # names only; values never leave config_store
            for field in fields:
                source = value_source(field["key"])
                field["configured"] = source is not None
                field["source"] = source
                field["saved_in_config"] = field["key"] in saved
                # Saved to config.env, but a real environment variable wins on every start.
                field["shadowed"] = field["saved_in_config"] and source == "environment"
                field["unused"] = (
                    source is not None and field["key"] == LEAKCHECK_KEY_ENV and _is_leakcheck_key_unused()
                )
        return {
            "status": "ok",
            "can_save": can_save,
            "restricted": restricted,
            "forbidden_message": None if can_save else _SETUP_FORBIDDEN_MESSAGE,
            "config_path": str(config_path()) if _is_direct_local_request(request) else None,
            "keys": fields,
        }

    # ------------------------------------------------------------------
    # POST /api/demo/chat  — pre-scripted demo stream, no API key needed
    # ------------------------------------------------------------------

    # TODO: /api/demo/chat is currently unwired from the UI — decide wire-or-delete post-deploy
    @app.post("/api/demo/chat")
    async def demo_chat(req: ChatRequest):
        async def generate():
            async for event in _with_checks(_demo_chat_stream(req.message), []):
                yield f"data: {json.dumps(event)}\n\n"

        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    # ------------------------------------------------------------------
    # Graph routes — read the LOCAL SQLite graph store only. No outbound
    # network calls of any kind. followthemoney is imported lazily inside
    # each handler (via openosint.graph.web_view / .review) so a missing
    # `graph` extra degrades to 503 here and leaves every other route working.
    # ------------------------------------------------------------------

    @app.get("/api/graph/subgraph")
    async def graph_subgraph(
        request: Request,
        entity_id: str,
        depth: int = 1,
        cross_layer: bool = False,
        dataset: str | None = None,
    ):
        if denied := _graph_read_denial(request):
            return denied
        try:
            from openosint.graph.web_view import (
                build_subgraph,
                is_valid_entity_id,
                open_default_store,
            )
        except ImportError:
            return _graph_unavailable()

        if not is_valid_entity_id(entity_id):
            raise HTTPException(400, "invalid entity_id")
        if depth < 0:
            raise HTTPException(400, "depth must be >= 0")
        if dataset is not None and not dataset.strip():
            dataset = None

        def _work() -> dict:
            store = open_default_store()
            try:
                return build_subgraph(
                    store,
                    entity_id=entity_id,
                    depth=depth,
                    cross_layer=cross_layer,
                    dataset=dataset,
                )
            finally:
                store.close()

        return await asyncio.to_thread(_work)

    @app.get("/api/graph/entity")
    async def graph_entity(request: Request, entity_id: str):
        if denied := _graph_read_denial(request):
            return denied
        try:
            from openosint.graph.web_view import (
                entity_detail,
                is_valid_entity_id,
                open_default_store,
            )
        except ImportError:
            return _graph_unavailable()

        if not is_valid_entity_id(entity_id):
            raise HTTPException(400, "invalid entity_id")

        def _work() -> dict | None:
            store = open_default_store()
            try:
                return entity_detail(store, entity_id)
            finally:
                store.close()

        detail = await asyncio.to_thread(_work)
        if detail is None:
            raise HTTPException(404, "entity not found")
        return detail

    @app.get("/api/graph/review/candidates")
    async def graph_review_candidates(
        request: Request,
        schema: str | None = None,
        min_score: float | None = None,
        max_score: float | None = None,
        dataset: str | None = None,
    ):
        if denied := _graph_read_denial(request):
            return denied
        try:
            from dataclasses import asdict

            from openosint.graph.review import list_review_candidates
            from openosint.graph.web_view import open_default_store
        except ImportError:
            return _graph_unavailable()

        def _work() -> list[dict]:
            store = open_default_store()
            try:
                candidates = list_review_candidates(
                    store,
                    schema=schema,
                    min_score=min_score,
                    max_score=max_score,
                    dataset=dataset,
                )
                return [asdict(c) for c in candidates]
            finally:
                store.close()

        return {"candidates": await asyncio.to_thread(_work)}

    @app.post("/api/graph/review/decide")
    async def graph_review_decide(req: GraphDecideRequest, request: Request):
        if denied := _graph_denial(request) or _setup_denial(request):
            return denied
        try:
            from openosint.graph.review import decide_review_candidate
            from openosint.graph.web_view import (
                is_valid_entity_id,
                latest_resolution_for_pair,
                open_default_store,
            )
        except ImportError:
            return _graph_unavailable()

        if req.decision not in ("accept", "reject"):
            raise HTTPException(400, "decision must be 'accept' or 'reject'")
        if not is_valid_entity_id(req.entity_id) or not is_valid_entity_id(req.canonical_id):
            raise HTTPException(400, "invalid entity_id or canonical_id")
        if req.entity_id == req.canonical_id:
            raise HTTPException(400, "entity_id and canonical_id must differ")

        judgement = "positive" if req.decision == "accept" else "negative"

        def _work() -> dict:
            from datetime import datetime, timezone

            store = open_default_store()
            try:
                # Idempotent: if the pair's latest row already carries this
                # judgement, a repeat click (or replay) appends nothing —
                # return the existing resolution, keeping decision history clean.
                existing = latest_resolution_for_pair(store, req.entity_id, req.canonical_id)
                if existing is not None and existing.judgement == judgement:
                    resolution_id = existing.id
                    idempotent = True
                else:
                    resolution = decide_review_candidate(
                        store,
                        entity_id=req.entity_id,
                        canonical_id=req.canonical_id,
                        judgement=judgement,
                        decided_at=datetime.now(timezone.utc),
                        reviewer_id=req.reviewer_id,
                    )
                    resolution_id = resolution.id
                    idempotent = False

                canonical = store.canonical_for(req.entity_id)
                return {
                    "status": "ok",
                    "resolution_id": resolution_id,
                    "idempotent": idempotent,
                    "judgement": judgement,
                    "decision": req.decision,
                    "entity_id": req.entity_id,
                    "canonical_id": req.canonical_id,
                    "canonical": canonical,
                    "cluster": store.members_of_canonical(canonical),
                }
            finally:
                store.close()

        return await asyncio.to_thread(_work)

    @app.get("/graph", include_in_schema=False)
    async def graph_page():
        page = _WEB_DIR / "graph.html"
        if page.exists():
            return HTMLResponse(page.read_text(encoding="utf-8"))
        return HTMLResponse("<h1>graph.html not found</h1>", status_code=404)

    # ------------------------------------------------------------------
    # Static mounts — docs, then catch-all for frontend
    # ------------------------------------------------------------------

    docs_path = _ROOT / "docs"
    if docs_path.exists():
        app.mount("/docs", LocalDocs(directory=str(docs_path), html=True), name="docs")
    else:
        app.add_api_route("/docs", docs_not_included, include_in_schema=False)
        app.add_api_route("/docs/{path:path}", docs_not_included, include_in_schema=False)

    web_static = _WEB_DIR / "static"
    if web_static.exists():
        app.mount("/static", StaticFiles(directory=str(web_static)), name="static")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_frontend(full_path: str):
        index = _WEB_DIR / "index.html"
        if index.exists():
            return HTMLResponse(index.read_text(encoding="utf-8"))
        return HTMLResponse(
            "<h1>OpenOSINT</h1>"
            "<p><strong>web/index.html not found.</strong></p>"
            "<p>If you installed via pip, this is a packaging issue — please report it at "
            "https://github.com/OpenOSINT/OpenOSINT/issues</p>"
            "<p>If running from source, make sure <code>openosint/web/index.html</code> exists.</p>",
            status_code=404,
        )

    return app


# ---------------------------------------------------------------------------
# Entry points (called from cli.py)
# ---------------------------------------------------------------------------


def _require_safe_bind(host: str, allow_remote: bool) -> None:
    """Refuse to bind to a non-loopback interface without an explicit opt-in.

    GHSA-cqr4-hcfp-m6m4: binding 0.0.0.0 by default put /api/setup (and every
    other route) on the network unintentionally.
    """
    if host in _SAFE_BIND_HOSTS:
        return
    if allow_remote or os.environ.get("OPENOSINT_ALLOW_REMOTE", "").strip().lower() in (
        "1",
        "true",
        "yes",
    ):
        return
    raise SystemExit(
        f"Refusing to bind to {host!r}: this exposes the server to the network. "
        "Pass --allow-remote (or set OPENOSINT_ALLOW_REMOTE=1) if that's intended, "
        "and put it behind a firewall/reverse proxy."
    )


def _bind_socket(host: str, port: int) -> socket.socket:
    """Bind the listening socket up front so a busy port fails before anything is announced."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    if os.name != "nt":  # on Windows SO_REUSEADDR would allow a second bind to the same port
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((host, port))
    except OSError as exc:
        sock.close()
        if exc.errno == errno.EADDRINUSE:
            raise SystemExit(
                f"Port {port} is already in use. "
                f"Pick another one with: openosint web --port {port + 1}"
            ) from None
        raise SystemExit(f"Cannot listen on {host}:{port}: {exc.strerror or exc}") from None
    sock.set_inheritable(True)
    return sock


async def serve_async(
    host: str = "127.0.0.1",
    port: int = 8080,
    allow_remote: bool = False,
    on_started: Callable[[], None] | None = None,
) -> None:
    """Run uvicorn within an already-running asyncio event loop.

    `on_started` runs once the port is bound and the URL has been printed.
    """
    _require_safe_bind(host, allow_remote)
    load_env_or_exit()
    app = create_app(host=host, port=port)
    sock = _bind_socket(host, port)
    _print_banner(host, port)
    if on_started is not None:
        on_started()
    config = uvicorn.Config(app, host=host, port=port, log_level="warning", loop="none")
    hide_in_logs("uvicorn", "uvicorn.access")  # uvicorn sets up its own handlers
    server = uvicorn.Server(config)
    await server.serve(sockets=[sock])


def run_server(host: str = "127.0.0.1", port: int = 8080, allow_remote: bool = False) -> None:
    """Standalone blocking entry point."""
    asyncio.run(serve_async(host=host, port=port, allow_remote=allow_remote))


def _print_banner(host: str, port: int) -> None:
    display = "localhost" if host in ("0.0.0.0", "") else host
    lines = [
        f"[*] OpenOSINT {_VERSION} web server",
        f"[*] App  → http://{display}:{port}/",
        *([f"[*] Docs → http://{display}:{port}/docs/"] if (_ROOT / "docs").exists() else []),
        f"[*] Data → {home_dir()}",
    ]
    if not providers.configured_names() and not os.environ.get(providers.ENV, "").strip():
        lines.append(
            "[*] No AI provider configured (a local Ollama is auto-detected). "
            "Set ANTHROPIC_API_KEY to enable chat; keyless tools work without it."
        )
    if web_login.is_required(loopback_bind=_is_loopback_host(host)):
        lines.append(
            "[*] Login required: any user name, password = OPENOSINT_SETUP_TOKEN. "
            "Serve it over https only: the password is sent with every request."
        )
    elif _is_loopback_host(host) and not OPENOSINT_TRUSTED_PROXY:
        lines.append(
            "[*] Bound to loopback. If you put a reverse proxy in front of this, "
            "set OPENOSINT_TRUSTED_PROXY=true — otherwise credentialed tools and "
            "chat will refuse proxied requests. See the README before doing so."
        )
    lines.append("[*] Press Ctrl+C to stop.")
    try:
        # A redirected stdout on Windows is cp1252, which cannot encode "→".
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass  # not a TextIOWrapper (e.g. a test capture object)
    print("\n".join(lines), flush=True)
