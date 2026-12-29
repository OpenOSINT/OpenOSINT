#!/usr/bin/env python3
"""Run a command that imports or starts OpenOSINT without any of your real keys.

    python scripts/isolated_run.py python my_check.py
    python scripts/isolated_run.py openosint web --no-browser --port 8099

Importing openosint.web_server, .cli or .mcp_server loads the nearest .env, searching upward: from a git
worktree inside the main checkout that is the main checkout's real one. Here the command gets an almost
empty environment, dummy keys, a temporary HOME and OPENOSINT_HOME, and the guard of the test suite
(tests/netguard): reading a real key file or leaving this machine is an error in Python and Node.
A command that replaces its own environment, or a program in another language, is not covered.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GUARD = ROOT / "tests" / "netguard"
DUMMY = "dummy-not-a-real-key"
_KEPT = ("PATH", "LANG", "LC_ALL", "TMPDIR", "TEMP", "TMP", "SYSTEMROOT", "PATHEXT", "COMSPEC")
_SECRET_WORDS = ("KEY", "TOKEN", "SECRET", "PASSWORD")


def isolated_env(home: Path) -> dict[str, str]:
    sys.path.insert(0, str(ROOT))
    from openosint.settings_catalog import SETTING_NAMES  # loads no .env

    env_file = home / "dummy.env"
    names = sorted(n for n in SETTING_NAMES if any(word in n for word in _SECRET_WORDS))
    env_file.write_text("".join(f"{n}={DUMMY}\n" for n in names), encoding="utf-8")
    real_home = Path.home()
    real_files = [real_home / ".openosint", real_home / ".config" / "openosint"]
    real_files += [folder / ".env" for folder in (ROOT, *ROOT.parents, Path.cwd(), *Path.cwd().parents)]
    return {
        **{name: os.environ[name] for name in _KEPT if name in os.environ},
        "HOME": str(home),
        "USERPROFILE": str(home),
        "OPENOSINT_HOME": str(home / "openosint-home"),
        "OPENOSINT_ENV_FILE": str(env_file),
        "OPENOSINT_TEST_GUARD_LOG": str(home / "guard.log"),
        "OPENOSINT_TEST_GUARD_FILES": os.pathsep.join(map(str, real_files)),
        "PYTHONPATH": os.pathsep.join((str(GUARD), str(ROOT))),
        "PYTHONDONTWRITEBYTECODE": "1",
        "NODE_OPTIONS": f'--require "{(GUARD / "guard.cjs").as_posix()}"',
    }


def main(command: list[str]) -> int:
    if not command:
        print(__doc__, file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="openosint-isolated-") as folder:
        home = Path(folder)
        code = subprocess.run(command, env=isolated_env(home), check=False).returncode
        log = home / "guard.log"
        if log.exists():
            print(f"[isolated_run] refused:\n{log.read_text(encoding='utf-8')}", file=sys.stderr)
            return code or 1
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
