"""Ways a turn can end that are easy to miss: a crashed tool, a broken stream, text the filter removed, a key in an error."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from openosint import agent, model_errors, repl
from openosint import web_server as ws
from openosint.agent import AgentResponse, OllamaAgent, OpenOSINTAgent, ToolCall
from openosint.checks_report import ALL_REMOVED, Check, finalize, narrative_of
from tests.model_stand_in import FAKE_KEY, StandIn

ROOT = Path(__file__).parent.parent
DNS = "[DNS] Domain: example.com\n[DNS] A: 192.0.2.1\n[DNS] DKIM not checked: x"
ENTRY = "search_dns (example.com)"
FALSE_CLAIM = "No data breaches were found."
TOOL = [{"type": "tool_start", "tool": "search_dns", "input": "example.com"},
        {"type": "tool_result", "tool": "search_dns", "output": DNS, "elapsed": 0}]


@pytest.fixture
def stand_in(monkeypatch):
    server = StandIn()
    monkeypatch.setenv("ANTHROPIC_BASE_URL", server.url)

    async def dns(tool_input):
        return DNS

    monkeypatch.setitem(agent._TOOL_MAP, "search_dns", dns)
    yield server
    server.close()


async def _web(events, history=()):
    async def source():
        for event in events:
            if isinstance(event, Exception):
                raise event
            yield event

    return [e async for e in ws._with_checks(source(), list(history))]


def _lists(events):
    return [e["content"] for e in events if e["type"] == "checks"]


# -- the agent -----------------------------------------------------------------


async def test_a_single_message_reads_as_before(stand_in):
    """Taken from d12ecea, before ``content`` came to hold one message's checks only."""
    stand_in.steps = ["tool", f"It resolves. {FALSE_CLAIM}\n\n## Conclusion\nDone."]
    content = (await OpenOSINTAgent(api_key="x", model="m").run("example.com")).content
    assert re.sub(r"(Not run:\*\*) .*", r"\1 ...", content) == (
        "## Checks\n*Written by OpenOSINT, not by the model. A check that failed or did not run says nothing about the target.*\n\n"
        "- **Found:** search_dns (example.com)\n- **Nothing found:** none\n- **Failed:** none\n- **Not run:** ...\n\n"
        "*The text below was written by an AI model and can be wrong. The checks list above is the authoritative part.*\n\n"
        "It resolves.\n\n## Conclusion\nDone."
    )
    stand_in.steps = ["It resolves."]
    response = await OpenOSINTAgent(api_key="x", model="m").run("hello")
    assert response.content == response.report == (
        "**No checks were run.**\n\n*The text below was written by an AI model and can be wrong.*\n\nIt resolves."
    )


async def test_a_tool_that_crashes_is_a_failed_check(monkeypatch, stand_in):
    async def crash(tool_input):
        raise RuntimeError("boom")

    monkeypatch.setitem(agent._TOOL_MAP, "search_dns", crash)
    stand_in.steps = ["tool", "It is down."]
    response = await OpenOSINTAgent(api_key="x", model="m").run("x")
    assert f"- **Failed:** {ENTRY}" in response.content and "It is down." in response.content


async def test_a_later_message_with_a_tool_lists_the_new_check_and_points_to_the_earlier(monkeypatch):
    turns = iter([ToolCall("search_dns", {"d": "example.com"}, DNS), ToolCall("search_breach", {"e": "a@example.com"}, "No breaches found")])

    async def _run(self, prompt, on_tool_call, tool_calls):
        tool_calls.append(next(turns))
        return AgentResponse(content="Fine.")

    monkeypatch.setattr(OllamaAgent, "_run", _run)
    chat = OllamaAgent()
    await chat.run("x")
    second = await chat.run("y")
    assert ENTRY not in second.content and "search_breach (a@example.com)" in second.content
    assert "search_dns" not in second.content.split("**Not run:**")[1]  # it did run, earlier
    assert "Earlier checks in this conversation are listed above." in second.content
    assert second.report.count(ENTRY) == 1 and "listed above" not in second.report


async def test_text_the_filter_removed_is_explained(stand_in):
    stand_in.steps = ["tool", FALSE_CLAIM]
    response = await OpenOSINTAgent(api_key="x", model="m").run("x")
    assert response.content.endswith(ALL_REMOVED) and "written by an AI model" not in response.content
    assert narrative_of(response.content) == ALL_REMOVED


async def test_an_answer_cut_at_the_length_limit_keeps_its_list(monkeypatch, stand_in):
    import tests.model_stand_in as module

    real = module._anthropic
    monkeypatch.setattr(module, "_anthropic", lambda text, is_tool: {**real(text, is_tool), **({} if is_tool else {"stop_reason": "max_tokens"})})
    stand_in.steps = ["tool", "text"]
    response = await OpenOSINTAgent(api_key="x", model="m").run("x")
    assert ENTRY in response.report and "failed:** the answer reached the length limit" in response.report


# -- reasons never carry the provider's text ---------------------------------------


class _ProviderError(Exception):
    status_code = 429


@pytest.mark.parametrize("exc", [_ProviderError(f"x-api-key: {FAKE_KEY}"), RuntimeError(f"Authorization: Bearer {FAKE_KEY}")])
async def test_a_key_in_a_provider_error_is_never_shown(monkeypatch, capsys, caplog, exc):
    shown = []
    monkeypatch.setattr(repl, "_print_result", shown.append)
    monkeypatch.setattr(repl, "_print_error", shown.append)
    chat = OpenOSINTAgent(api_key=FAKE_KEY, model="m")

    class Messages:
        async def create(self, **kwargs):
            raise exc

    chat.client = type("Client", (), {"messages": Messages()})()
    response = await chat.run("x")
    events = await _web([exc])
    everything = json.dumps([response.error, response.report, events]) + "".join(capsys.readouterr())
    assert FAKE_KEY not in everything and "x-api-key" not in everything and "Bearer" not in everything
    assert "The AI model failed:" in response.report and len(response.error) < 100
    assert not any(FAKE_KEY in r.getMessage() for r in caplog.records)


