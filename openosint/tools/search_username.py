# openosint/tools/search_username.py
"""
Username OSINT module.

Runs sherlock to enumerate social networks and platforms where a target username is
registered. Returns a formatted string; never raises.

sherlock runs through sherlock_guard.py, which limits the size of each response. That needs
the Python sherlock is installed in. Where it cannot be found, sherlock's own command runs
without that limit, on a site list without DMOJ, and the result says so.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from pathlib import Path

from openosint import investigation_only, validate
from openosint.outcome import NOT_CHECKED_LINE
from openosint.proxy import get_proxy_url, get_sherlock_proxy_args
from openosint.tool_policy import requires_active
from openosint.tools.exceptions import OSINTError, ToolExecutionError
from openosint.tools.sherlock_exclusions import FALSE_POSITIVE_SITES, NEVER_QUERIED
from openosint.utils import SubprocessResult, attribution_line, run_subprocess

logger = logging.getLogger(__name__)

_BINARY = "sherlock"
_DEFAULT_TIMEOUT = 180  # overall subprocess timeout for the CLI-invoking run_username_osint() below
_INSTALL_HINT = "Install it with: uv tool install sherlock-project (or: pip install sherlock-project)"
_SITE_LINE_RE = re.compile(r"\[([+-])\] ([^:]+): ?([^\r\n]*)")  # Windows ends lines with \r\n
_NOT_FOUND_TEXT = "Not Found!"
_NOT_APPLICABLE_TEXT = "Illegal Username Format"  # decided without a request, so not an answer from the site
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_PER_SITE_TIMEOUT = 3  # seconds per request, for the text scan
_EXCLUDED_SITES = FALSE_POSITIVE_SITES | NEVER_QUERIED

_GUARD = Path(__file__).with_name("sherlock_guard.py")
# The guard stops starting requests here, so what was found is printed before the process is killed.
_GUARD_TIME_SHARE = 0.9
# For sherlock's own command. Refresh with scripts/refresh_sherlock_sites.py.
_FALLBACK_SITES = Path(__file__).with_name("sherlock_sites.json")
_NO_LIMIT_WARNING = (
    f"{NOT_CHECKED_LINE} Warning: the response size limit is not active, so a hostile site can use up the memory. "
    "The Python that sherlock is installed in was not found. To turn the limit on, install sherlock next to "
    "OpenOSINT: pip install sherlock-project in the same environment, or "
    "uv tool install openosint --with sherlock-project."
)

# How the reasons a site gave no answer are printed (by the guard, or by sherlock itself) and reported.
_SKIP_REASONS = (
    ("Too Large", "response too large"),
    ("Timeout Error", "timed out"),
    ("Blocked by bot detection", "blocked"),
    ("Not Attempted", "not attempted, out of time"),
)
_OTHER_REASON = "connection failed"

# Per-HTTP-request timeout passed to sherlock's own sherlock() call (library path,
# run_username_osint_structured() below). This is NOT the same knob as _DEFAULT_TIMEOUT
# above — that one bounds the whole CLI subprocess, this one bounds a single site's
# HTTP request. Conflating the two previously caused every unresponsive site to be
# allowed up to 180s each, with sherlock's own internal 20-worker cap meaning a
# handful of slow sites could stall an entire scan for minutes.
_DEFAULT_SITE_REQUEST_TIMEOUT_SECONDS = 10


async def _run_guarded(python: str, username: str, timeout_seconds: int) -> SubprocessResult:
    options = {
        "username": username,
        "excluded": sorted(_EXCLUDED_SITES),
        "proxy": get_proxy_url(),
        "timeout": _PER_SITE_TIMEOUT,
        "deadline": time.time() + _GUARD_TIME_SHARE * timeout_seconds,
    }
    return await run_subprocess(
        binary=python,
        args=[str(_GUARD), json.dumps(options)],
        timeout_seconds=timeout_seconds,
        install_hint=_INSTALL_HINT,
    )


async def _run_unguarded(username: str, timeout_seconds: int) -> SubprocessResult:
    # --json, --ignore-exclusions: our site list, and nothing downloaded at run time.
    # --print-all: also the sites that failed or blocked the request, which are not "no account".
    args = [username, "--json", str(_FALLBACK_SITES), "--ignore-exclusions", "--print-all"]
    args = [*args, "--timeout", str(_PER_SITE_TIMEOUT), *get_sherlock_proxy_args()]
    binary, args = investigation_only.command(_BINARY, args)
    return await run_subprocess(binary=binary, args=args, timeout_seconds=timeout_seconds, install_hint=_INSTALL_HINT)


async def _run_sherlock(username: str, timeout_seconds: int) -> tuple[str, bool]:
    """Scan username. Returns (one line per site, whether the response size limit was active)."""
    python = investigation_only.tool_python(_BINARY, "sherlock_project")
    if python:
        result = await _run_guarded(python, username, timeout_seconds)
    else:
        result = await _run_unguarded(username, timeout_seconds)
        logger.warning(_NO_LIMIT_WARNING.removeprefix(NOT_CHECKED_LINE).strip())
    if result.return_code != 0:
        reason = (result.stderr or result.stdout).strip().splitlines()
        raise ToolExecutionError(f"sherlock exited with code {result.return_code}: {reason[-1] if reason else 'no output'}")
    return result.stdout, bool(python)


def _skip_reason(detail: str) -> str:
    return next((reason for text, reason in _SKIP_REASONS if detail.startswith(text)), _OTHER_REASON)


def _skipped_lines(skipped: dict[str, str], total: int) -> list[str]:
    """How many sites gave no answer, then which ones for each reason."""
    if not skipped:
        return []
    lines = [f"{NOT_CHECKED_LINE} {len(skipped)} of {total} sites failed or blocked the request."]
    for reason in dict.fromkeys([*(reason for _, reason in _SKIP_REASONS), _OTHER_REASON]):
        names = [name for name, why in skipped.items() if why == reason]
        if names:
            lines = [*lines, f"{NOT_CHECKED_LINE} {reason} ({len(names)}): {', '.join(names)}"]
    return lines


def _format_username_results(raw: str, username: str, is_limited: bool = True) -> str:
    """Return a structured string suitable for CLI display and LLM consumption."""
    sites = [
        (mark, site, detail)
        for mark, site, detail in _SITE_LINE_RE.findall(_ANSI_RE.sub("", raw))
        if site not in _EXCLUDED_SITES and not detail.startswith(_NOT_APPLICABLE_TEXT)
    ]
    found = [f"[+] {site}: {detail}" for mark, site, detail in sites if mark == "+"]
    absent = sum(mark == "-" and detail.startswith(_NOT_FOUND_TEXT) for mark, _, detail in sites)
    skipped = {
        site: _skip_reason(detail)
        for mark, site, detail in sites
        if mark == "-" and not detail.startswith(_NOT_FOUND_TEXT)
    }
    if not found and not absent:
        raise ToolExecutionError(f"no site gave an answer, so nothing is known about '{username}'.")
    lines = (
        [f"OSINT results for username '{username}':", "", *found]
        if found
        else [f"No accounts found for username '{username}' on the {absent} sites that answered."]
    )
    notes = [*_skipped_lines(skipped, len(sites)), *([] if is_limited else [_NO_LIMIT_WARNING])]
    return "\n".join([*lines, *(["", *notes] if notes else []), "", attribution_line("sherlock")])


@requires_active("search_username")
async def run_username_osint(
    username: str,
    timeout_seconds: int = _DEFAULT_TIMEOUT,
) -> str:
    """
    Run a username OSINT scan and return a formatted result string.

    Calls sherlock to enumerate platforms where the username is registered.
    Returns a descriptive error string on failure rather than raising.

    Parameters
    ----------
    username:
        Target username or alias.
    timeout_seconds:
        Maximum execution time for the sherlock subprocess.

    Returns
    -------
    str
        Formatted result string or a descriptive error message.
    """
    logger.info("Starting username OSINT scan for: %s", username)
    try:
        username = validate.username(username)
        raw, is_limited = await _run_sherlock(username, timeout_seconds)
        result = _format_username_results(raw, username, is_limited)
        logger.info("Username scan complete for: %s", username)
        return result
    except OSINTError as exc:
        logger.info("Username scan failed: %s", exc)
        return f"Scan error: {exc}"
    except Exception as exc:  # pragma: no cover
        logger.exception("Unexpected error during username scan.")
        return f"Internal error: {exc}"


def build_sherlock_site_data() -> dict:
    """
    Load sherlock's site catalog (NSFW sites excluded), for structured scans.

    Reads the site list installed with sherlock (nothing is downloaded), without DMOJ
    and the sites known to give false positives. Call once per batch of usernames.

    Raises
    ------
    OSINTError
        When sherlock-project is not installed as a library, or the site
        catalog cannot be loaded.
    """
    try:
        from sherlock_project.sites import SitesInformation
    except ImportError as exc:
        raise OSINTError("sherlock-project is not installed. Run: pip install sherlock-project") from exc

    try:
        import sherlock_project

        local = Path(sherlock_project.__file__).parent / "resources" / "data.json"
        sites = SitesInformation(str(local), honor_exclusions=False)
    except Exception as exc:
        raise OSINTError(f"Failed to load sherlock site catalog: {exc}") from exc

    sites.remove_nsfw_sites()
    return {site.name: site.information for site in sites if site.name not in _EXCLUDED_SITES}


def _run_sherlock_structured(
    username: str, site_data: dict, timeout_seconds: int, include_skipped: bool = False
) -> list[dict]:
    try:
        from openosint.tools import sherlock_guard as guard
    except ImportError as exc:
        raise OSINTError("sherlock-project is not installed. Run: pip install sherlock-project") from exc

    try:
        results = list(guard.scan(username, site_data, timeout=timeout_seconds))
    except Exception as exc:
        raise ToolExecutionError(f"sherlock scan failed for '{username}': {exc}") from exc

    if results and all(r.outcome not in (guard.FOUND, guard.NOT_FOUND) for r in results):
        raise ToolExecutionError(f"none of the {len(results)} sites gave an answer for '{username}'.")
    # sherlock's site catalog carries no per-site category taxonomy —
    # category is always None until/unless a manual mapping is added.
    rows = [
        {
            "username": username,
            "platform": r.site,
            "url": r.url,
            "category": None,
            "status": "found" if r.outcome == guard.FOUND else "not_checked",
            "reason": None if r.outcome == guard.FOUND else r.outcome,
        }
        for r in results
        if r.outcome not in (guard.NOT_FOUND, guard.NOT_APPLICABLE)
    ]
    return [row for row in rows if include_skipped or row["status"] == "found"]


async def run_username_osint_structured(
    username: str,
    site_data: dict,
    timeout_seconds: int = _DEFAULT_SITE_REQUEST_TIMEOUT_SECONDS,
    include_skipped: bool = False,
) -> list[dict]:
    """
    Run a structured sherlock scan for username, returning one dict per hit.

    Unlike run_username_osint(), this calls sherlock's library API directly
    (no subprocess, no text parsing) and returns machine-readable rows:
    {username, platform, url, category, status, reason}. Raises OSINTError/ToolExecutionError
    on failure instead of returning an error string — callers that need the
    "never raises" contract should use run_username_osint() instead.

    Parameters
    ----------
    username:
        Target username or alias.
    site_data:
        Sherlock site catalog, from build_sherlock_site_data(). Passed in so
        callers scanning multiple usernames load it once and reuse it.
    timeout_seconds:
        Per-site request timeout passed through to sherlock.
    include_skipped:
        Also return the sites that gave no answer, with status "not_checked" (a hit has "found")
        and a reason: too_large, timeout, blocked or error. Off by default, so every row is a hit.
    """
    username = validate.username(username)
    return await asyncio.to_thread(_run_sherlock_structured, username, site_data, timeout_seconds, include_skipped)
