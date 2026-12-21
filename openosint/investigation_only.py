"""``OPENOSINT_INVESTIGATION_ONLY=1``: no contact that is not part of an investigation, and no tracked links.

Off by default. Set it in the environment or in ``config.env``. When on:

* sponsor names stay, and every sponsor, Bright Data and key-page link goes straight to the site, without
  campaign or referral parameters and without a click-counting redirect;
* the "Star on GitHub" prompt and the note about the hosted Investigator Board are not shown;
* the Globe view draws without its satellite background (no request to EOX);
* ``search_email`` and ``search_username`` run holehe and sherlock without their update checks. If that is
  not possible, they refuse to run.

It does not change which tools are on, and phoneinfoga is not covered: what it sends has never been verified.
"""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from openosint.tools.exceptions import ToolExecutionError
from openosint.utils import find_binary

ENV = "OPENOSINT_INVESTIGATION_ONLY"
_TRUTHY = frozenset({"1", "true", "yes", "on"})

# Run by the tool's own interpreter. Each reads the name before replacing it, so a release that
# renames its update check stops with an error instead of silently running the check.
# sys.path: `python -c` puts the current directory first; the tool's own script does not.
_PREFIX = "import sys; sys.path[:] = [p for p in sys.path if p]; "
NO_UPDATE_CHECK = {
    "holehe": _PREFIX
    + "import holehe.core as t; t.check_update; t.check_update = lambda: None; sys.exit(t.main())",
    # An empty URL makes requests.get raise before any connection; sherlock catches it and goes on.
    "sherlock": _PREFIX
    + "import sherlock_project.sherlock as t; t.forge_api_latest_release; "
    + "t.forge_api_latest_release = ''; sys.exit(t.main())",
}


def is_on() -> bool:
    return os.environ.get(ENV, "").strip().lower() in _TRUTHY


def plain_url(url: str) -> str:
    """The same page without campaign parameters: utm_* and sid*, and on LeakCheck links also ``from``."""
    parts = urlsplit(url)
    is_leakcheck = f".{parts.hostname}".endswith(".leakcheck.io")
    kept = [
        (k, v)
        for k, v in parse_qsl(parts.query)
        if not k.startswith(("utm_", "sid")) and not (is_leakcheck and k == "from")
    ]
    return urlunsplit(parts._replace(query=urlencode(kept)))


def _interpreter(script: str) -> str | None:
    """The Python named on a console script's ``#!`` line, or None (a .exe launcher, a shell wrapper)."""
    with open(script, "rb") as handle:
        first = handle.readline(4096)
    if not first.startswith(b"#!"):
        return None
    path = Path(first[2:].decode("utf-8", errors="replace").strip())
    return str(path) if path.name.startswith("python") and path.is_file() else None


def command(tool: str, args: list[str]) -> tuple[str, list[str]]:
    """``(binary, args)`` that runs *tool* without its update check; unchanged when the mode is off."""
    script = find_binary(tool) if is_on() else None
    if not script:
        return tool, args  # off, or not installed: run_subprocess reports that with its install hint
    python = _interpreter(script)
    if not python:
        raise ToolExecutionError(
            f"{ENV} is on, and {tool}'s own update check cannot be skipped for the copy at {script}. "
            f"Install {tool} with pip, pipx or uv on Linux or macOS, or unset {ENV}."
        )
    return python, ["-c", NO_UPDATE_CHECK[tool], *args]
