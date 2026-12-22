# openosint/tools/search_breach.py
"""
Data breach module.

Queries the HaveIBeenPwned v3 API to check whether an email address appears
in known public data breaches. Requires HIBP_API_KEY environment variable.
Returns a formatted string; never raises on failure.
"""

from __future__ import annotations

import asyncio
import logging
import os

import requests

from openosint import validate
from openosint.settings_catalog import missing_from, missing_keys_message
from openosint.proxy import get_requests_proxies
from openosint.tools.exceptions import OSINTError, ToolExecutionError
from openosint.utils import network_reason

logger = logging.getLogger(__name__)

_HIBP_API_URL = "https://haveibeenpwned.com/api/v3/breachedaccount/{email}"
_DEFAULT_TIMEOUT = 15
_USER_AGENT = "OpenOSINT/2.8.0"


def _fetch_hibp_breaches(email: str, timeout_seconds: int, api_key: str) -> list[dict]:
    """
    Query the HIBP v3 API for breaches associated with email.

    Raises
    ------
    OSINTError
        On missing API key, HTTP errors, or network failures.
    """
    if not api_key:
        raise OSINTError("HIBP API key is not set.")  # run_breach_osint reports this clearly first

    headers = {"hibp-api-key": api_key, "user-agent": _USER_AGENT}
    url = _HIBP_API_URL.format(email=validate.path_segment(email))

    try:
        response = requests.get(
            url,
            headers=headers,
            params={"truncateResponse": "false"},
            timeout=timeout_seconds,
            proxies=get_requests_proxies(),
        )
    except requests.RequestException as exc:
        raise OSINTError(f"Network error querying HIBP: {network_reason(exc)}") from exc

    if response.status_code == 404:
        return []
    if response.status_code == 401:
        raise OSINTError("Invalid HIBP API key.")
    if response.status_code == 429:
        raise OSINTError("HIBP rate limit exceeded. Wait 1 second and retry.")
    if response.status_code != 200:
        raise ToolExecutionError(f"HIBP returned HTTP {response.status_code}.")

    breaches = response.json()
    # HIBP says "no breach" with a 404. Anything but a list with entries is not an answer.
    if not isinstance(breaches, list) or not breaches:
        raise OSINTError("HIBP returned an empty or unexpected reply, so nothing is known about this address.")
    return breaches


def _format_breach_results(breaches: list[dict], email: str) -> str:
    """Return a structured string describing breach findings."""
    if not breaches:
        return f"No breaches found for '{email}'."

    lines = [f"Found in {len(breaches)} breach(es) for '{email}':\n"]
    for breach in breaches:
        data_classes = ", ".join(breach.get("DataClasses", [])[:4])
        lines.append(
            f"[+] {breach['Name']} ({breach.get('BreachDate', 'unknown')}) — leaked: {data_classes}"
        )
    return "\n".join(lines)


async def run_breach_osint(
    email: str,
    timeout_seconds: int = _DEFAULT_TIMEOUT,
    *,
    api_key: str | None = None,
) -> str:
    """
    Check whether email appears in known data breaches via HIBP.

    Requires HIBP_API_KEY environment variable. Returns a descriptive error
    string on failure rather than raising.

    Parameters
    ----------
    email:
        Target email address.
    timeout_seconds:
        HTTP request timeout in seconds.

    Returns
    -------
    str
        Formatted result string or a descriptive error message.
    """
    resolved_key = api_key or os.environ.get("HIBP_API_KEY", "")
    if missing_from(["HIBP_API_KEY"], {"HIBP_API_KEY": resolved_key}, {}):
        return missing_keys_message("search_breach", ["HIBP_API_KEY"])
    logger.info("Starting breach check for: %s", email)
    try:
        email = validate.email(email)
        breaches = await asyncio.to_thread(_fetch_hibp_breaches, email, timeout_seconds, resolved_key)
        result = _format_breach_results(breaches, email)
        logger.info("Breach check complete for: %s", email)
        return result
    except OSINTError as exc:
        logger.info("Breach check failed: %s", exc)
        return f"Scan error: {exc}"
    except Exception as exc:
        logger.exception("Unexpected error during breach check.")
        return f"Internal error: {exc}"
