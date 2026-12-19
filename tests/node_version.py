"""The mark for tests that run the page's code in Node. Not a test module."""

from __future__ import annotations

import re
import shutil
import subprocess

import pytest

MINIMUM = (20, 11)  # import.meta.dirname, in _static_resolver_loader.mjs


def _found() -> tuple[int, int] | None:
    if shutil.which("node") is None:
        return None
    match = re.match(r"v(\d+)\.(\d+)", subprocess.run(["node", "--version"], capture_output=True, text=True, timeout=30).stdout)
    return (int(match[1]), int(match[2])) if match else None


def skip_reason(found: tuple[int, int] | None) -> str:
    """Why the tests cannot run with this Node; empty when they can."""
    if found and found >= MINIMUM:
        return ""
    have = f"this is Node {found[0]}.{found[1]}" if found else "node is not installed"
    return f"the browser-code tests need Node {MINIMUM[0]}.{MINIMUM[1]} or later, {have}"


_REASON = skip_reason(_found())
needs_node = pytest.mark.skipif(bool(_REASON), reason=_REASON)
