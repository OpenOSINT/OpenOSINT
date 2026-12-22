# openosint/tools/search_email.py
"""
Email OSINT module.

Checks a target email address on the services whose 'holehe' module was seen to work.
Returns a formatted string; never raises on failure.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from openosint import investigation_only, validate
from openosint.outcome import NOT_CHECKED_LINE
from openosint.proxy import get_subprocess_env
from openosint.tool_policy import requires_active
from openosint.tools.exceptions import OSINTError, ToolExecutionError, ToolNotFoundError, ToolTimeoutError
from openosint.utils import attribution_line, find_binary, run_subprocess

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT = 120
HOLEHE_REQUIREMENT = "holehe==1.61"
INSTALL_HINT = f"uv tool install {HOLEHE_REQUIREMENT} (or: pip install {HOLEHE_REQUIREMENT})"
_RUNNER = Path(__file__).with_name("holehe_runner.py")

# One entry per holehe module: status, reason and date tested. An unchanged copy of src/services.json in the
# openosint-apify-actor repository, so the two can be compared with `diff`. Tested on 22 December 2026 with
# holehe commit 14da70f; the supported modules are the same, byte for byte, in the 1.61 release pinned above.
# "confirmed": right for an address known to be registered and for a random one. "unverified": gave both answers.
SERVICES: dict[str, dict[str, str]] = json.loads(
    Path(__file__).with_name("holehe_services.json").read_text(encoding="utf-8")
)
SUPPORTED = tuple(name for name, entry in SERVICES.items() if entry["status"] in ("confirmed", "unverified"))
_MAY_BE_EXCLUDED = frozenset({"xnxx", "xvideos"})  # their "registered" has a second meaning, see SERVICES

DESCRIPTION = (
    f"Check whether an email address is registered on {len(SUPPORTED)} tested services ({', '.join(SUPPORTED)}), "
    "using holehe. Each one is reported as registered, not registered or not checked. No other service is "
    "supported, so a result without accounts does not mean that the person has none elsewhere."
)


def _holehe_python(script: str) -> str | None:
    """The Python that holehe is installed in: named by its script, or beside its launcher."""
    folder = Path(script).resolve().parent
    beside = [folder / "python.exe", folder.parent / "python.exe", folder / "python"]
    return investigation_only.interpreter(script) or next((str(p) for p in beside if p.is_file()), None)


async def _run_holehe(email: str, timeout_seconds: int, services: tuple[str, ...]) -> str:
    """Run the given holehe modules (none given: all of them) and return the runner's raw stdout."""
    script = find_binary("holehe")
    if not script:
        raise ToolNotFoundError(f"'holehe' is not installed or not in PATH. Install it with: {INSTALL_HINT}")
    python = _holehe_python(script)
    if not python:
        raise ToolExecutionError(
            f"Not checked: the Python behind {script} was not found, so the tested services cannot be selected. "
            f"Install holehe in the same environment as OpenOSINT: pip install {HOLEHE_REQUIREMENT}"
        )
    try:
        result = await run_subprocess(
            binary=python,
            args=[str(_RUNNER), email, *services],
            timeout_seconds=timeout_seconds,
            env=get_subprocess_env(),
        )
    except ToolTimeoutError:
        raise ToolTimeoutError(f"'holehe' scan timed out after {timeout_seconds}s.") from None
    if result.return_code != 0:
        raise ToolExecutionError(f"holehe exited with code {result.return_code}: {result.stderr}")
    return result.stdout


def _one_line(text: str) -> str:
    """*text* without line breaks and terminal control characters: part of it was written by strangers."""
    return "".join(char for char in " ".join(text.split()) if char.isprintable())


def _read_rows(raw: str) -> list[dict[str, str]]:
    """The runner's rows, sorted by service, with every value on one line."""
    try:
        rows = json.loads(raw.strip().rpartition("\n")[2])
        clean = [{key: _one_line(str(value)) for key, value in row.items()} for row in rows]
        return sorted(clean, key=lambda row: row["service"])
    except (ValueError, AttributeError, KeyError, TypeError) as exc:
        raise ToolExecutionError("holehe gave no readable result.") from exc


