"""scripts/isolated_run.py: a hand-run script never sees the developer's real keys."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

RUNNER = Path(__file__).parent.parent / "scripts" / "isolated_run.py"
REAL = "value-from-the-real-env"


def _run(tmp_path, code):
    (tmp_path / ".env").write_text(f"ANTHROPIC_API_KEY={REAL}\nLEAKCHECK_API_KEY={REAL}\n", encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(RUNNER), sys.executable, "-c", code],
        cwd=tmp_path, env={**os.environ, "OPENAI_API_KEY": REAL}, capture_output=True, text=True, timeout=120,
    )


def test_importing_the_server_gets_dummies_and_a_temporary_home(tmp_path):
    result = _run(
        tmp_path,
        "import os, openosint.web_server\n"
        "for n in ('ANTHROPIC_API_KEY', 'LEAKCHECK_API_KEY', 'OPENAI_API_KEY'): print(os.environ[n])\n"
        "print(os.environ['OPENOSINT_HOME'])",
    )
    assert result.returncode == 0, result.stderr
    *keys, home = result.stdout.split()
    assert keys == ["dummy-not-a-real-key"] * 3
    assert "openosint-isolated-" in home and not Path(home).exists()
    assert REAL not in result.stdout + result.stderr


def test_reading_a_real_env_or_leaving_the_machine_fails_even_if_the_script_hides_it(tmp_path):
    for code in ("open('.env')", "import socket; socket.create_connection(('192.0.2.1', 80), 1)"):
        result = _run(tmp_path, f"try:\n    {code}\nexcept OSError: pass")
        assert result.returncode == 1 and "refused" in result.stderr, code
