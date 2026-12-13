"""A missing-key link reaches the person in every interface, once per tool per session, with its disclosure."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from openosint import brightdata, repl
from openosint.settings_catalog import (
    SETTINGS,
    SHOW_USER_TAG,
    key_links,
    missing_keys_message,
    parse_key_required,
)
from openosint.web_server import _with_key_prompts

ALL_BD = ["BRIGHTDATA_API_KEY", "BRIGHTDATA_SERP_ZONE"]
INDEX = Path(repl.__file__).parent / "web" / "index.html"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for setting in SETTINGS:
        monkeypatch.delenv(setting.key, raising=False)
    monkeypatch.delenv(brightdata.OPT_OUT_ENV, raising=False)
    monkeypatch.setattr(brightdata, "_surface", "cli")


def _drain(events):
    async def collect():
        return [e async for e in _with_key_prompts(_aiter(events))]

    return asyncio.run(collect())


async def _aiter(items):
    for item in items:
        yield item


class TestParseAndLinks:
    def test_parse_reads_the_tag_line(self):
        message = missing_keys_message("search_dorks_live", ALL_BD)
        assert parse_key_required(message) == ALL_BD

    def test_parse_ignores_ordinary_output(self):
        assert parse_key_required("Found 3 results\nhttps://example.com") == []
        assert parse_key_required("") == []

    def test_bright_data_link_carries_the_disclosure(self):
        [link] = key_links(ALL_BD)
        assert link["url"].startswith("https://get.brightdata.com/openosint-signup?")
        assert brightdata.REFERRAL_DISCLOSURE in link["note"]

    def test_opt_out_gives_a_plain_link_and_no_disclosure(self, monkeypatch):
        monkeypatch.setenv(brightdata.OPT_OUT_ENV, "1")
        [link] = key_links(ALL_BD)
        assert link["url"] == "https://brightdata.com"
        assert "commission" not in link["note"]

    def test_an_account_holder_missing_only_a_zone_gets_no_signup_link(self):
        assert key_links(["BRIGHTDATA_SERP_ZONE"]) == []


class TestMcpShowUserLine:
    def test_mcp_asks_the_model_to_show_the_link_once_per_tool(self, monkeypatch):
        monkeypatch.setattr(brightdata, "_surface", "mcp")
        first = missing_keys_message("search_dorks_live", ALL_BD)
        second = missing_keys_message("search_dorks_live", ALL_BD)
        other_tool = missing_keys_message("search_footprint", ALL_BD)

        assert SHOW_USER_TAG in first and "exactly as written" in first
        assert SHOW_USER_TAG not in second
        assert "Get one: https://get.brightdata.com/" in second  # the model still has the link
        assert SHOW_USER_TAG in other_tool

    def test_the_show_user_line_follows_the_link_and_its_disclosure(self, monkeypatch):
        monkeypatch.setattr(brightdata, "_surface", "mcp")
        lines = missing_keys_message("search_dorks_live", ALL_BD).splitlines()
        get_one = next(i for i, line in enumerate(lines) if line.startswith("Get one:"))
        assert brightdata.REFERRAL_DISCLOSURE in lines[get_one]
        assert lines[get_one + 1].startswith(SHOW_USER_TAG)

    @pytest.mark.parametrize("surface", ["cli", "webui", "webui-remote"])
    def test_other_surfaces_show_the_link_themselves(self, monkeypatch, surface):
        monkeypatch.setattr(brightdata, "_surface", surface)
        assert SHOW_USER_TAG not in missing_keys_message("search_dorks_live", ALL_BD)

    def test_no_show_user_line_without_a_link(self, monkeypatch):
        monkeypatch.setattr(brightdata, "_surface", "mcp")
        assert SHOW_USER_TAG not in missing_keys_message("search_dorks_live", ["BRIGHTDATA_SERP_ZONE"])

    def test_opt_out_still_relays_the_plain_link_without_commission(self, monkeypatch):
        monkeypatch.setattr(brightdata, "_surface", "mcp")
        monkeypatch.setenv(brightdata.OPT_OUT_ENV, "1")
        message = missing_keys_message("search_dorks_live", ALL_BD)
        assert "Get one: https://brightdata.com" in message and SHOW_USER_TAG in message
        assert "commission" not in message and "get.brightdata.com" not in message


class TestWebChatStream:
    def test_a_missing_key_result_is_followed_by_a_key_required_event(self, monkeypatch):
        monkeypatch.setattr(brightdata, "_surface", "webui")
        output = missing_keys_message("search_dorks_live", ALL_BD)
        events = _drain([{"type": "tool_result", "tool": "search_dorks_live", "output": output}])

        assert [e["type"] for e in events] == ["tool_result", "key_required"]
        prompt = events[1]
        assert prompt["tool"] == "search_dorks_live" and prompt["missing_keys"] == ALL_BD
        [link] = prompt["links"]
        assert "sid1=webui" in link["url"] and brightdata.REFERRAL_DISCLOSURE in link["note"]

    def test_ordinary_results_pass_through_unchanged(self):
        events = [
            {"type": "text", "content": "hi"},
            {"type": "tool_result", "tool": "search_dns", "output": "A 93.184.216.34"},
            {"type": "done"},
        ]
        assert _drain(events) == events

    def test_both_chat_paths_use_one_once_per_tool_handler(self):
        html = INDEX.read_text(encoding="utf-8")
        assert html.count("this._onKeyRequired(evt, msgIdx)") == 2  # server SSE and client-side loop
        assert "if (!evt.tool || this.keyPrompted[evt.tool]) return;" in html

    def test_tool_output_links_are_bound_not_injected(self):
        html = INDEX.read_text(encoding="utf-8")
        assert 'x-for="(seg, si) in linkSegments(line)"' in html
        assert ':href="seg.url"' in html
        # Links in tool output are checked to be https before they are bound.
        assert "u.protocol === 'https:' ? u.href : ''" in html


class TestRepl:
    def _repl(self):
        return SimpleNamespace(_key_prompted=set())

    def test_prints_a_missing_key_result_once_per_tool(self, monkeypatch):
        shown: list[str] = []
        monkeypatch.setattr(repl, "_print_key_required", shown.append)
        message = missing_keys_message("search_dorks_live", ALL_BD)
        calls = [
            SimpleNamespace(name="search_dorks_live", result=message),
            SimpleNamespace(name="search_dns", result="A 1.2.3.4"),
            SimpleNamespace(name="search_dorks_live", result=message),
        ]
        session = self._repl()

        repl.OpenOSINTRepl._show_key_prompts(session, calls)
        repl.OpenOSINTRepl._show_key_prompts(session, calls)  # a later turn, same session

        assert shown == [message]

    def test_the_printed_panel_keeps_the_link_and_disclosure(self, monkeypatch):
        printed = []
        monkeypatch.setattr(repl.console, "print", lambda *a, **k: printed.extend(a))
        repl._print_key_required(missing_keys_message("search_dorks_live", ALL_BD))

        text = "".join(str(p.renderable.plain) for p in printed if hasattr(p, "renderable"))
        assert "https://get.brightdata.com/openosint-signup?" in text
        assert brightdata.REFERRAL_DISCLOSURE in text
        assert "[key_required]" not in text


class TestEnabledLine:
    def test_the_message_says_the_tool_is_enabled_and_only_needs_the_key(self):
        message = missing_keys_message("search_dorks_live", ALL_BD)
        assert (
            "This tool is enabled; it only needs Bright Data API key and Bright Data SERP zone name."
            in message.splitlines()
        )

    def test_a_passive_mode_refusal_does_not_claim_the_tool_is_enabled(self):
        from openosint.settings_catalog import missing_keys_extra

        assert "is enabled" not in missing_keys_extra("scrape_url", ["BRIGHTDATA_API_KEY"])
