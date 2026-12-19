# openosint/utils.py
"""
Shared utility functions for OpenOSINT tool modules.

run_subprocess() centralises the asyncio subprocess execution pattern
(binary check → create_subprocess_exec → wait_for → kill on timeout)
that all binary-based OSINT tool wrappers share.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import sys
from pathlib import Path
from typing import NamedTuple

from openosint.tools.exceptions import ToolNotFoundError, ToolTimeoutError

logger = logging.getLogger(__name__)


# Upstream banners, social and donation lines, and promotions that a wrapped CLI prints
# around its results. They are not findings: left in, they reach the model and the user as
# if the tool had reported them. Credit to the tool is OpenOSINT's own attribution_line().
_PROMO_LINE_RE = re.compile(
    r"go deeper than a username"  # sherlock -> OSINTSearch
    r"|try osintsearch"  # sherlock -> OSINTSearch
    r"|^twitter\s*:"  # holehe credit
    r"|^github\s*:"  # holehe credit
    r"|^for btc donations"  # holehe donation address
    r"|coded by ahmed aboul-ela",  # sublist3r banner
    re.IGNORECASE,
)

_UPSTREAM_URLS = {
    "sherlock": "https://github.com/sherlock-project/sherlock",
    "holehe": "https://github.com/megadose/holehe",
    "sublist3r": "https://github.com/aboul3la/Sublist3r",
}


def strip_promotions(raw: str) -> str:
    """Drop upstream banner, social, donation and promotion lines from a wrapped tool's stdout."""
    kept = [line for line in raw.splitlines() if not _PROMO_LINE_RE.search(line.strip())]
    return "\n".join(kept).strip()


def attribution_line(tool: str) -> str:
    """OpenOSINT's own credit line for the open-source tool behind a result."""
    return f"Results via {tool} ({_UPSTREAM_URLS[tool]})"


def network_reason_from_text(text: str) -> str:
    """Why a request failed, in plain words; "" when the text does not name a network error."""
    text = text.lower()
    if "timeout" in text or "timed out" in text:
        return "no answer in time (timeout)"
    if "resol" in text or "name or service" in text or "nodename" in text or "getaddrinfo" in text:
        return "the host name could not be resolved; check the network connection"
    if "certificate" in text or "ssl" in text:
        return "the secure connection could not be set up"
    if "connect" in text or "network" in text:
        return "the connection failed"
    return ""


def network_reason(exc: BaseException) -> str:
    """Why a request failed, in plain words; the library's own text goes to the debug log."""
    logger.debug("Request failed: %s", exc)
    return network_reason_from_text(f"{type(exc).__name__} {exc}") or "the connection failed"


class SubprocessResult(NamedTuple):
    """Result of a completed external subprocess call."""

    stdout: str
    stderr: str
    return_code: int


def find_binary(binary: str) -> str | None:
    """Resolve *binary* the way tools run it: this interpreter's bin dir, then PATH.

    The interpreter's own bin dir comes first so console scripts installed next
    to OpenOSINT (a venv, or the environment `uvx` builds) are found without
    being on the user's PATH.
    """
    venv_bin = str(Path(sys.executable).parent)
    return shutil.which(binary, path=os.pathsep.join([venv_bin, os.environ.get("PATH", "")]))


async def run_subprocess(
    binary: str,
    args: list[str],
    timeout_seconds: int,
    install_hint: str = "",
    env: dict[str, str] | None = None,
) -> SubprocessResult:
    """
    Execute an external binary asynchronously and return its output.

    Parameters
    ----------
    binary:
        Executable name discoverable via PATH.
    args:
        Arguments forwarded to the binary.
    timeout_seconds:
        Hard wall-clock limit; process is killed on expiry.
    install_hint:
        Short installation message appended to ToolNotFoundError.
    env:
        Environment for the child process. None (default) inherits the
        current process environment unchanged.

    Raises
    ------
    ToolNotFoundError
        When the binary is absent from PATH.
    ToolTimeoutError
        When the process exceeds timeout_seconds.
    """
    resolved = find_binary(binary)
    if not resolved:
        detail = f" {install_hint}" if install_hint else ""
        raise ToolNotFoundError(f"'{binary}' is not installed or not in PATH.{detail}")
    binary = resolved

    process: asyncio.subprocess.Process | None = None
    try:
        process = await asyncio.create_subprocess_exec(
            binary,
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        raw_stdout, raw_stderr = await asyncio.wait_for(
            process.communicate(),
            timeout=float(timeout_seconds),
        )
        return SubprocessResult(
            stdout=raw_stdout.decode("utf-8", errors="replace").strip(),
            stderr=raw_stderr.decode("utf-8", errors="replace").strip(),
            return_code=process.returncode or 0,
        )
    except asyncio.TimeoutError:
        _kill_process(process)
        raise ToolTimeoutError(f"'{binary}' scan timed out after {timeout_seconds}s.")


def _kill_process(process: asyncio.subprocess.Process | None) -> None:
    """Terminate a subprocess, ignoring errors if it already exited."""
    if process is None:
        return
    try:
        process.kill()
    except ProcessLookupError:
        pass
