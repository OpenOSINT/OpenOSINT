# openosint/tools/search_footprint.py
"""
Bright Data SERP footprint tool.

Detects the entity type of the target (email, username, domain, phone, or
full name), selects entity-type-aware query templates, and runs them through
the Bright Data SERP API.  Returns structured results plus graph-compatible
``[Footprint] URL:`` lines that the Entity Correlation Graph extractor parses.

Differs from ``search_dorks_live``, which uses the generic ``_DORK_TEMPLATES``
regardless of entity type.  This tool selects queries optimised for what the
target actually is.

Request format: POST https://api.brightdata.com/request
  { zone, url, format: "raw", data_format: "parsed_light" }
With format="raw" + data_format="parsed_light", response.json() returns the
parsed SERP data directly as {"organic": [...]} — no envelope wrapper.

Requires BRIGHTDATA_API_KEY and BRIGHTDATA_SERP_ZONE environment variables.

OpenOSINT earns a referral commission if you sign up through our link.
Free tier: 5,000 requests/month — see openosint.brightdata.referral_link
"""

from __future__ import annotations

import asyncio
import logging
import os
import urllib.parse
from urllib.parse import urlparse

import requests

from openosint.brightdata_response import classify, status_hint
from openosint.regexes import detect_entity_kind
from openosint.settings_catalog import missing_from, missing_keys_message
from openosint.tools.exceptions import OSINTError
from openosint.utils import network_reason, one_line

logger = logging.getLogger(__name__)

_API_URL = "https://api.brightdata.com/request"
_DEFAULT_TIMEOUT = 30
_DEFAULT_MAX_QUERIES = 3
_GOOGLE_SEARCH_BASE = "https://www.google.com/search?q="


# ---------------------------------------------------------------------------
# Entity-type-aware query templates
# ---------------------------------------------------------------------------

_TEMPLATES: dict[str, list[str]] = {
    "email": [
        '"{target}"',
        '"{target}" (site:pastebin.com OR site:github.com OR site:trello.com)',
        '"{target}" -site:google.com',
    ],
    "username": [
        '"{target}"',
        '"{target}" (site:github.com OR site:twitter.com OR site:reddit.com OR site:linkedin.com)',
        '"{target}" profile',
    ],
    "domain": [
        "site:{target}",
        '"{target}" -site:{target}',
        'inurl:"{target}"',
    ],
    "phone": [
        '"{target}"',
        '"{target}" (site:truecaller.com OR site:whitepages.com OR site:spokeo.com)',
    ],
    "person": [
        '"{target}"',
        '"{target}" (site:linkedin.com OR site:twitter.com OR site:facebook.com)',
        '"{target}" resume OR cv OR portfolio',
    ],
}

# ip/url/hash — SERP footprint not applicable for these entity types
_UNSUPPORTED_KINDS = frozenset({"ip", "url", "hash"})


# ---------------------------------------------------------------------------
# HTTP layer
# ---------------------------------------------------------------------------


def _build_google_url(query: str) -> str:
    """Build a Google search URL with q= first (improves Bright Data success rate)."""
    return f"{_GOOGLE_SEARCH_BASE}{urllib.parse.quote(query)}&hl=en&gl=us"


