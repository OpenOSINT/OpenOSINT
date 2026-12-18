"""Every way an AI answer reaches a person, against every way a turn can end, with all three providers.

Only the model's API is replaced (``model_stand_in``) and one tool. ``multi`` and MCP give one message
per target, so they have no "later message".
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import shutil
import subprocess
import threading
import time
import zlib
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient
from tests.model_stand_in import FAKE_KEY, StandIn

from openosint import agent, mcp_server, multi_target, providers, repl
from openosint import web_server as ws

NONE_RUN = "No checks were run"
NO_NEW = "No new checks were run for this message"
AI_LABEL = "written by an AI model"
DNS = "[DNS] Domain: example.com\n[DNS] A: 192.0.2.1\n[DNS] DKIM not checked: x"
ENTRY = "search_dns (example.com)"
PROVIDERS = ["anthropic", "openai", "ollama"]
OUTCOMES = {
    "model answers": ["tool", "text"],
    "model error": ["tool", "error"],
    "empty answer": ["tool", "empty"],
    "no tool": ["text"],
    "later message with no tool": ["tool", "text", "text"],
}
ONE_MESSAGE = [o for o in OUTCOMES if not o.startswith("later")]


def _needs(module):
    pytest.importorskip(module)


@pytest.fixture
def stand_in():
    server = StandIn()
    yield server
    server.close()


@pytest.fixture
def setup(monkeypatch, tmp_path, stand_in):
    """Set the provider and the script; returns the provider's name."""
    monkeypatch.chdir(tmp_path)
    for name in ("ANTHROPIC_API_KEY", "OPENAI_BASE_URL", "OPENAI_API_KEY", "OLLAMA_HOST", "OPENOSINT_MODEL"):
        monkeypatch.delenv(name, raising=False)

    async def dns(*args):
        return DNS

    monkeypatch.setitem(agent._TOOL_MAP, "search_dns", dns)
    monkeypatch.setitem(ws._RUNNERS, "search_dns", dns)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", stand_in.url)

    def configure(provider, outcome):
        if provider != "anthropic":
            _needs(provider)
        name, value = {"anthropic": ("ANTHROPIC_API_KEY", FAKE_KEY), "openai": ("OPENAI_BASE_URL", f"{stand_in.url}/v1"),
                       "ollama": ("OLLAMA_HOST", stand_in.url)}[provider]
        monkeypatch.setenv(name, value)
        monkeypatch.setenv("OPENOSINT_PROVIDER", provider)
        stand_in.steps = list(OUTCOMES.get(outcome, outcome))

    return configure


def _assert_reads_well(text, outcome, *, is_saved=False):
    """What a person sees, in reading order. *is_saved*: a file holds the checks of the whole conversation."""
    assert FAKE_KEY not in text and "raw body" not in text
    ran = outcome != "no tool"
    assert (NONE_RUN in text) is not ran, text[:300]
    has_list = ran and (is_saved or not outcome.startswith("later"))
    assert text.count("- **Found:**") == has_list, text[:400]
    assert text.count(ENTRY) == has_list
    assert text.count(NO_NEW) == (outcome.startswith("later") and not is_saved)
    start = text.index("- **Found:**") if has_list else text.index(NO_NEW if ran else NONE_RUN)
    ending = {"model error": "AI model failed", "empty answer": "AI model returned no text"}.get(outcome)
    if ending:
        assert start < text.index(ending) and AI_LABEL not in text
    else:
        assert start < text.index(AI_LABEL) < text.index("It resolves.")


# -- the paths ----------------------------------------------------------------


async def _shell(monkeypatch, provider, stand_in, outcome):
    shown = []
    monkeypatch.setattr(repl, "_print_result", shown.append)
    monkeypatch.setattr(repl, "_print_error", shown.append)
    shell = repl.OpenOSINTRepl.__new__(repl.OpenOSINTRepl)
    shell.__dict__.update(
        _agent=providers.make_agent(provider), _session_prompts=[], _session_tools=[], _session_targets=[],
        _key_prompted=set(), _last_response="", _session_report_path="", _is_pdf_disabled=True,
        _provider=provider, _openai_base_url=None,
    )
    for _ in range(2 if outcome.startswith("later") else 1):
        shown.clear()
        await shell._run_investigation("example.com")
    return "\n\n".join(shown), shell


async def _multi(targets, is_pdf_disabled=True):
    try:
        return await multi_target.run_multi_target(targets, is_pdf_disabled=is_pdf_disabled)
    except multi_target.AllTargetsFailed as exc:
        return str(exc)


def _pdf_text(path: Path) -> str:
    words = []
    for stream in re.findall(rb"stream\r?\n(.*?)endstream", path.read_bytes(), re.S):
        page = zlib.decompress(base64.a85decode(stream.strip(), adobe=False) if not stream.strip().endswith(b"~>")
                               else base64.a85decode(b"<~" + stream.strip(), adobe=True))
        words += re.findall(rb"\(((?:\\.|[^\\)])*)\) Tj", page)
    return re.sub(r"\\([()\\])", r"\1", b" ".join(words).decode("latin-1"))


