"""A check's status comes from the code that ran it, never from a reading of its text by the page."""

from __future__ import annotations


import json

import pytest
from fastapi.testclient import TestClient
from tests.node_version import needs_node
from tests.test_outcome_matrix import ENTRY, PROVIDERS, _browser, _shell, _visible, setup, stand_in, web_url  # noqa: F401

from openosint import agent, checks_report, mcp_server, model_errors, multi_target, tool_policy
from openosint import web_server as ws

CRASHES = ["boom", "No module named 'x'", "No users found", "[DNS] Domain: example.com", ""]


def _crash(text):
    async def run(*args, **kwargs):
        raise RuntimeError(text)

    return run


def _assert_failed(text):
    line = {name: text.split(f"- **{name}:** ")[1].split("\n")[0] for name in ("Found", "Nothing found", "Failed", "Not run")}
    assert line["Failed"].startswith(ENTRY) and line["Found"] == line["Nothing found"] == "none", line
    assert "search_dns" not in line["Not run"]


def _local():
    return TestClient(ws.create_app(host="127.0.0.1"), base_url="http://localhost", raise_server_exceptions=False)


@needs_node
@pytest.mark.parametrize("provider", PROVIDERS)
class TestBrowserKey:
    """The page's real loop against the real local server."""

    @pytest.mark.parametrize("text", CRASHES)
    def test_a_crashed_tool_is_a_failed_check(self, monkeypatch, setup, stand_in, web_url, provider, text):  # noqa: F811
        setup(provider, "model answers")
        monkeypatch.setitem(ws._RUNNERS, "search_dns", _crash(text))
        events = _browser(web_url, stand_in, provider, ["example.com"])[-1]
        _assert_failed(_visible(events))
        assert next(e for e in events if e["type"] == "tool_result")["isError"] is True

    def test_a_lookup_over_the_limit_is_a_failed_check(self, monkeypatch, setup, stand_in, web_url, provider):  # noqa: F811
        setup(provider, "model answers")
        monkeypatch.setattr(ws, "_RATE_STORE", type(ws._RATE_STORE)())
        for _ in range(ws._RL_MAX_REQS):
            assert ws._check_rate_limit("127.0.0.1")
        events = _browser(web_url, stand_in, provider, ["example.com"])[-1]
        assert "Rate limit" in next(e for e in events if e["type"] == "tool_result")["output"]
        _assert_failed(_visible(events))

    def test_the_next_message_remembers_it_as_failed(self, monkeypatch, setup, stand_in, web_url, provider):  # noqa: F811
        setup(provider, "model answers")
        stand_in.steps = ["tool", "No DNS records exist."] * 2
        monkeypatch.setitem(ws._RUNNERS, "search_dns", _crash("No records"))
        for events in _browser(web_url, stand_in, provider, ["example.com"] * 2):
            assert "No DNS records exist." not in _visible(events)


def test_run_gives_the_status_with_every_reply(monkeypatch):
    def outcome(result=None, crash=None, tool="search_dns"):
        async def run(*args, **kwargs):
            return result

        monkeypatch.setitem(ws._RUNNERS, "search_dns", _crash(crash) if crash is not None else run)
        return _local().post(f"/api/run/{tool}", json={"input": "example.com"}).json()["outcome"]

    monkeypatch.setattr(ws, "_check_rate_limit", lambda ip: True)
    assert outcome("[DNS] A: 192.0.2.1") == "found"
    assert outcome("No Shodan data found") == "not_found"
    assert outcome("Scan error: x") == outcome("") == "not_checked"
    monkeypatch.setenv("OPENOSINT_ALLOW_ACTIVE", "0")  # search_domain is refused, not run
    assert outcome(crash="No x") == outcome(tool="nope") == outcome(tool="search_domain") == "not_checked"
    monkeypatch.delenv("SHODAN_API_KEY", raising=False)
    assert outcome(tool="search_shodan") == "not_checked"  # no key
    monkeypatch.setattr(ws, "_check_rate_limit", lambda ip: False)
    assert outcome("[DNS] A: 192.0.2.1") == "not_checked"


def test_the_list_uses_the_status_it_is_given():
    def line(**call):
        body = {"calls": [{"tool": "search_dns", "input": "example.com", "output": "[DNS] A: 192.0.2.1", **call}], "text": "Hi."}
        return _local().post("/api/checks", json=body).json()["checks"]

    assert f"- **Found:** {ENTRY}" in line(outcome="found")
    _assert_failed(line(outcome="not_checked"))
    _assert_failed(line())  # a reply without a status is not an answer


