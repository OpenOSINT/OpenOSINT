from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def fake_sites_url():
    script = Path(__file__).with_name("fake_sites.py")
    with subprocess.Popen([sys.executable, str(script)], stdout=subprocess.PIPE, text=True) as server:
        yield f"http://127.0.0.1:{server.stdout.readline().strip()}"
        server.terminate()


@pytest.fixture
def site(fake_sites_url):
    """Build one sherlock catalog entry served by the local server."""

    def _site(route: str, error_type: str = "message") -> dict:
        return {
            "url": f"{fake_sites_url}/{route}/{{}}",
            "urlMain": fake_sites_url,
            "errorType": error_type,
            "errorMsg": "No such user",
        }

    return _site