def _visible(events):
    """A page's answer: the last list is pinned on top, the rest follows in order."""
    lists = [e["content"] for e in events if e["type"] == "checks"]
    rest = [e.get("content") or e.get("message", "") for e in events if e["type"] in ("text", "error")]
    return (lists[-1] if lists else "") + "".join(rest)


@pytest.mark.parametrize("provider", PROVIDERS)
class TestMatrix:
    @pytest.mark.parametrize("outcome", OUTCOMES)
    async def test_shell(self, monkeypatch, setup, stand_in, provider, outcome):
        setup(provider, outcome)
        text, _ = await _shell(monkeypatch, provider, stand_in, outcome)
        _assert_reads_well(text, outcome)

    @pytest.mark.parametrize("outcome", ONE_MESSAGE)
    async def test_single_target(self, setup, provider, outcome):
        setup(provider, outcome)
        _assert_reads_well(await _multi(["example.com"]), outcome)

    @pytest.mark.parametrize("outcome", ONE_MESSAGE)
    async def test_multi(self, monkeypatch, setup, stand_in, provider, outcome):
        setup(provider, outcome)
        monkeypatch.setattr(asyncio, "gather", _one_after_another)
        stand_in.steps = OUTCOMES[outcome] * 2
        out = await _multi(["a.example", "b.example"])
        for part in out.split("\n## a.example")[1].split("\n## b.example"):
            _assert_reads_well(part, outcome)

    @pytest.mark.parametrize("outcome", ONE_MESSAGE)
    async def test_mcp(self, setup, provider, outcome):
        setup(provider, outcome)
        result = await mcp_server.call_tool("investigate_multi", {"targets": ["example.com"]})
        _assert_reads_well(result.content[0].text, outcome)

    @pytest.mark.parametrize("outcome", OUTCOMES)
    async def test_saved_md(self, monkeypatch, setup, stand_in, provider, outcome):
        setup(provider, outcome)
        _, shell = await _shell(monkeypatch, provider, stand_in, outcome)
        _assert_reads_well(repl._save_report(shell._last_response).read_text(), outcome, is_saved=True)
        if outcome in ONE_MESSAGE:
            stand_in.steps = list(OUTCOMES[outcome])
            await _multi(["example.com"])
            _assert_reads_well(next(Path("reports").glob("*_summary.md")).read_text(), outcome, is_saved=True)

    @pytest.mark.parametrize("outcome", OUTCOMES)
    async def test_saved_pdf(self, monkeypatch, setup, stand_in, provider, outcome):
        _needs("reportlab")
        setup(provider, outcome)
        _, shell = await _shell(monkeypatch, provider, stand_in, outcome)
        path = repl._save_report(shell._last_response)
        await shell._generate_pdf(path)
        _assert_reads_well(_pdf_text(path.with_suffix(".pdf")), outcome, is_saved=True)
        if outcome in ONE_MESSAGE:
            stand_in.steps = list(OUTCOMES[outcome])
            await _multi(["example.com"], is_pdf_disabled=False)
            _assert_reads_well(_pdf_text(next(Path("reports").glob("*_summary.pdf"))), outcome, is_saved=True)

    @pytest.mark.parametrize("outcome", OUTCOMES)
    def test_web_server_key(self, setup, provider, outcome):
        setup(provider, outcome)
        history, events = [], []
        with TestClient(ws.create_app(host="127.0.0.1"), base_url="http://localhost") as client:
            for _ in range(2 if outcome.startswith("later") else 1):
                body = client.post("/api/chat", json={"message": "example.com", "history": history}).text
                events = [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]
                history = [{"role": "user", "content": "example.com"}, {"role": "assistant", "content": _visible(events)}]
        _assert_reads_well(_visible(events), outcome)

    @pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
    @pytest.mark.parametrize("outcome", OUTCOMES)
    def test_web_browser_key(self, setup, stand_in, web_url, provider, outcome):
        setup(provider, outcome)
        messages = ["example.com"] * (2 if outcome.startswith("later") else 1)
        _assert_reads_well(_visible(_browser(web_url, stand_in, provider, messages)[-1]), outcome)


async def _one_after_another(*tasks):
    return [await t for t in tasks]


def _browser(web_url, stand_in, provider, messages):
    driver = Path(__file__).parent / "browser_loop_driver.mjs"
    done = subprocess.run(["node", str(driver), web_url, stand_in.url, provider, *messages],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.fixture
def web_url():
    server = uvicorn.Server(uvicorn.Config(ws.create_app(host="127.0.0.1"), host="127.0.0.1", port=0, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    server.should_exit = True
    thread.join(5)
