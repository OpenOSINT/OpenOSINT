"""The whole Actor, 20 usernames over 420 sites with gzip bombs, under a memory cap."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

ACTOR_DIR = Path(__file__).parent.parent
# Well under the 1 GB cap this must run in. Build 0.1.2 needs over 1 GB for the
# same input, with either of its two bugs (the bomb or the thread leak) alone.
PEAK_LIMIT_MB = 512
RUN_TIMEOUT_SECONDS = 300

ENTRYPOINT = """
import asyncio, json, os
import src.main as m
m.load_site_catalog = lambda: json.loads(os.environ["TEST_SITES"])
asyncio.run(m.main())
"""


def _rss_mb(pid: int) -> int:
    status = Path(f"/proc/{pid}/status")
    if status.exists():  # the Actor image has no ps
        lines = dict(line.split(":", 1) for line in status.read_text().splitlines())
        return int(lines.get("VmRSS", "0 kB").split()[0]) // 1024
    result = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, check=False)
    return int(result.stdout.strip() or 0) // 1024


def _run_capped(env: dict) -> tuple[int, int]:
    """Run the Actor; kill it once it passes the limit. Returns (exit code, peak MB)."""
    peak = 0
    deadline = time.monotonic() + RUN_TIMEOUT_SECONDS
    with subprocess.Popen([sys.executable, "-c", ENTRYPOINT], cwd=ACTOR_DIR, env=env) as actor:
        while actor.poll() is None:
            peak = max(peak, _rss_mb(actor.pid))
            if peak > PEAK_LIMIT_MB or time.monotonic() > deadline:
                actor.kill()
            time.sleep(0.05)
    return actor.returncode, peak


def test_full_run_with_gzip_bombs_stays_under_the_memory_cap(site, tmp_path):
    usernames = [f"user{i}" for i in range(20)]
    routes = {0: "drop", 5: "missing"}
    sites = {f"S{i}": site("bomb" if i % 100 == 55 else routes.get(i % 10, "found")) for i in range(420)}
    # Random control username is "found" everywhere too, so every hit is dropped as unreliable.
    store = tmp_path / "key_value_stores" / "default"
    store.mkdir(parents=True)
    (store / "INPUT.json").write_text(json.dumps({"usernames": usernames}))
    env = {
        **os.environ,
        "TEST_SITES": json.dumps(sites),
        "APIFY_LOCAL_STORAGE_DIR": str(tmp_path),
        "CRAWLEE_PURGE_ON_START": "0",
        "APIFY_PURGE_ON_START": "0",
    }

    exit_code, peak = _run_capped(env)

    print(f"peak RSS: {peak} MB")
    assert peak <= PEAK_LIMIT_MB
    assert exit_code == 0
    # The store keeps a metadata file next to each record, and glob order is arbitrary.
    (record,) = (path for path in store.glob("SUMMARY*") if "__metadata__" not in path.name)
    summary = json.loads(record.read_text())
    assert list(summary) == usernames
    for entry in summary.values():
        assert entry["status"] == "scanned"
        assert entry["skippedByReason"]["tooLarge"] == 4
        assert entry["skippedByReason"]["error"] == 42
