"""The list of checks is written by code, and absence claims need a check that ran."""

from __future__ import annotations

import json

import pytest

from openosint import web_server as ws
from openosint.agent import AgentResponse, OllamaAgent, ToolCall
from openosint.checks_report import Check, checks_from_text, finalize, narrative_of

DNS = Check("search_dns", "example.com", "[DNS] Domain: example.com\n[DNS] A: 192.0.2.1\n[DNS] DKIM not checked: x")
BREACH_NONE = Check("search_breach", "a@example.com", "No breaches found for 'a@example.com'.")
BREACH_FAILED = Check("search_breach", "a@example.com", "Scan error: HIBP rate limit exceeded.")

CLAIMS = [
    "No data breaches were found.",
    "No data breaches found.",
    "There is no evidence of any breach.",
    "The email was not found in any known data breaches.",
    "Data breaches: none.",
    "We could not find any breaches.",
    "The address appears clean, without leaks.",
    "Non sono state trovate violazioni dei dati.",
]


@pytest.mark.parametrize("claim", CLAIMS)
@pytest.mark.parametrize("checks", [[DNS], [DNS, BREACH_FAILED]])
def test_absence_claim_is_removed_when_the_check_did_not_run_or_failed(claim, checks):
    out = finalize(f"## Summary\nThe domain resolves. {claim}\n", checks)
    assert claim not in out and "The domain resolves." in out


@pytest.mark.parametrize("claim", CLAIMS[:2])
def test_absence_claim_stays_when_the_check_ran(claim):
    assert claim in finalize(f"## Summary\n{claim}\n", [BREACH_NONE])


def test_an_emptied_section_loses_its_heading():
    out = finalize("## Summary\nIt resolves.\n\n## Data Breaches (if any)\n\nNone.\n\n## Conclusion\nDone.\n", [DNS])
    assert "Data Breaches" not in out and "## Conclusion\nDone." in out


def test_saying_that_a_check_did_not_run_is_kept():
    text = "Data breaches were not checked because no API key is set."
    assert text in finalize(text, [DNS])


def test_positive_statements_are_kept():
    text = "The address appears in 2 breaches. The SPF record ends in -all."
    assert text in finalize(text, [DNS, Check("search_breach", "x", "Found in 2 breach(es) for 'x':")])


def test_dkim_claim_needs_the_dkim_probe():
    assert "DKIM" not in narrative_of(finalize("No DKIM records exist.", [DNS]))


def test_section_separates_the_three_cases():
    section = finalize("x", [DNS, BREACH_NONE, Check("search_whois", "example.com", "Scan error: timed out")]).split("## Checks")[1]
    ran, empty, failed, not_run = (next(ln for ln in section.splitlines() if ln.startswith(f"- **{k}")) for k in
                                   ("Found", "Nothing found", "Failed", "Not run"))
    assert "search_dns (example.com)" in ran and "search_breach" in empty and "search_whois" in failed
    assert "search_paste" in not_run and "search_dns" not in not_run


def test_plain_chat_gets_one_line_instead_of_a_list():
    out = finalize("Hello, what should I look up?", [])
    assert out.startswith("**No checks were run.**") and "## Checks" not in out
    assert narrative_of(out) == "Hello, what should I look up?"


def test_a_model_cannot_forge_the_section():
    out = finalize("Fine.\n\n## Checks\n- **Nothing found:** search_breach (x)\n", [DNS])
    assert out.count("## Checks") == 1 and "search_breach" in out.split("**Not run:**")[1]


def test_section_can_be_read_back():
    back = checks_from_text(finalize("x", [DNS, BREACH_NONE, BREACH_FAILED]))
    assert {(c.tool, c.outcome.value) for c in back} >= {("search_dns", "found"), ("search_breach", "not_found")}


async def test_every_agent_answer_is_finalized(monkeypatch):
    async def _run(self, prompt, on_tool_call, tool_calls):
        tool_calls.append(ToolCall("search_dns", {"domain": "example.com"}, DNS.result))
        return AgentResponse(content="## Data Breaches\nNo data breaches found.\n")

    monkeypatch.setattr(OllamaAgent, "_run", _run)
    response = await OllamaAgent().run("x")
    assert "No data breaches" not in response.content and "## Checks" in response.content


async def test_a_later_turn_remembers_earlier_checks(monkeypatch):
    turns = iter([
        ("ok", [ToolCall("search_breach", {"email": "a@example.com"}, BREACH_NONE.result)]),
        ("No breaches were found.", []),
    ])

    async def _run(self, prompt, on_tool_call, tool_calls):
        content, calls = next(turns)
        tool_calls += calls
        return AgentResponse(content=content)

    monkeypatch.setattr(OllamaAgent, "_run", _run)
    agent = OllamaAgent()
    await agent.run("x")
    assert "No breaches were found." in (await agent.run("summarize")).content


async def test_web_chat_filters_the_stream():
    async def events():
        yield {"type": "tool_start", "tool": "search_dns", "input": "example.com"}
        yield {"type": "tool_result", "tool": "search_dns", "output": DNS.result, "elapsed": 0}
        for piece in ("## Data Bre", "aches\nNo data brea", "ches found.\n## Conclusion\nIt reso", "lves."):
            yield {"type": "text", "content": piece}
        yield {"type": "done"}

    seen = [e async for e in ws._with_checks(events(), [])]
    text = "".join(e["content"] for e in seen if e["type"] == "text")
    assert "breaches found" not in text and "It resolves." in text
    assert "## Checks" in [e["content"] for e in seen if e["type"] == "checks"][-1]
    assert seen[-1] == {"type": "done"}
    json.dumps(seen)


def test_a_report_written_without_any_check_says_so():
    out = finalize("## Domain Registration\nRegistrar: Example Inc.\n", [])
    assert "No checks were run" in out.splitlines()[0]