def test_reasons_stay_useful_and_addresses_lose_their_password():
    assert "rate limit" in model_errors.reason(_ProviderError("x"))
    assert "cannot use tools" in model_errors.status_reason(400, '{"error":"m does not support tools"}')
    assert model_errors.safe_url("https://me:secret@host:1/v1;k=s?key=s") == "https://host:1/v1"
    assert model_errors.safe_url("localhost:11434") == "localhost:11434"


# -- the web chat --------------------------------------------------------------------


async def test_a_broken_stream_does_not_stay_in_progress():
    events = await _web([{"type": "text", "content": "Let me look. "}, ValueError("bad json")])
    assert "No checks were run" in _lists(events)[-1] and "in progress" not in _lists(events)[-1]
    assert events[-1]["type"] == "error" and events[-1]["message"].startswith("The AI model failed:")


async def test_a_stream_that_just_stops_is_closed():
    events = await _web(TOOL)
    assert "in progress" not in _lists(events)[-1] and events[-1]["message"].endswith("the answer stopped early")


async def test_an_empty_answer_does_not_leave_an_empty_message_for_the_provider(stand_in):
    stand_in.steps = ["empty", "Hi."]
    chat = OpenOSINTAgent(api_key="x", model="m")
    await chat.run("x")
    await chat.run("y")
    assert all(m["content"] for m in stand_in.requests[-1]["messages"])


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_a_reply_that_is_not_json_is_not_quoted_by_the_browser():
    script = (
        "globalThis.window={}; const {createAdapter} = await import('../openosint/web/static/adapters.js');"
        "globalThis.fetch = async () => new Response('sk-secret proxy page', {status: 200});"
        "for (const p of ['anthropic','openai','ollama']) try { await createAdapter(p, {apiKey:'k', model:'m', baseUrl:'http://h'})"
        ".chat([{role:'user', content:'x'}], []); console.log('no error') } catch (e) { console.log(e.message) }"
    )
    done = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30, cwd=ROOT / "tests")
    assert done.stdout.splitlines() == ["the provider gave an unexpected reply"] * 3, done.stdout + done.stderr


async def test_an_empty_web_answer_has_no_ai_label():
    events = await _web([*TOOL, {"type": "done"}])
    assert "written by an AI model" not in _lists(events)[-1]
    assert [e["content"] for e in events if e["type"] == "text"] == ["**The AI model returned no text.**"]


async def test_text_the_filter_removed_is_explained_in_the_web_chat():
    events = await _web([*TOOL, {"type": "text", "content": FALSE_CLAIM}, {"type": "done"}])
    assert [e["content"] for e in events if e["type"] == "text"] == [ALL_REMOVED]
    client = TestClient(ws.create_app(host="127.0.0.1"), base_url="http://localhost")
    call = {"tool": "search_dns", "input": "example.com", "output": DNS}
    assert client.post("/api/checks", json={"calls": [call], "text": FALSE_CLAIM}).json()["text"] == ALL_REMOVED


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("ending", ["error", "done"])
async def test_the_message_after_a_failed_one_still_knows_the_checks(ending):
    """The page's own history rule, run in Node: an answer without text keeps its list."""
    first = await _web([*TOOL, {"type": ending, "message": "x"}])
    script = (
        "import {register} from 'node:module'; register('./_static_resolver_loader.mjs', import.meta.url);"
        "const {historyEntry} = await import('/static/agent-loop.js');"
        f"console.log(JSON.stringify(historyEntry({json.dumps(_lists(first)[-1])}, '', [{{tool:'search_dns', input:'example.com'}}])))"
    )
    done = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30, cwd=ROOT / "tests")
    entry = json.loads(done.stdout)
    history = [{"role": "user", "content": "x"}, {"role": "assistant", "content": entry}]
    later = await _web([{"type": "text", "content": "Hi."}, {"type": "done"}], history)
    assert "No new checks were run for this message" in _lists(later)[-1]
    assert ws._model_history(history)[1]["content"] == '[Used search_dns on "example.com"]'


def test_history_never_sends_the_model_an_empty_answer_or_a_list():
    for text in (finalize("", [Check("search_dns", "x", DNS)]), finalize("", [], error="x"), "**No checks were run.**\n\n"):
        sent = ws._model_history([{"role": "assistant", "content": text}])[0]["content"]
        assert sent and "checks were run" not in sent.lower() and "## Checks" not in sent


# -- several providers, none chosen -----------------------------------------------------


def test_the_page_knows_that_a_provider_must_be_chosen(monkeypatch):
    for name, value in {"ANTHROPIC_API_KEY": "x", "OLLAMA_HOST": "http://127.0.0.1:1"}.items():
        monkeypatch.setenv(name, value)
    for name in ("OPENOSINT_PROVIDER", "OPENAI_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    health = TestClient(ws.create_app(host="127.0.0.1"), base_url="http://localhost").get("/api/health").json()
    assert health["ai_backend"] == "none" and health["configured_providers"] == ["anthropic", "ollama"]
    page = (ROOT / "openosint/web/index.html").read_text()
    assert "Several AI providers configured: choose one with OPENOSINT_PROVIDER" in page
    assert "this.mustChooseProvider = !d.provider && (d.configured_providers || []).length > 1;" in page
    assert "'none' && !this.mustChooseProvider" in page  # nor the first-run card
    assert "serverSideFallback && !mustChooseProvider\">Not configured" in page
