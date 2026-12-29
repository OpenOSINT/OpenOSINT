"""search_leakcheck in every interface: how it is called, and what may reach saved files and the graph."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch
from urllib.parse import quote

import pytest
from httpx import ASGITransport, AsyncClient
from tests.test_leakcheck import KEY, PUBLIC, ROW, SECRET, Reply, pro
from tests.test_leakcheck import _no_key_and_no_waiting as _no_key_and_no_waiting
from tests.test_leakcheck import api as api

from openosint import agent, cli, mcp_server, pivot, repl, session_history
from openosint import web_server as ws
from openosint.agent import AgentResponse, ToolCall
from openosint.checks_report import Check, finalize, target_of
from openosint.correlation import EntityType, make_entity
from openosint.extractors import EXTRACTOR_REGISTRY
from openosint.graph.mapping import map_breach
from openosint.outcome import Outcome, classify
from openosint.sponsors import load_sponsors
from openosint.tools import search_leakcheck as lc

ROOT = Path(__file__).resolve().parent.parent
NAME = "search_leakcheck"
EMAIL = make_entity(EntityType.EMAIL, "example@example.com", 1.0)
# What must never get past the tool: rows over the limit, and fields that are always hidden.
ROWS = [{**ROW, "username": f"invented-{i}", "source": {"name": f"Shop-{i}"}} for i in range(5)]
NOT_SHOWN = [SECRET, "000-FAKE", "Nowhere", *(f"{word}-{i}" for word in ("invented", "Shop") for i in (2, 3, 4))]


@pytest.fixture
async def shown(api):
    """A keyed answer with 5 rows, of which 2 are shown."""
    api.reply = Reply(pro(*ROWS))
    return await lc.run_leakcheck_osint("example@example.com", api_key=KEY, limit=2)


def assert_clean(text: str) -> None:
    assert not [value for value in NOT_SHOWN if value in text]


# --- the graph ---------------------------------------------------------------


async def test_only_breach_names_of_shown_rows_become_entities(shown):
    entities, relationships = EXTRACTOR_REGISTRY[NAME](shown, EMAIL)
    assert [(e.type, e.value) for e in entities] == [(EntityType.ORG, "Shop-0"), (EntityType.ORG, "Shop-1")]
    assert {(r.kind, r.source_tool) for r in relationships} == {("found_in_breach", NAME)}
    assert_clean(repr(entities) + repr(relationships))


async def test_keyless_sources_become_entities_once(api):
    twice = {**PUBLIC, "sources": [*PUBLIC["sources"], PUBLIC["sources"][0], {"date": "2020"}]}
    api.reply = Reply(twice)
    entities, _ = EXTRACTOR_REGISTRY[NAME](await lc.run_leakcheck_osint("example"), EMAIL)
    assert [e.value for e in entities] == ["Invented Shop", "Madeup.example"]


async def test_the_statement_graph_gets_breach_names_only(shown):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    result = map_breach(shown, EMAIL, run_id="r", collected_at=now, tool=NAME)
    text = repr([(s.dataset, s.prop, s.value) for s in result.statements]) + repr(result.provenance)
    assert "Shop-0" in text and "Shop-1" in text and "openosint:leakcheck" in text
    assert "invented-" not in text  # not even the shown rows' values
    assert_clean(text)
    username = make_entity(EntityType.USERNAME, "example", 1.0)
    assert not map_breach(shown, username, run_id="r", collected_at=now, tool=NAME).statements


async def test_pivot_is_keyless_even_with_a_key(api, monkeypatch):
    monkeypatch.setenv("LEAKCHECK_API_KEY", KEY)
    for seed in ("example@example.com", "example"):
        api.calls.clear()
        api.reply = Reply(PUBLIC)
        graph = json.loads((await _pivot(seed, monkeypatch)).to_json())
        ((url, kwargs),) = api.calls
        assert url == lc._PUBLIC_URL and KEY not in repr(kwargs)
        assert "Invented Shop" in json.dumps(graph)


async def _pivot(seed, monkeypatch):
    monkeypatch.setattr(pivot, "_TOOL_ROUTES", {k: [t for t in v if t == NAME] for k, v in pivot._TOOL_ROUTES.items()})
    return await pivot.investigate_graph(seed, max_depth=1)


def test_pivot_routes_email_and_username_only():
    assert {k for k, v in pivot._TOOL_ROUTES.items() if NAME in v} == {EntityType.EMAIL, EntityType.USERNAME}


# --- session history and saved reports ---------------------------------------


async def test_session_history_and_report_hold_nothing_hidden(shown, monkeypatch, tmp_path):
    call = ToolCall(NAME, {"search_type": "email", "query": "example@example.com"}, shown)
    report = finalize("## Summary\n" + "Found in two breaches. " * 20, [Check(NAME, target_of(call.input), shown)])
    response = AgentResponse(content=report, tool_calls=[call], report=report)
    monkeypatch.setattr(session_history, "HISTORY_DIR", tmp_path / "history")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(repl.console, "print", lambda *a, **k: None)
    session = _repl_session(response)
    await session._run_investigation("check example@example.com")
    session._save_session()
    saved = {p.name: p.read_text(encoding="utf-8") for p in tmp_path.rglob("*") if p.is_file()}
    (record,) = [json.loads(text) for name, text in saved.items() if name.endswith("_session.json")]
    assert record["tools_used"] == [NAME] and record["targets"] == ["example@example.com"]
    assert len(saved) == 2, "the session record and the report"
    for text in saved.values():
        assert_clean(text)


def _repl_session(response):
    session = object.__new__(repl.OpenOSINTRepl)
    vars(session).update(
        _agent=type("Agent", (), {"run": AsyncMock(return_value=response)})(),
        _provider="ollama", _openai_base_url="", _session_prompts=[], _session_tools=[], _session_targets=[],
        _key_prompted=set(), _last_response="", _session_report_path="", _is_pdf_disabled=True,
        _session_start=datetime(2026, 1, 1),
    )
    return session


# --- how each interface calls it ---------------------------------------------


@pytest.mark.parametrize("handler", [agent._TOOL_MAP[NAME], mcp_server._HANDLERS[NAME][0]])
async def test_ai_and_mcp_can_set_the_type(api, handler):
    out = await handler({"query": "example.com", "search_type": "username"})
    assert "Searched as: username (as requested)" in out
    api.calls.clear()
    assert classify(await handler({"query": "example", "search_type": "password"})) is Outcome.NOT_CHECKED
    assert api.calls == []


def test_every_schema_offers_the_same_types():
    ours = next(t for t in agent.TOOL_DEFINITIONS if t["name"] == NAME)["input_schema"]
    mcp = next(t for t in mcp_server._all_tools() if t.name == NAME).inputSchema
    web = next(t for t in ws._CLAUDE_TOOLS if t["name"] == NAME)["input_schema"]
    for schema in (ours, mcp, web):
        assert schema["properties"]["search_type"]["enum"] == list(lc.SEARCH_TYPES)
        assert "search_type" not in schema["required"]


def test_the_agent_offers_phone_and_domain_only_with_a_key(monkeypatch):
    assert "phone number or a domain, also run search_leakcheck" not in agent._system_prompt()
    monkeypatch.setenv("LEAKCHECK_API_KEY", KEY)
    assert "phone number or a domain, also run search_leakcheck" in agent._system_prompt()


def test_the_type_is_never_taken_for_the_target():
    assert target_of({"search_type": "username", "query": "example"}) == "example"
    assert ws._tool_call_args({"search_type": "username", "value": "example"}) == ("example", "username")
    assert ws._tool_call_args({"search_type": "username"}) == ("", "username")
    assert ws._tool_call_args({"input": "example"}) == ("example", "auto")


def test_cli(api, capsys):
    argv = ["openosint", "--json", "leakcheck", "example.com", "--type", "username", "--limit", "1", "-t", "7"]
    with patch("sys.argv", argv):
        cli.main()
    data = json.loads(capsys.readouterr().out)
    assert data["tool"] == NAME and data["target"] == "example.com"
    assert "Showing 1 of the 2 sources" in json.dumps(data)
    assert api.calls[0][1]["timeout"] == 7


# --- the line that offers full records ---------------------------------------

OFFER = "Full records with your own key: https://leakcheck.io/?from=gh_openosint"


def _cli(capsys, *argv) -> str:
    with patch("sys.argv", ["openosint", *argv]):
        try:
            cli.main()
        except SystemExit:
            pass  # a failed check exits with 1
    return capsys.readouterr().out


async def _mcp(**arguments) -> str:
    return "\n".join(block.text for block in (await mcp_server.call_tool(NAME, arguments)).content)


def test_the_cli_offers_full_records_once(api, capsys):
    assert _cli(capsys, "leakcheck", "example").splitlines().count(OFFER) == 1


async def test_the_mcp_server_offers_full_records_once(api):
    assert (await _mcp(query="example")).splitlines().count(OFFER) == 1


async def test_the_offer_has_no_referral_in_investigation_only_mode(api, monkeypatch):
    monkeypatch.setenv("OPENOSINT_INVESTIGATION_ONLY", "1")
    out = await _mcp(query="example")
    assert "Full records with your own key: https://leakcheck.io/" in out.splitlines() and "from=" not in out


@pytest.mark.parametrize("reply,key,query", [
    (Reply({"success": False, "error": "Not found"}), "", "example"),
    (Reply({}, 500), "", "example"),
    (Reply(PUBLIC), "", "example.com"),
    (Reply(pro(ROW)), KEY, "example"),
], ids=["no matches", "failed", "needs a key", "has a key"])
async def test_no_offer_without_keyless_matches(api, monkeypatch, reply, key, query):
    monkeypatch.setenv("LEAKCHECK_API_KEY", key)
    api.reply = reply
    assert "Full records" not in await _mcp(query=query)


async def test_the_offer_stays_out_of_json_the_ai_agent_and_the_web_page(api, capsys):
    outputs = [
        await _mcp(query="example", json_output=True),
        await agent._TOOL_MAP[NAME]({"query": "example"}),
        await ws._run_tool(NAME, "example"),
        (await _post({"input": "example"})).text,
        (await _post(None, path=f"/api/stream/{NAME}?input=example")).text,
    ]
    assert not [out for out in outputs if "Full records" in out]


def test_the_offer_stays_out_of_json_on_the_command_line(api, capsys):
    assert "Full records" not in _cli(capsys, "--json", "leakcheck", "example")


async def test_the_offer_adds_nothing_to_the_graph_or_the_checks(api):
    """Even if a printed result is fed back in."""
    result = await lc.run_leakcheck_osint("example@example.com")
    printed = lc.with_key_offer(result)
    assert printed != result
    assert EXTRACTOR_REGISTRY[NAME](printed, EMAIL) == EXTRACTOR_REGISTRY[NAME](result, EMAIL)
    assert classify(printed) is classify(result)
    lists = [finalize("", [Check(NAME, "example@example.com", text)]) for text in (result, printed)]
    assert lists[0] == lists[1] and "Full records" not in lists[1]


def test_cli_refuses_an_unknown_type(api, capsys):
    with patch("sys.argv", ["openosint", "leakcheck", "example", "--type", "password"]), pytest.raises(SystemExit):
        cli.main()
    assert api.calls == []


# --- the web server ----------------------------------------------------------


async def _post(body, host="127.0.0.1", path=f"/api/run/{NAME}", headers=None):
    ws._RATE_STORE.clear()
    app = ws.create_app(host=host)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://127.0.0.1", headers=headers) as client:
        return await (client.get(path) if body is None else client.post(path, json=body))


async def test_web_run_passes_the_type_and_the_callers_key(api):
    api.reply = Reply(pro(ROW))
    answer = (await _post({"input": "example.com", "search_type": "username", "api_keys": {"LEAKCHECK_API_KEY": KEY}})).json()
    assert answer["outcome"] == "found" and "Searched as: username" in answer["output"]
    assert api.calls[0][1]["headers"]["X-API-Key"] == KEY and KEY not in json.dumps(answer)


@pytest.mark.parametrize("search_type", ["password", "hash", "origin", "keyword", "phash", "", "EMAIL"])
async def test_web_run_refuses_other_types_before_any_request(api, search_type):
    answer = (await _post({"input": "example", "search_type": search_type})).json()
    assert answer["outcome"] == "not_checked" and "Invalid search type" in answer["output"]
    assert await ws._run_tool(NAME, "example", search_type=search_type or "x") == answer["output"]
    assert api.calls == []


@pytest.mark.parametrize("search_type", ["username", "password"])
async def test_the_restricted_block_comes_before_the_type_check(api, search_type):
    body = {"input": "example", "search_type": search_type, "api_keys": {"LEAKCHECK_API_KEY": KEY}}
    reply = await _post(body, host="0.0.0.0")
    assert reply.status_code == 403 and "Breach-data lookups are disabled" in reply.json()["output"]
    stream = await _post(None, host="0.0.0.0", path=f"/api/stream/{NAME}?input=example")
    assert "Breach-data lookups are disabled" in stream.text
    assert api.calls == []


_FORWARDED = {"X-Forwarded-For": "203.0.113.9"}


@pytest.mark.parametrize("own_key", [{}, {"LEAKCHECK_API_KEY": KEY}], ids=["keyless", "own key"])
@pytest.mark.parametrize(
    "host,headers,trusted",
    [
        ("0.0.0.0", {}, False),
        ("127.0.0.1", _FORWARDED, False),
        ("127.0.0.1", {"X-Forwarded-Proto": "https, http"}, True),
    ],
    ids=["public bind", "undeclared proxy", "contradicting headers"],
)
async def test_restricted_web_mode_blocks_both_endpoints(api, monkeypatch, host, headers, trusted, own_key):
    monkeypatch.setattr(ws, "OPENOSINT_TRUSTED_PROXY", trusted)
    run = await _post({"input": "example", "api_keys": own_key}, host=host, headers=headers)
    stream = await _post(None, host=host, path=f"/api/stream/{NAME}?input=example", headers=headers)
    assert run.status_code == 403
    assert all("Breach-data lookups are disabled" in reply.text for reply in (run, stream))
    assert api.calls == []


@pytest.fixture
def trusted_proxy(monkeypatch):
    monkeypatch.setattr(ws, "OPENOSINT_TRUSTED_PROXY", True)
    monkeypatch.setenv("LEAKCHECK_API_KEY", KEY)


async def test_a_direct_local_request_uses_the_servers_key(api, monkeypatch):
    monkeypatch.setattr(ws, "OPENOSINT_TRUSTED_PROXY", False)
    monkeypatch.setenv("LEAKCHECK_API_KEY", KEY)
    api.reply = Reply(pro(ROW))
    await _post({"input": "example"})
    await _post(None, path=f"/api/stream/{NAME}?input=example")
    await ws._run_tool(NAME, "example")
    assert [sent["headers"].get("X-API-Key") for _, sent in api.calls] == [KEY] * 3


@pytest.mark.parametrize("headers", [_FORWARDED, {}], ids=["forwarded", "proxy adds no header"])
async def test_behind_a_trusted_proxy_the_servers_key_is_never_used(api, trusted_proxy, headers):
    run = await _post({"input": "example"}, headers=headers)
    stream = await _post(None, path=f"/api/stream/{NAME}?input=example", headers=headers)
    chat = await ws._run_tool(NAME, "example")
    assert all("public API, without a key" in text for text in (run.json()["output"], stream.text, chat))
    assert [url for url, _ in api.calls] == ["https://leakcheck.io/api/public"] * 3
    assert not [sent for _, sent in api.calls if "X-API-Key" in sent["headers"]]


@pytest.mark.parametrize("value,kind", [("example.com", "domain"), ("+39 040 123456", "phone")])
async def test_behind_a_trusted_proxy_the_refusal_says_why_and_what_to_do(api, trusted_proxy, value, kind):
    run = (await _post({"input": value}, headers=_FORWARDED)).json()
    stream = (await _post(None, path=f"/api/stream/{NAME}?input={quote(value)}", headers=_FORWARDED)).text
    chat = await ws._run_tool(NAME, value)
    assert run["outcome"] == "not_checked" and run["output"] == chat
    for text in (stream, chat):
        assert "the server's LeakCheck key is not used for web requests on this instance" in text
        assert "Send your own key with the request" in text and "openosint leakcheck" in text
        assert f"Searched as: {kind}" in text
        # Not the message for a missing key: here the key may well be set, and setting it would not help.
        assert "not set" not in text and "[key_required]" not in text and KEY not in text
    assert api.calls == []


async def test_a_local_instance_without_a_key_still_says_that_it_is_missing(api, monkeypatch):
    monkeypatch.setattr(ws, "OPENOSINT_TRUSTED_PROXY", False)
    assert "[key_required] LEAKCHECK_API_KEY" in await ws._run_tool(NAME, "example.com")


async def test_behind_a_trusted_proxy_a_caller_may_use_their_own_key(api, trusted_proxy):
    api.reply = Reply(pro(ROW))
    await _post({"input": "example", "api_keys": {"LEAKCHECK_API_KEY": "callers-own"}}, headers=_FORWARDED)
    assert [sent["headers"]["X-API-Key"] for _, sent in api.calls] == ["callers-own"]


# --- the documentation -------------------------------------------------------


@pytest.mark.parametrize("reply,key", [(PUBLIC, ""), (pro(ROW), KEY)], ids=["keyless", "own key"])
async def test_the_integration_page_shows_what_the_tool_prints(api, reply, key):
    page = (ROOT / "docs/integrations/leakcheck.md").read_text(encoding="utf-8")
    api.reply = Reply(reply)
    assert f"```\n{lc.with_key_offer(await lc.run_leakcheck_osint('example@example.com', api_key=key))}\n```" in page


def test_every_leakcheck_sign_up_link_is_the_sponsors_exact_address():
    page = (ROOT / "docs/integrations/leakcheck.md").read_text(encoding="utf-8")
    links = re.findall(r"\]\((https://(?:www\.)?leakcheck\.io[^)]*)\)", page)
    links = [link for link in links if link != "https://leakcheck.io/tos"]  # their terms: not a sign-up link
    assert links and set(links) == {"https://leakcheck.io/?from=gh_openosint"}


async def test_troubleshooting_quotes_the_real_message(api, trusted_proxy):
    page = (ROOT / "site/content/docs/troubleshooting.md").read_text(encoding="utf-8")
    heading = next(line for line in page.splitlines() if line.startswith("## `the server's LeakCheck key"))
    assert heading.removeprefix("## ").strip("`") in await ws._run_tool(NAME, "example.com")


# --- the sponsor's placements ------------------------------------------------


def test_the_sponsor_entry_uses_the_agreed_words_and_address():
    entry, = [s for s in load_sponsors() if s["name"] == "LeakCheck"]
    assert entry["url"] == "https://leakcheck.io/?from=gh_openosint"
    assert entry["tagline"] == "Search 10B+ leaked records by email, username, phone or domain"
    assert (entry["tier"], entry["tool"]) == ("featured", NAME)
    assert (ROOT / entry["integration_doc"]).is_file()
    for field in ("html_logo", "html_logo_dark"):
        assert (ROOT / entry[field].split("/main/")[1]).is_file()


@pytest.mark.parametrize("path", ["SPONSORSHIP.md", "docs/integrations/index.md"])
def test_the_breach_category_is_taken(path):
    row, = [r for r in (ROOT / path).read_text(encoding="utf-8").splitlines() if r.startswith("| Breach /")]
    assert "LeakCheck" in row and "open" not in row.lower()


def test_the_readme_lists_it_directly_above_search_breach():
    rows = [r for r in (ROOT / "README.md").read_text(encoding="utf-8").splitlines() if r.startswith("| [`search_")]
    at = next(i for i, r in enumerate(rows) if r.startswith("| [`search_breach`]"))
    assert rows[at - 1].startswith(f"| [`{NAME}`]") and "*(sponsored)*" in rows[at - 1]


def test_the_web_page_credits_leakcheck_under_its_results():
    page = (ROOT / "openosint/web/index.html").read_text(encoding="utf-8")
    link = page[page.index('data-testid="powered-by-leakcheck"'):].split("</a>")[0]
    assert "part.tool === 'search_leakcheck'" in link and "part.output" in link
    assert ':href="leakcheckUrl()"' in link and 'rel="noopener sponsored"' in link and "Powered by LeakCheck" in link


@pytest.mark.parametrize("on,url", [("", "https://leakcheck.io/?from=gh_openosint"), ("1", "https://leakcheck.io/")])
async def test_the_credit_link_carries_the_referral_only_outside_investigation_only_mode(monkeypatch, on, url):
    """The page takes the address from /api/sponsors; its fallback has no referral parameter."""
    monkeypatch.setenv("OPENOSINT_INVESTIGATION_ONLY", on)
    sponsors = (await _post(None, path="/api/sponsors")).json()["sponsors"]
    assert [s["url"] for s in sponsors if s.get("tool") == NAME] == [url]
    page = (ROOT / "openosint/web/index.html").read_text(encoding="utf-8")
    assert "gh_openosint" not in page and "|| 'https://leakcheck.io/'" in page


# --- investigation-only mode -------------------------------------------------


async def test_the_tool_works_in_investigation_only_mode(api, monkeypatch):
    monkeypatch.setenv("OPENOSINT_INVESTIGATION_ONLY", "1")
    assert classify(await lc.run_leakcheck_osint("example")) is Outcome.FOUND


# --- the list of checks ------------------------------------------------------


@pytest.mark.parametrize("claim", ["No data breaches were found.", "The address has not been leaked."])
def test_a_breach_claim_needs_a_leakcheck_answer_or_another_breach_check(claim):
    answered = Check(NAME, "example", "No matches in LeakCheck for 'example'.")
    failed = Check(NAME, "example", "Scan error: LeakCheck returned HTTP 500.")
    assert claim in finalize(claim, [answered])
    assert claim not in finalize(claim, [failed])

