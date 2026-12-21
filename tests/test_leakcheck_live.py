"""Opt-in live check against LeakCheck, on the documentation's own example values only.

    OPENOSINT_LIVE=1 LEAKCHECK_API_KEY=... pytest tests/test_leakcheck_live.py -v
"""

from __future__ import annotations

import os

import pytest

from openosint.outcome import Outcome, classify
from openosint.tools.search_leakcheck import run_leakcheck_osint

KEY = os.environ.get("LEAKCHECK_API_KEY", "")
pytestmark = pytest.mark.skipif(
    os.environ.get("OPENOSINT_LIVE") != "1" or not KEY, reason="live network check; set OPENOSINT_LIVE=1 and LEAKCHECK_API_KEY"
)


@pytest.mark.parametrize("key", ["", KEY], ids=["keyless", "keyed"])
@pytest.mark.parametrize("value", ["example@example.com", "example"])
async def test_live_lookup(value, key):
    out = await run_leakcheck_osint(value, api_key=key, limit=3)
    # Not `assert ... in out`: a failure would print rows about real accounts.
    is_found, has_key = classify(out) is Outcome.FOUND, bool(KEY) and KEY in out
    assert is_found, out.splitlines()[0] if out.startswith("Scan error") else "not a found result"
    assert not has_key, "the key is in the output"