# -- the other paths, so that "a failed check is listed as failed" holds in each ----------


@pytest.mark.parametrize("provider", PROVIDERS)
@pytest.mark.parametrize("text", CRASHES)
async def test_a_crash_is_a_failed_check_in_the_other_paths(monkeypatch, setup, stand_in, provider, text):  # noqa: F811
    setup(provider, "model answers")
    monkeypatch.setitem(agent._TOOL_MAP, "search_dns", _crash(text))
    monkeypatch.setitem(ws._RUNNERS, "search_dns", _crash(text))
    _assert_failed(await multi_target.run_multi_target(["example.com"], is_pdf_disabled=True))
    stand_in.steps = ["tool", "text"]
    _assert_failed((await mcp_server.call_tool("investigate_multi", {"targets": ["example.com"]})).content[0].text)
    stand_in.steps = ["tool", "text"]
    body = _local().post("/api/chat", json={"message": "example.com"}).text
    _assert_failed(_visible([json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]))
    assert '"outcome": "not_checked"' in body  # what the page shows on the tool's card


# -- an answer the provider cut off --------------------------------------------------------

CUT = "This answer was cut off by the AI provider."


def _cut_off(monkeypatch):
    """Every reply of the stand-in without a tool call says that it reached the length limit."""
    import tests.model_stand_in as module

    real = {name: getattr(module, name) for name in ("_anthropic", "_openai", "_ollama")}

    def anthropic(text, is_tool):
        return {**real["_anthropic"](text, is_tool), **({} if is_tool else {"stop_reason": "max_tokens"})}

    def openai(text, is_tool):
        reply = real["_openai"](text, is_tool)
        return reply if is_tool else {**reply, "choices": [{**reply["choices"][0], "finish_reason": "length"}]}

    monkeypatch.setattr(module, "_anthropic", anthropic)
    monkeypatch.setattr(module, "_openai", openai)
    monkeypatch.setattr(module, "_ollama", lambda t, is_tool: {**real["_ollama"](t, is_tool), **({} if is_tool else {"done_reason": "length"})})


@needs_node
@pytest.mark.parametrize("provider", PROVIDERS)
@pytest.mark.parametrize("is_cut", [True, False])
async def test_an_answer_cut_off_by_the_provider_says_so(monkeypatch, setup, stand_in, web_url, provider, is_cut):  # noqa: F811
    if is_cut:
        _cut_off(monkeypatch)
    setup(provider, "no tool")
    page = _local().post("/api/chat", json={"message": "x"}).text
    assert (CUT in page) is is_cut and "It resolves." in page
    stand_in.steps = ["text"]
    browser = _visible(_browser(web_url, stand_in, provider, ["x"])[-1])
    assert (CUT in browser) is is_cut and "It resolves." in browser
    if provider != "anthropic":  # that agent already reports it as "reached the length limit"
        stand_in.steps = ["text"]
        assert (CUT in await multi_target.run_multi_target(["x.example"], is_pdf_disabled=True)) is is_cut


def test_a_claude_stream_that_closes_early_says_so(monkeypatch, setup, stand_in):  # noqa: F811
    import tests.model_stand_in as module

    real = module._anthropic_events
    monkeypatch.setattr(module, "_anthropic_events", lambda reply: real(reply).split("event: message_delta")[0])
    setup("anthropic", "no tool")
    assert CUT in _local().post("/api/chat", json={"message": "x"}).text