def _hit_line(row: dict[str, str]) -> str:
    notes = [
        *(["unverified"] if SERVICES[row["service"]]["status"] == "unverified" else []),
        *(["can also mean that the owner excluded the address"] if row["service"] in _MAY_BE_EXCLUDED else []),
    ]
    note = f" ({'; '.join(notes)})" if notes else ""
    return f"[+] {row['domain']}: registered{note}{' ' + row['details'] if row['details'] else ''}"


def _miss_line(row: dict[str, str]) -> str:
    note = " (unverified)" if SERVICES[row["service"]]["status"] == "unverified" else ""
    return f"[-] {row['domain']}: not registered{note}"


def _unsupported_hits(rows: list[dict[str, str]]) -> list[str]:
    hits = [f"[?] {row['domain']} {row['details']}".rstrip() for row in rows if row["result"] == "registered"]
    title = "UNVERIFIED, from modules that failed our tests. Treat these as leads to check by hand, not as accounts:"
    return ["", title, *hits] if hits else []


def _format_email_results(raw: str, email: str) -> str:
    """Return a structured string suitable for CLI display and LLM consumption."""
    rows = _read_rows(raw)
    tested = [row for row in rows if row["service"] in SUPPORTED]
    hits = [_hit_line(row) for row in tested if row["result"] == "registered"]
    misses = [_miss_line(row) for row in tested if row["result"] == "not_registered"]
    failed = ", ".join(f"{row['service']} ({row['reason']})" for row in tested if row["result"] == "not_checked")
    leads = _unsupported_hits([row for row in rows if row["service"] not in SUPPORTED])
    answered = len(hits) + len(misses)
    if not answered:
        reason = f"none of the {len(SUPPORTED)} tested services gave an answer, so nothing is known about {email}."
        raise ToolExecutionError("\n".join([reason, *([f"{NOT_CHECKED_LINE} {failed}"] if failed else []), *leads]))
    is_all = any(row["service"] not in SUPPORTED for row in rows)
    others = 'so a "no" or a failure from them is not listed' if is_all else "so nothing is known about them"
    title = (
        f"OSINT results for '{email}':" if hits else f"No account found for {email} on the {answered} services that answered."
    )
    return "\n".join([
        title, "", *hits, *misses, *leads, "",
        *([f"{NOT_CHECKED_LINE} {failed}"] if failed else []),
        f"{NOT_CHECKED_LINE} all other services: not supported, {others}",
        f"Checked {answered} of {len(SUPPORTED)} tested services. \"Unverified\" means that the check gave both answers "
        "in our tests, but was not confirmed with an account known to exist.",
        "", attribution_line("holehe"),
    ])


@requires_active("search_email")
async def run_email_osint(
    email: str,
    timeout_seconds: int = _DEFAULT_TIMEOUT,
    all_services: bool = False,
) -> str:
    """
    Run an email OSINT scan and return a formatted result string.

    Asks the tested services, through holehe, whether the email is registered. Returns a
    descriptive error string on failure rather than raising.

    Parameters
    ----------
    email:
        Target email address.
    timeout_seconds:
        Maximum execution time for the holehe subprocess.
    all_services:
        Also run the modules that failed our tests. Their hits are listed apart, as unverified.
        For the command line only: never offer it to a model.

    Returns
    -------
    str
        Formatted result string or a descriptive error message.
    """
    logger.info("Starting email OSINT scan for: %s", email)
    try:
        email = validate.email(email)
        raw = await _run_holehe(email, timeout_seconds, () if all_services else SUPPORTED)
        result = _format_email_results(raw, email)
        logger.info("Email scan complete for: %s", email)
        return result
    except OSINTError as exc:
        logger.info("Email scan failed: %s", exc)
        return f"Scan error: {exc}"
    except Exception as exc:  # pragma: no cover
        logger.exception("Unexpected error during email scan.")
        return f"Internal error: {exc}"
