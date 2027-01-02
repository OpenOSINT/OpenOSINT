"""The checks list written by code is in every result and report, before the model's text."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from openosint import mcp_server, multi_target, repl
from openosint import web_server as ws
from openosint.agent import AgentResponse, OllamaAgent, ToolCall
from openosint.checks_report import Check, checks_from_text, finalize
from openosint.playbooks import runner

NONE_RUN = "No checks were run"
IN_PROGRESS = "Checks in progress"
AI_LABEL = "written by an AI model"
DNS_OK = "[DNS] Domain: example.com\n[DNS] A: 192.0.2.1\n[DNS] DKIM not checked: x"
DNS_PARTIAL = (
    "[DNS] Domain: example.com\n[DNS] A: 192.0.2.1\n"
    "[not checked] SPF and other TXT records: the lookup failed, so nothing is known about them.\n"
    "[not checked] DMARC: the lookup failed, so nothing is known about it."
)
SPF_ONLY = "\n".join(ln for ln in DNS_PARTIAL.splitlines() if "DMARC" not in ln)
CALLS = [ToolCall("search_dns", {"domain": "example.com"}, DNS_OK)]
TEXTS = {
    "prescribed layout": "## Summary\nIt resolves.\n\n## Findings\nA record.\n\n## Conclusion\nDone.",
    "long": "## Report\n" + "It resolves. " * 80,
    "bold headings": "**Summary**\nNessuna fuga di dati rilevata. " + "Testo. " * 60,
    "short": "ok",
}


def _agent(monkeypatch, content, calls, error=""):
    async def _run(self, prompt, on_tool_call, tool_calls):
        tool_calls += calls
        return AgentResponse(content=content, error=error)

    monkeypatch.setattr(OllamaAgent, "_run", _run)


def _assert_list_first(text, calls, narrative):
    marker = "## Checks" if calls else NONE_RUN
    assert marker in text, text[:300]
    assert text.index(marker) < text.index(AI_LABEL) < text.index(narrative[:12])
    if not calls:
        assert "Not run:" not in text and sum(NONE_RUN in ln for ln in text.splitlines()) == 1


@pytest.fixture(autouse=True)
def _cwd(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for name in ("ANTHROPIC_API_KEY", "OPENAI_BASE_URL", "OLLAMA_HOST"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPENOSINT_PROVIDER", "ollama")
    return tmp_path


@pytest.mark.parametrize("calls", [CALLS, []], ids=["tool ran", "no tool"])
@pytest.mark.parametrize("text", TEXTS.values(), ids=TEXTS)
class TestEveryPath:
    async def test_agent_answer(self, monkeypatch, text, calls):
        _agent(monkeypatch, text, calls)
        _assert_list_first((await OllamaAgent().run("x")).content, calls, text)

    async def test_multi_combined_and_saved(self, monkeypatch, tmp_path, text, calls):
        _agent(monkeypatch, text, calls)
        out = await multi_target.run_multi_target(["a.com", "b.com"], is_pdf_disabled=True, make_agent=OllamaAgent)
        saved = next((tmp_path / "reports").glob("*_summary.md")).read_text()
        assert saved == out
        for part in out.split("\n## a.com")[1].split("\n## b.com"):
            _assert_list_first(part, calls, text)
        for path in (tmp_path / "reports").glob("*_report.md"):
            _assert_list_first(path.read_text(), calls, text)

    async def test_mcp_multi(self, monkeypatch, text, calls):
        _agent(monkeypatch, text, calls)
        result = await mcp_server.call_tool("investigate_multi", {"targets": ["a.com"]})
        _assert_list_first(result.content[0].text, calls, text)

    async def test_shell_saved_report(self, monkeypatch, tmp_path, text, calls):
        _agent(monkeypatch, text, calls)
        shell = repl.OpenOSINTRepl.__new__(repl.OpenOSINTRepl)
        shell.__dict__.update(
            _agent=OllamaAgent(), _session_prompts=[], _session_tools=[], _session_targets=[], _key_prompted=set(),
            _last_response="", _session_report_path="", _is_pdf_disabled=True, _provider="ollama", _openai_base_url=None,
        )
        shown = []
        monkeypatch.setattr(repl, "_print_result", shown.append)
        await shell._run_investigation("x")
        _assert_list_first(shown[0], calls, text)
        saved = list((tmp_path / "reports").glob("*.md"))
        assert bool(saved) == ("##" in text and len(text) > 300)
        for path in saved:
            _assert_list_first(path.read_text(), calls, text)

    async def test_web_stream(self, text, calls):
        events = [e async for e in ws._with_checks(_stream(text, calls), [])]
        first_text = next(i for i, e in enumerate(events) if e["type"] == "text")
        before = [e for e in events[:first_text] if e["type"] == "checks"]
        assert before and AI_LABEL in before[-1]["content"]
        assert calls or IN_PROGRESS in before[0]["content"]
        assert ("## Checks" if calls else NONE_RUN) in [e for e in events if e["type"] == "checks"][-1]["content"]

    def test_browser_loop_endpoint(self, text, calls):
        body = {"calls": [{"tool": c.name, "input": "example.com", "output": c.result} for c in calls], "text": text}
        data = TestClient(ws.create_app(host="127.0.0.1"), base_url="http://localhost").post("/api/checks", json=body).json()
        _assert_list_first(data["checks"] + data["text"], calls, text)


async def _stream(text, calls, size=7):
    for c in calls:
        yield {"type": "tool_start", "tool": c.name, "input": "example.com"}
        yield {"type": "tool_result", "tool": c.name, "output": c.result, "elapsed": 0}
    for i in range(0, len(text), size):
        yield {"type": "text", "content": text[i : i + size]}
    yield {"type": "done"}


async def test_a_failed_target_still_lists_its_checks(monkeypatch):
    _agent(monkeypatch, "", CALLS, error="server down")
    with pytest.raises(multi_target.AllTargetsFailed) as failed:
        await multi_target.run_multi_target(["a.com"], is_pdf_disabled=True, make_agent=OllamaAgent)
    assert "search_dns (example.com)" in str(failed.value) and "server down" in str(failed.value)


async def test_the_demo_stream_has_the_list_too():
    with TestClient(ws.create_app(host="127.0.0.1"), base_url="http://localhost") as client:
        body = client.post("/api/demo/chat", json={"message": "what tools"}).text
    assert NONE_RUN in body


# -- streaming ---------------------------------------------------------------


async def test_list_follows_each_tool_at_once_and_text_streams_by_sentence():
    seen, fed = [], []

    async def events():
        yield {"type": "tool_start", "tool": "search_dns", "input": "example.com"}
        yield {"type": "tool_result", "tool": "search_dns", "output": DNS_OK, "elapsed": 0}
        fed.append("tools done")
        for piece in ("It resolves. No data brea", "ches were found. It uses", " one address. And", " more"):
            fed.append(piece)
            yield {"type": "text", "content": piece}
        yield {"type": "done"}

    async for event in ws._with_checks(events(), []):
        seen.append((len(fed), event))
    kinds = [(n, e["type"]) for n, e in seen]
    assert (0, "checks") in kinds  # sent before the model writes anything
    texts = [(n, e["content"]) for n, e in seen if e["type"] == "text"]
    assert texts[0] == (2, "It resolves. ") and len(texts) >= 3  # released while later pieces are still to come
    assert "".join(t for _, t in texts) == "It resolves. It uses one address. And more"


@pytest.mark.parametrize("ending", ["done", "error"])
@pytest.mark.parametrize("tools", [0, 1, 2])
async def test_no_checks_were_run_is_only_said_when_the_turn_has_ended(tools, ending):
    position = []

    async def events():
        yield {"type": "text", "content": "Let me look. "}
        for _ in range(tools):
            position.append("running")
            yield {"type": "tool_start", "tool": "search_dns", "input": "example.com"}
            yield {"type": "tool_result", "tool": "search_dns", "output": DNS_OK, "elapsed": 0}
            yield {"type": "text", "content": "One more. "}
        position.append("ended")
        yield {"type": ending, "message": "x"}

    shown = [(position[-1:], e["content"]) async for e in ws._with_checks(events(), []) if e["type"] == "checks"]
    assert all(at == ["ended"] for at, text in shown if NONE_RUN in text)
    assert (NONE_RUN in shown[-1][1]) is (tools == 0) and IN_PROGRESS not in shown[-1][1]
    assert IN_PROGRESS in shown[0][1]
    assert sum(IN_PROGRESS in text for _, text in shown) == 1 + tools  # before the first tool, and while each one runs


async def test_list_survives_an_error_in_the_stream():
    async def events():
        yield {"type": "tool_start", "tool": "search_dns", "input": "example.com"}
        yield {"type": "tool_result", "tool": "search_dns", "output": DNS_OK, "elapsed": 0}
        yield {"type": "error", "message": "boom"}

    assert "checks" in [e["type"] async for e in ws._with_checks(events(), [])]


def test_earlier_lists_are_not_sent_back_to_the_model():
    answer = finalize("It resolves.", [Check("search_dns", "example.com", DNS_OK)])
    assert ws._model_history([{"role": "assistant", "content": answer}]) == [{"role": "assistant", "content": "It resolves."}]


# -- partly failed lookups (B) -------------------------------------------------

SPF_CLAIMS = [
    "No SPF record was found and no DMARC policy exists.",
    "The domain lacks SPF.",
    "Il dominio non ha un record SPF.",
    "SPF: manca.",
    "El dominio carece de DMARC.",
    "| SPF | None |",
    "Anyone can spoof email from this domain.",
    "## SPF\nThe domain does not publish one, which is a serious weakness for its mail.",
    "## No SPF record",
    "- **SPF:**\n  - None",
    "There is no `_dmarc` record for this domain.",
    "No TXT record exists at _dmarc.example.com.",
    "No v=spf1 record is published.",
    "No v=DMARC1 policy was found.",
    "Nessun record _dmarc è stato trovato.",
]


@pytest.mark.parametrize("claim", SPF_CLAIMS)
@pytest.mark.parametrize("result", [DNS_PARTIAL, "Scan error: the DNS lookups for example.com failed."])
def test_no_sentence_about_spf_or_dmarc_when_the_lookup_failed(claim, result):
    out = finalize(f"It resolves.\n\n{claim}\n\n## Conclusion\nDone.", [Check("search_dns", "example.com", result)])
    narrative = out.split(AI_LABEL)[1]
    for line in claim.splitlines():
        assert line.strip() not in narrative
    assert "It resolves." in narrative and "Done." in narrative


def test_partly_failed_lookup_is_listed_as_failed():
    for checks in ([Check("search_dns", "example.com", SPF_ONLY)],):
        out = finalize("x", checks)
        failed = next(ln for ln in out.splitlines() if ln.startswith("- **Failed:**"))
        assert "search_dns (example.com)" in failed and "SPF" in failed and "DMARC" not in failed
        assert "incomplete" in next(ln for ln in out.splitlines() if ln.startswith("- **Found:**"))


def test_a_dmarc_absence_that_was_checked_stays():
    out = finalize("No DMARC policy exists.", [Check("search_dns", "example.com", SPF_ONLY)])
    assert "No DMARC policy exists." in out


def test_explaining_spf_is_fine_when_nothing_failed():
    assert "SPF lists the servers" in finalize("SPF lists the servers that may send mail.", [])


def test_partial_failure_is_remembered_by_the_web_chat():
    first = finalize("x", [Check("search_dns", "example.com", DNS_PARTIAL)])
    later = finalize("There is no SPF record.", checks_from_text(first))
    assert "no SPF record" not in later and "SPF and other TXT records" in later


def test_sites_that_gave_no_answer_are_listed():
    result = "Accounts found for 'x':\n[+] GitHub\n\n[not checked] 36 of 413 sites failed or blocked the request."
    assert "36 of 413 sites" in next(
        ln for ln in finalize("x", [Check("search_username", "x", result)]).splitlines() if ln.startswith("- **Failed")
    )


def test_playbook_list_shows_the_partial_failure():
    lines = runner._checks_list([("dns", "search_dns", runner.StepState.SUCCESS, DNS_PARTIAL)])
    failed = next(ln for ln in lines if ln.startswith("- **Failed"))
    assert "SPF" in failed and "DMARC" in failed


def test_sample_data_is_not_a_result():
    assert "search_email" in finalize("x", [Check("search_email", "a@example.com", "[DEMO DATA — install holehe]\n[+] x")]
                                      ).split("**Failed:**")[1]


def test_events_are_json():
    json.dumps(finalize("x", []))


@pytest.mark.parametrize("answered,failed", [("DMARC: v=DMARC1; p=reject", "SPF"), ("SPF: v=spf1 -all", "DMARC")])
def test_playbook_summary_does_not_call_a_failed_lookup_missing(answered, failed):
    dns = f"[DNS] Domain: example.com\n[DNS] {answered}\n[not checked] {failed}: the lookup failed, so nothing is known."
    out = runner._build_observations([("dns", "search_dns", runner.StepState.SUCCESS, dns)])
    assert f"no {failed} record" not in out and "spoofing may be possible" not in out and f"{failed} not checked" in out
    checked = runner._build_observations([("dns", "search_dns", runner.StepState.SUCCESS, f"[DNS] {answered}")])
    assert f"no {failed} record" in checked


def test_an_odd_target_does_not_break_reading_the_list_back():
    from openosint.checks_report import target_of

    checks = [Check("search_breach", target_of("## Checks"), "No breaches found"), Check("search_paste", "z", "found 3")]
    assert [c.tool for c in checks_from_text(finalize("x", checks))] == ["search_paste", "search_breach"]


def test_target_of_uses_named_target_argument_over_numeric_options():
    from openosint.checks_report import target_of

    assert target_of({"max_queries": "3", "target": "example.com"}, "search_footprint") == "example.com"
    assert target_of({"maxpoints": "250", "timespan": "24h", "query": "ukraine war"}, "search_gdelt_geo") == "ukraine war"
    assert target_of({"search_type": "username", "query": "johndoe"}, "search_leakcheck") == "johndoe"
    # Backwards-compatible when tool name is omitted
    assert target_of({"max_queries": "3", "target": "example.com"}) == "example.com"
    assert target_of({"maxpoints": "250", "query": "ukraine war"}) == "ukraine war"

