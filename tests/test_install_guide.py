"""The install guide: CI runs its commands (scripts/ci/run_install_guide.py); these checks need no network."""

from __future__ import annotations

import importlib.util
import shlex
from pathlib import Path

import pytest

from openosint.cli import _build_parser

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("run_install_guide", ROOT / "scripts" / "ci" / "run_install_guide.py")
guide = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guide)
COMMANDS = guide.commands(guide.GUIDE.read_text(encoding="utf-8"))


def test_the_guide_has_the_commands_we_expect_to_run():
    assert {"pip install openosint", "docker compose up --build", "openosint dns example.com"} <= set(COMMANDS)


def test_the_image_has_no_entrypoint_so_one_off_commands_name_the_program():
    """`docker compose run openosint email …` looked for a program called "email" and crashed."""
    assert "ENTRYPOINT" not in (ROOT / "Dockerfile").read_text()
    one_off = [c for c in COMMANDS if c.startswith("docker compose run")]
    assert one_off
    for command in one_off:
        argv = shlex.split(command)
        assert argv[argv.index("openosint") + 1] == "openosint", command


@pytest.mark.parametrize("command", [c for c in COMMANDS if "openosint " in c and c.split()[0] in ("openosint", "docker", "uvx")])
def test_openosint_commands_parse(command):
    argv = shlex.split(command)
    if "up" in argv:
        pytest.skip("starts the whole service")
    args = argv[len(argv) - argv[::-1].index("openosint"):]
    if args != ["--help"]:
        _build_parser().parse_args(args)


def test_ci_runs_the_guide():
    assert "scripts/ci/run_install_guide.py" in (ROOT / ".github" / "workflows" / "install-check.yml").read_text()
