# openosint/tools/search_virustotal.py
"""
VirusTotal integration module.

Checks IP addresses, domains, URLs, and file hashes against
VirusTotal's 70+ antivirus engines and threat intelligence.

Auto-detects the input type and calls the appropriate VirusTotal API v3
endpoint:
  - IPv4 address  → GET /ip_addresses/{ip}
  - Domain        → GET /domains/{domain}
  - URL           → POST /urls → poll GET /analyses/{id}
  - File hash     → GET /files/{hash}  (MD5 / SHA-1 / SHA-256)

Requires VIRUSTOTAL_API_KEY environment variable.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re

import requests

from openosint import validate
from openosint.settings_catalog import missing_keys_message
from openosint.proxy import get_requests_proxies
from openosint.tool_policy import disabled_result, is_tool_enabled
from openosint.outcome import NOT_CHECKED_LINE
from openosint.tools.exceptions import OSINTError, ToolExecutionError
from openosint.utils import network_reason

logger = logging.getLogger(__name__)


class NotInDatabase(OSINTError):
    """VirusTotal answered that it has no record of the target."""


_BASE_URL = "https://www.virustotal.com/api/v3"
_DEFAULT_TIMEOUT = 30
_POLL_ATTEMPTS = 3
_POLL_DELAY = 5  # seconds between URL analysis polls

_IP_RE = re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$")
_HASH_RE = re.compile(r"^([0-9a-fA-F]{32}|[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$")


# ---------------------------------------------------------------------------
# Input-type detection
# ---------------------------------------------------------------------------


def _detect_input_type(target: str) -> str:
    """Classify target as 'ip', 'hash', 'url', or 'domain' for API routing."""
    if _IP_RE.match(target):
        return "ip"
    if _HASH_RE.match(target):
        return "hash"
    if target.startswith("http://") or target.startswith("https://"):
        return "url"
    return "domain"


# ---------------------------------------------------------------------------
# Shared HTTP helpers
# ---------------------------------------------------------------------------


def _headers(api_key: str) -> dict[str, str]:
    return {"x-apikey": api_key, "Accept": "application/json"}


def _validate_response(response: requests.Response) -> None:
    """Raise a descriptive error for any non-success HTTP status."""
    if response.status_code == 401:
        raise OSINTError("Invalid VirusTotal API key.")
    if response.status_code == 429:
        raise OSINTError("VirusTotal rate limit reached. Try again in 60s.")
    if response.status_code == 404:
        raise NotInDatabase("No VirusTotal record exists for this target.")
    if response.status_code not in (200, 201):
        raise ToolExecutionError(f"VirusTotal returned HTTP {response.status_code}.")


def _attributes(data: object) -> dict:
    """What VirusTotal says about the target. A reply without it is not an answer."""
    record = data.get("data") if isinstance(data, dict) else None
    attrs = record.get("attributes") if isinstance(record, dict) else None
    if not isinstance(attrs, dict) or not attrs:
        raise OSINTError("VirusTotal returned an empty reply, so nothing is known about this target.")
    return attrs


_COUNTS = ("malicious", "suspicious", "harmless", "undetected")


def _append_stats(lines: list[str], raw: dict | None) -> None:
    received = {n: raw[n] for n in _COUNTS if isinstance(raw.get(n), int)} if isinstance(raw, dict) else {}
    # All zeros: no engine has looked at it. That is not "0 detections".
    if not any(received.values()):
        lines.append(f"{NOT_CHECKED_LINE} scan results: VirusTotal did not send them, or has not finished the scan.")
        return
    lines += [f"[VirusTotal] {name.capitalize()}: {count}" for name, count in received.items()]
    if received.get("malicious", 0) > 0:
        lines.append(f"⚠️  FLAGGED AS MALICIOUS by {received['malicious']} engines")
    missing = [name for name in _COUNTS if name not in received]
    if missing:
        lines.append(f"{NOT_CHECKED_LINE} scan results ({', '.join(missing)}): VirusTotal did not send these counts.")


# ---------------------------------------------------------------------------
# Formatters
# ---------------------------------------------------------------------------


def _format_ip(data: dict) -> str:
    attrs = _attributes(data)
    lines = ["[VirusTotal] Type: ip"]
    country = attrs.get("country", "")
    if country:
        lines.append(f"[VirusTotal] Country: {country}")
    asn = attrs.get("asn", "")
    as_owner = attrs.get("as_owner", "")
    if asn:
        lines.append(f"[VirusTotal] ASN: AS{asn} {as_owner}".rstrip())
    network = attrs.get("network", "")
    if network:
        lines.append(f"[VirusTotal] Network: {network}")
    _append_stats(lines, attrs.get("last_analysis_stats"))
    return "\n".join(lines)


def _format_domain(data: dict) -> str:
    attrs = _attributes(data)
    lines = ["[VirusTotal] Type: domain"]
    registrar = attrs.get("registrar", "")
    if registrar:
        lines.append(f"[VirusTotal] Registrar: {registrar}")
    creation = attrs.get("creation_date", "")
    if creation:
        lines.append(f"[VirusTotal] Created: {creation}")
    categories = attrs.get("categories", {})
    if categories:
        cat_vals = list(categories.values())[:3]
        lines.append(f"[VirusTotal] Categories: {', '.join(cat_vals)}")
    _append_stats(lines, attrs.get("last_analysis_stats"))
    return "\n".join(lines)


def _format_url_analysis(data: dict, target_url: str) -> str:
    """Format a GET /analyses/{id} response for a URL scan."""
    attrs = _attributes(data)
    lines = ["[VirusTotal] Type: url"]
    lines.append(f"[VirusTotal] Final URL: {target_url}")
    # The analysis endpoint uses "stats"; fall back to "last_analysis_stats"
    is_running = attrs.get("status") in ("queued", "in-progress")
    _append_stats(lines, None if is_running else attrs.get("stats") or attrs.get("last_analysis_stats"))
    return "\n".join(lines)


def _format_hash(data: dict) -> str:
    attrs = _attributes(data)
    lines = ["[VirusTotal] Type: file"]
    name = attrs.get("meaningful_name", "")
    if name:
        lines.append(f"[VirusTotal] Name: {name}")
    ftype = attrs.get("type_description", "")
    if ftype:
        lines.append(f"[VirusTotal] File Type: {ftype}")
    size = attrs.get("size", "")
    if size:
        lines.append(f"[VirusTotal] Size: {size} bytes")
    threat_label = attrs.get("popular_threat_classification", {}).get("suggested_threat_label", "")
    if threat_label:
        lines.append(f"[VirusTotal] Threat Label: {threat_label}")
    _append_stats(lines, attrs.get("last_analysis_stats"))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# API calls (synchronous — matches existing tool pattern)
# ---------------------------------------------------------------------------


def _lookup_ip(api_key: str, ip: str, timeout: int) -> str:
    try:
        response = requests.get(
            f"{_BASE_URL}/ip_addresses/{validate.path_segment(ip)}",
            headers=_headers(api_key),
            timeout=timeout,
            proxies=get_requests_proxies(),
        )
    except requests.RequestException as exc:
        raise OSINTError(f"Network error querying VirusTotal: {network_reason(exc)}") from exc
    _validate_response(response)
    return _format_ip(response.json())


def _lookup_domain(api_key: str, domain: str, timeout: int) -> str:
    try:
        response = requests.get(
            f"{_BASE_URL}/domains/{validate.path_segment(domain)}",
            headers=_headers(api_key),
            timeout=timeout,
            proxies=get_requests_proxies(),
        )
    except requests.RequestException as exc:
        raise OSINTError(f"Network error querying VirusTotal: {network_reason(exc)}") from exc
    _validate_response(response)
    return _format_domain(response.json())


async def _lookup_url(api_key: str, target_url: str, timeout: int) -> str:
    # Step 1 — submit URL for analysis
    try:
        submit_response = await asyncio.to_thread(
            requests.post,
            f"{_BASE_URL}/urls",
            headers=_headers(api_key),
            data={"url": target_url},
            timeout=timeout,
            proxies=get_requests_proxies(),
        )
    except requests.RequestException as exc:
        raise OSINTError(f"Network error submitting URL to VirusTotal: {network_reason(exc)}") from exc
    _validate_response(submit_response)

    analysis_id = submit_response.json().get("data", {}).get("id", "")
    if not analysis_id:
        raise OSINTError("VirusTotal did not return an analysis ID for the URL.")

    # Step 2 — poll the analysis endpoint (max 3 attempts, 5 s apart)
    poll_data: dict = {}
    for _ in range(_POLL_ATTEMPTS):
        await asyncio.sleep(_POLL_DELAY)
        try:
            poll_response = await asyncio.to_thread(
                requests.get,
                f"{_BASE_URL}/analyses/{validate.path_segment(analysis_id)}",
                headers=_headers(api_key),
                timeout=timeout,
                proxies=get_requests_proxies(),
            )
        except requests.RequestException as exc:
            raise OSINTError(f"Network error polling VirusTotal analysis: {network_reason(exc)}") from exc
        _validate_response(poll_response)
        poll_data = poll_response.json()
        status = poll_data.get("data", {}).get("attributes", {}).get("status", "")
        if status == "completed":
            break

    return _format_url_analysis(poll_data, target_url)


def _lookup_hash(api_key: str, file_hash: str, timeout: int) -> str:
    try:
        response = requests.get(
            f"{_BASE_URL}/files/{validate.path_segment(file_hash)}",
            headers=_headers(api_key),
            timeout=timeout,
            proxies=get_requests_proxies(),
        )
    except requests.RequestException as exc:
        raise OSINTError(f"Network error querying VirusTotal: {network_reason(exc)}") from exc
    _validate_response(response)
    return _format_hash(response.json())


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def run_virustotal_osint(target: str, timeout_seconds: int = _DEFAULT_TIMEOUT, *, api_key: str | None = None) -> str:
    """
    Check *target* against VirusTotal's 70+ antivirus engines.

    Auto-detects the input type: IPv4 address, domain, URL, or file hash
    (MD5 / SHA-1 / SHA-256).

    Requires ``VIRUSTOTAL_API_KEY`` environment variable.

    Returns
    -------
    str
        Formatted result string or descriptive error message.
    """
    resolved_key = api_key or os.environ.get("VIRUSTOTAL_API_KEY", "")
    if not resolved_key:
        return missing_keys_message("search_virustotal", ["VIRUSTOTAL_API_KEY"])

    target = target.strip()
    input_type = _detect_input_type(target)
    if input_type == "url" and not is_tool_enabled("search_virustotal_url"):
        return disabled_result(
            "search_virustotal_url",
            "Submitting a URL makes VirusTotal fetch it and makes it visible to the VirusTotal "
            "community, which can reveal your investigation. IP, domain and hash lookups still work.",
        )
    logger.info("Starting VirusTotal lookup for: %s (type: %s)", target, input_type)

    try:
        if input_type == "ip":
            result = await asyncio.to_thread(_lookup_ip, resolved_key, target, timeout_seconds)
        elif input_type == "domain":
            result = await asyncio.to_thread(_lookup_domain, resolved_key, validate.domain(target), timeout_seconds)
        elif input_type == "url":
            result = await _lookup_url(resolved_key, target, timeout_seconds)
        else:
            result = await asyncio.to_thread(_lookup_hash, resolved_key, target, timeout_seconds)
        logger.info("VirusTotal lookup complete for: %s", target)
        return result
    except NotInDatabase as exc:
        return str(exc)
    except OSINTError as exc:
        logger.info("VirusTotal lookup failed: %s", exc)
        return f"Scan error: {exc}"
    except Exception as exc:
        logger.exception("Unexpected error during VirusTotal lookup.")
        return f"Internal error: {exc}"