def _fetch_serp(url: str, api_key: str, zone: str, timeout: int) -> dict:
    try:
        response = requests.post(
            _API_URL,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            json={"zone": zone, "url": url, "format": "raw", "data_format": "parsed_light"},
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise OSINTError(f"Network error querying Bright Data SERP: {network_reason(exc)}{status_hint(exc)}") from exc

    error = classify(
        response, api_key=api_key, zone=zone, zone_env="BRIGHTDATA_SERP_ZONE", product="SERP API"
    )
    if error is not None:
        raise error

    # format="raw" + data_format="parsed_light": body IS the parsed JSON dict
    return response.json()


def _extract_organic(data: dict) -> list[dict]:
    results = []
    for rank, item in enumerate(data.get("organic", [])[:5], start=1):
        link = one_line(item.get("link") or item.get("url"))
        if not link:
            continue
        results.append(
            {
                "rank": rank,
                "title": one_line(item.get("title")),
                "url": link,
                "display_url": one_line(item.get("display_link")) or urlparse(link).netloc,
                "snippet": one_line(item.get("description") or item.get("snippet"))[:200],
            }
        )
    return results


def _domain_from_url(url: str) -> str:
    """Extract netloc from a URL, stripping www. prefix."""
    try:
        host = urlparse(url).netloc.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def run_footprint_osint(
    target: str,
    max_queries: int = _DEFAULT_MAX_QUERIES,
    timeout_seconds: int = _DEFAULT_TIMEOUT,
    *,
    api_keys: dict[str, str] | None = None,
) -> str:
    """
    Collect a target's public search-engine footprint via the Bright Data SERP API.

    Detects the entity type of *target* (email, username, domain, phone, or
    full name) and runs entity-type-aware Google search queries.  Returns
    structured results (title, URL, snippet, rank) plus ``[Footprint] URL:``
    lines for the Entity Correlation Graph extractor.

    Parameters
    ----------
    target:
        Any OSINT target: email address, username, domain, phone number, or
        full name.
    max_queries:
        Maximum number of SERP calls to make (default 3).  Each call is
        billable — keep this low to stay within the free-tier budget.
    timeout_seconds:
        Per-request HTTP timeout.

    Requires ``BRIGHTDATA_API_KEY`` and ``BRIGHTDATA_SERP_ZONE`` environment variables.
    OpenOSINT earns a referral commission if you sign up through our link.

    Returns
    -------
    str
        Formatted footprint report with graph-compatible URL lines, or a
        descriptive error message.
    """
    _k = api_keys or {}
    missing = missing_from(["BRIGHTDATA_API_KEY", "BRIGHTDATA_SERP_ZONE"], _k, os.environ)
    if missing:
        return missing_keys_message("search_footprint", missing)
    api_key = _k.get("BRIGHTDATA_API_KEY") or os.environ["BRIGHTDATA_API_KEY"]
    zone = _k.get("BRIGHTDATA_SERP_ZONE") or os.environ["BRIGHTDATA_SERP_ZONE"]

    target = target.strip()
    if not target:
        return "Invalid input: target must not be empty."

    kind = detect_entity_kind(target)
    if kind in _UNSUPPORTED_KINDS:
        return (
            f"Scan error: footprint search is not supported for entity type '{kind}'. "
            "Use search_virustotal, search_ip, or search_shodan instead."
        )

    templates = _TEMPLATES.get(kind, _TEMPLATES["person"])
    queries = [t.format(target=target) for t in templates[:max_queries]]

    logger.info(
        "Starting footprint search for '%s' (type=%s, %d queries)", target, kind, len(queries)
    )

    lines: list[str] = [
        f"[Footprint] {target}  |  type: {kind}  |  "
        f"{len(queries)} quer{'y' if len(queries) == 1 else 'ies'}\n"
    ]

    seen_urls: set[str] = set()
    seen_domains: set[str] = set()
    discovered_urls: list[str] = []
    error_count = 0
    stop_message: str | None = None

    for i, query in enumerate(queries, start=1):
        google_url = _build_google_url(query)
        lines.append(f"[+] Query {i}/{len(queries)}: {query}")
        try:
            data = await asyncio.to_thread(_fetch_serp, google_url, api_key, zone, timeout_seconds)
            results = _extract_organic(data)
            if results:
                for r in results:
                    url_key = r["url"].rstrip("/")
                    if url_key in seen_urls:
                        continue
                    seen_urls.add(url_key)
                    discovered_urls.append(r["url"])
                    lines.append(f"    {r['rank']}. {r['title']}")
                    lines.append(f"       URL:     {r['url']}")
                    if r["display_url"]:
                        lines.append(f"       Display: {r['display_url']}")
                    if r["snippet"]:
                        lines.append(f"       Snippet: {r['snippet']}")
                    lines.append("")
            else:
                lines.append("    (no organic results)")
                lines.append("")
        except OSINTError as exc:
            error_count += 1
            logger.info("Footprint SERP query failed: %s", exc)
            if getattr(exc, "stop_batch", False):
                stop_message = str(exc)  # every further query would fail the same way
                break
            lines.append(f"    (error: {exc})")
            lines.append("")
        except Exception as exc:
            error_count += 1
            logger.exception("Unexpected error in footprint SERP query.")
            lines.append(f"    (internal error: {exc})")
            lines.append("")

    if stop_message:
        if error_count == i:
            return f"Scan error: {stop_message}"
        lines.append(f"[stopped early after {i - 1} of {len(queries)} queries] {stop_message}")
        return "\n".join(lines)

    if error_count == len(queries):
        return (
            "Scan error: all SERP requests failed. "
            "Check BRIGHTDATA_API_KEY and BRIGHTDATA_SERP_ZONE."
        )

    # Append graph-compatible summary lines (parsed by _extract_footprint in extractors.py)
    if discovered_urls:
        lines.append("── Discovered URLs " + "─" * 42)
        for url in discovered_urls:
            lines.append(f"[Footprint] URL: {url}")
            domain = _domain_from_url(url)
            if domain and domain not in seen_domains:
                seen_domains.add(domain)
                lines.append(f"[Footprint] Domain: {domain}")

    logger.info(
        "Footprint search complete for '%s': %d URLs, %d domains",
        target,
        len(discovered_urls),
        len(seen_domains),
    )
    return "\n".join(lines)
