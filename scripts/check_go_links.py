#!/usr/bin/env python3
"""
Check that every go.openosint.tech sponsor link redirects to its sponsor.

For each slug in data/go_links.json, request https://go.openosint.tech/<slug>
without following redirects and assert a 302 whose Location is exactly the
target URL in the table (which tests/test_go_links.py pins to sponsors.json).

The User-Agent contains "bot" so the redirect service does not count these
requests as clicks.

Usage:
    python scripts/check_go_links.py    # exit 1 if any link is wrong
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import requests

GO_BASE_URL = "https://go.openosint.tech/"
_TABLE = Path(__file__).parent.parent / "data" / "go_links.json"
_USER_AGENT = "openosint-go-links-check-bot/1.0"
_TIMEOUT_SECONDS = 15


def check_link(slug: str, target: str) -> str | None:
    """Return None when the go link redirects correctly, else a one-line problem."""
    try:
        resp = requests.get(
            GO_BASE_URL + slug,
            headers={"User-Agent": _USER_AGENT},
            allow_redirects=False,
            timeout=_TIMEOUT_SECONDS,
        )
    except requests.RequestException as exc:
        return f"{slug}: request failed: {exc}"
    location = resp.headers.get("Location")
    if resp.status_code != 302 or location != target:
        return f"{slug}: got {resp.status_code} Location={location!r}, want 302 Location={target!r}"
    return None


def main() -> int:
    table = json.loads(_TABLE.read_text(encoding="utf-8"))
    problems = [p for p in (check_link(slug, target) for slug, target in table.items()) if p]
    for problem in problems:
        print(f"[check_go_links] FAIL {problem}")
    print(f"[check_go_links] {len(table) - len(problems)}/{len(table)} go links redirect correctly.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
