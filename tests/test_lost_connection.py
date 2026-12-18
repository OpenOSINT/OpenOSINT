"""The server goes away while a tool runs: the page still says that the check was started and did not complete."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from tests.model_stand_in import FAKE_KEY
from tests.node_version import needs_node
from tests.test_outcome_matrix import ENTRY, PROVIDERS, stand_in  # noqa: F401

from openosint import web_server as ws
from openosint.checks_report import LIST_LOST, Check, checks_from_text, lost, narrative_of, preamble

ROOT = Path(__file__).parent.parent
DNS = "[DNS] Domain: example.com\\n[DNS] A: 192.0.2.1"
# The tool ends the whole process at call number argv[2], once; the next process answers normally.
SERVER = f"""
import asyncio, os, pathlib, sys, uvicorn
from openosint import web_server as ws
calls, died = [], pathlib.Path("died")
async def dns(*args, **kwargs):
    calls.append(1)
    if len(calls) == int(sys.argv[2]) and not died.exists():
        died.touch()
        await asyncio.sleep(float(sys.argv[3]))
        os._exit(1)
    return "{DNS}"
ws._RUNNERS["search_dns"] = dns
uvicorn.run(ws.create_app(host="127.0.0.1"), host="127.0.0.1", port=int(sys.argv[1]), log_level="error")
"""


@pytest.fixture
def ask(tmp_path, stand_in):  # noqa: F811
    """Ask the page questions, with a server that dies at tool call *dies_at* and then starts again."""
    processes, is_over = [], threading.Event()

    def run(mode, provider, dies_at, steps, questions, delay=0.3):
        if provider != "anthropic":
            pytest.importorskip(provider)
        stand_in.steps = list(steps)
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        setting = {"anthropic": {"ANTHROPIC_API_KEY": FAKE_KEY}, "openai": {"OPENAI_BASE_URL": f"{stand_in.url}/v1"},
                   "ollama": {"OLLAMA_HOST": stand_in.url}}[provider]
        env = {**os.environ, "ANTHROPIC_BASE_URL": stand_in.url, "OPENOSINT_PROVIDER": provider, "PYTHONPATH": str(ROOT), **setting}

        def keep_running():
            while not is_over.is_set():
                processes.append(subprocess.Popen([sys.executable, "-c", SERVER, str(port), str(dies_at), str(delay)], cwd=tmp_path, env=env))
                processes[-1].wait()

        threading.Thread(target=keep_running, daemon=True).start()
        driver = ["node", str(ROOT / "tests/page_driver.mjs"), f"http://127.0.0.1:{port}", stand_in.url, mode, provider]
        done = subprocess.run([*driver, *questions], capture_output=True, text=True, timeout=90)
        assert done.returncode == 0, done.stderr
        assert (tmp_path / "died").exists(), "the server was meant to die"
        return json.loads(done.stdout)

    yield run
    is_over.set()
    for process in processes:
        process.kill()


def _list(parts):
    return next(p["content"] for p in parts if p["type"] == "checks")


def _line(text, name):
    return text.split(f"- **{name}:** ")[1].split("\n")[0]


@needs_node
@pytest.mark.parametrize("provider", PROVIDERS)
@pytest.mark.parametrize("mode", ["server", "browser"])
class TestThePage:
    def test_the_first_tool_is_lost(self, ask, stand_in, mode, provider):  # noqa: F811
        first, second = ask(mode, provider, 1, ["tool", "text"], ["example.com", "And now?"])
        shown = _list(first)
        assert _line(shown, "Not completed") == ENTRY
        assert _line(shown, "Found") == _line(shown, "Nothing found") == _line(shown, "Failed") == "none"
        assert "search_dns" not in _line(shown, "Not run") and "in progress" not in shown
        assert [p["status"] for p in first if p["type"] == "tool"] == ["error"]
        assert "No checks were run" not in json.dumps([first, second])
        assert "No new checks were run for this message" in _list(second) and "It resolves." in json.dumps(second)
        assert "Not completed" not in json.dumps(stand_in.requests)  # a model that sees the list imitates it

    def test_the_second_tool_is_lost(self, ask, mode, provider):
        (shown,) = map(_list, ask(mode, provider, 2, ["tool", "tool"], ["example.com"]))
        assert _line(shown, "Found") == _line(shown, "Not completed") == ENTRY
        assert "search_dns" not in _line(shown, "Not run")

    def test_a_tool_that_answers_after_a_lost_one_is_found(self, ask, mode, provider):
        _, second = ask(mode, provider, 1, ["tool", "tool", "text"], ["example.com"] * 2)
        assert _line(_list(second), "Found") == ENTRY and "Not completed" not in _list(second)


@needs_node
def test_a_server_that_dies_at_once_does_not_become_no_checks(ask):
    """The page may not even hear that a tool started."""
    for part in ask("server", "anthropic", 1, ["tool", "text"], ["example.com", "And now?"], delay=0):
        assert "No checks were run" not in _list(part)


async def test_a_lost_answer_is_not_no_checks_later():
    history = [{"role": "assistant", "content": f"{LIST_LOST}\n\nHi."}]

    async def source():
        yield {"type": "done"}

    events = [e async for e in ws._with_checks(source(), history)]
    assert "No checks were run" not in json.dumps(events) and "No new checks were run" in json.dumps(events)
    assert ws._model_history(history)[0]["content"] == "Hi."
    page = (ROOT / "openosint/web/index.html").read_text(encoding="utf-8")
    assert LIST_LOST in page


async def test_a_stream_that_breaks_while_a_tool_runs_lists_it():
    async def source():
        yield {"type": "tool_start", "tool": "search_dns", "input": "example.com"}
        raise ValueError("x")

    events = [e async for e in ws._with_checks(source(), [])]
    final = [e["content"] for e in events if e["type"] == "checks"][-1]
    assert _line(final, "Not completed") == ENTRY and "No checks were run" not in final


def test_the_endpoint_writes_the_list_for_a_lost_tool():
    client = TestClient(ws.create_app(host="127.0.0.1"), base_url="http://localhost")
    body = {"state": "running", "calls": [], "started": {"tool": "search_dns", "input": "example.com"}}
    assert _line(client.post("/api/checks", json=body).json()["if_lost"], "Not completed") == ENTRY
    assert client.post("/api/checks", json={"state": "running"}).json()["if_lost"] == ""


def test_a_lost_check_reads_back_and_changes_nothing_else():
    ran = Check("search_ip", "192.0.2.1", "[IP] x")
    text = preamble([ran, lost("search_dns", "example.com")]) + "Hi."
    back = checks_from_text(text)
    assert [(c.tool, c.target, c.is_lost) for c in back] == [("search_ip", "192.0.2.1", False), ("search_dns", "example.com", True)]
    assert narrative_of(text) == "Hi."
    assert "Not completed" not in preamble([ran])
