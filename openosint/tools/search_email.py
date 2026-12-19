# openosint/tools/search_email.py
"""
Email OSINT module.

Wraps the 'holehe' binary to enumerate online services registered against a
target email address. Returns a formatted string; never raises on failure.
"""

from __future__ import annotations

import logging
import re

from openosint import investigation_only, validate
from openosint.outcome import NOT_CHECKED_LINE
from openosint.proxy import get_subprocess_env
from openosint.tool_policy import requires_active
from openosint.tools.exceptions import OSINTError, ToolExecutionError
from openosint.utils import attribution_line, network_reason_from_text, run_subprocess

logger = logging.getLogger(__name__)

_BINARY = "holehe"
_DEFAULT_TIMEOUT = 120
_SITE_LINE_RE = re.compile(r"^\[([+x-])\] (\S+\.\S+.*)$", re.MULTILINE)
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_INSTALL_HINT = "Install it with: uv tool install holehe (or: pip install holehe)"


def _failure_reason(stderr: str) -> str:
    """Why holehe failed, in plain words; its full stderr goes to the debug log."""
    text = stderr.strip()
    if "Traceback (most recent call last):" not in text:
        return text or "no output"
    return network_reason_from_text(text) or "an unexpected error"


async def _run_holehe(email: str, timeout_seconds: int) -> str:
    """Execute holehe against email and return raw stdout."""
    binary, args = investigation_only.command(_BINARY, [email, "--no-color", "--no-clear"])
    result = await run_subprocess(
        binary=binary,
        args=args,
        timeout_seconds=timeout_seconds,
        install_hint=_INSTALL_HINT,
        env=get_subprocess_env(),
    )
    if result.return_code != 0:
        logger.debug("holehe exited with code %s. stderr:\n%s", result.return_code, result.stderr)
        reason = _failure_reason(result.stderr)
        raise ToolExecutionError(f"holehe exited with code {result.return_code}: {reason}")
    return result.stdout


def _format_email_results(raw: str, email: str) -> str:
    """Return a structured string suitable for CLI display and LLM consumption."""
    sites = _SITE_LINE_RE.findall(_ANSI_RE.sub("", raw))
    used = [f"[+] {site}" for mark, site in sites if mark == "+"]
    unused = sum(mark == "-" for mark, _ in sites)
    refused = sum(mark == "x" for mark, _ in sites)  # holehe marks rate limits and errors alike
    if not used and not unused:
        raise ToolExecutionError(f"no site gave an answer, so nothing is known about {email}.")
    lines = (
        [f"OSINT results for '{email}':", "", *used]
        if used
        else [f"No registered services found for {email} on the {unused} sites that answered."]
    )
    if refused:
        lines += ["", f"{NOT_CHECKED_LINE} {refused} of {len(sites)} sites failed or limited the request."]
    return "\n".join([*lines, "", attribution_line("holehe")])


@requires_active("search_email")
async def run_email_osint(
    email: str,
    timeout_seconds: int = _DEFAULT_TIMEOUT,
) -> str:
    """
    Run an email OSINT scan and return a formatted result string.

    Calls holehe to enumerate online services registered against the target
    email. Returns a descriptive error string on failure rather than raising.

    Parameters
    ----------
    email:
        Target email address.
    timeout_seconds:
        Maximum execution time for the holehe subprocess.

    Returns
    -------
    str
        Formatted result string or a descriptive error message.
    """
    logger.info("Starting email OSINT scan for: %s", email)
    try:
        email = validate.email(email)
        raw = await _run_holehe(email, timeout_seconds)
        result = _format_email_results(raw, email)
        logger.info("Email scan complete for: %s", email)
        return result
    except OSINTError as exc:
        logger.info("Email scan failed: %s", exc)
        return f"Scan error: {exc}"
    except Exception as exc:  # pragma: no cover
        logger.exception("Unexpected error during email scan.")
        return f"Internal error: {exc}"