@needs_node
@pytest.mark.parametrize("provider", PROVIDERS)
@pytest.mark.parametrize("record", ["SPF", "DMARC"])
async def test_the_cut_off_line_stays_under_the_heading_of_a_failed_lookup(monkeypatch, setup, stand_in, web_url, provider, record):  # noqa: F811
    async def dns(*args):
        return f"[DNS] Domain: example.com\n[DNS] A: 192.0.2.1\n[not checked] {record}: the lookup timed out"

    _cut_off(monkeypatch)
    setup(provider, "model answers")
    monkeypatch.setitem(ws._RUNNERS, "search_dns", dns)
    monkeypatch.setitem(agent._TOOL_MAP, "search_dns", dns)
    steps = ["tool", "It resolves.\n\n## SPF and DMARC\nThe rec"]

    def check(text):
        assert CUT in text and "It resolves." in text and "The rec" not in text

    stand_in.steps = list(steps)
    body = _local().post("/api/chat", json={"message": "example.com"}).text
    check(_visible([json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]))
    stand_in.steps = list(steps)
    check(_visible(_browser(web_url, stand_in, provider, ["example.com"])[-1]))
    if provider != "anthropic":
        stand_in.steps = list(steps)
        check((await _shell(monkeypatch, provider, stand_in, "model answers"))[0])
        stand_in.steps = list(steps)
        check(await multi_target.run_multi_target(["example.com"], is_pdf_disabled=True))
        stand_in.steps = list(steps)
        check((await mcp_server.call_tool("investigate_multi", {"targets": ["example.com"]})).content[0].text)


LONG = {"no headings": "It resolves. " * 80, "with a conclusion": "## Summary\nIt resolves.\n\n## Findings\nA record.\n\n## Conclusion\nDo"}


@pytest.mark.parametrize("provider", ["openai", "ollama"])
@pytest.mark.parametrize("text", LONG.values(), ids=LONG)
async def test_a_shortened_answer_keeps_the_cut_off_line(monkeypatch, setup, stand_in, provider, text):  # noqa: F811
    _cut_off(monkeypatch)
    setup(provider, "no tool")
    stand_in.steps = [text, text]
    for out in (await multi_target.run_multi_target(["example.com"], is_pdf_disabled=True),
                (await mcp_server.call_tool("investigate_multi", {"targets": ["example.com"]})).content[0].text):
        assert out.count(CUT) == 1 and "It resolves." in out and "## Conclusion" not in out


@pytest.mark.parametrize("provider", PROVIDERS)
@pytest.mark.parametrize("said", ["It resolves.\n\n## SPF and DMARC\nThe rec", LONG["no headings"], LONG["with a conclusion"]])
async def test_the_tool_limit_line_stays(monkeypatch, setup, stand_in, provider, said):  # noqa: F811
    import tests.model_stand_in as module

    async def dns(*args):
        return "[DNS] Domain: example.com\n[not checked] SPF: the lookup timed out"

    real = getattr(module, f"_{provider}")

    def reply(text, is_tool):
        out = real(text, is_tool)
        if provider == "anthropic":
            return {**out, "content": [{"type": "text", "text": said}, *out["content"]]}
        message = out["choices"][0]["message"] if provider == "openai" else out["message"]
        message["content"] = said
        return out

    monkeypatch.setattr(module, f"_{provider}", reply)
    monkeypatch.setenv("OPENOSINT_MAX_TOOL_CALLS_MULTI", "1")
    setup(provider, "no tool")
    stand_in.steps = ["tool", "tool"]
    monkeypatch.setitem(agent._TOOL_MAP, "search_dns", dns)
    out = await multi_target.run_multi_target(["example.com"], is_pdf_disabled=True)
    line = f"⚠ {tool_policy.ToolBudget(limit=1).message()}"
    assert line in out.split("## example.com")[1] and "It resolves." in out and "The rec" not in out


FAILED_SPF = checks_report.Check("search_dns", "example.com", "[DNS] A: 192.0.2.1\n[not checked] SPF: timeout")
OWN_LINES = [model_errors.CUT_OFF, f"⚠ {tool_policy.ToolBudget(limit=30).message()}"]


@pytest.mark.parametrize("own", OWN_LINES, ids=["cut off", "limit"])
@pytest.mark.parametrize("size", [1, 7, 1000])
def test_our_own_line_passes_the_filter_in_pieces_of_any_size(own, size):
    text = f"It resolves.\n\n## SPF\nNo SPF record exists.\n\n{own}"
    claims = checks_report.ClaimFilter([FAILED_SPF])
    out = "".join(claims.feed(text[i:i + size]) for i in range(0, len(text), size)) + claims.finish()
    assert out.startswith("It resolves.") and out.endswith(own) and "SPF" not in out


@pytest.mark.parametrize("line", [f"{OWN_LINES[0]} No SPF record exists.", "⚠ Tool call limit reached (30 calls). No SPF record exists."])
def test_a_line_that_only_looks_like_ours_is_filtered(line):
    assert "No SPF" not in checks_report.filtered(f"It resolves.\n\n{line}", [FAILED_SPF])
