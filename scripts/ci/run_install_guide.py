#!/usr/bin/env python
"""Run every command shown in the install guide against this checkout.

    python scripts/ci/run_install_guide.py dist/openosint-*.whl [--skip-docker] [--list]

Commands are read from site/content/docs/install.md: the bash blocks and the commands in backticks. The
only changes: the package name becomes the wheel under test, the GitHub address becomes this checkout,
servers are stopped after they answer, and no browser is opened. A command this script does not know how
to check is an error, so the guide cannot gain one that nobody ran.
"""

from __future__ import annotations

import argparse
import base64
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "site" / "content" / "docs" / "install.md"
PROGRAMS = ("pip", "pipx", "uv", "uvx", "git", "docker", "openosint")
PLACEHOLDER_EXTRA = "openosint[name]"
EXTRA_UNDER_TEST = "ollama"  # pure Python, so it installs the same way everywhere
PORT = 8080
SERVER_SECONDS = 120
DOCKER_PASSWORD = "4c81f7e2a95b3d607f1ec842d95a0b36"  # the Compose file asks for a login


def commands(markdown: str) -> list[str]:
    """Every command in the guide, in order, once."""
    body = markdown.split("---\n", 2)[-1]
    blocks = [ln.strip() for b in re.findall(r"```bash\n(.*?)```", body, re.DOTALL) for ln in b.splitlines()]
    inline = re.findall(r"`([^`\n]+)`", re.sub(r"```.*?```", "", body, flags=re.DOTALL))
    candidates = [c for c in [*blocks, *inline] if c and not c.startswith("#")]
    return list(dict.fromkeys(c for c in candidates if " " in c and c.split()[0] in PROGRAMS))


def _answers(path: str, text: str, password: str = "") -> bool:
    request = urllib.request.Request(f"http://localhost:{PORT}{path}")
    if password:
        request.add_header("Authorization", "Basic " + base64.b64encode(f"ci:{password}".encode()).decode())
        request.add_header("X-OpenOSINT-Request", "1")
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            return text in response.read().decode("utf-8", "replace")
    except OSError:
        return False


def _wait_for_server(password: str = "") -> None:
    deadline = time.monotonic() + SERVER_SECONDS
    while time.monotonic() < deadline:
        if _answers("/api/health", '"investigation_only"', password):  # ours, not another program on the port
            return
        time.sleep(1)
    raise RuntimeError(f"nothing answered on port {PORT}")


class Runner:
    def __init__(self, wheel: Path, work: Path) -> None:
        self.wheel, self.work = wheel, work
        self.clone = work / "OpenOSINT"
        venv_bin = work / "venv" / "bin"
        subprocess.run([sys.executable, "-m", "venv", str(work / "venv")], check=True)
        self.env = {
            **os.environ,
            "PATH": f"{venv_bin}{os.pathsep}{os.environ['PATH']}",
            "OPENOSINT_HOME": str(work / "home"),
            "PIPX_HOME": str(work / "pipx"), "PIPX_BIN_DIR": str(work / "pipx-bin"),
            "UV_TOOL_DIR": str(work / "uv-tools"), "UV_TOOL_BIN_DIR": str(work / "uv-bin"),
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        }

    def _run(self, argv: list[str], cwd: Path | None = None) -> None:
        subprocess.run(argv, cwd=cwd or self.work, env=self.env, check=True)

    def _serve(self, argv: list[str]) -> None:
        server = subprocess.Popen(argv, cwd=self.work, env=self.env)
        try:
            _wait_for_server()
        finally:
            server.terminate()
            server.wait(timeout=20)

    def run(self, command: str) -> None:
        argv = shlex.split(command)
        program = argv[0]
        if program == "git":
            self._run(["git", "clone", "--quiet", str(ROOT), str(self.clone)])
        elif program == "docker":
            self._docker(argv)
        elif program == "uvx":
            self._serve(["uvx", "--from", str(self.wheel), *argv[1:], "--no-browser"])
        elif argv[1] == "install" and argv[-1] == ".":
            self._run(argv, cwd=self.clone)
        elif argv[:2] in (["pip", "install"], ["pipx", "install"]) or argv[:3] == ["uv", "tool", "install"]:
            package = argv[-1].replace(PLACEHOLDER_EXTRA, f"openosint[{EXTRA_UNDER_TEST}]")
            name, bracket, extra = package.partition("[")
            self._run([*argv[:-1], f"{self.wheel}{bracket}{extra}" if name == "openosint" else package])
        elif argv[:2] == ["pip", "show"] or program == "openosint":
            self._run(argv)
        else:
            raise RuntimeError(f"no check is written for: {command}")

    def _docker(self, argv: list[str]) -> None:
        if argv[:3] != ["docker", "compose", "up"]:
            self._run(argv[:3] + ["-T"] + argv[3:] if argv[2] == "run" else argv, cwd=ROOT)
            return
        self.env["OPENOSINT_SETUP_TOKEN"] = DOCKER_PASSWORD
        self._run([*argv, "--detach"], cwd=ROOT)
        _wait_for_server(DOCKER_PASSWORD)
        if not _answers("/docs/docs/install/", "Install OpenOSINT", DOCKER_PASSWORD):
            raise RuntimeError("the image does not serve the documentation at /docs/")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("wheel", type=Path, nargs="?")
    parser.add_argument("--skip-docker", action="store_true")
    parser.add_argument("--list", action="store_true", help="print the commands and stop")
    args = parser.parse_args()
    todo = [c for c in commands(GUIDE.read_text(encoding="utf-8")) if not (args.skip_docker and c.startswith("docker"))]
    if args.list or not args.wheel:
        print("\n".join(todo))
        return 0 if args.list else 2
    # The clone must exist before the install that runs inside it, and the image before one-off commands.
    todo.sort(key=lambda c: (c.startswith("docker"), "compose run" in c))
    failed = []
    with tempfile.TemporaryDirectory() as work:
        runner = Runner(args.wheel.resolve(), Path(work))
        for command in todo:
            print(f"::group::{command}", flush=True)
            try:
                runner.run(command)
            except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                failed.append(f"{command}: {exc}")
            print("::endgroup::", flush=True)
    for line in failed:
        print(f"FAILED {line}")
    print(f"{len(todo) - len(failed)} of {len(todo)} commands of the guide work")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
