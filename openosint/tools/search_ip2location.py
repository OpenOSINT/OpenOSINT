# openosint/tools/search_ip2location.py
"""
IP2Location integration module.

Queries the IP2Location.io API for enhanced IP intelligence including
geolocation, ISP, ASN, and detection of VPN, proxy, Tor exit nodes,
and datacenter hosting.

Requires IP2LOCATION_API_KEY environment variable.
Sponsored integration.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re

import requests

from openosint.checks_report import IP2LOCATION_FIELDS
from openosint.settings_catalog import missing_keys_message
from openosint.outcome import NOT_CHECKED_LINE
from openosint.proxy import get_requests_proxies
from openosint.tools.exceptions import OSINTError, ToolExecutionError
from openosint.utils import network_reason

logger = logging.getLogger(__name__)

_API_URL = "https://api.ip2location.io/"
_DEFAULT_TIMEOUT = 30

_IP_RE = re.compile(
    r"^("
    r"(\d{1,3}\.){3}\d{1,3}"  # IPv4
    r"|"
    r"([0-9a-fA-F]{0,4}:){2,7}[0-9a-fA-F]{0,4}"  # IPv6 (simplified)
    r")$"
)


def _is_valid_ip(ip: str) -> bool:
    return bool(_IP_RE.match(ip.strip()))


def _fetch_ip2location_data(ip: str, api_key: str, timeout: int) -> dict:
    try:
        response = requests.get(
            _API_URL,
            params={"key": api_key, "ip": ip, "format": "json"},
            timeout=timeout,
            proxies=get_requests_proxies(),
        )
    except requests.RequestException as exc:
        raise OSINTError(f"Network error querying IP2Location: {network_reason(exc)}") from exc

    if response.status_code == 400:
        raise OSINTError("IP2Location: invalid request or API key.")
    if response.status_code == 401:
        raise OSINTError("IP2Location: invalid API key.")
    if response.status_code == 429:
        raise OSINTError("IP2Location: rate limit exceeded.")
    if response.status_code != 200:
        raise ToolExecutionError(f"IP2Location returned HTTP {response.status_code}.")

    return response.json()


def _require_answer(data: object) -> None:
    if not isinstance(data, dict) or not data:
        raise ToolExecutionError("IP2Location returned an empty or unexpected reply, so nothing is known about this address.")
    error = data.get("error")
    if error or data.get("error_code") or data.get("error_message"):
        # Its own text is not shown: it could repeat the key.
        code = str((error if isinstance(error, dict) else data).get("error_code", ""))
        raise ToolExecutionError(f"IP2Location answered with an error{f' (code {code})' if code.isdigit() else ''}.")


def _security_lines(data: dict) -> list[str]:
    """Proxy and threat fields under the source's own names and values. A field it did not send is never a "no"."""
    proxy = data.get("proxy") if isinstance(data.get("proxy"), dict) else {}
    top = {name: data[name] for name in ("is_proxy", "fraud_score") if data.get(name) is not None}
    fields = {**top, **{f"proxy.{name}": value for name, value in proxy.items()}}
    lines = [f"[IP2Location] {name}: {v if isinstance(v, str) else json.dumps(v)}" for name, v in fields.items()]
    if top.get("is_proxy") is True or any(proxy.get(name) is True for name in ("is_proxy", "is_vpn", "is_tor")):
        lines.append("⚠️  FLAGGED: the source reports a proxy, VPN or Tor address")
    missing = [name for name in IP2LOCATION_FIELDS if proxy.get(name) is None and top.get(name) is None]
    if missing:
        lines.append(f"{NOT_CHECKED_LINE} {', '.join(missing)}: the source did not send them (they depend on the API plan).")
    return lines


def _format_ip2location_results(data: dict, ip: str) -> str:
    lines = [
        f"[IP2Location] IP: {data.get('ip', ip)}",
    ]

    country_name = data.get("country_name", "")
    country_code = data.get("country_code", "")
    if country_name:
        country_display = f"{country_name} ({country_code})" if country_code else country_name
        lines.append(f"[IP2Location] Country: {country_display}")

    region = data.get("region_name", "")
    if region:
        lines.append(f"[IP2Location] Region: {region}")

    city = data.get("city_name", "")
    if city:
        lines.append(f"[IP2Location] City: {city}")

    lat = data.get("latitude", "")
    if lat != "":
        lines.append(f"[IP2Location] Latitude: {lat}")

    lon = data.get("longitude", "")
    if lon != "":
        lines.append(f"[IP2Location] Longitude: {lon}")

    zip_code = data.get("zip_code", "")
    if zip_code:
        lines.append(f"[IP2Location] ZIP: {zip_code}")

    isp = data.get("isp", "")
    if isp:
        lines.append(f"[IP2Location] ISP: {isp}")

    domain = data.get("domain", "")
    if domain:
        lines.append(f"[IP2Location] Domain: {domain}")

    asn = data.get("as", "")
    if asn:
        lines.append(f"[IP2Location] ASN: {asn}")

    lines += _security_lines(data)

    return "\n".join(lines)


async def run_ip2location_osint(
    ip: str,
    timeout_seconds: int = _DEFAULT_TIMEOUT,
    *,
    api_key: str | None = None,
) -> str:
    """
    Retrieve enhanced IP intelligence via the IP2Location.io API.

    Returns geolocation, ISP, ASN, and detects VPN, proxy, Tor exit nodes,
    and datacenter hosting. Sponsored integration.

    Requires ``IP2LOCATION_API_KEY`` environment variable.

    Returns
    -------
    str
        Formatted result string or descriptive error message.
    """
    resolved_key = api_key or os.environ.get("IP2LOCATION_API_KEY", "")
    if not resolved_key:
        return missing_keys_message("search_ip2location", ["IP2LOCATION_API_KEY"])

    ip = ip.strip()
    if not _is_valid_ip(ip):
        return "Invalid IP address format."

    logger.info("Starting IP2Location lookup for: %s", ip)
    try:
        data = await asyncio.to_thread(_fetch_ip2location_data, ip, resolved_key, timeout_seconds)
        _require_answer(data)
        result = _format_ip2location_results(data, ip)
        logger.info("IP2Location lookup complete for: %s", ip)
        return result
    except OSINTError as exc:
        logger.info("IP2Location lookup failed: %s", exc)
        return f"Scan error: {exc}"
    except Exception as exc:
        logger.exception("Unexpected error during IP2Location lookup.")
        return f"Internal error: {exc}"
