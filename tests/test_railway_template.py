"""docs/deploy/railway.md: the values typed into the Railway dashboard must fit this version of OpenOSINT."""

from __future__ import annotations

import re
import secrets
from pathlib import Path

from openosint import web_login

ROOT = Path(__file__).parent.parent
GUIDE = (ROOT / "docs" / "deploy" / "railway.md").read_text(encoding="utf-8")


def test_image_pin_is_the_current_version():
    version = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.MULTILINE)
    assert re.findall(r"ghcr\.io/openosint/openosint:([\w.-]+)", GUIDE) == [version.group(1)]


def test_generated_password_passes_the_login_rule():
    length, alphabet = re.search(r'\$\{\{secret\((\d+), "([^"]+)"\)\}\}', GUIDE).groups()
    for _ in range(2000):
        password = "".join(secrets.choice(alphabet) for _ in range(int(length)))
        assert web_login._weakness(password) is None, password
