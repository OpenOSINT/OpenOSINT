"""The guard in tests/netguard: without it a tool that swallows a network error lets a live call pass."""

import os
import shutil
import socket
import subprocess
import sys

import pytest

from tests import conftest

_PROBE = "import socket\ntry: socket.create_connection(('192.0.2.1', 9), 1)\nexcept OSError as e: print(e)"
_NODE_PROBE = "try { require('net').connect(9, '192.0.2.1') } catch (e) { console.log(e.message) }"


def test_an_outbound_call_here_is_refused_and_reported():
    for call in (lambda: socket.create_connection(("192.0.2.1", 9), 1), lambda: socket.getaddrinfo("example.com", 443)):
        with pytest.raises(OSError, match="test guard"):
            call()
        assert conftest._guard_reports()  # reading it also clears it, so this test itself passes


@pytest.mark.parametrize("env", [None, {"PATH": os.environ.get("PATH", "")}], ids=["inherited", "from scratch"])
def test_an_outbound_call_in_a_child_is_refused_and_reported(env):
    done = subprocess.run([sys.executable, "-c", _PROBE], env=env, capture_output=True, text=True, timeout=30)
    assert "test guard" in done.stdout, done.stderr
    assert "192.0.2.1" in conftest._guard_reports()


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_an_outbound_call_in_node_is_refused_and_reported():
    done = subprocess.run(["node", "-e", _NODE_PROBE], capture_output=True, text=True, timeout=30)
    assert "test guard" in done.stdout, done.stderr
    assert "192.0.2.1" in conftest._guard_reports()


def test_a_real_key_file_cannot_be_read():
    for path in (conftest._REAL_HOME / ".openosint" / "config.env", conftest.ROOT / ".env"):
        with pytest.raises(OSError, match="test guard"):
            path.open()
        assert conftest._guard_reports()


def test_localhost_stays_allowed():
    with socket.create_server(("127.0.0.1", 0)) as server:
        socket.create_connection(server.getsockname(), 5).close()


def test_a_child_imports_this_checkout(tmp_path):
    code = "import openosint; print(openosint.__file__)"
    done = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env={"PATH": ""}, capture_output=True, text=True, timeout=30)
    assert done.stdout.startswith(str(conftest.ROOT)), done.stdout + done.stderr
