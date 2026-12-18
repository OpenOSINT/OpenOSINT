# openosint/tools/search_domain.py
"""
Domain enumeration module.

Wraps the 'sublist3r' binary to discover subdomains of a target domain.
Returns a formatted string; never raises on failure.
"""

from __future__ import annotations

import logging
import re

from openosint import validate
from openosint.outcome import NOT_CHECKED_LINE
from openosint.proxy import get_subprocess_env
from openosint.tool_policy import requires_active
from openosint.tools.exceptions import OSINTError, ToolExecutionError
from openosint.utils import attribution_line, run_subprocess, strip_promotions

logger = logging.getLogger(__name__)

_BINARY = "sublist3r"
_DEFAULT_TIMEOUT = 120
_BLOCKED_RE = re.compile(r"Error: (\w+) probably now is blocking")
_INSTALL_HINT = "Install it with: uv tool install sublist3r (or: pip install sublist3r)"


async def _run_sublist3r(domain: str, timeout_seconds: int) -> str:
    """Execute sublist3r against domain and return raw stdout."""
    result = await run_subprocess(
        binary=_BINARY,
        args=["-d", domain, "-n"],
        timeout_seconds=timeout_seconds,
        install_hint=_INSTALL_HINT,
        env=get_subprocess_env(),
    )
    return result.stdout


def _format_domain_results(raw: str, domain: str) -> str:
    """Return a structured string suitable for CLI display and LLM consumption."""
    blocked = sorted(set(_BLOCKED_RE.findall(raw)))
    # sublist3r mixes error texts with the names, and joins some names with <BR>.
    candidates = (name.strip().lower() for name in re.split(r"<BR>|\n", strip_promotions(raw), flags=re.IGNORECASE))
    lines = [name for name in candidates if validate.is_subdomain(name, domain)]
    credit = attribution_line("sublist3r")
    note = f"{', '.join(blocked)} blocked the request. " if blocked else ""
    if not lines:
        # sublist3r prints the same empty output when its sources have nothing and when they fail.
        raise ToolExecutionError(
            f"sublist3r returned no subdomain for '{domain}'. {note}It does not say which sources failed, "
            "so this does not show that there are none."
        )
    return (
        f"Subdomains found for '{domain}':\n\n"
        + "\n".join(f"[+] {subdomain}" for subdomain in lines)
        + f"\n\n{NOT_CHECKED_LINE} {note}sublist3r does not report sources that failed: the list may be incomplete."
        + f"\n\n{credit}"
    )


@requires_active("search_domain")
async def run_domain_osint(
    domain: str,
    timeout_seconds: int = _DEFAULT_TIMEOUT,
) -> str:
    """
    Enumerate subdomains of domain using sublist3r.

    Returns a descriptive error string on failure rather than raising.

    Parameters
    ----------
    domain:
        Target domain (e.g. example.com).
    timeout_seconds:
        Maximum execution time for the sublist3r subprocess.

    Returns
    -------
    str
        Formatted result string or a descriptive error message.
    """
    logger.info("Starting domain enumeration for: %s", domain)
    try:
        domain = validate.domain(domain)
        raw = await _run_sublist3r(domain, timeout_seconds)
        result = _format_domain_results(raw, domain)
        logger.info("Domain enumeration complete for: %s", domain)
        return result
    except OSINTError as exc:
        logger.info("Domain scan failed: %s", exc)
        return f"Scan error: {exc}"
    except Exception as exc:
        logger.exception("Unexpected error during domain scan.")
        return f"Internal error: {exc}"
